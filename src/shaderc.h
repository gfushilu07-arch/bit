/* The compiler's shader compiler: GLSL in, a gfx shader blob out
   (src/gfx_blob.h). Implemented in C by src/shaderc.c over the copied
   third_party/cute_spirv; always built, with or without SDL, so that a
   program embedding shaders typechecks and emits C the same either way. */

#ifndef GS_SHADERC_H
#define GS_SHADERC_H

#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    unsigned char *blob;   /* malloc'd; set on success */
    size_t size;
    char *error;           /* malloc'd; set on failure, "path:line: error: ..." */
} gs_shaderc_result;

/* Compiles `source` for `stage` (GS_GFX_STAGE_*). `path` names the file in
   error messages, and #include resolves relative to its directory. */
/* Optional include reader. A null result means missing; the returned string
   is borrowed until the next call and copied by the compiler. */
typedef const char *(*gs_shaderc_reader)(const char *path, void *user);
gs_shaderc_result gs_shaderc_compile(const char *source, const char *path, int stage,
                                     gs_shaderc_reader read_include, void *user);
void gs_shaderc_free(gs_shaderc_result *r);

#ifdef __cplusplus
}
#endif

#endif
