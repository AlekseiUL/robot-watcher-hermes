#pragma once
#include <cstdint>
#include "lvgl.h"
extern "C" {
LV_FONT_DECLARE(hermes_caption_24);
}

// One display per process. The caller owns the simulated clock.
lv_display_t *prepare();
void advance(uint32_t milliseconds);
void snapshot(const char *filename);
void snapshot_rect(const char *filename);
