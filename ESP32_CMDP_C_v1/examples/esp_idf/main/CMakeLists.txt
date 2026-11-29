set(CMDP_ROOT "${CMAKE_CURRENT_LIST_DIR}/../../..")
idf_component_register(
    SRCS "benchmark_main.c"
         "${CMDP_ROOT}/src/cmdp_transition.c"
         "${CMDP_ROOT}/src/cmdp_planner.c"
         "${CMDP_ROOT}/src/cmdp_config.c"
         "${CMDP_ROOT}/src/cmdp_calibrations.c"
    INCLUDE_DIRS "${CMDP_ROOT}/include"
    REQUIRES esp_timer heap esp_system freertos)
target_compile_features(${COMPONENT_LIB} PRIVATE c_std_11)
target_compile_options(${COMPONENT_LIB} PRIVATE
    -Wall -Wextra -fno-fast-math -ffp-contract=off)
