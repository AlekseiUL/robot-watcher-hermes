#pragma once

#include <lvgl.h>
#include <algorithm>
#include <cstdint>
#include <deque>
#include <string>
#include <string_view>
#include <vector>

LV_FONT_DECLARE(hermes_caption_24);

// Explicit breaks keep each line inside a chord of the round display.
// Input is UTF-8. Advance by a whole code point, even for a long unbroken URL.
namespace hermes {
struct Page {
    std::string text;
    uint32_t duration;
};

inline std::vector<Page> Paginate(std::string_view text) {
    constexpr int widths[] = {344, 308, 262};
    std::vector<Page> pages;
    std::string line, body;
    int row = 0;
    auto finish = [&] {
        if (body.empty()) return;
        size_t count = 0;
        for (unsigned char c : body) count += (c & 0xc0) != 0x80;
        pages.push_back({body, static_cast<uint32_t>(std::clamp<size_t>(count * 62, 1680, 5400))});
        body.clear(); row = 0;
    };
    auto commit = [&] {
        if (line.empty()) return;
        if (row) body += '\n';
        body += line;
        line.clear();
        if (++row == 3) finish();
    };
    auto fits = [&](const std::string& s) {
        return lv_text_get_width(s.data(), s.size(), &hermes_caption_24, 0) <= widths[row];
    };
    // The Watcher caps an incoming websocket frame. Also bound the amount
    // of work performed under the display lock for an unexpected long message.
    if (text.size() > 4096) {
        size_t n = 4096;
        while (n && (static_cast<uint8_t>(text[n]) & 0xc0) == 0x80) --n;
        text = text.substr(0, n);
    }
    for (size_t pos = 0; pos < text.size();) {
        size_t end = text.find_first_of(" \n\r\t", pos);
        if (end == std::string_view::npos) end = text.size();
        auto word = text.substr(pos, end - pos);
        if (!word.empty()) {
            std::string candidate = line;
            if (!line.empty()) candidate += ' ';
            candidate.append(word.data(), word.size());
            if (candidate.size() < 240 && fits(candidate)) {
                line = std::move(candidate);
            } else {
                // Keep a short preposition with its noun if the pair fits.
                auto last = line.rfind(' ');
                std::string carry;
                if (last != std::string::npos && line.size() - last <= 5 && word.size() < 110) {
                    auto prefix = line.substr(last + 1);
                    if (prefix == "в" || prefix == "к" || prefix == "с" || prefix == "у" ||
                        prefix == "на" || prefix == "из" || prefix == "и" || prefix == "о") {
                        auto pair = prefix + " " + std::string(word);
                        if (lv_text_get_width(pair.data(), pair.size(), &hermes_caption_24, 0) <= widths[(row + 1) % 3]) {
                            carry = prefix + " ";
                            line.resize(last);
                        }
                    }
                }
                commit();
                line = std::move(carry);
                for (size_t i = 0; i < word.size();) {
                    size_t j = i + 1;
                    while (j < word.size() && (static_cast<uint8_t>(word[j]) & 0xc0) == 0x80) ++j;
                    auto next = line;
                    next.append(word.data() + i, j - i);
                    if (!fits(next)) commit();
                    line.append(word.data() + i, j - i);
                    i = j;
                }
            }
        }
        if (end < text.size() && text[end] == '\n') commit();
        pos = end + 1;
    }
    commit();
    finish();
    return pages;
}
}  // namespace hermes
