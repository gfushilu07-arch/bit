/* The executor drives all socket I/O. This adapter owns the TLS state and
   bounded ciphertext buffers; it never keeps a pointer into Sunbit storage. */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <mbedtls/ssl.h>
#include <mbedtls/x509_crt.h>
#include <psa/crypto.h>
#ifdef _WIN32
#define TLS_API __declspec(dllexport)
#else
#define TLS_API __attribute__((visibility("default")))
#endif

enum { NEED_READ = -1, NEED_WRITE = -2, CLOSED = -3, BAD_CHAIN = -4,
       EXPIRED = -5, WRONG_NAME = -6, TLS_FAILURE = -7, BAD_ROOTS = -8, RETRY = -9 };
typedef struct {
    mbedtls_ssl_context ssl;
    mbedtls_ssl_config config;
    mbedtls_x509_crt roots;
    unsigned char in[4096], out[4096];
    size_t in_start, in_end, out_size;
} client;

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

TLS_API void sunbit_tls_free(uint64_t token) {
    client *c = (client *)(uintptr_t)token;
    if (!c) return;
    mbedtls_ssl_free(&c->ssl);
    mbedtls_ssl_config_free(&c->config);
    mbedtls_x509_crt_free(&c->roots);
    free(c);
}
/* The example calls this after every client and executor in the process has stopped. */
TLS_API void sunbit_tls_backend_done(void) { mbedtls_psa_crypto_free(); }

TLS_API int sunbit_tls_open(const unsigned char *name, int size, const unsigned char *pem,
                            int pem_size, uint64_t *out) {
    char hostname[255];
    if (size <= 0 || size >= (int)sizeof hostname || memchr(name, 0, (size_t)size)) return WRONG_NAME;
    memcpy(hostname, name, (size_t)size);
    hostname[size] = 0;
    if (pem_size <= 1 || pem[pem_size - 1] || memchr(pem, 0, (size_t)(pem_size - 1))) return BAD_ROOTS;
    if (psa_crypto_init() != PSA_SUCCESS) return TLS_FAILURE;
    client *c = calloc(1, sizeof *c);
    if (!c) return TLS_FAILURE;
    uint64_t token = (uint64_t)(uintptr_t)c;
    mbedtls_ssl_init(&c->ssl);
    mbedtls_ssl_config_init(&c->config);
    mbedtls_x509_crt_init(&c->roots);
    int error = BAD_ROOTS;
    if (mbedtls_x509_crt_parse(&c->roots, pem, (size_t)pem_size) != 0) goto failed;
    error = TLS_FAILURE;
    if (mbedtls_ssl_config_defaults(&c->config, MBEDTLS_SSL_IS_CLIENT, MBEDTLS_SSL_TRANSPORT_STREAM,
                                    MBEDTLS_SSL_PRESET_DEFAULT) != 0) goto failed;
    mbedtls_ssl_conf_authmode(&c->config, MBEDTLS_SSL_VERIFY_REQUIRED);
    mbedtls_ssl_conf_ca_chain(&c->config, &c->roots, NULL);
    if (mbedtls_ssl_setup(&c->ssl, &c->config) != 0 ||
        mbedtls_ssl_set_hostname(&c->ssl, hostname) != 0) goto failed;
    mbedtls_ssl_set_bio(&c->ssl, c, send_bytes, receive_bytes, NULL);
    memcpy(out, &token, sizeof token);
    return 0;
failed:
    sunbit_tls_free(token);
    return error;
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
TLS_API int sunbit_tls_handshake(uint64_t t) {
    client *c = (client *)(uintptr_t)t;
    return status(c, mbedtls_ssl_handshake(&c->ssl));
}
TLS_API int sunbit_tls_write(uint64_t t, const unsigned char *p, int n) {
    client *c = (client *)(uintptr_t)t;
    if (n <= 0 || n > 4096) return TLS_FAILURE;
    return status(c, mbedtls_ssl_write(&c->ssl, p, (size_t)n));
}
TLS_API int sunbit_tls_read(uint64_t t, unsigned char *p, int n) {
    client *c = (client *)(uintptr_t)t;
    if (n <= 0 || n > 4096) return TLS_FAILURE;
    return status(c, mbedtls_ssl_read(&c->ssl, p, (size_t)n));
}
TLS_API int sunbit_tls_shutdown(uint64_t t) {
    client *c = (client *)(uintptr_t)t;
    return status(c, mbedtls_ssl_close_notify(&c->ssl));
}
TLS_API int sunbit_tls_feed(uint64_t t, const unsigned char *p, int n) {
    client *c = (client *)(uintptr_t)t;
    if (n <= 0 || n > (int)sizeof c->in || c->in_start != c->in_end) return TLS_FAILURE;
    memcpy(c->in, p, (size_t)n);
    c->in_start = 0;
    c->in_end = (size_t)n;
    return 0;
}
TLS_API int sunbit_tls_drain(uint64_t t, unsigned char *p, int cap) {
    client *c = (client *)(uintptr_t)t;
    int n = (int)c->out_size;
    if (cap < n) return TLS_FAILURE;
    memcpy(p, c->out, c->out_size);
    c->out_size = 0;
    return n;
}
