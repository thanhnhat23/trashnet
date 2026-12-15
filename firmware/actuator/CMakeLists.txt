cmake_minimum_required(VERSION 3.16)
set(EXTRA_COMPONENT_DIRS "${CMAKE_CURRENT_LIST_DIR}/../tn_common")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(trashnet_actuator)
# Wokwi simulator
# idf_component_get_property(tn_common_lib tn_common COMPONENT_LIB)
# target_compile_definitions(${tn_common_lib} PRIVATE DEFAULT_WIFI_SSID="Wokwi-GUEST" DEFAULT_WIFI_PASS="")
# idf_component_get_property(main_lib main COMPONENT_LIB)
# target_compile_definitions(${main_lib} PRIVATE WOKWI_SIM=1)
