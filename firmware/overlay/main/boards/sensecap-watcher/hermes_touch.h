// SenseCAP Watcher / SPD2010, ESP-IDF 5.4 I2C master API.
// Protocol references: Seeed SenseCAP-Watcher-Firmware, bsp_touch_indev_init;
// Espressif esp-iot-solution, esp_lcd_touch_spd2010 (Apache-2.0).
#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <utility>
#include "config.h"
#include "driver/i2c_master.h"
#include "esp_log.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

// One board-lifetime instance. Touch has its own pins and bus. Never reset
// the LCD, reconfigure the expander or borrow the codec's bus here.
class HermesTouch {
public:
    // The existing knob poll already reads P0.5. No I2C work on that timer.
    void ObserveIrq(bool low) { pending_.store(low, std::memory_order_relaxed); }
    void SetSleeping(bool asleep) { sleep_.store(asleep, std::memory_order_relaxed); }

    bool Begin(std::function<void()> tap) {
        if (tap_ || !tap) return false;
        tap_ = std::move(tap);
        if (xTaskCreate([](void* ctx) {
                auto* self = static_cast<HermesTouch*>(ctx);
                self->Run();
                if (self->device_) i2c_master_bus_rm_device(self->device_);
                if (self->bus_) i2c_del_master_bus(self->bus_);
                vTaskDelete(nullptr);
            }, "hermes_touch", 4096, this, 1, nullptr) != pdPASS) {
            ESP_LOGW("HermesTouch", "No task available, wheel only");
            return false;
        }
        return true;
    }

private:
    static constexpr int kAddress = 0x53;
    static constexpr int kTimeoutMs = 20;
    std::atomic<bool> pending_{false}, sleep_{false};
    std::function<void()> tap_;
    i2c_master_bus_handle_t bus_ = nullptr;
    i2c_master_dev_handle_t device_ = nullptr;

    enum class Event { None, Point, Up, Cancel };
    struct Report {
        Event event = Event::None;
        int x = 0, y = 0, id = 0;
    };
    struct Tap {
        bool down = false, cancelled = false;
        Report start;
        int64_t begin_ms = 0, quiet_until_ms = 0;

        bool Feed(const Report& p, int64_t now) {
            if (p.event == Event::None) return false;
            if (p.event == Event::Cancel) {
                cancelled = true;
                down = true;
                begin_ms = now;
                return false;
            }
            if (p.event == Event::Up) {
                const bool hit = down && !cancelled && now - begin_ms >= 12 &&
                                 now - begin_ms <= 500 && now >= quiet_until_ms;
                down = cancelled = false;
                if (hit) quiet_until_ms = now + 400;
                return hit;
            }
            if (!down) {
                down = true;
                cancelled = now < quiet_until_ms;
                start = p;
                begin_ms = now;
            }
            const int dx = p.x - start.x, dy = p.y - start.y;
            if (p.id != start.id || dx*dx + dy*dy > 32*32) cancelled = true;
            return false;
        }
    };

    bool Connect() {
        // The stock board drives 39/38 low until panel power is stable.
        // Release just these two lines after display setup.
        if (gpio_set_direction(BSP_TOUCH_I2C_SDA, GPIO_MODE_INPUT) != ESP_OK ||
            gpio_set_direction(BSP_TOUCH_I2C_SCL, GPIO_MODE_INPUT) != ESP_OK) return false;
        i2c_master_bus_config_t bus{};
        bus.i2c_port = static_cast<decltype(bus.i2c_port)>(BSP_TOUCH_I2C_NUM);
        bus.sda_io_num = BSP_TOUCH_I2C_SDA;
        bus.scl_io_num = BSP_TOUCH_I2C_SCL;
        bus.clk_source = I2C_CLK_SRC_DEFAULT;
        bus.glitch_ignore_cnt = 7;
        bus.flags.enable_internal_pullup = 1;
        if (i2c_new_master_bus(&bus, &bus_) != ESP_OK) return false;
        i2c_device_config_t cfg{};
        cfg.dev_addr_length = I2C_ADDR_BIT_LEN_7;
        cfg.device_address = kAddress;
        cfg.scl_speed_hz = BSP_TOUCH_I2C_CLK;
        if (i2c_master_bus_add_device(bus_, &cfg, &device_) != ESP_OK) return false;
        for (int tries = 0; tries < 3; ++tries) {
            vTaskDelay(pdMS_TO_TICKS(50));
            if (i2c_master_probe(bus_, kAddress, kTimeoutMs) == ESP_OK) return true;
        }
        return false;
    }

    bool Write(const uint8_t* data, size_t len) {
        if (i2c_master_transmit(device_, data, len, kTimeoutMs) != ESP_OK) return false;
        esp_rom_delay_us(200);
        return true;
    }

    bool Command(uint8_t reg, uint8_t arg) {
        const uint8_t bytes[] = {reg, 0, arg, 0};
        return Write(bytes, sizeof(bytes));
    }

    bool Read(uint16_t reg, uint8_t* out, size_t len) {
        // The controller requires a STOP and a delay before a separate read.
        const uint8_t addr[] = {uint8_t(reg), uint8_t(reg >> 8)};
        if (!Write(addr, sizeof(addr)) ||
            i2c_master_receive(device_, out, len, kTimeoutMs) != ESP_OK) return false;
        esp_rom_delay_us(200);
        return true;
    }

    bool ReadReport(Report& p) {
        uint8_t status[4];
        if (!Read(0x0020, status, sizeof(status))) return false;
        const int size = status[2] | (status[3] << 8);
        // Initial BIOS -> CPU -> point reporting. Never toggle hardware reset.
        if (status[1] & 0x40) return Command(2, 1) && Command(4, 1);
        if (status[1] & 0x20) return Command(0x50, 0) && Command(0x46, 0) && Command(2, 1);
        if ((status[1] & 8) && size == 0) {
            p.event = Event::Up;
            return Command(2, 1);
        }
        if (!(status[0] & 3)) {
            if ((status[0] & 8) && (status[1] & 8)) return Command(2, 1);
            return true;
        }
        constexpr int capacity = 4 + 10 * 6;
        uint8_t data[capacity];
        if (size < 5 || size > capacity) {
            Command(2, 1);
            return false;
        }
        if (!Read(0x0300, data, size)) return false;
        p.event = Event::Cancel;
        // Exactly one finger. Ignore built-in gestures, extra fingers and swipes.
        if (size == 10 && (status[0] & 1) && data[4] <= 10) {
            p.id = data[4];
            p.x = data[5] | ((data[7] & 0xf0) << 4);
            p.y = data[6] | ((data[7] & 0x0f) << 8);
            if (data[8] == 0) p.event = Event::Up;
            else if (p.x < DISPLAY_WIDTH && p.y < DISPLAY_HEIGHT) p.event = Event::Point;
        }
        // Drain bounded continuation packets. A malformed stream must not
        // block the board or turn a partial multi-touch frame into a tap.
        for (int i = 0; i < 4; ++i) {
            uint8_t tail[8];
            if (!Read(0x02fc, tail, sizeof(tail))) return false;
            if (tail[5] == 0x82) return Command(2, 1);
            const int more = tail[2] | (tail[3] << 8);
            if (tail[5] != 0 || more <= 0 || more > capacity) break;
            p.event = Event::Cancel;
            if (!Read(0x0300, data, more)) return false;
        }
        Command(2, 1);
        return false;
    }

    void Run() {
        if (!Connect()) {
            ESP_LOGW("HermesTouch", "No SPD2010 on touch bus, wheel only");
            return;
        }
        ESP_LOGI("HermesTouch", "I2C1 SPD2010 acknowledged");
        Tap tap;
        int errors = 0;
        const auto settle = esp_timer_get_time() + 700000;
        for (;;) {
            const bool boot = esp_timer_get_time() < settle;
            // Kick the controller through both boot states even if INT was
            // already asserted. Later, no I2C transactions when INT is high.
            const bool due = pending_.exchange(false, std::memory_order_relaxed);
            if (boot || due) {
                Report report;
                const bool ok = ReadReport(report);
                // Do not consume a duplicate of the pre-ACK interrupt. The
                // wheel's next hardware poll will sample the actual pin again.
                pending_.store(false, std::memory_order_relaxed);
                if (!ok) {
                    tap = Tap{};
                    if (++errors >= 5) {
                        ESP_LOGW("HermesTouch", "Touch read errors, wheel only");
                        return;
                    }
                    vTaskDelay(pdMS_TO_TICKS(100));
                    continue;
                }
                errors = 0;
                if (!boot && tap.Feed(report, esp_timer_get_time() / 1000)) {
                    ESP_LOGI("HermesTouch", "Tap");
                    tap_();
                }
            }
            const int delay_ms = boot ? 50 : (sleep_.load(std::memory_order_relaxed) && !tap.down ? 50 : 18);
            vTaskDelay(pdMS_TO_TICKS(delay_ms));
        }
    }
};
