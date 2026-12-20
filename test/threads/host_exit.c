/* The C host of host_exit.goose, built by run_tests.py with the C the
   compiler writes for the program (--header): the program is started, used
   and ended three times over, each round finding nothing of the last (main's
   line shows the globals fresh, and the queue is empty again); with the
   argument "live", it is ended while a worker of it still runs, which is a
   runtime error. With "wrong-thread" a host-created thread tries to enter
   an export while the initializing thread is outside Goose. */
#include "host_exit.h"
#include <stdio.h>
#include <string.h>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#else
#include <pthread.h>
#endif

#ifdef _WIN32
static DWORD WINAPI call_export(void *unused) {
#else
static void *call_export(void *unused) {
#endif
    (void)unused;
    bump();
    return 0;
}

int main(int argc, char **argv) {
    int live = argc > 1 && !strcmp(argv[1], "live");
    /* The runtime makes stdout unbuffered as it starts; this host's lines
       are to order with the program's from the first. */
    setvbuf(stdout, NULL, _IONBF, 0);
    goose_exit();   /* nothing is started yet: it does nothing */
    if (argc > 1 && !strcmp(argv[1], "wrong-thread")) {
        goose_init(argc, argv);
#ifdef _WIN32
        HANDLE thread = CreateThread(NULL, 0, call_export, NULL, 0, NULL);
        if (!thread) return 2;
        DWORD result = WaitForSingleObject(thread, INFINITE);
        CloseHandle(thread);
        if (result != WAIT_OBJECT_0) return 2;
#else
        pthread_t thread;
        if (pthread_create(&thread, NULL, call_export, NULL)) return 2;
        if (pthread_join(thread, NULL)) return 2;
#endif
        puts("not reached");
        return 0;
    }
    for (int round = 0; round < 3; round++) {
        goose_init(argc, argv);
        goose_init(argc, argv);   /* a second call does nothing */
        long long a = (long long)bump();
        long long b = (long long)bump();
        printf("round %d: %lld %lld\n", round, a, b);
        if (live && round == 2) park();
        goose_exit();
    }
    puts("host done");
    return 0;
}
