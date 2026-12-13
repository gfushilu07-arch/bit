/* c_sources: linked into a native program, loaded as a library by bit run.
   All callbacks registered here live in that module, never in TinyCC memory. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

static void event(const char *name) {
    fprintf(stderr, "sunbit-package: %s\n", name);
    fflush(stderr);
}

static void first(void) { event("first"); }
static void second(void) { event("second"); }

#ifdef _MSC_VER
/* MSVC C has no destructor attribute. Check the DLL's own CRT on unload. */
static void finish(void) { event("source-end"); }
static void __cdecl start(void) {
    event("source-init");
    if (atexit(finish)) event("registration-failed");
}
#pragma section(".CRT$XCV", read)
__declspec(allocate(".CRT$XCV")) void (__cdecl *source_init)(void) = start;
#else
__attribute__((constructor)) static void start(void) { event("source-init"); }
__attribute__((destructor)) static void finish(void) { event("source-end"); }
#endif

void life_event(int32_t code) {
    switch (code) {
    case 0:
    case 6:
        event(code == 0 ? "main" : "test-main");
        if (atexit(first) || atexit(second)) event("registration-failed");
        break;
    case 1: event("return"); break;
    case 2: event("exit"); break;
    case 3: event("worker"); break;
    case 4: event("header-init"); break;
    case 5: event("header-end"); break;
    default: event("unknown");
    }
}
