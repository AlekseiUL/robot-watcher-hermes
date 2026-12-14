#include "host.h"
#include "hermes_panel.h"
#include <cassert>
#include <cstdio>
#include <sstream>
#include <vector>
#include <string>

// This is the very same face and pagination code compiled in the device.
static void check(const std::string& text) {
    auto pages = hermes::Paginate(text);
    std::string joined;
    for (auto& p : pages) {
        int limits[] = {344,308,262};
        int row=0;
        std::istringstream stream(p.text);
        for (std::string line; std::getline(stream,line);) {
            int width=lv_text_get_width(line.data(),line.size(),&hermes_caption_24,0);
            assert(row < 3 && width <= limits[row]);
            joined += line;
            ++row;
        }
    }
    auto norm=[](std::string s) {
        s.erase(std::remove_if(s.begin(),s.end(),[](char c){return c==' '||c=='\n';}),s.end());
        return s;
    };
    assert(norm(joined)==norm(text));
}

int main() {
    prepare();
    auto screen=lv_screen_active();
    auto root=lv_obj_create(screen);
    lv_obj_set_size(root,412,412);
    lv_obj_set_style_radius(root,0,0);
    auto title=lv_label_create(screen);
    auto preview=lv_image_create(root);
    auto icons=lv_label_create(screen);
    lv_obj_set_style_text_font(icons,&lv_font_montserrat_16,0);
    lv_obj_set_style_text_color(icons,lv_color_hex(0xA1BBC2),0);
    lv_label_set_text(icons,LV_SYMBOL_BATTERY_FULL "   " LV_SYMBOL_WIFI);
    lv_obj_align(icons,LV_ALIGN_TOP_MID,0,15);
    HermesPanel panel;
    using Mode = HermesPanel::Mode;
    panel.Attach(root,title,preview,true);
    auto shot=[](const char* file) { advance(240); snapshot(file); };
    panel.Status(Mode::Listening,"Слушаю");
    panel.Emotion("happy");
    shot("listen.png");
    panel.Emotion("thinking");
    panel.Caption("user","Hermes, что написано на фотографии?");
    shot("question.png");
    panel.Emotion("relaxed");
    panel.Status(Mode::Speaking,"Отвечаю");
    panel.Caption("assistant","Встреча с командой завтра в 12:30.\nМесто встречи указано в приглашении. Возьми с собой пропуск.");
    shot("answer.png");
    advance(3100);
    shot("next.png");
    panel.Status(Mode::Listening,"Слушаю");
    panel.Caption("user","Hermes, подмигни мне.");
    panel.Emotion("winking");
    panel.Status(Mode::Speaking,"Отвечаю");
    panel.Caption("assistant","Вот так!");
    shot("wink.png");
    panel.Status(Mode::Listening,"Слушаю");
    panel.Emotion("thinking");
    panel.Caption("user","Сделай фото.");
    static uint16_t sample[640*480];
    for (int y=0;y<480;++y) for (int x=0;x<640;++x) {
        uint16_t color = lv_color_to_u16(lv_color_hex(0x82ABCC));
        if ((x-455)*(x-455)+(y-124)*(y-124)<3600) color=0xff0e;
        if (y>240-std::abs(x-260)/4 && y>130+std::abs(x-250)/2) color=0x52F2;
        if (y>291-std::abs(x-240)/5) color=0x2A4C;
        if (y>336) color=0x3393;
        sample[y*640+x]=color;
    }
    static lv_image_dsc_t image{};
    image.header.magic=LV_IMAGE_HEADER_MAGIC;
    image.header.cf=LV_COLOR_FORMAT_RGB565;
    image.header.w=640; image.header.h=480; image.header.stride=1280;
    image.data_size=sizeof(sample);
    image.data=(const uint8_t*)sample;
    lv_image_set_scale(preview,128*412/640);
    lv_image_set_src(preview,&image);
    panel.Photo(true);
    panel.Status(Mode::Speaking,"Отвечаю");
    panel.Caption("assistant","Снял и сохранил.");
    shot("photo.png");
    panel.Status(Mode::Listening,"Слушаю");
    panel.Emotion("happy");
    panel.Theme(false);
    panel.Caption("user","Где мы встретимся?");
    shot("day.png");
    panel.Status(Mode::Idle,"Hermes");
    panel.Theme(true);
    panel.Emotion("sleepy");
    shot("sleep.png");
    check("Ёжик нёс ёлку. Образец строки № 7. Дата и время");
    check("ЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖЖ");
    check("Привет! Вот план на сегодня.\nЗавтрак. Потом прогулка и разговор с Hermes.");
    check(std::string(1000,'J'));
    for(int n=0;n<250;n++) {
        panel.Status(Mode::Listening,"Слушаю");
        panel.Caption("user","Hermes, посмотри фотографию.");
        panel.Emotion("thinking");
        advance(100);
        panel.Status(Mode::Speaking,"Отвечаю");
        panel.Emotion("relaxed");
        panel.Caption("assistant","Открываю альбом с фотографиями.");
        advance(130);
    }
    puts("Geometry, UTF-8, page retention, frame rendering and 250 turns OK");
}
