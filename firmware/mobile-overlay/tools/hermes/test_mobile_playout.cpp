// Host-only. No ESP headers, network, recorded speech or wall-clock sleeps.
#include "../../main/audio/mobile_playout.h"

#include <algorithm>
#include <cassert>
#include <cstdio>
#include <vector>

static void limits() {
    MobilePlayout p;
    constexpr int64_t t = 5'000'000'000;
    p.Arrive(t, true);
    assert(!p.Enabled() && !p.Holding() && p.WaitMs(t, 1) == 0);
    p.Configure(true);
    for (int n = 1; n < 5; ++n) {
        p.Reset();
        assert(p.Enabled() && !p.Holding());
        for (int i = 0; i < n; ++i) {
            p.Arrive(t + 60 * i, i == 0);
            assert(p.WaitMs(t + 60 * i, i + 1) == 360 - 60 * i);
        }
        assert(p.WaitMs(t + 359, n) == 1);
        assert(p.WaitMs(t + 360, n) == 0);
        assert(!p.Holding());
    }
    p.Reset();
    p.Arrive(t, true);
    p.Finish();
    assert(p.WaitMs(t, 1) == 0);
    p.Arrive(t + 800, true);
    assert(!p.Holding());
    p.Reset();
    p.Arrive(t + 900, true);
    assert(p.WaitMs(t + 900, 1) == 360);
    p.Configure(false);
    assert(!p.Holding() && p.WaitMs(t + 901, 1) == 0);
}

static void adaptation() {
    MobilePlayout p;
    p.Configure(true);
    p.Arrive(0, true);
    p.Arrive(100, false);
    assert(p.Target() == 6);
    p.Arrive(230, false);
    assert(p.Target() == 7);
    p.Arrive(355, false);
    assert(p.WaitMs(355, 4) == 5);  // Never restart the initial timeout.
    assert(p.WaitMs(360, 4) == 0);
    p.Arrive(550, false);
    assert(p.Target() == 8 && !p.Holding());  // PCM still playing.
    p.Arrive(610, true);
    assert(!p.Holding());  // An empty queue alone is not a network stall.
    p.Arrive(880, true);
    assert(p.Holding());
    assert(p.WaitMs(880, 7) == 360);
    assert(p.WaitMs(880, 8) == 0);
    for (int i = 1; i <= 80; ++i) {
        p.Arrive(880 + i * 60, false);
        assert(p.Target() == std::max(5, 8 - i / 20));
        assert(!p.Holding());
    }
    p.Arrive(6000, true);
    p.Reset();
    assert(!p.Holding() && p.Target() == 5);
}

struct Playback {
    int first = -1;
    int gaps_ms = 0;
    size_t frames = 0;
};

// Simulate 60 ms frames in order. A delayed TCP read can release many at once.
static Playback play(bool mobile, const std::vector<int>& arrivals) {
    MobilePlayout p;
    p.Configure(mobile);
    Playback out;
    size_t received = 0;
    int end = 0;
    for (int now = 0; out.frames < arrivals.size(); ++now) {
        assert(now < arrivals.back() + 400 + static_cast<int>(arrivals.size()) * 60);
        while (received < arrivals.size() && arrivals[received] == now) {
            p.Arrive(now, received == out.frames && end <= now);
            ++received;
        }
        if (received == out.frames || now < end || p.WaitMs(now, received - out.frames)) continue;
        if (out.frames == 0) out.first = now;
        else out.gaps_ms += now - end;
        ++out.frames;
        end = now + MobilePlayout::kFrameMs;
    }
    return out;
}

int main() {
    limits();
    adaptation();
    std::vector<int> packets;
    for (int i = 0; i < 100; ++i) packets.push_back(std::max(0, i * 60 - 120));
    assert(play(false, packets).first == 0);
    const auto stable = play(true, packets);
    assert(stable.first == 120 && stable.gaps_ms == 0);
    for (int& t : packets) {
        if (t >= 540 && t < 750) t = 750;
    }
    const auto immediate = play(false, packets);
    const auto buffered = play(true, packets);
    assert(immediate.gaps_ms == 90 && buffered.gaps_ms == 0);
    assert(buffered.frames == packets.size());
    assert(play(true, {0, 0, 0, 180, 180, 180, 240, 300}).first == 300);
    assert(play(true, {0}).first == 360);
    assert(play(true, {0, 0, 0, 60, 120, 1500}).frames == 6);
    std::printf("Simulated Opus: start %d ms, interruption %d -> %d ms, %zu/100 frames\n",
                stable.first, immediate.gaps_ms, buffered.gaps_ms, buffered.frames);
}
