cmake_minimum_required(VERSION 3.14)
project(ds-console VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

find_package(CURL REQUIRED)
find_package(Threads REQUIRED)

if(WIN32)
    set(PLATFORM_LIBS ws2_32)
else()
    set(PLATFORM_LIBS)
endif()

add_executable(ds-console
    main.cpp
    proxy.cpp
    stats.cpp
)

target_link_libraries(ds-console PRIVATE
    CURL::libcurl
    Threads::Threads
    ${PLATFORM_LIBS}
)

target_include_directories(ds-console PRIVATE ${CMAKE_CURRENT_SOURCE_DIR})

# Release optimizations
if(CMAKE_BUILD_TYPE STREQUAL "Release" OR NOT CMAKE_BUILD_TYPE)
    target_compile_options(ds-console PRIVATE -O2)
    if(MSVC)
        target_compile_options(ds-console PRIVATE /O2 /MT)
    endif()
endif()