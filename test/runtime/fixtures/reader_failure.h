/* Forced into traced JIT hosts and the standalone Reader failure fixture only. */
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <io.h>
#else
#include <unistd.h>
#endif

/* Give the CRT a valid FILE whose underlying descriptor is write-only. */
static void reader_write_only(FILE *f) {
    FILE *sink = fopen("write-only.bin", "wb");
    if (!sink) abort();
#ifdef _WIN32
    if (_dup2(_fileno(sink), _fileno(f)) != 0) abort();
#else
    if (dup2(fileno(sink), fileno(f)) < 0) abort();
#endif
    if (fclose(sink)) abort();
}

static size_t reader_real_failure(void *buf, size_t size, size_t count, FILE *f) {
    reader_write_only(f);
    errno = 0;
    size_t n = fread(buf, size, count, f);
    int code = errno;
    if (n || !code || !ferror(f)) abort();
    FILE *record = fopen("observed.errno", "w");
    if (!record) abort();
    fprintf(record, "%d", code);
    if (fclose(record)) abort();
    errno = code;
    return n;
}

#include "../../../bench/logq_reader/trace.h"

static FILE *reader_failed;
static FILE *reader_fail_close;
static int reader_step;

static size_t reader_fread(void *buf, size_t size, size_t count, FILE *f) {
    const char *mode = getenv("BIT_READER_FAULT");
    if (!mode || tracked[0].file != f) return fread(buf, size, count, f);
    if (reader_failed) abort();  /* no more reads until the error is acknowledged */
    if (!strcmp(mode, "real")) return reader_real_failure(buf, size, count, f);
    if (!strcmp(mode, "archive-both")) {
        /* --only finishes and closes the manifest before opening its archive. */
        if (tracked[0].sequence != 2) return fread(buf, size, count, f);
        reader_fail_close = f;
        return reader_real_failure(buf, size, count, f);
    }
    if (++reader_step == 2) {
        /* The first 64 KiB have already been appended. This call returns
           another byte and sets the error flag at the same time. */
        if (size != 1 || count < 2 || fread(buf, 1, 1, f) != 1) abort();
        reader_failed = f;
        errno = !strcmp(mode, "unknown") ? 0 : EACCES;
        return 1;
    }
    return fread(buf, size, count, f);
}

static int reader_ferror(FILE *f) {
    if (reader_failed != f) return ferror(f);
    errno = ERANGE;  /* the caller must already have saved the actual errno */
    return 1;
}

static void reader_clearerr(FILE *f) {
    if (reader_failed == f) reader_failed = NULL;
    clearerr(f);
}

static int reader_fclose(FILE *f) {
    if (f != reader_fail_close) return trace_close(f);
    reader_fail_close = NULL;
    if (trace_close(f)) abort();
    errno = EIO;
    return EOF;
}

#undef fread
#undef ferror
#undef clearerr
#undef fclose
#define fread reader_fread
#define ferror reader_ferror
#define clearerr reader_clearerr
#define fclose reader_fclose
