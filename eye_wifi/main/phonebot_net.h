// PhoneBot NET-01 network manager: STA primary + AP fallback provisioning.
// The camera, image endpoints and nine-point page stay in camera_main.c / index.html.
#pragma once

#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"

#define PHONEBOT_FW_VERSION "NET01-1.0.2"
#define PHONEBOT_HOSTNAME   "phonebot"

typedef struct {
    bool sta_configured;        // 已保存家庭 Wi-Fi 配置
    bool sta_connected;         // 已拿到局域网 IP
    bool ap_active;             // 备用热点当前是否开启
    bool provisioning_forced;   // 控制台强制进入配网模式
    char mode[8];               // "sta" 或 "apsta"
    char wifi_state[16];        // connected / connecting / ap_fallback / unconfigured
    char ip[16];                // STA 局域网 IP（未连接时为空）
    char ap_ip[16];             // 备用热点 IP（未开启时为空）
    char ap_ssid[33];           // 备用热点名称（未开启时为空）
    int rssi;                   // STA 信号强度 dBm（未连接时为 0）
    int reset_reason;           // esp_reset_reason() 枚举值
    const char *reset_reason_name;
    int last_disconnect_reason; // 最近一次 Wi-Fi 断开原因码
    uint32_t uptime_s;
    uint32_t free_heap;
    uint32_t free_psram;
    uint32_t boot_id;           // 每次启动随机生成，用于电脑端判断是否重启
    bool mdns_started;
} phonebot_net_status_t;

// 阶段一：在摄像头 / Wi-Fi 初始化之前调用，初始化 NVS 并读取或生成随机凭据。
esp_err_t phonebot_net_prepare(void);
// 阶段二：创建 netif、启动 Wi-Fi（STA 主模式 + AP 备用）、mDNS、监控任务和串口控制台。
esp_err_t phonebot_net_start(void);

void phonebot_net_get_status(phonebot_net_status_t *out);
bool phonebot_net_sta_configured(void);
bool phonebot_net_ap_enabled(void);
bool phonebot_net_check_token(const char *token);
bool phonebot_net_is_ap_client(int sockfd);
esp_err_t phonebot_net_apply_wifi(const char *ssid, const char *password);
esp_err_t phonebot_net_clear_wifi(void);
void phonebot_net_enter_provisioning(bool enable);
void phonebot_net_request_reconnect(void);
const char *phonebot_net_reset_reason_name(int reason);