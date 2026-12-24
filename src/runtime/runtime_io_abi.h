/* The native driver owns requests until their completion callback. The task
   runtime owns buffers and identifies a wait by root, job and request number.
   A submission may return an immediate result with no request. Otherwise
   it publishes a request and poll delivers its final callback. Cancellation
   does not invoke application callbacks inline. Only gs_thread_driver.notify
   may run outside the creating thread. */
typedef void (*gs_io_completion)(uint64_t domain, uint64_t job, uint64_t serial, int64_t result);
enum gs_net_kind { GS_NET_LISTEN, GS_NET_ACCEPT, GS_NET_CONNECT, GS_NET_READ, GS_NET_WRITE, GS_NET_SHUTDOWN, GS_NET_CONNECT_HOST };
typedef struct {
    uint8_t bytes[16], family;
    uint16_t port;
    uint32_t scope;
} gs_net_address;
typedef struct {
    gs_net_address address;
    void *socket, *acquired;
    unsigned char *bytes;
    unsigned size;
    int backlog;
    uint8_t kind, committed, unknown_progress;
    /* Keep the virtual clock's deadline-before-host-poll ordering. */
    uint8_t defer_read;
} gs_net_operation;
typedef struct {
    int64_t (*start)(void *loop, uint64_t domain, uint64_t job, uint64_t serial,
                     gs_net_operation *op, void **request);
    int (*local_address)(void *socket, gs_net_address *address);
    void (*close)(void *socket);
} gs_net_driver;
typedef struct {
    void *(*open_loop)(gs_io_completion complete);
    void (*close_loop)(void *loop);
    void (*poll)(void *loop, int64_t timeout_ms);
    int (*read_at)(void *loop, uint64_t domain, uint64_t job, uint64_t serial,
                   int fd, int64_t offset, unsigned char *buffer, unsigned size, void **request);
    void (*cancel)(void *request);
    int (*open_reader)(void *loop, uint64_t domain, uint64_t job, uint64_t serial,
                       const char *path, void **request);
    const gs_net_driver *net;
    int (*create_new)(void *loop, uint64_t domain, uint64_t job, uint64_t serial,
                      const char *path, void **request);
    /* On completion with a negative result, report whether bytes may have landed. */
    int (*write_at)(void *loop, uint64_t domain, uint64_t job, uint64_t serial,
                    int fd, int64_t offset, unsigned char *bytes, unsigned size,
                    uint8_t *unknown, void **request);
} gs_io_driver;
/* Separate capability: a host without stop support keeps its original I/O ABI. */
typedef struct {
    const gs_io_driver *io;
    int (*enable)(void *loop);
    int (*wait)(void *loop, uint64_t domain, uint64_t job, uint64_t serial, void **request);
} gs_stop_driver;
/* Only notify runs on a different thread. A matching completion on the
   owner loop must detach the observer before closing the event handle. */
typedef struct {
    const gs_io_driver *io;
    int (*start)(void *loop, uint64_t domain, uint64_t job, uint64_t serial, void **request);
    void (*notify)(void *request);
} gs_thread_driver;
