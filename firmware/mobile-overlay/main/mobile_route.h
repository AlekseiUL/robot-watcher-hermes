#pragma once
#include <string>
#include <algorithm>

// Resolve at every voice connection. A Wi-Fi change does not require a reboot.
// Provisioning and OTA must never be sent through the external route.
namespace watcher {
enum class Route { Offline, Home, Away };

inline bool SecureVoiceEndpoint(const std::string& url, const std::string& token) {
    constexpr auto suffix = "/xiaozhi/v1/";
    if (token.size()!=64 || token.find_first_not_of("0123456789abcdef")!=std::string::npos ||
        url.compare(0,6,"wss://")!=0 || url.size()>271) return false;
    auto end = url.find('/',6);
    if (end==std::string::npos || url.compare(end,std::string::npos,suffix)!=0) return false;
    auto host=url.substr(6,end-6);
    if (host.empty() || host.size()>253 || host.front()=='.' || host.back()=='.' ||
        host.find('.')==std::string::npos || host.find("..")!=std::string::npos ||
        host.find_first_not_of("abcdefghijklmnopqrstuvwxyz0123456789.-")!=std::string::npos) return false;
    for (size_t start=0; start<host.size();) {
        size_t stop=host.find('.',start);
        if (stop==std::string::npos) stop=host.size();
        if (stop-start>63 || host[start]=='-' || host[stop-1]=='-') return false;
        start=stop+1;
    }
    return true;
}
inline Route SelectRoute(const std::string& ssid, const std::string& home,
                         const std::string& url, const std::string& token) {
    if (ssid.empty() || home.empty()) return Route::Offline;
    if (ssid==home) return Route::Home;
    return SecureVoiceEndpoint(url,token) ? Route::Away : Route::Offline;
}
}
