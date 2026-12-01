cmake_minimum_required(VERSION 3.25)
project(testcase_agent_fvp LANGUAGES C ASM)

find_package(MCEmbeddedRuntimeSdk CONFIG REQUIRED)

if(NOT EXISTS "${MC_CASE_SOURCE}")
    message(FATAL_ERROR "MC_CASE_SOURCE must point to a C source file")
endif()

add_executable(testcase "${MC_CASE_SOURCE}")
target_compile_features(testcase PRIVATE c_std_11)
set_target_properties(testcase PROPERTIES SUFFIX ".axf")

target_link_libraries(testcase PRIVATE
    MCEmbeddedRuntimeSdk::Runtime
    MCEmbeddedRuntimeSdk::Sse320FvpBsp
)
target_link_options(testcase PRIVATE
    "LINKER:-Map,$<TARGET_FILE_DIR:testcase>/testcase.map"
)