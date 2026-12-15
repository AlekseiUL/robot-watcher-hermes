#include "../../main/mobile_route.h"
#include <cassert>
int main() {
    using namespace watcher;
    const std::string valid="wss://watcher.example.org/xiaozhi/v1/";
    const std::string token(64,'a');
    assert(SelectRoute("base","base",{}, {})==Route::Home);
    assert(SelectRoute("base","base",valid,token)==Route::Home);
    assert(SelectRoute("phone","base",valid,token)==Route::Away);
    assert(SelectRoute("base","base",valid,token)==Route::Home);
    assert(SelectRoute("","base",valid,token)==Route::Offline);
    assert(SelectRoute("phone","",valid,token)==Route::Offline);
    assert(SelectRoute("phone","base",{}, {})==Route::Offline);
    assert(SelectRoute("phone","base",valid,"")==Route::Offline);
    assert(SelectRoute("phone","base",valid,token+"b")==Route::Offline);
    for (auto url: {"ws://watcher.example.org/xiaozhi/v1/", "wss://localhost/xiaozhi/v1/",
                    "wss://evil@example.org/xiaozhi/v1/", "wss://watcher.example.org:80/xiaozhi/v1/",
                    "wss://watcher.example.org/xiaozhi/v1/?t=123","wss://foo..bar/xiaozhi/v1/",
                    "wss://watcher.example.org/xiaozhi/ota/", "wss://a.-b/xiaozhi/v1/"})
        assert(SelectRoute("phone","base",url,token)==Route::Offline);
}
