#pragma once
#include "mobile_route.h"
#include "settings.h"
#include <esp_wifi.h>
#include <esp_netif_sntp.h>
#include <ctime>
#include <cstring>

namespace watcher {
inline std::string CurrentSsid() {
    wifi_ap_record_t ap{};
    if (esp_wifi_sta_get_ap_info(&ap)!=ESP_OK) return {};
    auto s=reinterpret_cast<const char*>(ap.ssid);
    return std::string(s,strnlen(s,32));
}

// When booting away from the LAN there is no local OTA time reply.
// Synchronize in the background so the board can verify certificate dates.
inline bool PrepareClock() {
    if (std::time(nullptr) >= 1735689600) return true;
    static bool syncing=false;
    if (!syncing) {
        esp_sntp_config_t config=ESP_NETIF_SNTP_DEFAULT_CONFIG("time.cloudflare.com");
        syncing=esp_netif_sntp_init(&config)==ESP_OK;
    }
    return false;
}
}
