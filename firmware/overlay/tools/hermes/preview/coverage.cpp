#include "host.h"
#include <cassert>
#include <cstdio>
#include <string>
#include <vector>
int main() {
    prepare();
    std::u32string points = U"ЁёҐґІіЇїЄєЎў«»‐‑‒–—„“”‘’…•№₾₽€₴₺₸₿°±×÷−½™©®‼\u00a0\u202f\u2009";
    for (char32_t c=32; c<=126; ++c) points += c;
    for (char32_t c=1040; c<=1103; ++c) points += c;
    assert(points.size()==206);
    for (const char32_t point : points) {
        lv_font_glyph_dsc_t desc{};
        const bool valid = lv_font_get_glyph_dsc(&hermes_caption_24, &desc, point, 0);
        if (!valid || desc.is_placeholder || desc.resolved_font != &hermes_caption_24 ||
            !desc.adv_w || desc.ofs_y < -hermes_caption_24.base_line ||
            desc.ofs_y+desc.box_h > hermes_caption_24.line_height-hermes_caption_24.base_line) {
            std::fprintf(stderr,"Unexpected glyph U+%04X\n",static_cast<unsigned>(point));
            return 1;
        }
    }
    std::printf("LVGL 9.2.2: %zu glyphs with valid advance, no fallback or vertical clipping\n",points.size());
}
