cmake_minimum_required(VERSION 3.16)

# Reuse the managed_components from the production project (same chip,
# same IDF version). This avoids re-downloading ~300 MB of components.
set(EXTRA_COMPONENT_DIRS
    "${CMAKE_CURRENT_SOURCE_DIR}/../esp32_p4_h264_spi/managed_components"
)

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(esp32_p4_h264_spi_dma)
