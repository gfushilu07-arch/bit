/* c_headers: part of the generated translation unit. Do not hand the host
   an atexit pointer into an image it can release before process exit. */
#include <stdint.h>
void life_event(int32_t);

#if defined(_MSC_VER) && !defined(__TINYC__)
#include <stdlib.h>
static void header_stop(void) { life_event(5); }
static void __cdecl header_start(void) {
    life_event(4);
    if (atexit(header_stop)) life_event(-1);
}
#pragma section(".CRT$XCV", read)
__declspec(allocate(".CRT$XCV")) void (__cdecl *header_init)(void) = header_start;
#else
__attribute__((constructor)) static void header_start(void) { life_event(4); }
__attribute__((destructor)) static void header_stop(void) { life_event(5); }
#endif
