// Exercise the exact producer method with a deterministic PCM and clock.
#include <cassert>
#include <chrono>
#include <cstdint>
#include <memory>
#define ALOGI(...) ((void)0)
#define ALOGW(...) ((void)0)
#define LOG_ALWAYS_FATAL_IF(x) assert(!(x))
static int elapsed, opens, result;
static bool offline;
namespace talsa {
std::unique_ptr<int> pcmOpen(unsigned card, unsigned device, unsigned channels,
                             unsigned rate, unsigned frames, bool out) {
    assert(card == 3 && device == 4 && channels == 1 && rate == 8000 && frames == 160 && !out);
    ++opens;
    if (offline) return nullptr;
    return std::make_unique<int>(opens);
}
int pcmRead(int*, void*, size_t, unsigned) { return result; }
}
struct Source {
    unsigned mCard=3, mDevice=4, mFrameSize=2, mSampleRateHz=8000, mReadSizeFrames=160;
    bool mProduceThreadRunning=true;
    unsigned mFailures=0;
    std::unique_ptr<int> mPcm = std::make_unique<int>(0);
    void waitForRetry() { elapsed += 5; }
#include "recovery.inc"
};
int main() {
    Source s;
    result = -1;
    assert(!s.doRead(nullptr,320) && !s.mPcm && elapsed == 5);
    offline = true;
    for (int delay : {10,20,40,80,160,160}) {
        elapsed = 0;
        assert(!s.doRead(nullptr,320) && elapsed == delay);
    }
    offline = false;
    result = 80;
    assert(s.doRead(nullptr,320)==80 && opens==7 && !s.mFailures);
    result = 320;
    for (int i=0; i<3000; ++i) assert(s.doRead(nullptr,320)==320 && opens==7);
    result = 0;
    elapsed = 0;
    assert(!s.doRead(nullptr,320) && elapsed==5);
    s.mProduceThreadRunning=false;
    assert(!s.doRead(nullptr,320) && opens==7);
    Source other;
    other.mSampleRateHz=16000;
    assert(!other.doRead(nullptr,320) && other.mPcm && elapsed==5);
}
