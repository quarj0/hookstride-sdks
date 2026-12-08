cmake_minimum_required(VERSION 3.21)
project(hookstride VERSION 0.1.0 LANGUAGES CXX)

include(GNUInstallDirs)
include(CMakePackageConfigHelpers)
find_package(CURL 7.85 REQUIRED)
find_package(OpenSSL 3 REQUIRED COMPONENTS Crypto)
find_package(nlohmann_json 3.10 REQUIRED)

add_library(hookstride src/hookstride.cpp)
add_library(hookstride::hookstride ALIAS hookstride)
target_compile_features(hookstride PUBLIC cxx_std_20)
target_link_libraries(hookstride PUBLIC nlohmann_json::nlohmann_json PRIVATE CURL::libcurl OpenSSL::Crypto)
target_include_directories(hookstride PUBLIC
  $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
  $<INSTALL_INTERFACE:${CMAKE_INSTALL_INCLUDEDIR}>)
set_target_properties(hookstride PROPERTIES WINDOWS_EXPORT_ALL_SYMBOLS ON)

option(HOOKSTRIDE_BUILD_TESTS "Build offline SDK contract tests" ${PROJECT_IS_TOP_LEVEL})
if(HOOKSTRIDE_BUILD_TESTS)
  enable_testing()
  find_package(Python3 3.9 REQUIRED COMPONENTS Interpreter)
  find_program(OPENSSL_EXECUTABLE NAMES openssl REQUIRED)
  add_executable(hookstride_contract tests/contract.cpp)
  target_link_libraries(hookstride_contract PRIVATE hookstride::hookstride)
  add_test(NAME hookstride_offline_contract COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/tests/https_fixture.py ${OPENSSL_EXECUTABLE} $<TARGET_FILE:hookstride_contract>)
  set_tests_properties(hookstride_offline_contract PROPERTIES TIMEOUT 35)
endif()

set(config_dir "${CMAKE_INSTALL_LIBDIR}/cmake/hookstride")
install(TARGETS hookstride EXPORT hookstride-targets)
install(DIRECTORY include/ DESTINATION ${CMAKE_INSTALL_INCLUDEDIR})
install(FILES LICENSE DESTINATION ${CMAKE_INSTALL_DOCDIR})
install(EXPORT hookstride-targets NAMESPACE hookstride:: DESTINATION "${config_dir}")
configure_package_config_file(cmake/hookstride-config.cmake.in
  "${CMAKE_CURRENT_BINARY_DIR}/hookstride-config.cmake" INSTALL_DESTINATION "${config_dir}")
write_basic_package_version_file("${CMAKE_CURRENT_BINARY_DIR}/hookstride-config-version.cmake" COMPATIBILITY SameMinorVersion)
install(FILES
  "${CMAKE_CURRENT_BINARY_DIR}/hookstride-config.cmake"
  "${CMAKE_CURRENT_BINARY_DIR}/hookstride-config-version.cmake"
  DESTINATION "${config_dir}")
