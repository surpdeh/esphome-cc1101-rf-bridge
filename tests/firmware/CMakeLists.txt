# SPDX-License-Identifier: GPL-3.0-or-later
# Host tests for the pure C++ protocol library. Build out of tree:
#   cmake -S tests/firmware -B /tmp/rf_fw_build && cmake --build /tmp/rf_fw_build && ctest --test-dir /tmp/rf_fw_build
# or just run tests/firmware/run.sh. Options: -DRF_SANITIZE=ON (ASan + UBSan), -DRF_CXX_STD=11|14|17.
cmake_minimum_required(VERSION 3.16)
project(rf_bridge_protocols_tests CXX)

set(RF_CXX_STD "17" CACHE STRING "C++ standard (the library must build as 11, 14 and 17)")
option(RF_SANITIZE "Build with -fsanitize=address,undefined" OFF)

set(PROTO_DIR ${CMAKE_CURRENT_SOURCE_DIR}/../../components/rf_bridge/protocols)
file(GLOB PROTO_SRC ${PROTO_DIR}/*.cpp)

add_executable(protocol_tests test_main.cpp ${PROTO_SRC})
target_include_directories(protocol_tests PRIVATE ${PROTO_DIR} ${CMAKE_CURRENT_SOURCE_DIR})
set_target_properties(protocol_tests PROPERTIES CXX_STANDARD ${RF_CXX_STD} CXX_STANDARD_REQUIRED ON CXX_EXTENSIONS OFF)
target_compile_options(protocol_tests PRIVATE -Wall -Wextra -Werror -pedantic -O1 -g)
if(RF_SANITIZE)
  target_compile_options(protocol_tests PRIVATE -fsanitize=address,undefined -fno-sanitize-recover=undefined -fno-omit-frame-pointer)
  target_link_options(protocol_tests PRIVATE -fsanitize=address,undefined)
endif()

# The library alone must compile with no exceptions / RTTI, like the ESP8266 build.
add_library(rf_protocols_embedded OBJECT ${PROTO_SRC})
target_include_directories(rf_protocols_embedded PRIVATE ${PROTO_DIR})
set_target_properties(rf_protocols_embedded PROPERTIES CXX_STANDARD 11 CXX_STANDARD_REQUIRED ON CXX_EXTENSIONS OFF)
target_compile_options(rf_protocols_embedded PRIVATE -Wall -Wextra -Werror -pedantic -fno-exceptions -fno-rtti -Os)

enable_testing()
add_test(NAME protocol_tests COMMAND protocol_tests)
add_test(NAME vectors_header_up_to_date
         COMMAND python3 ${CMAKE_CURRENT_SOURCE_DIR}/../../tools/gen_test_header.py --check)
