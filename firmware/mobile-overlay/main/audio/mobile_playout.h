#pragma once

#include <cstddef>
#include <cstdint>

// Scheduling only. Audio remains in the existing bounded Opus queue.
// All calls are serialized by AudioService's audio_queue_mutex_.
class MobilePlayout {
public:
    static constexpr int kFrameMs = 60;
    static constexpr int kMaxWaitMs = 360;
    static constexpr int kMinFrames = 5;
    static constexpr int kMaxFrames = 8;

    void Configure(bool enabled) {
        enabled_ = enabled;
        Reset();
    }

    void Reset() {
        target_ = kMinFrames;
        stable_ = 0;
        previous_ms_ = -1;
        deadline_ms_ = -1;
        draining_ = false;
    }

    bool Enabled() const { return enabled_; }
    bool Holding() const { return deadline_ms_ >= 0; }
    int Target() const { return target_; }

    void Arrive(int64_t now_ms, bool starved) {
        if (!enabled_ || draining_) return;
        if (previous_ms_ < 0) {
            deadline_ms_ = now_ms + kMaxWaitMs;
        } else {
            // The sender leads by two frames. Bursts are normal, only
            // late packets increase the target. Never stall active playback.
            const auto gap = now_ms - previous_ms_;
            if (gap > kFrameMs + 30) {
                const int extra = gap >= 3 * kFrameMs ? 3 : (gap >= 2 * kFrameMs ? 2 : 1);
                if (target_ < kMinFrames + extra) target_ = kMinFrames + extra;
                stable_ = 0;
                if (starved && !Holding()) deadline_ms_ = now_ms + kMaxWaitMs;
            } else if (target_ > kMinFrames && ++stable_ >= 20) {
                --target_;
                stable_ = 0;
            }
        }
        previous_ms_ = now_ms;
    }

    // A single short word may never reach the target. The timeout is
    // absolute from the first packet and never renewed by a wake-up.
    int WaitMs(int64_t now_ms, size_t queued) {
        if (!Holding()) return 0;
        if (queued >= static_cast<size_t>(target_) || now_ms >= deadline_ms_) {
            deadline_ms_ = -1;
            return 0;
        }
        return static_cast<int>(deadline_ms_ - now_ms);
    }

    void Finish() {
        draining_ = true;
        deadline_ms_ = -1;
    }

private:
    bool enabled_ = false;
    bool draining_ = false;
    int target_ = kMinFrames;
    int stable_ = 0;
    int64_t previous_ms_ = -1;
    int64_t deadline_ms_ = -1;
};
