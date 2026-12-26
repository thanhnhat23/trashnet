if(NOT CMAKE_BUILD_EARLY_EXPANSION AND NOT EXISTS "${CMAKE_CURRENT_LIST_DIR}/wifi_pair_key.h")
    execute_process(COMMAND "${PYTHON}" "${CMAKE_CURRENT_LIST_DIR}/gen_pair_key.py"
                    COMMAND_ERROR_IS_FATAL ANY)
endif()

idf_component_register(
    SRCS "tn_common.c" "wifi_sync.c"
    INCLUDE_DIRS "include"
    REQUIRES nvs_flash esp_wifi esp_event esp_netif esp_http_server esp_http_client json mdns app_update driver lwip esp_timer mbedtls
)
