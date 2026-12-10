# Build the same host backend for the JIT and for bit build, entirely offline.
include(FetchContent)
set(LIBUV_BUILD_SHARED OFF CACHE BOOL "Build only the embedded static backend" FORCE)
set(LIBUV_BUILD_TESTS OFF CACHE BOOL "Build upstream libuv tests" FORCE)
set(LIBUV_BUILD_BENCH OFF CACHE BOOL "Build upstream libuv benchmarks" FORCE)
set(sunbit_uv_version "1.53.0")
set(sunbit_uv_sha256 "cb0d6dd2128d5a95bd242c6cc982a24fe608fa93da57b6b4ec763b0018c53e64")
FetchContent_Declare(sunbit_libuv
    URL "${CMAKE_CURRENT_SOURCE_DIR}/third_party/libuv/libuv-v${sunbit_uv_version}.tar.gz"
    URL_HASH "SHA256=${sunbit_uv_sha256}")
FetchContent_MakeAvailable(sunbit_libuv)
target_sources(uv_a PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/src/async_io_uv.c" "${CMAKE_CURRENT_SOURCE_DIR}/src/process_uv.c")
set_target_properties(uv_a PROPERTIES POSITION_INDEPENDENT_CODE ON PREFIX "" OUTPUT_NAME sunbit-io)
if(WIN32)
    set_target_properties(uv_a PROPERTIES SUFFIX ".lib")
endif()
target_link_libraries(goose PRIVATE uv_a)

# Keep the installed archive and its system link flags beside the compiler.
# Passing the archive as a separate argument lets a relocated package use paths
# with spaces and leaves each response file independent of the build tree.
set(io_dir "${TCC_STAGE}/async")
file(MAKE_DIRECTORY "${io_dir}")
configure_file(third_party/libuv/LICENSE "${io_dir}/LICENSE-libuv" COPYONLY)
file(WRITE "${io_dir}/backend.json"
     "{\"name\":\"libuv\",\"version\":\"${sunbit_uv_version}\",\"source_sha256\":\"${sunbit_uv_sha256}\"}\n")
get_target_property(io_libs uv_a LINK_LIBRARIES)
set(io_cc "")
set(io_msvc "")
foreach(lib IN LISTS io_libs)
    string(APPEND io_cc "-l${lib}\n")
    string(APPEND io_msvc "${lib}.lib\n")
endforeach()
file(WRITE "${io_dir}/link-cc.rsp" "${io_cc}")
file(WRITE "${io_dir}/link-msvc.rsp" "${io_msvc}")
add_custom_command(TARGET goose POST_BUILD
    COMMAND "${CMAKE_COMMAND}" -E copy_if_different "$<TARGET_FILE:uv_a>"
            "${io_dir}/$<TARGET_FILE_NAME:uv_a>")
