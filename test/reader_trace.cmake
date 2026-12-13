# Test builds only, via -DCMAKE_PROJECT_goose_INCLUDE=.../test/reader_trace.cmake.
# JIT file operations live in the host, not in the TinyCC translation unit.
set(trace_header "${CMAKE_CURRENT_LIST_DIR}/runtime/fixtures/reader_failure.h")
if(MSVC)
    set_property(SOURCE src/jit_runtime.c APPEND_STRING PROPERTY COMPILE_FLAGS " /FI\"${trace_header}\"")
else()
    set_property(SOURCE src/jit_runtime.c APPEND_STRING PROPERTY COMPILE_FLAGS " -include \"${trace_header}\"")
endif()
unset(trace_header)
