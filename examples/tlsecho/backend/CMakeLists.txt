cmake_minimum_required(VERSION 3.22)
project(tlsecho_backend C)
# Keep the original tlsecho build command. The package also builds on its own.
add_subdirectory(../tls/backend tls)
