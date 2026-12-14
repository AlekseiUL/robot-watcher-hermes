#pragma once
#include "hermes_captions.h"
#include <cstring>

// A board-local LVGL view. Calls are made under the display lock, or by
// the LVGL timer itself. No networking, audio, file access or image buffers.
class HermesPanel {
public:
    enum class Mode { Idle, Listening, Speaking, Other };

    void Attach(lv_obj_t* parent, lv_obj_t* status, lv_obj_t* preview, bool dark) {
        root_ = parent;
        title_ = status;
        preview_ = preview;
        lv_obj_set_layout(root_, LV_LAYOUT_NONE);
        lv_obj_set_style_pad_all(root_, 0, 0);
        lv_obj_set_style_border_width(root_, 0, 0);
        lv_obj_remove_flag(root_, LV_OBJ_FLAG_SCROLLABLE);
        lv_obj_set_style_text_font(title_, &hermes_caption_24, 0);
        lv_obj_set_style_text_align(title_, LV_TEXT_ALIGN_CENTER, 0);
        lv_obj_set_width(title_, 260);
        lv_obj_align(title_, LV_ALIGN_TOP_MID, 0, 39);
        lv_label_set_long_mode(title_, LV_LABEL_LONG_SCROLL_CIRCULAR);
        face_ = Box(root_, 0, 0, 412, 412);
        lv_obj_set_style_bg_opa(face_, LV_OPA_TRANSP, 0);
        rim_ = lv_arc_create(face_);
        lv_obj_remove_style_all(rim_);
        lv_obj_remove_flag(rim_, LV_OBJ_FLAG_CLICKABLE);
        lv_obj_set_size(rim_, 392, 392);
        lv_obj_set_pos(rim_, 10, 10);
        lv_obj_set_style_arc_width(rim_, 3, LV_PART_INDICATOR);
        lv_obj_set_style_arc_rounded(rim_, true, LV_PART_INDICATOR);
        lv_obj_set_style_arc_width(rim_, 2, LV_PART_MAIN);
        lv_arc_set_bg_angles(rim_, 0, 360);
        lv_arc_set_angles(rim_, 55, 125);
        for (int i = 0; i < 2; ++i) {
            eyes_[i] = Box(face_, 0, 0, 58, 82);
            lv_obj_set_style_bg_grad_dir(eyes_[i], LV_GRAD_DIR_VER, 0);
            lv_obj_set_style_radius(eyes_[i], LV_RADIUS_CIRCLE, 0);
            shine_[i] = Box(eyes_[i], 12, 11, 12, 12);
            lv_obj_set_style_radius(shine_[i], LV_RADIUS_CIRCLE, 0);
            lv_obj_set_style_bg_color(shine_[i], lv_color_white(), 0);
            lv_obj_set_style_bg_opa(shine_[i], LV_OPA_70, 0);
        }
        smile_ = lv_arc_create(face_);
        lv_obj_remove_style_all(smile_);
        lv_obj_remove_flag(smile_, LV_OBJ_FLAG_CLICKABLE);
        lv_obj_set_size(smile_, 108, 108);
        lv_obj_set_style_arc_width(smile_, 8, LV_PART_INDICATOR);
        lv_obj_set_style_arc_rounded(smile_, true, LV_PART_INDICATOR);
        lv_arc_set_angles(smile_, 34, 146);
        for (auto& bar : bars_) {
            bar = Box(face_, 0, 0, 8, 8);
            lv_obj_set_style_radius(bar, LV_RADIUS_CIRCLE, 0);
        }
        for (auto& line : rule_) line = Box(root_, 0, 0, 48, 2);
        who_ = Label();
        body_ = Label();
        lv_obj_set_style_text_line_space(body_, 3, 0);
        lv_obj_set_style_text_letter_space(body_, 0, 0);
        lv_label_set_long_mode(body_, LV_LABEL_LONG_CLIP);
        lv_obj_set_width(body_, 360);
        for (auto& dot : dots_) {
            dot = Box(root_, 0, 0, 7, 7);
            lv_obj_set_style_radius(dot, LV_RADIUS_CIRCLE, 0);
        }
        started_ = lv_tick_get();
        Theme(dark);
        Status(Mode::Idle, "Hermes");
        Caption("system", "");
        timer_ = lv_timer_create([](lv_timer_t* timer) {
            static_cast<HermesPanel*>(lv_timer_get_user_data(timer))->Tick();
        }, 65, this);
    }

    ~HermesPanel() { if (timer_) lv_timer_delete(timer_); }
    HermesPanel() = default;
    HermesPanel(const HermesPanel&) = delete;
    HermesPanel& operator=(const HermesPanel&) = delete;

    void Theme(bool dark) {
        dark_ = dark;
        lv_obj_set_style_bg_color(root_, lv_color_hex(dark ? 0x07151D : 0xF4FAFD), 0);
        lv_obj_set_style_bg_opa(root_, LV_OPA_COVER, 0);
        lv_obj_set_style_text_color(body_, lv_color_hex(dark ? 0xF7FBFF : 0x0C2133), 0);
        lv_obj_set_style_text_color(title_, lv_color_hex(dark ? 0xBDDAE3 : 0x234B60), 0);
        Paint();
    }

    void Status(Mode mode, const char* title) {
        mode_ = mode;
        title_text_ = title;
        if (mode == Mode::Idle || mode == Mode::Listening) {
            thinking_ = false;
            Photo(false);
        }
        if (mode == Mode::Idle) Caption("system", "");
        if (mode == Mode::Listening && role_ == "assistant") last_listen_ = lv_tick_get();
        Paint();
    }

    void Emotion(const char* mood) {
        mood_ = mood ? mood : "neutral";
        thinking_ = mood_ == "thinking";
        started_ = lv_tick_get();
        if (mood_ == "sleepy") Photo(false);
        Paint();
    }

    void Photo(bool on) {
        photo_ = on;
        Visible(face_, !on);
        Visible(preview_, on);
        if (on) {
            lv_obj_set_size(preview_, 212, 160);
            lv_obj_align(preview_, LV_ALIGN_TOP_MID, 0, 69);
        }
        Paint();
    }

    void Caption(const char* role, const char* text) {
        // Preserve the last page on returning to listen. A new user turn,
        // an error or disconnect replaces it immediately.
        bool append = role_ == "assistant" && !std::strcmp(role, "assistant") &&
                      mode_ == Mode::Speaking && !pages_.empty();
        if (!text || !*text || !append) {
            pages_.clear();
            page_ = 0;
        }
        role_ = role;
        if (text && *text) {
            if (append && pages_.size() == 1 && lv_tick_elaps(page_start_) >= pages_.front().duration) {
                pages_.clear();
                page_ = 0;
            }
            auto list = hermes::Paginate(text);
            const bool was_empty = pages_.empty();
            for (auto& p : list) {
                if (pages_.size() >= 64) pages_.pop_back();
                pages_.push_back(std::move(p));
            }
            if (!was_empty) {
                Indicators();
                return;
            }
        }
        RenderPage();
    }

private:
    lv_obj_t *root_{}, *face_{}, *title_{}, *who_{}, *body_{}, *smile_{}, *preview_{};
    lv_obj_t *rim_{}, *eyes_[2]{}, *shine_[2]{}, *bars_[7]{}, *rule_[2]{}, *dots_[5]{};
    lv_timer_t* timer_{};
    bool dark_{true}, thinking_{false}, photo_{false};
    Mode mode_{Mode::Idle};
    std::string role_, title_text_, mood_{"neutral"};
    std::deque<hermes::Page> pages_;
    unsigned page_{0};
    uint32_t started_{0}, page_start_{0}, last_listen_{0};

    static void Visible(lv_obj_t* obj, bool show) {
        if (show) lv_obj_remove_flag(obj, LV_OBJ_FLAG_HIDDEN);
        else lv_obj_add_flag(obj, LV_OBJ_FLAG_HIDDEN);
    }
    static lv_obj_t* Box(lv_obj_t* parent, int x, int y, int w, int h) {
        auto* o = lv_obj_create(parent);
        lv_obj_remove_style_all(o);
        lv_obj_remove_flag(o, LV_OBJ_FLAG_SCROLLABLE);
        lv_obj_remove_flag(o, LV_OBJ_FLAG_CLICKABLE);
        lv_obj_set_size(o, w, h);
        lv_obj_set_pos(o, x, y);
        lv_obj_set_style_bg_opa(o, LV_OPA_COVER, 0);
        return o;
    }
    lv_obj_t* Label() {
        auto* label = lv_label_create(root_);
        lv_obj_set_style_text_font(label, &hermes_caption_24, 0);
        lv_obj_set_style_text_align(label, LV_TEXT_ALIGN_CENTER, 0);
        lv_label_set_text(label, "");
        return label;
    }

    bool Sad() const { return mood_ == "sad" || mood_ == "confused" || mood_ == "crying"; }
    bool Speaking() const { return mode_ == Mode::Speaking && !thinking_; }
    lv_color_t Ink() const {
        if (Sad()) return lv_color_hex(dark_ ? 0xFFAC9D : 0xA13232);
        if (thinking_) return lv_color_hex(dark_ ? 0xFFD089 : 0x934C00);
        if (Speaking()) return lv_color_hex(dark_ ? 0x8BCFFF : 0x075D9E);
        return lv_color_hex(dark_ ? 0x63F2CF : 0x006E64);
    }
    void Indicators() {
        unsigned total = page_ + pages_.size();
        unsigned n = std::min(5u, total);
        for (unsigned i = 0; i < 5; ++i) {
            Visible(dots_[i], !pages_.empty() && n > 1 && i < n);
            if (i >= n || n <= 1) continue;
            lv_obj_set_pos(dots_[i], 203 - int(n-1)*8 + int(i)*16, 359);
            const bool selected = i == page_ * (n - 1) / (total - 1);
            lv_obj_set_style_bg_color(dots_[i], selected ? Ink() : lv_color_hex(dark_ ? 0x375465 : 0xAFCDCE), 0);
        }
    }
    void RenderPage() {
        page_start_ = lv_tick_get();
        const bool active = !pages_.empty();
        lv_label_set_text(body_, active ? pages_.front().text.c_str() : "");
        lv_obj_align(body_, LV_ALIGN_TOP_MID, 0, 257);
        const char* speaker = role_ == "user" ? "Вы" : role_ == "assistant" ? "Hermes" : "Watcher";
        lv_label_set_text(who_, active ? speaker : "");
        lv_obj_align(who_, LV_ALIGN_TOP_MID, 0, 226);
        for (int i = 0; i < 2; ++i) {
            Visible(rule_[i], active);
            lv_obj_set_pos(rule_[i], i ? 264 : 100, 241);
        }
        Paint();
    }
    void Paint() {
        auto color = Ink();
        auto secondary = lv_color_hex(dark_ ? 0x315263 : 0xB3CCDA);
        lv_label_set_text(title_, photo_ ? "Снимок" : thinking_ ? "Думаю" : title_text_.c_str());
        lv_obj_set_style_arc_color(rim_, lv_color_hex(dark_ ? 0x1A3841 : 0xCADFE7), LV_PART_MAIN);
        lv_obj_set_style_arc_color(rim_, color, LV_PART_INDICATOR);
        Visible(rim_, mood_ != "sleepy");
        lv_obj_set_style_text_color(who_, role_=="user" ?
            lv_color_hex(dark_ ? 0x72ECD2 : 0x00695C) :
            lv_color_hex(dark_ ? 0x89CFFF : 0x125A91), 0);
        for (auto* line : rule_) lv_obj_set_style_bg_color(line, secondary, 0);
        for (auto* eye : eyes_) {
            lv_obj_set_style_bg_color(eye, dark_ ? lv_color_lighten(color, 110) : color, 0);
            lv_obj_set_style_bg_grad_color(eye, dark_ ? color : lv_color_darken(color, 55), 0);
        }
        lv_obj_set_style_arc_color(smile_, color, LV_PART_INDICATOR);
        for (auto* bar : bars_) lv_obj_set_style_bg_color(bar, color, 0);
        bool wave = Speaking() || thinking_;
        Visible(smile_, !wave && mood_ != "sleepy");
        if (Sad()) lv_arc_set_angles(smile_, 216, 324);
        else lv_arc_set_angles(smile_, 34, 146);
        for (int i = 0; i < 7; ++i) Visible(bars_[i], wave && (!thinking_ || (i>=2 && i<=4)));
        Indicators();
        Animate();
    }
    void Animate() {
        if (photo_) return;
        const uint32_t t = lv_tick_elaps(started_);
        const int shift = pages_.empty() ? 63 : 0;
        const uint32_t phase = (t + 630) % 3900;
        const int gaze = thinking_ ? (t%2600 < 1300 ? 12 : -12) : 0;
        int h = pages_.empty() ? 105 : 80;
        for (int i = 0; i < 2; ++i) {
            int hh = (thinking_ && i==1) ? h*3/4 : h;
            if (mood_ == "sleepy" || (mood_ == "winking" && i == 1 && t < 790)) hh = 11;
            else if (phase < 185) hh = (phase < 55 || phase > 130) ? h/2 : 9;
            int w = pages_.empty() ? 68 : 55;
            int x = 206 + (i ? 1 : -1) * (pages_.empty() ? 87 : 77) + gaze;
            lv_obj_set_size(eyes_[i], w, hh);
            Visible(shine_[i], hh > 45);
            lv_obj_set_pos(eyes_[i], x - w/2, 126 + shift - hh/2 - (thinking_ ? 5 : 0));
        }
        lv_obj_set_pos(smile_, 152, (Sad() ? 187 : 99) + shift + (shift ? 13 : 0));
        if (Speaking() || thinking_) {
            constexpr int pulse[] = {0,3,7,11,14,11,7,3};
            constexpr int heights[] = {8,17,26,36,24,17,8};
            for (int i = 0; i < 7; ++i) {
                if (thinking_ && (i<2 || i>4)) continue;
                int a = pulse[(t/(thinking_ ? 115 : 68) + (7-i)*2)&7];
                int bh = thinking_ ? 12 : 8 + heights[i]*a/14;
                int bw = thinking_ ? 12 : 8;
                lv_obj_set_size(bars_[i], bw, bh);
                lv_obj_set_pos(bars_[i], 206 + (i-3)*(thinking_ ? 25 : 17) - bw/2,
                               198 + shift + (shift ? 13 : 0) - bh/2 - (thinking_ ? a : 0));
            }
        }
    }
    void Tick() {
        if (pages_.size() > 1 && lv_tick_elaps(page_start_) >= pages_.front().duration) {
            pages_.pop_front();
            ++page_;
            RenderPage();
        } else if (mode_ == Mode::Listening && !thinking_ && role_ == "assistant" &&
                   pages_.size()==1 && lv_tick_elaps(last_listen_) > 9000 &&
                   lv_tick_elaps(page_start_) > 6000) {
            Caption("system", "");
        }
        if (mood_ != "sleepy") Animate();
    }
};
