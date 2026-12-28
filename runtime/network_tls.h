/* Private implementation included only by network.c with C100_NET_OPENSSL.
 * Keep descriptors, private keys and all provider state outside C100. */
#include <openssl/err.h>
#include <openssl/ssl.h>
#include <openssl/x509v3.h>
#if OPENSSL_VERSION_MAJOR != 3
#error "C100_NET_OPENSSL requires system OpenSSL 3"
#endif

enum { RECORD=16384 };
struct Secure {
    SSL *ssl;
    BIO_METHOD *method;
    int client;
    size_t start, end, pending;
    unsigned char input[RECORD], output[RECORD];
};

const char *c100_net_tls_provider(void) {
    return OpenSSL_version(OPENSSL_VERSION);
}

const char *c100_net_tls_protocol(C100Net *net, C100Socket s) {
    Slot *slot=lookup(net,s);
    return slot && slot->state==SECURE ? SSL_get_version(slot->tls->ssl) : NULL;
}

static void tls_free(Slot *slot) {
    struct Secure *tls=slot->tls;
    if (!tls) return;
    SSL_free(tls->ssl);
    BIO_meth_free(tls->method);
    OPENSSL_clear_free(tls,sizeof *tls);
    slot->tls=NULL;
}

/* SSL_set_fd uses system writes which can signal SIGPIPE. Keep the
 * existing per-send suppression and never change process signal handlers. */
static int bio_input(BIO *bio, char *data, int size) {
    Slot *slot=BIO_get_data(bio);
    BIO_clear_retry_flags(bio);
    if (size<=0) return 0;
    ssize_t n=recv(slot->fd,data,(size_t)size,MSG_DONTWAIT);
    if (n<0 && (errno==EAGAIN || errno==EWOULDBLOCK || errno==EINTR))
        BIO_set_retry_read(bio);
    return (int)n;
}

static int bio_output(BIO *bio, const char *data, int size) {
    Slot *slot=BIO_get_data(bio);
    BIO_clear_retry_flags(bio);
    if (size<=0) return 0;
    ssize_t n=send(slot->fd,data,(size_t)size,MSG_DONTWAIT|MSG_NOSIGNAL);
    if (n<0 && (errno==EAGAIN || errno==EWOULDBLOCK || errno==EINTR))
        BIO_set_retry_write(bio);
    return (int)n;
}

static long bio_ctrl(BIO *bio, int command, long arg, void *ptr) {
    (void)bio; (void)arg; (void)ptr;
    return command==BIO_CTRL_FLUSH;
}

/* OpenSSL assigns a finite process-wide set of custom BIO type numbers. */
static CRYPTO_ONCE type_once=CRYPTO_ONCE_STATIC_INIT;
static int bio_type;
static void get_bio_type(void) { bio_type=BIO_get_new_index(); }

static int attach(Slot *slot) {
    if (!CRYPTO_THREAD_run_once(&type_once,get_bio_type) || bio_type<0) return EIO;
    struct Secure *tls=slot->tls;
    tls->method=BIO_meth_new(BIO_TYPE_SOURCE_SINK|bio_type,"C100 stream");
    if (!tls->method || !BIO_meth_set_write(tls->method,bio_output) ||
        !BIO_meth_set_read(tls->method,bio_input) ||
        !BIO_meth_set_ctrl(tls->method,bio_ctrl)) return ENOMEM;
    BIO *bio=BIO_new(tls->method);
    if (!bio) return ENOMEM;
    BIO_set_data(bio,slot);
    BIO_set_init(bio,1);
    SSL_set_bio(tls->ssl,bio,bio);
    return 0;
}

static int no_prompt(char *buf, int size, int writing, void *context) {
    (void)buf; (void)size; (void)writing; (void)context;
    return 0;
}

static int configure(SSL_CTX *ctx, Slot *slot, const char *name, const char *file) {
    struct Secure *tls=slot->tls;
    if (SSL_CTX_get_min_proto_version(ctx)<TLS1_2_VERSION &&
        !SSL_CTX_set_min_proto_version(ctx,TLS1_2_VERSION)) return EPROTO;
    SSL_CTX_clear_options(ctx,SSL_OP_IGNORE_UNEXPECTED_EOF);
    SSL_CTX_set_options(ctx,SSL_OP_NO_COMPRESSION|SSL_OP_NO_RENEGOTIATION);
    SSL_CTX_set_session_cache_mode(ctx,SSL_SESS_CACHE_OFF);
    SSL_CTX_set_default_passwd_cb(ctx,no_prompt);
    if (tls->client) {
        SSL_CTX_set_verify(ctx,SSL_VERIFY_PEER,NULL);
        if (!(file ? SSL_CTX_load_verify_file(ctx,file) : SSL_CTX_set_default_verify_paths(ctx)))
            return EACCES;
    } else {
        if (!file || !SSL_CTX_use_certificate_chain_file(ctx,name) ||
            !SSL_CTX_use_PrivateKey_file(ctx,file,SSL_FILETYPE_PEM) ||
            !SSL_CTX_check_private_key(ctx) || !SSL_CTX_set_num_tickets(ctx,0)) return EINVAL;
    }
    SSL *ssl=tls->ssl=SSL_new(ctx);
    if (!ssl) return ENOMEM;
    if (tls->client) {
        SSL_set_connect_state(ssl);
        X509_VERIFY_PARAM *params=SSL_get0_param(ssl);
        C100Endpoint ip;
        if (!c100_net_address(name,0,&ip)) {
            if (!X509_VERIFY_PARAM_set1_ip_asc(params,name)) return EINVAL;
        } else {
            X509_VERIFY_PARAM_set_hostflags(params,X509_CHECK_FLAG_NO_PARTIAL_WILDCARDS |
                                                   X509_CHECK_FLAG_NEVER_CHECK_SUBJECT);
            if (!valid_name(name) || !SSL_set1_host(ssl,name) ||
                !SSL_set_tlsext_host_name(ssl,name)) return EINVAL;
        }
    } else SSL_set_accept_state(ssl);
    return attach(slot);
}

static int setup(C100Net *net, C100Socket s, int client, const char *name, const char *file) {
    Slot *slot=lookup(net,s);
    if (!slot) return EBADF;
    if (slot->state==CONNECTING) slot->state=FAILED;
    if (slot->state!=STREAM) return ENOTCONN;
    /* An attempted upgrade is irreversible, including a setup failure. */
    slot->state=FAILED;
    if (!(net->grants&C100_NET_TLS)) return EACCES;
    if (!name || !*name || (file && !*file) || slot->used) return EINVAL;
    int err=cancelled(net,slot->fd);
    if (err) return err;
    ERR_clear_error();
    slot->tls=OPENSSL_zalloc(sizeof *slot->tls);
    if (!slot->tls) return ENOMEM;
    slot->tls->client=client;
    SSL_CTX *ctx=SSL_CTX_new(client ? TLS_client_method() : TLS_server_method());
    if (!ctx) return EIO;
    err=configure(ctx,slot,name,file);
    SSL_CTX_free(ctx);
    if (!err) slot->state=NEGOTIATING;
    return err;
}

int c100_net_tls_client(C100Net *net, C100Socket s, const char *name, const char *ca_file) {
    return setup(net,s,1,name,ca_file);
}

int c100_net_tls_server(C100Net *net, C100Socket s, const char *chain, const char *key) {
    return setup(net,s,0,chain,key);
}

enum Action { HANDSHAKE, READ_RECORD, WRITE_RECORD, SHUTDOWN };

/* Repeat an OpenSSL operation only with its original, slot-owned buffers.
 * Either direction may need the opposite readiness event. */
static int advance(C100Net *net, Slot *slot, enum Action action, unsigned ms) {
    struct Secure *tls=slot->tls;
    SSL *ssl=tls->ssl;
    uint64_t end=0;
    int err=deadline(ms,&end);
    if (err) return err;
    for (;;) {
        if ((err=cancelled(net,slot->fd))) return err;
        ERR_clear_error();
        errno=0;
        size_t count=0;
        int rc;
        switch (action) {
        case HANDSHAKE: rc=SSL_do_handshake(ssl); break;
        case READ_RECORD: rc=SSL_read_ex(ssl,tls->input,RECORD,&count); break;
        case WRITE_RECORD: rc=SSL_write_ex(ssl,tls->output,tls->pending,&count); break;
        default: rc=SSL_shutdown(ssl); break;
        }
        if (rc==1) {
            if (action==READ_RECORD) { tls->start=0; tls->end=count; }
            if (action==WRITE_RECORD && count!=tls->pending) {
                slot->state=FAILED;
                return EPROTO;
            }
            return 0;
        }
        int saved=errno;
        int reason=action==SHUTDOWN && !rc ? SSL_ERROR_WANT_READ : SSL_get_error(ssl,rc);
        if (reason==SSL_ERROR_ZERO_RETURN && action==READ_RECORD &&
            (SSL_get_shutdown(ssl)&SSL_RECEIVED_SHUTDOWN)) {
            tls->start=tls->end=0;
            return 0;
        }
        if (reason!=SSL_ERROR_WANT_READ && reason!=SSL_ERROR_WANT_WRITE) {
            slot->state=FAILED;
            if (tls->client && SSL_get_verify_result(ssl)!=X509_V_OK) return EACCES;
            return reason==SSL_ERROR_SYSCALL && saved ? saved : EPROTO;
        }
        if (!ms) return EAGAIN;
        err=wait_for(net,slot->fd,reason==SSL_ERROR_WANT_READ ? POLLIN : POLLOUT,end);
        if (err) return err;
    }
}

int c100_net_tls_handshake(C100Net *net, C100Socket s, unsigned ms) {
    Slot *slot=lookup(net,s);
    if (!slot) return EBADF;
    if (slot->state!=NEGOTIATING) return ENOTCONN;
    int err=advance(net,slot,HANDSHAKE,ms);
    if (err) return err;
    if (slot->tls->client && SSL_get_verify_result(slot->tls->ssl)!=X509_V_OK) {
        slot->state=FAILED;
        return EACCES;
    }
    slot->state=SECURE;
    return 0;
}

static int tls_read(C100Net *net, Slot *slot, void *buffer, size_t capacity,
                    unsigned ms, size_t *count) {
    struct Secure *tls=slot->tls;
    if (ms>C100_NET_MAX_MS) return EINVAL;
    if (tls->pending) return EALREADY;
    int err=cancelled(net,slot->fd);
    if (err) return err;
    if (tls->end==tls->start) {
        err=advance(net,slot,READ_RECORD,ms);
        if (err) return err;
    }
    size_t size=tls->end-tls->start;
    if (size>capacity) size=capacity;
    memcpy(buffer,tls->input+tls->start,size);
    tls->start+=size;
    *count=size;
    return 0;
}

static int tls_write(C100Net *net, Slot *slot, const void *data, size_t size,
                     unsigned ms, size_t *count) {
    struct Secure *tls=slot->tls;
    if (ms>C100_NET_MAX_MS) return EINVAL;
    if (SSL_get_shutdown(tls->ssl)) return EPIPE;
    int err=cancelled(net,slot->fd);
    if (err) return err;
    if (size>RECORD) size=RECORD;
    if (tls->pending && (size!=tls->pending || memcmp(data,tls->output,size)))
        return EALREADY;
    if (!tls->pending) {
        memcpy(tls->output,data,size);
        tls->pending=size;
    }
    err=advance(net,slot,WRITE_RECORD,ms);
    if (err) return err;
    tls->pending=0;
    *count=size;
    return 0;
}

int c100_net_tls_shutdown(C100Net *net, C100Socket s, unsigned ms) {
    Slot *slot=lookup(net,s);
    if (!slot) return EBADF;
    if (slot->state!=SECURE && slot->state!=CLOSING) return ENOTCONN;
    if (ms>C100_NET_MAX_MS) return EINVAL;
    if (slot->tls->pending || slot->tls->start<slot->tls->end) return EALREADY;
    slot->state=CLOSING;
    int err=advance(net,slot,SHUTDOWN,ms);
    if (!err) slot->state=CLOSED;
    return err;
}
