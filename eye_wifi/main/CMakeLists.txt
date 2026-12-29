idf_component_register(SRCS "camera_main.c" "phonebot_net.c"
                       INCLUDE_DIRS "."
                       PRIV_REQUIRES esp_http_server esp_wifi esp_event esp_netif nvs_flash
                                     esp_psram esp_hw_support bootloader_support esp_timer
                                     console json lwip mdns
                       EMBED_FILES "index.html" "setup.html")
