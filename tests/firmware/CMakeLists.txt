# SPDX-License-Identifier: GPL-3.0-or-later
# Host tests for the pure C++ protocol library and the rf_bridge core. Build out of tree:
#   cmake -S tests/firmware -B /tmp/rf_fw_build && cmake --build /tmp/rf_fw_build && ctest --test-dir /tmp/rf_fw_build
# or just run tests/firmware/run.sh. Options: -DRF_SANITIZE=ON (ASan + UBSan), -DRF_CXX_STD=11|14|17.
cmake_minimum_required(VERSION 3.16)
project(rf_bridge_tests CXX)

set(RF_CXX_STD "17" CACHE STRING "C++ standard (the library must build as 11, 14 and 17)")
option(RF_SANITIZE "Build with -fsanitize=address,undefined" OFF)

# ESPHome only copies files that sit directly in a component directory, so the pure C++ library lives next to the glue.
# The glue (rf_bridge.cpp, automation.h) needs ESPHome headers and is not built here; everything else is pure C++.
set(COMP_DIR ${CMAKE_CURRENT_SOURCE_DIR}/../../components/rf_bridge)
set(PROTO_DIR ${COMP_DIR})
file(GLOB PROTO_SRC ${COMP_DIR}/*.cpp)
list(FILTER PROTO_SRC EXCLUDE REGEX "/(rf_bridge|bridge_core)\\.cpp$")
set(CORE_SRC ${COMP_DIR}/bridge_core.cpp)

add_executable(protocol_tests test_main.cpp ${PROTO_SRC})
target_include_directories(protocol_tests PRIVATE ${PROTO_DIR} ${CMAKE_CURRENT_SOURCE_DIR})
set_target_properties(protocol_tests PROPERTIES CXX_STANDARD ${RF_CXX_STD} CXX_STANDARD_REQUIRED ON CXX_EXTENSIONS OFF)
target_compile_options(protocol_tests PRIVATE -Wall -Wextra -Werror -pedantic -O1 -g)
if(RF_SANITIZE)
  target_compile_options(protocol_tests PRIVATE -fsanitize=address,undefined -fno-sanitize-recover=undefined -fno-omit-frame-pointer)
  target_link_options(protocol_tests PRIVATE -fsanitize=address,undefined)
endif()

# Pure core of the rf_bridge component (queue, sequencer, debounce, JSON builders).
add_executable(core_tests test_core.cpp ${CORE_SRC} ${PROTO_SRC})
target_include_directories(core_tests PRIVATE ${COMP_DIR})
set_target_properties(core_tests PROPERTIES CXX_STANDARD ${RF_CXX_STD} CXX_STANDARD_REQUIRED ON CXX_EXTENSIONS OFF)
target_compile_options(core_tests PRIVATE -Wall -Wextra -Werror -pedantic -O1 -g)
if(RF_SANITIZE)
  target_compile_options(core_tests PRIVATE -fsanitize=address,undefined -fno-sanitize-recover=undefined -fno-omit-frame-pointer)
  target_link_options(core_tests PRIVATE -fsanitize=address,undefined)
endif()

# ArduinoJson -> request mapping used by the ESPHome glue; needs the ArduinoJson sources (-DARDUINOJSON_DIR=<.../src>
# or the ARDUINOJSON_DIR environment variable), otherwise it is skipped.
if(NOT ARDUINOJSON_DIR AND DEFINED ENV{ARDUINOJSON_DIR})
  set(ARDUINOJSON_DIR $ENV{ARDUINOJSON_DIR})
endif()
if(ARDUINOJSON_DIR AND EXISTS ${ARDUINOJSON_DIR}/ArduinoJson.h)
  add_executable(json_glue json_glue.cpp ${CORE_SRC} ${PROTO_SRC})
  target_include_directories(json_glue PRIVATE ${COMP_DIR})
  # SYSTEM: third-party headers must not trip -Werror on newer compilers
  target_include_directories(json_glue SYSTEM PRIVATE ${ARDUINOJSON_DIR})
  set_target_properties(json_glue PROPERTIES CXX_STANDARD 17 CXX_STANDARD_REQUIRED ON CXX_EXTENSIONS OFF)
  # ArduinoJson trips -Wmaybe-uninitialized on newer GCC (reported against the inlined caller); keep it a warning
  target_compile_options(json_glue PRIVATE -Wall -Wextra -Werror -Wno-error=maybe-uninitialized -O1 -g)
  if(RF_SANITIZE)
    target_compile_options(json_glue PRIVATE -fsanitize=address,undefined -fno-sanitize-recover=undefined)
    target_link_options(json_glue PRIVATE -fsanitize=address,undefined)
  endif()
  set(HAVE_JSON_GLUE ON)
else()
  message(STATUS "ARDUINOJSON_DIR not set: json_glue test skipped")
endif()

# The library alone must compile with no exceptions / RTTI, like the ESP8266 build.
add_library(rf_protocols_embedded OBJECT ${PROTO_SRC} ${CORE_SRC})
target_include_directories(rf_protocols_embedded PRIVATE ${PROTO_DIR} ${COMP_DIR})
set_target_properties(rf_protocols_embedded PROPERTIES CXX_STANDARD 11 CXX_STANDARD_REQUIRED ON CXX_EXTENSIONS OFF)
target_compile_options(rf_protocols_embedded PRIVATE -Wall -Wextra -Werror -pedantic -fno-exceptions -fno-rtti -Os)

enable_testing()
add_test(NAME protocol_tests COMMAND protocol_tests)
add_test(NAME core_tests COMMAND core_tests)
add_test(NAME core_json_valid COMMAND python3 ${CMAKE_CURRENT_SOURCE_DIR}/check_json.py $<TARGET_FILE:core_tests>)
if(HAVE_JSON_GLUE)
  add_test(NAME json_glue COMMAND python3 ${CMAKE_CURRENT_SOURCE_DIR}/check_glue.py $<TARGET_FILE:json_glue>)
endif()
add_test(NAME vectors_header_up_to_date
         COMMAND python3 ${CMAKE_CURRENT_SOURCE_DIR}/../../tools/gen_test_header.py --check)
