#include <cstdlib>
#include <string>
#include "host.h"
#include <algorithm>
#include <array>
#include <cstring>
#include <stdexcept>
#include <vector>
#include <png.h>

namespace {
constexpr int n=412;
alignas(64) std::array<uint16_t,n*n> pixels{};
std::array<uint16_t,n*n> panel{};
lv_display_t *display=nullptr;
size_t captures=0;

void flush(lv_display_t *disp, const lv_area_t *area, uint8_t *map) {
    const auto width=area->x2-area->x1+1;
    const auto rows=area->y2-area->y1+1;
    if (area->x1<0 || area->y1<0 || area->x2>=n || area->y2>=n) {
        std::abort();
    }
    for(int r=0;r<rows;++r)
        std::memcpy(panel.data()+(area->y1+r)*n+area->x1,map+r*width*2,width*2);
    ++captures;
    lv_display_flush_ready(disp);
}

void save(const char *file, bool round) {
    lv_refr_now(prepare());
    if(!captures) throw std::runtime_error("LVGL did not flush");
    std::vector<uint8_t> rgba(4*n*n);
    for(int y=0; y<n; ++y) for(int x=0; x<n; ++x) {
        const int k=y*n+x;
        const int sx=2*x+1-n, sy=2*y+1-n;
        if(round && sx*sx+sy*sy>n*n) continue;
        const auto p=panel[k];
        rgba[4*k]=(255*((p>>11)&31)+15)/31;
        rgba[4*k+1]=(255*((p>>5)&63)+31)/63;
        rgba[4*k+2]=(255*(p&31)+15)/31;
        rgba[4*k+3]=255;
    }
    png_image im{};
    im.version=PNG_IMAGE_VERSION;
    im.width=n;
    im.height=n;
    im.format=PNG_FORMAT_RGBA;
    if(!png_image_write_to_file(&im,file,0,rgba.data(),0,nullptr)) {
        const std::string reason(im.message);
        png_image_free(&im);
        throw std::runtime_error(reason);
    }
    png_image_free(&im);
}
}

lv_display_t *prepare() {
    if(display) return display;
    lv_init();
    display=lv_display_create(n,n);
    if(!display) throw std::runtime_error("Could not create LVGL display");
    lv_display_set_default(display);
    lv_display_set_color_format(display,LV_COLOR_FORMAT_RGB565);
    lv_display_set_buffers(display,pixels.data(),nullptr,sizeof(pixels),LV_DISPLAY_RENDER_MODE_FULL);
    lv_display_set_flush_cb(display,flush);
    return display;
}

void advance(uint32_t ms) {
    prepare();
    do {
        const auto interval=std::min<uint32_t>(5,ms);
        lv_tick_inc(interval);
        lv_timer_handler();
        ms-=interval;
    } while(ms);
}

void snapshot(const char *file) {save(file,true);}
void snapshot_rect(const char *file) {save(file,false);}
