# Firmware sources and third-party assets

**English** · [Русский](THIRD_PARTY.ru.md)

## Included here

- [Xiaozhi ESP32](https://github.com/78/xiaozhi-esp32/tree/d58d55cfe7821e61f3769c1e0eb24e7d2f56867c) supplies the base for [watcher.patch](watcher.patch). The patch changes the Watcher display, controls, provisioning, OTA confirmation and component selection. See the original [MIT license](LICENSE).
- The caption bitmap [hermes_caption_24.c](overlay/main/boards/sensecap-watcher/hermes_caption_24.c) is a derivative of [Noto Sans](https://github.com/google/fonts/tree/8b0a1d0f5983c89bc2b93f1b5fb55f9e252744b5/ofl/notosans), copyright 2022 The Noto Project Authors. The subset contains 206 glyphs at 24 px, weight 600, width 92, converted to 4-bit LVGL data. Keep the [SIL Open Font License 1.1](overlay/tools/hermes/font/OFL.txt) and the copyright with the font.
- [generate_caption.py](overlay/tools/hermes/font/generate_caption.py) pins the source and license hashes. Regeneration is optional. In the **prepared** tree under `tools/hermes/font`, use a disposable Python environment with `fonttools==4.59.2`, run `npm ci` and then `python generate_caption.py`. Compare the resulting C file with the board copy. Neither Node.js nor a font download is required to build the checked-in bitmap.

## Downloaded or linked during a build

This distribution contains source changes. The toolchain, managed components, upstream audio prompts, other fonts and wake-word model binaries are obtained separately. The [component lock](overlay/dependencies.lock) records the versions and hashes. Check both the component metadata and the actual files under the prepared tree before redistributing a build.

| Input | Files to review |
| --- | --- |
| [ESP-IDF v5.4.1](https://github.com/espressif/esp-idf/tree/v5.4.1) | Root Apache 2.0 license and per-component terms, including Wi-Fi, PHY, coexistence libraries, FreeRTOS, lwIP, newlib and TLS |
| [LVGL 9.2.2](https://github.com/lvgl/lvgl/tree/v9.2.2) | `lvgl__lvgl/LICENCE.txt` (MIT) |
| Opus and encoder | `78__esp-opus/COPYING`, `LICENSE_PLEASE_READ.txt` and BSD notices in `78__esp-opus-encoder/include/` |
| ESP-SR 2.1.5 | `espressif__esp-sr/LICENSE` includes an Espressif product condition. The Jarvis and Sophia WakeNet data live in a separate model partition. |
| Drivers and camera | Component licenses in `managed_components/`, including the display, codec, SSCMA client and JPEG components |
| Other interface fonts | `78__xiaozhi-fonts` uses Alibaba PuHuiTi and Font Awesome. The generator references both `fa-regular-400.ttf` and `fa-light-300.ttf`. Verify the rights for the specific embedded styles. |
| Emoji | The component credits [Twemoji](https://github.com/twitter/twemoji) by Twitter and other contributors, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The graphics are converted to LVGL bitmaps. |
| Local prompts | The pinned upstream build links `main/assets/en-US/*.p3` and `main/assets/common/*.p3`. Check the source and terms of the individual recordings. |

The component metadata alone does not establish redistribution rights for every embedded asset. This project publishes the patch and source overlay. Binary distributors should review the linked assets, supply corresponding notices and replace any assets whose terms they cannot establish.
