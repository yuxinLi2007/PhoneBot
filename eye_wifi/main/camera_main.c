// PhoneBot eye_wifi (NET-01): ESP32-S3-EYE MB v2.2, ESP-IDF 5.4.3.
// Camera capture + image endpoints (unchanged from S01) + STA-primary network
// with an AP fallback for first-time provisioning. No microphone, LCD, cloud
// or motor control. See docs/NETWORK.md for the architecture.
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "sdkconfig.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_err.h"
#include "esp_log.h"
#include "esp_camera.h"
#include "esp_psram.h"
#include "esp_http_server.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "cJSON.h"
#include "phonebot_net.h"

#if !defined(CONFIG_IDF_TARGET_ESP32S3)
#error "Select esp32s3. In the ESP-IDF terminal run: idf.py set-target esp32s3"
#endif
#if !defined(CONFIG_SPIRAM_MODE_OCT) || !defined(CONFIG_ESPTOOLPY_FLASHSIZE_8MB)
#error "This project expects an 8 MB flash and octal PSRAM. Use a clean project with its sdkconfig.defaults."
#endif

static const char *TAG = "PhoneBot";
extern const uint8_t index_start[] asm("_binary_index_html_start");
extern const uint8_t index_end[] asm("_binary_index_html_end");
extern const uint8_t setup_start[] asm("_binary_setup_html_start");
extern const uint8_t setup_end[] asm("_binary_setup_html_end");

// Reported by /status. Only touched from the HTTP server task (and set once in
// start_camera() before the server starts), so no lock is needed.
static bool camera_ready;
static char camera_sensor_name[24] = "unknown";
static uint32_t captures_ok;
static uint32_t captures_fail;

static esp_err_t start_camera(void)
{
    const camera_config_t config = {
        .pin_pwdn = -1, .pin_reset = -1, .pin_xclk = 15,
        .pin_sccb_sda = 4, .pin_sccb_scl = 5,
        .pin_d0 = 11, .pin_d1 = 9, .pin_d2 = 8, .pin_d3 = 10,
        .pin_d4 = 12, .pin_d5 = 18, .pin_d6 = 17, .pin_d7 = 16,
        .pin_vsync = 6, .pin_href = 7, .pin_pclk = 13,
        .xclk_freq_hz = 20000000,
        .ledc_timer = LEDC_TIMER_0, .ledc_channel = LEDC_CHANNEL_0,
        .pixel_format = PIXFORMAT_JPEG, .frame_size = FRAMESIZE_UXGA,
        .jpeg_quality = 10, .fb_count = 2, .fb_location = CAMERA_FB_IN_PSRAM,
        .grab_mode = CAMERA_GRAB_LATEST
    };
    esp_err_t err = esp_camera_init(&config);
    if (err != ESP_OK) return err;
    sensor_t *s = esp_camera_sensor_get();
    if (!s) return ESP_ERR_NOT_FOUND;
    camera_sensor_info_t *info = esp_camera_sensor_get_info(&s->id);
    if (info && info->name) {
        snprintf(camera_sensor_name, sizeof(camera_sensor_name), "%s", info->name);
    }
    if (s->set_vflip) s->set_vflip(s, 1);
    // OV2640 has no sharpness/denoise registers, so enable the corrections it does have.
    if (s->set_bpc) s->set_bpc(s, 1);
    if (s->set_wpc) s->set_wpc(s, 1);
    if (s->set_lenc) s->set_lenc(s, 1);
    if (s->set_raw_gma) s->set_raw_gma(s, 1);
    if (s->set_awb_gain) s->set_awb_gain(s, 1);
    // Check real data before advertising a working camera.
    for (int i = 0; i < 3; ++i) {
        camera_fb_t *fb = esp_camera_fb_get();
        if (!fb) continue;
        bool good = fb->format == PIXFORMAT_JPEG && fb->len > 4 &&
                    fb->buf[0] == 0xff && fb->buf[1] == 0xd8;
        if (good) {
            ESP_LOGI(TAG, "CAMERA OK %s %ux%u JPEG %u bytes",
                     camera_sensor_name, (unsigned)fb->width, (unsigned)fb->height, (unsigned)fb->len);
        }
        esp_camera_fb_return(fb);
        if (good) {
            camera_ready = true;
            return ESP_OK;
        }
    }
    return ESP_ERR_TIMEOUT;
}

#define STEP_TRY(fn) do { esp_err_t rc_ = (fn); if (rc_ != ESP_OK) return rc_; } while (0)

static esp_err_t page(httpd_req_t *r)
{
    httpd_resp_set_type(r, "text/html; charset=utf-8");
    httpd_resp_set_hdr(r, "Cache-Control", "no-store");
    httpd_resp_set_hdr(r, "X-Frame-Options", "DENY");
    return httpd_resp_send(r, (const char *)index_start, (ssize_t)(index_end-index_start));
}

// Preview (/capture) runs at 800x600 so one frame is captured, encoded and sent
// quickly. A saved photo and the nine-point test (/still) switch to 1600x1200.
// The OV2640 has no sharpness control and a fixed-focus lens, so close-ups of a
// screen stay soft no matter what the firmware does; hold the target farther.
static bool view_full = true;   // start_camera() configures 1600x1200 first
static int64_t last_report_us;

static esp_err_t use_view(bool full)
{
    sensor_t *s = esp_camera_sensor_get();
    if (!s || !s->set_framesize || !s->set_quality) return ESP_ERR_NOT_SUPPORTED;
    if (view_full == full) return ESP_OK;
    if (s->set_framesize(s, full ? FRAMESIZE_UXGA : FRAMESIZE_SVGA) != 0) return ESP_FAIL;
    if (s->set_quality(s, full ? 10 : 12) != 0) return ESP_FAIL;
    view_full = full;
    // Drop frames that still carry the old size and let auto exposure settle.
    for (int i = 0; i < 3; ++i) {
        camera_fb_t *fb = esp_camera_fb_get();
        if (fb) esp_camera_fb_return(fb);
    }
    return ESP_OK;
}

static esp_err_t send_frame(httpd_req_t *r, bool full)
{
    if (use_view(full) != ESP_OK) {
        captures_fail++;
        return httpd_resp_send_err(r, HTTPD_500_INTERNAL_SERVER_ERROR, "No frame");
    }
    const unsigned want_w = full ? 1600u : 800u, want_h = full ? 1200u : 600u;
    camera_fb_t *fb = NULL;
    for (int tries = 0; tries < 8 && !fb; ++tries) {
        camera_fb_t *next = esp_camera_fb_get();
        if (!next) { vTaskDelay(pdMS_TO_TICKS(20)); continue; }
        bool good = next->format == PIXFORMAT_JPEG && next->len > 4 &&
                    next->buf[0] == 0xff && next->buf[1] == 0xd8 &&
                    next->width == want_w && next->height == want_h;
        if (good) fb = next;
        else esp_camera_fb_return(next);
    }
    if (!fb) {
        captures_fail++;
        return httpd_resp_send_err(r, HTTPD_500_INTERNAL_SERVER_ERROR, "No frame");
    }
    httpd_resp_set_type(r, "image/jpeg");
    httpd_resp_set_hdr(r, "Cache-Control", "no-store");
    httpd_resp_set_hdr(r, "Cross-Origin-Resource-Policy", "same-origin");
    int64_t t0 = esp_timer_get_time();
    esp_err_t rc = httpd_resp_send(r, (const char *)fb->buf, (ssize_t)fb->len);
    int64_t now = esp_timer_get_time();
    if (now - last_report_us > 2000000) {
        last_report_us = now;
        ESP_LOGI(TAG, "CAPTURE %s %ux%u JPEG %u bytes, send %lld ms",
                 full ? "still" : "view", (unsigned)fb->width, (unsigned)fb->height,
                 (unsigned)fb->len, (long long)((now - t0) / 1000));
    }
    esp_camera_fb_return(fb);
    if (rc == ESP_OK) captures_ok++; else captures_fail++;
    return rc;
}

// ---- access control -------------------------------------------------------
// /capture and /still require the per-device API token in the header
// X-PhoneBot-Token (a 32 hex character value generated on first boot, shown
// only on the local USB serial console with 'phonebot-token').
static bool require_token(httpd_req_t *r)
{
    char token[72] = {0};
    if (httpd_req_get_hdr_value_str(r, "X-PhoneBot-Token", token, sizeof(token)) == ESP_OK &&
        phonebot_net_check_token(token)) {
        return true;
    }
    httpd_resp_set_status(r, "401 Unauthorized");
    httpd_resp_set_type(r, "application/json");
    httpd_resp_set_hdr(r, "Cache-Control", "no-store");
    httpd_resp_set_hdr(r, "WWW-Authenticate", "X-PhoneBot-Token realm=\"PhoneBot\"");
    httpd_resp_sendstr(r, "{\"ok\":false,\"error\":\"auth_required\"}");
    return false;
}

static esp_err_t capture(httpd_req_t *r)
{
    if (!require_token(r)) return ESP_OK;
    return send_frame(r, false);
}

static esp_err_t still(httpd_req_t *r)
{
    if (!require_token(r)) return ESP_OK;
    return send_frame(r, true);
}

static esp_err_t send_json(httpd_req_t *r, const char *status_line, const char *json)
{
    httpd_resp_set_status(r, status_line);
    httpd_resp_set_type(r, "application/json");
    httpd_resp_set_hdr(r, "Cache-Control", "no-store");
    return httpd_resp_sendstr(r, json);
}

// Public, non-sensitive device status. Never contains passwords or the token.
static esp_err_t status_handler(httpd_req_t *r)
{
    phonebot_net_status_t st;
    phonebot_net_get_status(&st);
    char body[800];
    int n = snprintf(body, sizeof(body),
        "{\"device\":\"PhoneBot\",\"firmware\":\"%s\",\"network_mode\":\"%s\",\"wifi_state\":\"%s\","
        "\"sta_configured\":%s,\"sta_connected\":%s,\"ip\":\"%s\",\"ap_active\":%s,\"ap_ip\":\"%s\","
        "\"ap_ssid\":\"%s\",\"rssi\":%d,\"camera_ready\":%s,\"camera_sensor\":\"%s\","
        "\"captures_ok\":%u,\"captures_fail\":%u,\"uptime_s\":%u,\"free_heap\":%u,\"free_psram\":%u,"
        "\"reset_reason\":%d,\"reset_reason_name\":\"%s\",\"last_disconnect_reason\":%d,"
        "\"boot_id\":%u,\"mdns_started\":%s}",
        PHONEBOT_FW_VERSION, st.mode, st.wifi_state,
        st.sta_configured ? "true" : "false", st.sta_connected ? "true" : "false", st.ip,
        st.ap_active ? "true" : "false", st.ap_ip, st.ap_ssid, st.rssi,
        camera_ready ? "true" : "false", camera_sensor_name,
        (unsigned)captures_ok, (unsigned)captures_fail, (unsigned)st.uptime_s,
        (unsigned)st.free_heap, (unsigned)st.free_psram,
        st.reset_reason, st.reset_reason_name, st.last_disconnect_reason,
        (unsigned)st.boot_id, st.mdns_started ? "true" : "false");
    if (n < 0 || n >= (int)sizeof(body)) {
        return httpd_resp_send_err(r, HTTPD_500_INTERNAL_SERVER_ERROR, "status");
    }
    httpd_resp_set_type(r, "application/json");
    httpd_resp_set_hdr(r, "Cache-Control", "no-store");
    return httpd_resp_send(r, body, n);
}

// The provisioning page and the Wi-Fi API only answer clients that are
// connected to the device's own backup AP (checked by peer address, not by a
// header that a LAN client could forge).
static esp_err_t setup_page(httpd_req_t *r)
{
    if (!phonebot_net_is_ap_client(httpd_req_to_sockfd(r))) {
        return httpd_resp_send_err(r, HTTPD_403_FORBIDDEN, "Setup is only available on the backup AP");
    }
    httpd_resp_set_type(r, "text/html; charset=utf-8");
    httpd_resp_set_hdr(r, "Cache-Control", "no-store");
    httpd_resp_set_hdr(r, "X-Frame-Options", "DENY");
    return httpd_resp_send(r, (const char *)setup_start, (ssize_t)(setup_end-setup_start));
}

// POST /api/wifi  {"ssid":"...","password":"..."}
// The password is used once, written to NVS by phonebot_net_apply_wifi() and
// never echoed back, never logged.
static esp_err_t wifi_api(httpd_req_t *r)
{
    if (!phonebot_net_is_ap_client(httpd_req_to_sockfd(r))) {
        return send_json(r, "403 Forbidden", "{\"ok\":false,\"error\":\"ap_client_required\"}");
    }
    if (r->content_len == 0 || r->content_len >= 250) {
        return send_json(r, "400 Bad Request", "{\"ok\":false,\"error\":\"invalid_length\"}");
    }

    char body[256];
    int total = 0, timeouts = 0;
    while (total < (int)r->content_len) {
        int got = httpd_req_recv(r, body + total, (size_t)((int)r->content_len - total));
        if (got == HTTPD_SOCK_ERR_TIMEOUT) {
            if (++timeouts > 3) break;
            continue;
        }
        if (got <= 0) break;
        total += got;
    }
    body[total] = '\0';

    cJSON *root = cJSON_Parse(body);
    memset(body, 0, sizeof(body));   // drop the plaintext password copy early
    if (!root) {
        return send_json(r, "400 Bad Request", "{\"ok\":false,\"error\":\"invalid_json\"}");
    }

    const cJSON *jssid = cJSON_GetObjectItemCaseSensitive(root, "ssid");
    const cJSON *jpass = cJSON_GetObjectItemCaseSensitive(root, "password");
    esp_err_t result = ESP_ERR_INVALID_ARG;
    if (cJSON_IsString(jssid) && cJSON_IsString(jpass) &&
        jssid->valuestring && jpass->valuestring) {
        size_t sl = strlen(jssid->valuestring), pl = strlen(jpass->valuestring);
        if (sl >= 1 && sl <= 32 && pl >= 8 && pl <= 64) {
            result = phonebot_net_apply_wifi(jssid->valuestring, jpass->valuestring);
        }
    }
    cJSON_Delete(root);

    if (result == ESP_ERR_INVALID_ARG) {
        return send_json(r, "400 Bad Request", "{\"ok\":false,\"error\":\"invalid_fields\"}");
    }
    if (result != ESP_OK) {
        return send_json(r, "500 Internal Server Error", "{\"ok\":false,\"error\":\"save_failed\"}");
    }
    ESP_LOGI(TAG, "Wi-Fi provisioning request accepted (values not logged)");
    return send_json(r, "200 OK",
        "{\"ok\":true,\"message\":\"saved; connecting. After it joins the home network the backup AP closes.\"}");
}

static esp_err_t start_http(void)
{
    httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
    cfg.lru_purge_enable = true;
    cfg.stack_size = 6144;
    cfg.send_wait_timeout = 4;
    httpd_handle_t server = NULL;
    STEP_TRY(httpd_start(&server, &cfg));
    const httpd_uri_t home = { .uri = "/", .method = HTTP_GET, .handler = page };
    const httpd_uri_t jpg = { .uri = "/capture", .method = HTTP_GET, .handler = capture };
    const httpd_uri_t raw = { .uri = "/still", .method = HTTP_GET, .handler = still };
    const httpd_uri_t status = { .uri = "/status", .method = HTTP_GET, .handler = status_handler };
    const httpd_uri_t setup = { .uri = "/setup", .method = HTTP_GET, .handler = setup_page };
    const httpd_uri_t wifi = { .uri = "/api/wifi", .method = HTTP_POST, .handler = wifi_api };
    STEP_TRY(httpd_register_uri_handler(server, &home));
    STEP_TRY(httpd_register_uri_handler(server, &jpg));
    STEP_TRY(httpd_register_uri_handler(server, &raw));
    STEP_TRY(httpd_register_uri_handler(server, &status));
    STEP_TRY(httpd_register_uri_handler(server, &setup));
    return httpd_register_uri_handler(server, &wifi);
}

static void check_stage(const char *stage, esp_err_t rc)
{
    while (rc != ESP_OK) {
        ESP_LOGE(TAG, "%s FAILED: %s (0x%x)", stage, esp_err_to_name(rc), (unsigned)rc);
        vTaskDelay(pdMS_TO_TICKS(6000));
    }
}

void app_main(void)
{
    vTaskDelay(pdMS_TO_TICKS(1400));
    esp_reset_reason_t rr = esp_reset_reason();
    ESP_LOGI(TAG, "RESET reason=%d (%s)", (int)rr, phonebot_net_reset_reason_name((int)rr));
    ESP_LOGI(TAG, "ESP32-S3-EYE camera test | PSRAM: %u bytes", (unsigned)esp_psram_get_size());
    check_stage("PSRAM", esp_psram_get_size() ? ESP_OK : ESP_ERR_NO_MEM);
    // Secrets (backup AP password, API token) are generated/read here, before
    // the camera and Wi-Fi drivers start: that is when the hardware RNG is usable.
    check_stage("NVS", phonebot_net_prepare());
    check_stage("CAMERA", start_camera());
    check_stage("NET", phonebot_net_start());
    check_stage("HTTP", start_http());
    ESP_LOGI(TAG, "PhoneBot %s ready | camera=%s | console: phonebot-status / phonebot-token / phonebot-ap",
             PHONEBOT_FW_VERSION, camera_sensor_name);

    for (;;) {
        phonebot_net_status_t st;
        phonebot_net_get_status(&st);
        if (st.sta_connected) {
            ESP_LOGI(TAG, "ONLINE http://%s/  mDNS http://%s.local/  rssi=%d dBm  uptime=%us",
                     st.ip, PHONEBOT_HOSTNAME, st.rssi, (unsigned)st.uptime_s);
        } else if (st.ap_active) {
            ESP_LOGI(TAG, "PROVISIONING: join backup AP '%s' then open http://%s/setup "
                          "(type 'phonebot-ap' here for the AP password)",
                     st.ap_ssid, st.ap_ip[0] ? st.ap_ip : "ap-ip");
        } else {
            ESP_LOGI(TAG, "Wi-Fi state=%s (retrying; no reboot)", st.wifi_state);
        }
        vTaskDelay(pdMS_TO_TICKS(15000));
    }
}
