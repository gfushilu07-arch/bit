/* The executor drives all socket I/O. This adapter owns the TLS state and
   bounded ciphertext buffers; it never keeps a pointer into Sunbit storage. */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <mbedtls/ssl.h>
#include <mbedtls/x509_crt.h>
#include <psa/crypto.h>
#ifdef _WIN32
#include <windows.h>
#define TLS_API __declspec(dllexport)
static SRWLOCK lock = SRWLOCK_INIT;
#define enter() AcquireSRWLockExclusive(&lock)
#define leave() ReleaseSRWLockExclusive(&lock)
#else
#include <pthread.h>
#define TLS_API __attribute__((visibility("default")))
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
#define enter() pthread_mutex_lock(&lock)
#define leave() pthread_mutex_unlock(&lock)
#endif

enum { NEED_READ = -1, NEED_WRITE = -2, CLOSED = -3, BAD_CHAIN = -4,
       EXPIRED = -5, WRONG_NAME = -6, TLS_FAILURE = -7, BAD_ROOTS = -8, RETRY = -9,
       TOO_LARGE = -10, INVALID = -11, TRUNCATED = -12 };
enum { HANDSHAKE = 1, WRITE, READ, SHUTDOWN };
enum { MAX_BODY = 16 * 1024 * 1024 + 4 };
typedef struct client {
    struct client *next;
    uint64_t id;
    unsigned char name[254], *request, *reply;
    int name_len, started, stage, complete, request_size, sent, limit, received, capacity;
    mbedtls_ssl_context ssl;
    mbedtls_ssl_config config;
    mbedtls_x509_crt roots;
    unsigned char in[4096], out[4096];
    size_t in_start, in_end, out_size;
} client;

/* Handles are never pointer values. A stale copy cannot reopen a freed
   session. Serialize PSA and context operations, never network waits. */
static client *clients;
static uint64_t sequence;
static int live;

static client *lookup(uint64_t id) {
    for (client *c = clients; c; c = c->next) if (c->id == id) return c;
    return NULL;
}

static int send_bytes(void *ctx, const unsigned char *p, size_t n) {
    client *c = ctx;
    size_t space = sizeof c->out - c->out_size;
    if (!space) return MBEDTLS_ERR_SSL_WANT_WRITE;
    if (n > space) n = space;
    memcpy(c->out + c->out_size, p, n);
    c->out_size += n;
    return (int)n;
}
static int receive_bytes(void *ctx, unsigned char *p, size_t n) {
    client *c = ctx;
    size_t left = c->in_end - c->in_start;
    if (!left) return MBEDTLS_ERR_SSL_WANT_READ;
    if (n > left) n = left;
    memcpy(p, c->in + c->in_start, n);
    c->in_start += n;
    return (int)n;
}

static void destroy(client *c) {
    mbedtls_ssl_free(&c->ssl);
    mbedtls_ssl_config_free(&c->config);
    mbedtls_x509_crt_free(&c->roots);
    free(c->request);
    free(c->reply);
    free(c);
}

TLS_API int sunbit_tls_release(uint64_t id) {
    enter();
    client **slot = &clients;
    while (*slot && (*slot)->id != id) slot = &(*slot)->next;
    client *c = *slot;
    int result = c ? 0 : INVALID;
    if (c) {
        *slot = c->next;
        destroy(c);
        if (--live == 0) mbedtls_psa_crypto_free();
    }
    leave();
    return result;
}

TLS_API int sunbit_tls_live(void) {
    enter();
    int count = live;
    leave();
    return count;
}

static int create(const unsigned char *name, int size, const unsigned char *pem, int pem_size,
                  const unsigned char *request, int length, int limit, uint64_t *out) {
    char hostname[255];
    if (size <= 0 || size >= (int)sizeof hostname || memchr(name, 0, (size_t)size)) return WRONG_NAME;
    memcpy(hostname, name, (size_t)size);
    hostname[size] = 0;
    if (pem_size <= 1 || pem_size > 1048577 || pem[pem_size - 1] ||
        memchr(pem, 0, (size_t)(pem_size - 1))) return BAD_ROOTS;
    if (length < 0 || length > MAX_BODY || limit < 0 || limit > MAX_BODY) return TOO_LARGE;
    if (sequence == UINT64_MAX || live == INT32_MAX) return TLS_FAILURE;
    client *c = calloc(1, sizeof *c);
    if (!c) return TLS_FAILURE;
    mbedtls_ssl_init(&c->ssl);
    mbedtls_ssl_config_init(&c->config);
    mbedtls_x509_crt_init(&c->roots);
    int error = TLS_FAILURE;
    if (!live && psa_crypto_init() != PSA_SUCCESS) goto failed;
    if (length && !(c->request = malloc((size_t)length))) goto failed;
    if (length) memcpy(c->request, request, (size_t)length);
    c->request_size = length;
    c->limit = limit;
    c->name_len = size;
    memcpy(c->name, name, (size_t)size);
    error = BAD_ROOTS;
    if (mbedtls_x509_crt_parse(&c->roots, pem, (size_t)pem_size) != 0) goto failed;
    error = TLS_FAILURE;
    if (mbedtls_ssl_config_defaults(&c->config, MBEDTLS_SSL_IS_CLIENT, MBEDTLS_SSL_TRANSPORT_STREAM,
                                    MBEDTLS_SSL_PRESET_DEFAULT) != 0) goto failed;
    mbedtls_ssl_conf_authmode(&c->config, MBEDTLS_SSL_VERIFY_REQUIRED);
    mbedtls_ssl_conf_ca_chain(&c->config, &c->roots, NULL);
    if (mbedtls_ssl_setup(&c->ssl, &c->config) != 0 ||
        mbedtls_ssl_set_hostname(&c->ssl, hostname) != 0) goto failed;
    mbedtls_ssl_set_bio(&c->ssl, c, send_bytes, receive_bytes, NULL);
    c->id = ++sequence;
    c->next = clients;
    clients = c;
    ++live;
    memcpy(out, &c->id, sizeof c->id);
    return 0;
failed:
    destroy(c);
    if (!live) mbedtls_psa_crypto_free();
    return error;
}

TLS_API int sunbit_tls_create(const unsigned char *name, int size, const unsigned char *pem, int pem_size,
                             const unsigned char *request, int length, int limit, uint64_t *out) {
    enter();
    int rc = create(name, size, pem, pem_size, request, length, limit, out);
    leave();
    return rc;
}

TLS_API int sunbit_tls_begin(uint64_t id, unsigned char *name) {
    enter();
    client *c = lookup(id);
    int n = INVALID;
    if (c && !c->started) {
        c->started = 1;
        n = c->name_len;
        memcpy(name, c->name, (size_t)n);
    }
    leave();
    return n;
}

static int status(client *c, int rc) {
    if (rc >= 0) return rc;
    /* TLS 1.3 can yield between records while the previous TCP fragment
       still contains ciphertext. Consume it before asking the executor for more. */
    if (rc == MBEDTLS_ERR_SSL_WANT_READ) return c->in_start < c->in_end ? RETRY : NEED_READ;
    if (rc == MBEDTLS_ERR_SSL_WANT_WRITE) return NEED_WRITE;
    if (rc == MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY) return CLOSED;
    if (rc == MBEDTLS_ERR_SSL_RECEIVED_NEW_SESSION_TICKET) return RETRY;
    if (rc == MBEDTLS_ERR_X509_CERT_VERIFY_FAILED) {
        uint32_t flags = mbedtls_ssl_get_verify_result(&c->ssl);
        if (flags & MBEDTLS_X509_BADCERT_EXPIRED) return EXPIRED;
        if (flags & MBEDTLS_X509_BADCERT_CN_MISMATCH) return WRONG_NAME;
        return BAD_CHAIN;
    }
    return TLS_FAILURE;
}
/* A limit is a ceiling, not a reservation. Retain the same prefix on
   overflow regardless of how the server splits its TLS records. */
static int append_reply(client *c, const unsigned char *bytes, int n) {
    int room = c->limit - c->received;
    int keep = n < room ? n : room;
    int need = c->received + keep;
    if (need > c->capacity) {
        /* Both sizes are bounded by MAX_BODY, well below INT_MAX / 2. */
        int cap = c->capacity ? 2 * c->capacity : 4096;
        if (cap < need) cap = need;
        if (cap > c->limit) cap = c->limit;
        unsigned char *buf = realloc(c->reply, (size_t)cap);
        if (!buf) return TLS_FAILURE;
        c->reply = buf;
        c->capacity = cap;
    }
    if (keep) memcpy(c->reply + c->received, bytes, (size_t)keep);
    c->received = need;
    return keep == n ? RETRY : TOO_LARGE;
}

/* Keep the same request pointer and length on WANT_READ / WANT_WRITE.
   Positive partial progress advances only the plaintext already accepted. */
static int step(client *c, int stage) {
    c->stage = stage;
    if (stage == HANDSHAKE) return status(c, mbedtls_ssl_handshake(&c->ssl));
    if (stage == SHUTDOWN) return status(c, mbedtls_ssl_close_notify(&c->ssl));
    if (stage == WRITE) {
        int left = c->request_size - c->sent;
        if (!left) return 0;
        int n = left > 4096 ? 4096 : left;
        int rc = status(c, mbedtls_ssl_write(&c->ssl, c->request + c->sent, (size_t)n));
        if (rc < 0) return rc;
        if (!rc || rc > n) return TLS_FAILURE;
        c->sent += rc;
        if (c->sent < c->request_size) return RETRY;
        free(c->request);
        c->request = NULL;
        return 0;
    }
    if (stage == READ) {
        unsigned char bytes[4096];
        int rc = status(c, mbedtls_ssl_read(&c->ssl, bytes, sizeof bytes));
        if (rc < 0) return rc;
        if (!rc) return TRUNCATED;
        return append_reply(c, bytes, rc);
    }
    return INVALID;
}

TLS_API int sunbit_tls_step(uint64_t id, int stage) {
    enter();
    client *c = lookup(id);
    int rc = c && c->started ? step(c, stage) : INVALID;
    leave();
    return rc;
}

TLS_API int sunbit_tls_feed(uint64_t id, const unsigned char *p, int n) {
    enter();
    client *c = lookup(id);
    int rc = INVALID;
    if (c && n > 0 && n <= (int)sizeof c->in && c->in_start == c->in_end) {
        memcpy(c->in, p, (size_t)n);
        c->in_start = 0;
        c->in_end = (size_t)n;
        rc = 0;
    }
    leave();
    return rc;
}

TLS_API int sunbit_tls_drain(uint64_t id, unsigned char *p, int cap) {
    enter();
    client *c = lookup(id);
    int n = INVALID;
    if (c && cap >= (int)c->out_size) {
        n = (int)c->out_size;
        memcpy(p, c->out, c->out_size);
        c->out_size = 0;
    }
    leave();
    return n;
}

TLS_API int sunbit_tls_progress(uint64_t id, int *sent, int *received) {
    enter();
    client *c = lookup(id);
    int stage = INVALID;
    if (c) {
        stage = c->stage;
        memcpy(sent, &c->sent, sizeof c->sent);
        memcpy(received, &c->received, sizeof c->received);
    }
    leave();
    return stage;
}

TLS_API int sunbit_tls_complete(uint64_t id) {
    enter();
    client *c = lookup(id);
    int rc = INVALID;
    if (c && c->stage == SHUTDOWN) {
        c->complete = 1;
        rc = 0;
    }
    leave();
    return rc;
}

TLS_API int sunbit_tls_copy(uint64_t id, int offset, unsigned char *dst, int cap) {
    enter();
    client *c = lookup(id);
    int n = INVALID;
    if (c && c->complete && offset >= 0 && offset <= c->received && cap > 0) {
        n = c->received - offset;
        if (n > cap) n = cap;
        if (n) memcpy(dst, c->reply + offset, (size_t)n);
    }
    leave();
    return n;
}
