// PhoneBot NET-01 network manager: STA primary + AP fallback provisioning.
// Secrets are stored in NVS and never written to ESP_LOG output or /status.
#include "phonebot_net.h"

#include <stdio.h>
#include <string.h>
#include <stdbool.h>

#include "sdkconfig.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_err.h"
#include "esp_log.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_random.h"
#include "bootloader_random.h"
#include "esp_event.h"
#include "esp_wifi.h"
#include "esp_netif.h"
#include "esp_netif_ip_addr.h"
#include "esp_heap_caps.h"
#include "nvs_flash.h"
#include "nvs.h"
#include "lwip/sockets.h"
#include "mdns.h"
#if defined(CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG)
#include "esp_console.h"
#endif

static const char *TAG = "PhoneBot.NET";

#define NVS_NAMESPACE       "phonebot_net"
#define NVS_KEY_STA_SSID    "wifi_ssid"
#define NVS_KEY_STA_PASS    "wifi_pass"
#define NVS_KEY_AP_SSID     "ap_ssid"
#define NVS_KEY_AP_PASS     "ap_pass"
#define NVS_KEY_API_TOKEN   "api_token"

#define BACKOFF_MIN_MS          2000u
#define BACKOFF_MAX_MS          15000u
#define BOOT_STA_FALLBACK_MS    15000u
#define RUNTIME_AP_FALLBACK_MS  20000u
#define AP_CLOSE_DELAY_MS       5000u
#define CONNECT_ATTEMPT_TIMEOUT 30000u
#define NET_LOOP_MS             250u
#define STA_SYNC_INTERVAL_MS    1000u
#define MDNS_MAX_ATTEMPTS       5
#define MDNS_RETRY_MS           10000u

static portMUX_TYPE s_lock = portMUX_INITIALIZER_UNLOCKED;
static bool s_prepared = false;
static bool s_started = false;
static bool s_sta_configured = false;
static bool s_sta_connected = false;
static bool s_sta_started_event = false;
static bool s_ap_active = false;
static bool s_provisioning_forced = false;
static bool s_apply_pending = false;
static bool s_reconnect_requested = false;
static bool s_mdns_requested = false;
static bool s_mdns_started = false;
static int s_mdns_attempts = 0;

static esp_netif_t *s_sta_netif = NULL;
static esp_netif_t *s_ap_netif = NULL;
static TaskHandle_t s_net_task = NULL;

static char s_sta_ssid[33];
static char s_sta_pass[65];
static char s_ap_ssid[33];
static char s_ap_pass[65];
static char s_api_token[65];
static char s_ip[16];
static char s_ap_ip[16];
static int s_rssi = 0;
static int s_last_disconnect_reason = 0;
static uint32_t s_boot_id = 0;
static uint32_t s_disconnect_seq = 0;
static uint32_t s_got_ip_seq = 0;

static uint32_t now_ms(void)
{
    return (uint32_t)(esp_timer_get_time() / 1000LL);
}

// Same argument order as the classic strlcpy(): (dst, src, size of dst).
// picolibc does not declare strlcpy() unless BSD visibility is enabled.
static void copy_str(char *dst, const char *src, size_t cap)
{
    if (!dst || cap == 0) return;
    if (!src) { dst[0] = '\0'; return; }
    snprintf(dst, cap, "%s", src);
}

static void wake_net_task(void)
{
    TaskHandle_t task = s_net_task;
    if (task) xTaskNotifyGive(task);
}

static void random_bytes(uint8_t *out, size_t len)
{
    // Entropy is only needed during provisioning/credential generation,
    // before Wi-Fi and camera drivers start using the RNG.
    bootloader_random_enable();
    esp_fill_random(out, len);
    bootloader_random_disable();
}

static void make_ap_credentials(char *ssid, size_t ssid_cap, char *password, size_t pass_cap)
{
    static const char alphabet[] = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
    uint8_t rnd[16] = {0};
    random_bytes(rnd, sizeof(rnd));
    snprintf(ssid, ssid_cap, "PhoneBot-%02X%02X", (unsigned)rnd[0], (unsigned)rnd[1]);
    size_t n = pass_cap - 1;
    if (n > 16) n = 16;
    if (n < 12) n = 12;
    for (size_t i = 0; i < n; ++i) {
        password[i] = alphabet[rnd[2 + (i % 14)] & 31u];
    }
    password[n] = '\0';
}

static void make_api_token(char *token, size_t cap)
{
    static const char hex[] = "0123456789abcdef";
    uint8_t rnd[16] = {0};
    random_bytes(rnd, sizeof(rnd));
    if (cap < 33) {
        if (cap) token[0] = '\0';
        return;
    }
    for (size_t i = 0; i < 16; ++i) {
        token[i * 2] = hex[rnd[i] >> 4];
        token[i * 2 + 1] = hex[rnd[i] & 0x0f];
    }
    token[32] = '\0';
}

esp_err_t phonebot_net_prepare(void)
{
    if (s_prepared) return ESP_OK;
    if (s_started) return ESP_ERR_INVALID_STATE;

    esp_err_t err = nvs_flash_init();
    if (err != ESP_OK) {
        // Do not erase existing NVS automatically. A flash/NVS partition problem
        // must be investigated rather than silently destroying stored settings.
        ESP_LOGE(TAG, "NVS init failed: %s", esp_err_to_name(err));
        return err;
    }

    nvs_handle_t h;
    err = nvs_open(NVS_NAMESPACE, NVS_READWRITE, &h);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "NVS namespace open failed: %s", esp_err_to_name(err));
        return err;
    }

    bool need_commit = false;
    esp_err_t werr;

    // nvs_get_str() reports the buffer size including the terminating NUL.
    size_t len = sizeof(s_ap_ssid);
    err = nvs_get_str(h, NVS_KEY_AP_SSID, s_ap_ssid, &len);
    bool ap_ok = (err == ESP_OK && len >= 2 && len <= sizeof(s_ap_ssid) &&
                  strlen(s_ap_ssid) >= 1 && strlen(s_ap_ssid) <= 32);
    if (ap_ok) {
        len = sizeof(s_ap_pass);
        err = nvs_get_str(h, NVS_KEY_AP_PASS, s_ap_pass, &len);
        ap_ok = (err == ESP_OK && len >= 9 && len <= sizeof(s_ap_pass) &&
                 strlen(s_ap_pass) >= 8 && strlen(s_ap_pass) <= 63);
    }
    if (!ap_ok) {
        make_ap_credentials(s_ap_ssid, sizeof(s_ap_ssid), s_ap_pass, sizeof(s_ap_pass));
        werr = nvs_set_str(h, NVS_KEY_AP_SSID, s_ap_ssid);
        if (werr == ESP_OK) werr = nvs_set_str(h, NVS_KEY_AP_PASS, s_ap_pass);
        if (werr != ESP_OK) {
            nvs_close(h);
            ESP_LOGE(TAG, "NVS write (AP credentials) failed: %s", esp_err_to_name(werr));
            return werr;
        }
        need_commit = true;
    }

    len = sizeof(s_api_token);
    err = nvs_get_str(h, NVS_KEY_API_TOKEN, s_api_token, &len);
    size_t tchars = (err == ESP_OK) ? strlen(s_api_token) : 0;
    if (!(err == ESP_OK && tchars >= 16 && tchars <= 64)) {
        make_api_token(s_api_token, sizeof(s_api_token));
        werr = nvs_set_str(h, NVS_KEY_API_TOKEN, s_api_token);
        if (werr != ESP_OK) {
            nvs_close(h);
            ESP_LOGE(TAG, "NVS write (API token) failed: %s", esp_err_to_name(werr));
            return werr;
        }
        need_commit = true;
    }

    char ssid[33] = {0};
    char pass[65] = {0};
    size_t ssid_len = sizeof(ssid);
    size_t pass_len = sizeof(pass);
    esp_err_t e1 = nvs_get_str(h, NVS_KEY_STA_SSID, ssid, &ssid_len);
    esp_err_t e2 = nvs_get_str(h, NVS_KEY_STA_PASS, pass, &pass_len);
    if (e1 == ESP_OK && e2 == ESP_OK && ssid_len >= 2 && ssid_len <= 33 &&
        pass_len >= 9 && pass_len <= 65) {
        memcpy(s_sta_ssid, ssid, ssid_len);
        memcpy(s_sta_pass, pass, pass_len);
        s_sta_configured = strlen(s_sta_ssid) >= 1 && strlen(s_sta_pass) >= 8;
    } else {
        s_sta_ssid[0] = '\0';
        s_sta_pass[0] = '\0';
        s_sta_configured = false;
    }

    if (need_commit) {
        err = nvs_commit(h);
        if (err != ESP_OK) {
            nvs_close(h);
            ESP_LOGE(TAG, "NVS commit failed: %s", esp_err_to_name(err));
            return err;
        }
    }
    nvs_close(h);

    uint8_t bid[4] = {0};
    random_bytes(bid, sizeof(bid));
    s_boot_id = ((uint32_t)bid[0]) | ((uint32_t)bid[1] << 8) |
                ((uint32_t)bid[2] << 16) | ((uint32_t)bid[3] << 24);
    s_prepared = true;
    ESP_LOGI(TAG, "NVS ready; STA configured=%s; local secrets are not logged",
             s_sta_configured ? "yes" : "no");
    return ESP_OK;
}

const char *phonebot_net_reset_reason_name(int reason)
{
    switch ((esp_reset_reason_t)reason) {
    case ESP_RST_POWERON:  return "POWERON";
    case ESP_RST_EXT:      return "EXTERNAL_PIN";
    case ESP_RST_SW:       return "SOFTWARE_RESTART";
    case ESP_RST_PANIC:    return "PANIC";
    case ESP_RST_INT_WDT:  return "INTERRUPT_WATCHDOG";
    case ESP_RST_TASK_WDT: return "TASK_WATCHDOG";
    case ESP_RST_WDT:      return "OTHER_WATCHDOG";
    case ESP_RST_DEEPSLEEP:return "DEEPSLEEP_WAKE";
    case ESP_RST_BROWNOUT: return "BROWNOUT";
    case ESP_RST_SDIO:     return "SDIO";
    case ESP_RST_USB:      return "USB";
    case ESP_RST_JTAG:     return "JTAG";
    case ESP_RST_EFUSE:    return "EFUSE_ERROR";
    case ESP_RST_PWR_GLITCH: return "POWER_GLITCH";
    case ESP_RST_CPU_LOCKUP: return "CPU_LOCKUP";
    default:               return "UNKNOWN";
    }
}

static void copy_ip(char *dst, size_t cap, const esp_ip4_addr_t *ip)
{
    if (!dst || cap == 0) return;
    if (!ip || ip->addr == 0) {
        dst[0] = '\0';
        return;
    }
    snprintf(dst, cap, IPSTR, IP2STR(ip));
}

// One mDNS start attempt. Returns true when the responder is running.
// Failure is never fatal: the numeric STA IP address keeps working.
static bool try_start_mdns(void)
{
    esp_err_t err = mdns_init();
    if (err == ESP_ERR_INVALID_STATE) err = ESP_OK;   // already initialised
    if (err == ESP_OK) err = mdns_hostname_set(PHONEBOT_HOSTNAME);
    if (err == ESP_OK) err = mdns_instance_name_set("PhoneBot Camera");
    if (err == ESP_OK) {
        mdns_txt_item_t txt[] = {
            {"device", "PhoneBot"},
            {"version", PHONEBOT_FW_VERSION},
        };
        err = mdns_service_add(NULL, "_http", "_tcp", 80, txt, 2);
    }
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "mDNS start failed: %s", esp_err_to_name(err));
        return false;
    }
    taskENTER_CRITICAL(&s_lock);
    s_mdns_started = true;
    taskEXIT_CRITICAL(&s_lock);
    ESP_LOGI(TAG, "mDNS ready: http://%s.local/", PHONEBOT_HOSTNAME);
    return true;
}

static void wifi_event_handler(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    (void)arg;
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START) {
        taskENTER_CRITICAL(&s_lock);
        s_sta_started_event = true;
        taskEXIT_CRITICAL(&s_lock);
        wake_net_task();
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        wifi_event_sta_disconnected_t *ev = (wifi_event_sta_disconnected_t *)data;
        taskENTER_CRITICAL(&s_lock);
        s_sta_connected = false;
        s_ip[0] = '\0';
        s_rssi = 0;
        s_last_disconnect_reason = ev ? ev->reason : 0;
        s_disconnect_seq++;
        taskEXIT_CRITICAL(&s_lock);
        ESP_LOGW(TAG, "STA disconnected reason=%d", ev ? ev->reason : 0);
        wake_net_task();
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        ip_event_got_ip_t *ev = (ip_event_got_ip_t *)data;
        char ip[16] = {0};
        if (ev) copy_ip(ip, sizeof(ip), &ev->ip_info.ip);
        taskENTER_CRITICAL(&s_lock);
        s_sta_connected = true;
        s_got_ip_seq++;
        copy_str(s_ip, ip, sizeof(s_ip));
        s_mdns_requested = true;
        s_last_disconnect_reason = 0;   // link is healthy again
        taskEXIT_CRITICAL(&s_lock);
        ESP_LOGI(TAG, "STA GOT_IP %s -> http://%s/", ip, ip);
        wake_net_task();
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_AP_STACONNECTED) {
        ESP_LOGI(TAG, "backup AP client connected");
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_AP_STADISCONNECTED) {
        ESP_LOGI(TAG, "backup AP client disconnected");
    }
}

static esp_err_t enable_ap_mode(void)
{
    wifi_config_t cfg;
    memset(&cfg, 0, sizeof(cfg));

    taskENTER_CRITICAL(&s_lock);
    size_t ssid_len = strlen(s_ap_ssid);
    if (ssid_len > sizeof(cfg.ap.ssid)) ssid_len = sizeof(cfg.ap.ssid);
    memcpy(cfg.ap.ssid, s_ap_ssid, ssid_len);
    cfg.ap.ssid_len = (uint8_t)ssid_len;
    copy_str((char *)cfg.ap.password, s_ap_pass, sizeof(cfg.ap.password));
    taskEXIT_CRITICAL(&s_lock);

    cfg.ap.channel = 6;
    cfg.ap.authmode = WIFI_AUTH_WPA2_PSK;
    cfg.ap.max_connection = 1;

    // esp_wifi_set_mode() restarts the Wi-Fi driver, so the AP config must be
    // written after the mode switch. The STA link drops and reconnects by itself.
    esp_err_t err = esp_wifi_set_mode(WIFI_MODE_APSTA);
    if (err != ESP_OK) return err;
    err = esp_wifi_set_config(WIFI_IF_AP, &cfg);
    if (err != ESP_OK) return err;

    taskENTER_CRITICAL(&s_lock);
    s_ap_active = true;
    s_ap_ip[0] = '\0';   // filled in by update_ap_ip() from the AP netif
    taskEXIT_CRITICAL(&s_lock);
    ESP_LOGI(TAG, "backup AP enabled (SSID/password not logged; run 'phonebot-ap' on the USB serial console)");
    return ESP_OK;
}

static esp_err_t disable_ap_mode(void)
{
    esp_err_t err = esp_wifi_set_mode(WIFI_MODE_STA);
    if (err != ESP_OK) return err;
    taskENTER_CRITICAL(&s_lock);
    s_ap_active = false;
    s_ap_ip[0] = '\0';
    // Do NOT clear the cached STA state here. On ESP-IDF v5.4 the APSTA -> STA
    // switch keeps the current STA association: no disconnect event and no new
    // GOT_IP arrives. Clearing s_sta_connected here made /status report
    // "disconnected" while the board still answered on its LAN IP, and the
    // fallback timer then re-opened the backup AP.
    taskEXIT_CRITICAL(&s_lock);
    ESP_LOGI(TAG, "backup AP closed; STA link kept");
    return ESP_OK;
}

static void update_ap_ip(void)
{
    bool active;
    taskENTER_CRITICAL(&s_lock);
    active = s_ap_active;
    taskEXIT_CRITICAL(&s_lock);
    if (!active || !s_ap_netif) return;
    esp_netif_ip_info_t info = {0};
    if (esp_netif_get_ip_info(s_ap_netif, &info) == ESP_OK && info.ip.addr != 0) {
        char ip[16] = {0};
        copy_ip(ip, sizeof(ip), &info.ip);
        taskENTER_CRITICAL(&s_lock);
        copy_str(s_ap_ip, ip, sizeof(s_ap_ip));
        taskEXIT_CRITICAL(&s_lock);
    }
}

// Ask the Wi-Fi driver for the real STA state: associated to an AP and holding
// an IPv4 address. Used when the cached flag says "not connected" but the link
// is actually still up (seen after the APSTA -> STA switch), so /status and the
// fallback timer stay honest. Only upgrades false -> true; a real disconnect is
// still reported by WIFI_EVENT_STA_DISCONNECTED.
static bool reconcile_sta_state(void)
{
    wifi_ap_record_t rec;
    if (esp_wifi_sta_get_ap_info(&rec) != ESP_OK) return false;

    esp_netif_ip_info_t info = {0};
    if (!s_sta_netif) return false;
    if (esp_netif_get_ip_info(s_sta_netif, &info) != ESP_OK) return false;
    if (info.ip.addr == 0) return false;

    char ip[16] = {0};
    copy_ip(ip, sizeof(ip), &info.ip);

    taskENTER_CRITICAL(&s_lock);
    bool was = s_sta_connected;
    s_sta_connected = true;
    copy_str(s_ip, ip, sizeof(s_ip));
    s_rssi = rec.rssi;
    s_last_disconnect_reason = 0;
    taskEXIT_CRITICAL(&s_lock);
    if (!was) {
        ESP_LOGI(TAG, "STA state re-synced from driver: ip=%s rssi=%d", ip, (int)rec.rssi);
    }
    return true;
}

static void net_task(void *arg)
{
    (void)arg;
    uint32_t now = now_ms();
    uint32_t fallback_at = now + BOOT_STA_FALLBACK_MS;
    uint32_t retry_at = 0;
    uint32_t backoff_ms = BACKOFF_MIN_MS;
    uint32_t attempt_started = 0;
    uint32_t attempt_seq = 0;
    uint32_t seen_disc_seq = 0;
    uint32_t quiet_until = 0;
    uint32_t ap_close_at = 0;
    uint32_t mdns_retry_at = 0;
    uint32_t sta_sync_at = 0;
    bool attempt_active = false;
    bool mode_ap = false;
    bool was_connected = false;
    bool mdns_started = false;

    for (;;) {
        now = now_ms();

        bool configured, connected, forced, apply, reconnect, mdns_req, sta_started, ap_active;
        uint32_t disc_seq;
        taskENTER_CRITICAL(&s_lock);
        configured = s_sta_configured;
        connected = s_sta_connected;
        forced = s_provisioning_forced;
        apply = s_apply_pending;
        reconnect = s_reconnect_requested;
        mdns_req = s_mdns_requested;
        sta_started = s_sta_started_event;
        ap_active = s_ap_active;
        disc_seq = s_disconnect_seq;
        s_apply_pending = false;
        s_reconnect_requested = false;
        s_mdns_requested = false;
        taskEXIT_CRITICAL(&s_lock);
        mode_ap = ap_active;

        if (apply) {
            if (connected) esp_wifi_disconnect();
            if (configured) {
                wifi_config_t cfg;
                memset(&cfg, 0, sizeof(cfg));
                taskENTER_CRITICAL(&s_lock);
                size_t sl = strlen(s_sta_ssid);
                if (sl > sizeof(cfg.sta.ssid)) sl = sizeof(cfg.sta.ssid);
                memcpy(cfg.sta.ssid, s_sta_ssid, sl);
                copy_str((char *)cfg.sta.password, s_sta_pass, sizeof(cfg.sta.password));
                taskEXIT_CRITICAL(&s_lock);
                cfg.sta.threshold.authmode = WIFI_AUTH_WPA_PSK;
                esp_err_t e = esp_wifi_set_config(WIFI_IF_STA, &cfg);
                if (e != ESP_OK) ESP_LOGE(TAG, "STA config apply failed: %s", esp_err_to_name(e));
            }
            taskENTER_CRITICAL(&s_lock);
            s_sta_connected = false;
            s_ip[0] = '\0';
            s_rssi = 0;
            taskEXIT_CRITICAL(&s_lock);
            connected = false;
            attempt_active = false;
            backoff_ms = BACKOFF_MIN_MS;
            retry_at = now + 500u;
            quiet_until = now + 500u;
            seen_disc_seq = disc_seq;
            was_connected = false;
            fallback_at = now + BOOT_STA_FALLBACK_MS;
            sta_sync_at = now + 2000u;   // let the driver finish dropping the old link
            ESP_LOGI(TAG, "Wi-Fi configuration %s", configured ? "saved; connecting" : "cleared");
        }

        if (reconnect) {
            attempt_active = false;
            backoff_ms = BACKOFF_MIN_MS;
            retry_at = now;
            fallback_at = now + BOOT_STA_FALLBACK_MS;
        }

        // Re-read the real STA state from the driver at most once a second so a
        // missed (or never emitted) event cannot freeze /status or the AP timer.
        if (!connected && (uint32_t)(now - sta_sync_at) >= STA_SYNC_INTERVAL_MS) {
            sta_sync_at = now;
            connected = reconcile_sta_state();
        }

        if (!attempt_active && disc_seq != seen_disc_seq) seen_disc_seq = disc_seq;

        if (attempt_active) {
            if (connected) {
                attempt_active = false;
                backoff_ms = BACKOFF_MIN_MS;
                retry_at = 0;
            } else if (disc_seq != attempt_seq) {
                attempt_active = false;
                retry_at = now + backoff_ms;
                uint32_t next = backoff_ms * 2u;
                if (next > BACKOFF_MAX_MS) next = BACKOFF_MAX_MS;
                backoff_ms = next;
                ESP_LOGI(TAG, "STA retry in %u ms", (unsigned)(retry_at - now));
            } else if ((uint32_t)(now - attempt_started) > CONNECT_ATTEMPT_TIMEOUT) {
                attempt_active = false;
                retry_at = now + backoff_ms;
            }
        }

        if (connected) {
            was_connected = true;
            fallback_at = now + RUNTIME_AP_FALLBACK_MS;
        } else if (was_connected) {
            was_connected = false;
            fallback_at = now + RUNTIME_AP_FALLBACK_MS;
        }

        bool want_ap = !configured || forced || (!connected && now >= fallback_at);
        if (want_ap && !mode_ap) {
            if (enable_ap_mode() == ESP_OK) mode_ap = true;
        } else if (mode_ap && connected && configured && !forced && !want_ap) {
            if (ap_close_at == 0) ap_close_at = now + AP_CLOSE_DELAY_MS;
            if (now >= ap_close_at) {
                if (disable_ap_mode() == ESP_OK) {
                    mode_ap = false;
                    ap_close_at = 0;
                }
            }
        } else {
            ap_close_at = 0;
        }

        if (mode_ap) update_ap_ip();

        if (!mdns_started && s_mdns_attempts < MDNS_MAX_ATTEMPTS &&
            (mdns_req || connected) && now >= mdns_retry_at) {
            if (try_start_mdns()) {
                mdns_started = true;
            } else {
                s_mdns_attempts++;
                mdns_retry_at = now + MDNS_RETRY_MS;
                if (s_mdns_attempts >= MDNS_MAX_ATTEMPTS) {
                    ESP_LOGW(TAG, "mDNS unavailable after %d attempts; use the STA IP address instead",
                             s_mdns_attempts);
                } else {
                    ESP_LOGW(TAG, "mDNS retry %d/%d in %u s",
                             s_mdns_attempts, MDNS_MAX_ATTEMPTS, (unsigned)(MDNS_RETRY_MS / 1000u));
                }
            }
        }

        if (sta_started && configured && !connected && !attempt_active &&
            now >= retry_at && now >= quiet_until) {
            taskENTER_CRITICAL(&s_lock);
            attempt_seq = s_disconnect_seq;
            taskEXIT_CRITICAL(&s_lock);
            attempt_started = now;
            attempt_active = true;
            esp_err_t e = esp_wifi_connect();
            if (e != ESP_OK) {
                attempt_active = false;
                retry_at = now + backoff_ms;
                uint32_t next = backoff_ms * 2u;
                if (next > BACKOFF_MAX_MS) next = BACKOFF_MAX_MS;
                backoff_ms = next;
                ESP_LOGW(TAG, "esp_wifi_connect failed: %s", esp_err_to_name(e));
            }
        }

        if (connected) {
            wifi_ap_record_t rec;
            if (esp_wifi_sta_get_ap_info(&rec) == ESP_OK) {
                taskENTER_CRITICAL(&s_lock);
                s_rssi = rec.rssi;
                taskEXIT_CRITICAL(&s_lock);
            }
        }

        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(NET_LOOP_MS));
    }
}

#if defined(CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG)
static void register_console_commands(void);
#endif

esp_err_t phonebot_net_start(void)
{
    if (!s_prepared) return ESP_ERR_INVALID_STATE;
    if (s_started) return ESP_OK;

    esp_err_t err = esp_netif_init();
    if (err != ESP_OK && err != ESP_ERR_INVALID_STATE) return err;
    err = esp_event_loop_create_default();
    if (err != ESP_OK && err != ESP_ERR_INVALID_STATE) return err;

    s_sta_netif = esp_netif_create_default_wifi_sta();
    s_ap_netif = esp_netif_create_default_wifi_ap();
    if (!s_sta_netif || !s_ap_netif) return ESP_ERR_NO_MEM;
    esp_netif_set_hostname(s_sta_netif, PHONEBOT_HOSTNAME);

    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    err = esp_wifi_init(&init);
    if (err != ESP_OK) return err;
    err = esp_wifi_set_storage(WIFI_STORAGE_RAM);
    if (err != ESP_OK) return err;
    esp_wifi_set_ps(WIFI_PS_NONE);

    err = esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, wifi_event_handler, NULL);
    if (err != ESP_OK) return err;
    err = esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, wifi_event_handler, NULL);
    if (err != ESP_OK) return err;

    // Initial mode: STA only when a home Wi-Fi is saved (and provisioning was not
    // forced); otherwise APSTA so the phone can reach the setup page.
    bool ap_now = !s_sta_configured || s_provisioning_forced;
    wifi_mode_t initial_mode = ap_now ? WIFI_MODE_APSTA : WIFI_MODE_STA;

    // esp_wifi_set_mode() must be called before esp_wifi_set_config().
    err = esp_wifi_set_mode(initial_mode);
    if (err != ESP_OK) return err;

    if (ap_now) {
        wifi_config_t ap_cfg;
        memset(&ap_cfg, 0, sizeof(ap_cfg));
        size_t ap_len = strlen(s_ap_ssid);
        if (ap_len > sizeof(ap_cfg.ap.ssid)) ap_len = sizeof(ap_cfg.ap.ssid);
        memcpy(ap_cfg.ap.ssid, s_ap_ssid, ap_len);
        ap_cfg.ap.ssid_len = (uint8_t)ap_len;
        copy_str((char *)ap_cfg.ap.password, s_ap_pass, sizeof(ap_cfg.ap.password));
        ap_cfg.ap.channel = 6;
        ap_cfg.ap.authmode = WIFI_AUTH_WPA2_PSK;
        ap_cfg.ap.max_connection = 1;
        err = esp_wifi_set_config(WIFI_IF_AP, &ap_cfg);
        if (err != ESP_OK) return err;
    }

    if (s_sta_configured) {
        wifi_config_t sta_cfg;
        memset(&sta_cfg, 0, sizeof(sta_cfg));
        size_t sl = strlen(s_sta_ssid);
        if (sl > sizeof(sta_cfg.sta.ssid)) sl = sizeof(sta_cfg.sta.ssid);
        memcpy(sta_cfg.sta.ssid, s_sta_ssid, sl);
        copy_str((char *)sta_cfg.sta.password, s_sta_pass, sizeof(sta_cfg.sta.password));
        sta_cfg.sta.threshold.authmode = WIFI_AUTH_WPA_PSK;
        err = esp_wifi_set_config(WIFI_IF_STA, &sta_cfg);
        if (err != ESP_OK) return err;
    }

    err = esp_wifi_start();
    if (err != ESP_OK) return err;

    taskENTER_CRITICAL(&s_lock);
    s_ap_active = ap_now;
    s_ap_ip[0] = '\0';   // filled in by update_ap_ip() from the AP netif
    taskEXIT_CRITICAL(&s_lock);

    s_started = true;
    if (xTaskCreate(net_task, "phonebot_net", 6144, NULL, 5, &s_net_task) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }

#if defined(CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG)
    // Interactive local console: lets the user obtain the backup AP password
    // and camera token without rebooting or exposing them in normal logs.
    esp_console_repl_t *repl = NULL;
    esp_console_repl_config_t repl_cfg = ESP_CONSOLE_REPL_CONFIG_DEFAULT();
    repl_cfg.prompt = "phonebot> ";
    repl_cfg.max_cmdline_length = 128;
    esp_console_dev_usb_serial_jtag_config_t dev_cfg = ESP_CONSOLE_DEV_USB_SERIAL_JTAG_CONFIG_DEFAULT();
    esp_err_t ce = esp_console_new_repl_usb_serial_jtag(&dev_cfg, &repl_cfg, &repl);
    if (ce == ESP_OK) ce = esp_console_register_help_command();
    if (ce == ESP_OK) register_console_commands();
    if (ce == ESP_OK) ce = esp_console_start_repl(repl);
    if (ce != ESP_OK) ESP_LOGW(TAG, "USB serial console unavailable: %s", esp_err_to_name(ce));
#endif

    ESP_LOGI(TAG, "network manager started: firmware=%s initial_mode=%s",
             PHONEBOT_FW_VERSION, ap_now ? "apsta" : "sta");
    return ESP_OK;
}

void phonebot_net_get_status(phonebot_net_status_t *out)
{
    if (!out) return;
    memset(out, 0, sizeof(*out));
    taskENTER_CRITICAL(&s_lock);
    out->sta_configured = s_sta_configured;
    out->sta_connected = s_sta_connected;
    out->ap_active = s_ap_active;
    out->provisioning_forced = s_provisioning_forced;
    copy_str(out->mode, s_ap_active ? "apsta" : "sta", sizeof(out->mode));
    copy_str(out->wifi_state,
            s_sta_connected ? "connected" :
            (!s_sta_configured ? "unconfigured" :
             (s_ap_active ? "ap_fallback" : "connecting")),
            sizeof(out->wifi_state));
    copy_str(out->ip, s_sta_connected ? s_ip : "", sizeof(out->ip));
    copy_str(out->ap_ip, s_ap_active ? s_ap_ip : "", sizeof(out->ap_ip));
    if (s_ap_active) copy_str(out->ap_ssid, s_ap_ssid, sizeof(out->ap_ssid));
    out->rssi = s_sta_connected ? s_rssi : 0;
    out->last_disconnect_reason = s_last_disconnect_reason;
    out->boot_id = s_boot_id;
    out->mdns_started = s_mdns_started;
    taskEXIT_CRITICAL(&s_lock);

    out->reset_reason = (int)esp_reset_reason();
    out->reset_reason_name = phonebot_net_reset_reason_name(out->reset_reason);
    out->uptime_s = (uint32_t)(esp_timer_get_time() / 1000000LL);
    out->free_heap = (uint32_t)esp_get_free_heap_size();
    out->free_psram = (uint32_t)heap_caps_get_free_size(MALLOC_CAP_SPIRAM);
}

bool phonebot_net_sta_configured(void)
{
    bool v;
    taskENTER_CRITICAL(&s_lock);
    v = s_sta_configured;
    taskEXIT_CRITICAL(&s_lock);
    return v;
}

bool phonebot_net_ap_enabled(void)
{
    bool v;
    taskENTER_CRITICAL(&s_lock);
    v = s_ap_active;
    taskEXIT_CRITICAL(&s_lock);
    return v;
}

bool phonebot_net_check_token(const char *token)
{
    if (!token || token[0] == '\0') return false;
    char expected[65];
    taskENTER_CRITICAL(&s_lock);
    copy_str(expected, s_api_token, sizeof(expected));
    taskEXIT_CRITICAL(&s_lock);
    size_t la = strlen(token);
    size_t lb = strlen(expected);
    unsigned diff = (unsigned)(la ^ lb);
    size_t n = la > lb ? la : lb;
    for (size_t i = 0; i < n; ++i) {
        unsigned ca = i < la ? (unsigned char)token[i] : 0u;
        unsigned cb = i < lb ? (unsigned char)expected[i] : 0u;
        diff |= ca ^ cb;
    }
    return diff == 0u;
}

// Extract an IPv4 address from a socket address buffer.
// CONFIG_LWIP_IPV6 is enabled, so esp_http_server listens on an IPv6 dual-stack
// socket and getpeername()/getsockname() report IPv4 clients as AF_INET6 with
// an IPv4-mapped address (::ffff:a.b.c.d). Reading that into a sockaddr_in
// silently fails, so handle both layouts here.
static bool sockaddr_buffer_to_ipv4(const struct sockaddr_storage *ss, uint32_t *out)
{
    if (ss->ss_family == AF_INET) {
        const struct sockaddr_in *s4 = (const struct sockaddr_in *)ss;
        *out = s4->sin_addr.s_addr;
        return true;
    }
#if LWIP_IPV6
    if (ss->ss_family == AF_INET6) {
        const struct sockaddr_in6 *s6 = (const struct sockaddr_in6 *)ss;
        static const uint8_t v4mapped_prefix[12] = {
            0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0xff, 0xff
        };
        if (memcmp(s6->sin6_addr.s6_addr, v4mapped_prefix, sizeof(v4mapped_prefix)) != 0) {
            return false;   // real IPv6 peer: cannot belong to the IPv4 backup AP
        }
        memcpy(out, &s6->sin6_addr.s6_addr[12], sizeof(uint32_t));
        return true;
    }
#endif
    return false;
}

// Read the peer (peer=true) or local (peer=false) IPv4 address of a socket.
static bool socket_get_ipv4(int sockfd, bool peer, uint32_t *out)
{
    struct sockaddr_storage ss;
    socklen_t len = sizeof(ss);
    memset(&ss, 0, sizeof(ss));
    int rc = peer ? getpeername(sockfd, (struct sockaddr *)&ss, &len)
                  : getsockname(sockfd, (struct sockaddr *)&ss, &len);
    if (rc != 0) return false;
    return sockaddr_buffer_to_ipv4(&ss, out);
}

// True when the HTTP connection came in through the device's own backup AP.
bool phonebot_net_is_ap_client(int sockfd)
{
    if (sockfd < 0) return false;
    bool active;
    taskENTER_CRITICAL(&s_lock);
    active = s_ap_active;
    taskEXIT_CRITICAL(&s_lock);
    if (!active || !s_ap_netif) return false;

    esp_netif_ip_info_t info = {0};
    if (esp_netif_get_ip_info(s_ap_netif, &info) != ESP_OK) return false;
    if (info.ip.addr == 0 || info.netmask.addr == 0) return false;

    uint32_t peer_addr = 0;
    if (!socket_get_ipv4(sockfd, true, &peer_addr)) return false;

    // Primary check: the client connected to the AP's own address (192.168.4.1).
    // This is exact even if the home router happens to use the same subnet.
    uint32_t local_addr = 0;
    if (socket_get_ipv4(sockfd, false, &local_addr) && local_addr != 0) {
        return local_addr == info.ip.addr && peer_addr != info.ip.addr;
    }

    // Fallback when the local address is unavailable: peer inside the AP subnet.
    uint32_t mask = info.netmask.addr;
    return (peer_addr & mask) == (info.ip.addr & mask) && peer_addr != info.ip.addr;
}

esp_err_t phonebot_net_apply_wifi(const char *ssid, const char *password)
{
    if (!ssid || !password) return ESP_ERR_INVALID_ARG;
    size_t sl = strlen(ssid), pl = strlen(password);
    if (sl < 1 || sl > 32 || pl < 8 || pl > 64) return ESP_ERR_INVALID_ARG;

    nvs_handle_t h;
    esp_err_t err = nvs_open(NVS_NAMESPACE, NVS_READWRITE, &h);
    if (err != ESP_OK) return err;
    err = nvs_set_str(h, NVS_KEY_STA_SSID, ssid);
    if (err == ESP_OK) err = nvs_set_str(h, NVS_KEY_STA_PASS, password);
    if (err == ESP_OK) err = nvs_commit(h);
    nvs_close(h);
    if (err != ESP_OK) return err;

    taskENTER_CRITICAL(&s_lock);
    copy_str(s_sta_ssid, ssid, sizeof(s_sta_ssid));
    copy_str(s_sta_pass, password, sizeof(s_sta_pass));
    s_sta_configured = true;
    s_provisioning_forced = false;
    s_apply_pending = true;
    s_reconnect_requested = true;
    taskEXIT_CRITICAL(&s_lock);
    wake_net_task();
    ESP_LOGI(TAG, "STA credentials saved to NVS (values not logged)");
    return ESP_OK;
}

esp_err_t phonebot_net_clear_wifi(void)
{
    nvs_handle_t h;
    esp_err_t err = nvs_open(NVS_NAMESPACE, NVS_READWRITE, &h);
    if (err == ESP_OK) {
        esp_err_t e1 = nvs_erase_key(h, NVS_KEY_STA_SSID);
        esp_err_t e2 = nvs_erase_key(h, NVS_KEY_STA_PASS);
        if (e1 != ESP_OK && e1 != ESP_ERR_NVS_NOT_FOUND) err = e1;
        if (e2 != ESP_OK && e2 != ESP_ERR_NVS_NOT_FOUND && err == ESP_OK) err = e2;
        if (err == ESP_OK) err = nvs_commit(h);
        nvs_close(h);
    }
    if (err != ESP_OK && err != ESP_ERR_NVS_NOT_FOUND) return err;

    taskENTER_CRITICAL(&s_lock);
    s_sta_ssid[0] = '\0';
    s_sta_pass[0] = '\0';
    s_sta_configured = false;
    s_provisioning_forced = true;
    s_apply_pending = true;
    taskEXIT_CRITICAL(&s_lock);
    wake_net_task();
    ESP_LOGI(TAG, "STA credentials cleared; backup AP provisioning enabled");
    return ESP_OK;
}

void phonebot_net_enter_provisioning(bool enable)
{
    taskENTER_CRITICAL(&s_lock);
    s_provisioning_forced = enable;
    taskEXIT_CRITICAL(&s_lock);
    wake_net_task();
    ESP_LOGI(TAG, "provisioning mode %s", enable ? "enabled" : "released");
}

void phonebot_net_request_reconnect(void)
{
    taskENTER_CRITICAL(&s_lock);
    s_reconnect_requested = true;
    taskEXIT_CRITICAL(&s_lock);
    wake_net_task();
}

#if defined(CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG)
static int console_ap_credentials(int argc, char **argv)
{
    (void)argc; (void)argv;
    char ssid[33], pass[65];
    taskENTER_CRITICAL(&s_lock);
    copy_str(ssid, s_ap_ssid, sizeof(ssid));
    copy_str(pass, s_ap_pass, sizeof(pass));
    taskEXIT_CRITICAL(&s_lock);
    printf("\n[仅本机 USB 串口显示，请勿复制到 GitHub 或聊天记录]\nAP_SSID=%s\nAP_PASSWORD=%s\n", ssid, pass);
    fflush(stdout);
    return 0;
}

static int console_api_token(int argc, char **argv)
{
    (void)argc; (void)argv;
    char token[65];
    taskENTER_CRITICAL(&s_lock);
    copy_str(token, s_api_token, sizeof(token));
    taskEXIT_CRITICAL(&s_lock);
    printf("\n[仅本机 USB 串口显示，请勿复制到 GitHub 或聊天记录]\nAPI_TOKEN=%s\n", token);
    fflush(stdout);
    return 0;
}

static int console_status(int argc, char **argv)
{
    (void)argc; (void)argv;
    phonebot_net_status_t st;
    phonebot_net_get_status(&st);
    printf("mode=%s state=%s configured=%s connected=%s ap=%s ip=%s ap_ip=%s rssi=%d reset=%s boot_id=%08x\n",
           st.mode, st.wifi_state, st.sta_configured ? "yes" : "no",
           st.sta_connected ? "yes" : "no", st.ap_active ? "yes" : "no",
           st.ip[0] ? st.ip : "-", st.ap_ip[0] ? st.ap_ip : "-", st.rssi,
           st.reset_reason_name, (unsigned)st.boot_id);
    fflush(stdout);
    return 0;
}

static int console_provision(int argc, char **argv)
{
    (void)argc; (void)argv;
    phonebot_net_enter_provisioning(true);
    printf("provisioning AP requested; run 'phonebot-ap' for local AP credentials\n");
    return 0;
}

static int console_reconnect(int argc, char **argv)
{
    (void)argc; (void)argv;
    phonebot_net_request_reconnect();
    printf("STA reconnect requested\n");
    return 0;
}

static int console_clear_wifi(int argc, char **argv)
{
    (void)argc; (void)argv;
    esp_err_t e = phonebot_net_clear_wifi();
    printf("clear saved STA Wi-Fi: %s\n", esp_err_to_name(e));
    return 0;
}

static void register_console_commands(void)
{
    static const esp_console_cmd_t cmds[] = {
        {.command = "phonebot-ap", .help = "show backup AP SSID/password on local USB serial", .func = console_ap_credentials},
        {.command = "phonebot-token", .help = "show camera API token on local USB serial", .func = console_api_token},
        {.command = "phonebot-status", .help = "show non-secret network status", .func = console_status},
        {.command = "phonebot-provision", .help = "enable backup AP for Wi-Fi provisioning", .func = console_provision},
        {.command = "phonebot-reconnect", .help = "request STA reconnect now", .func = console_reconnect},
        {.command = "phonebot-clear-wifi", .help = "erase saved STA Wi-Fi and enable provisioning AP", .func = console_clear_wifi},
    };
    for (size_t i = 0; i < sizeof(cmds) / sizeof(cmds[0]); ++i) {
        esp_err_t e = esp_console_cmd_register(&cmds[i]);
        if (e != ESP_OK) ESP_LOGW(TAG, "console command %s register failed: %s", cmds[i].command, esp_err_to_name(e));
    }
}
#endif
