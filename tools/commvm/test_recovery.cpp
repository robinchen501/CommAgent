// Exercise the exact producer method with a deterministic PCM and clock.
#include <cassert>
#include <chrono>
#include <cstdint>
#include <memory>
#include <vector>
#include <cstring>
#include <thread>
#define ALOGI(...) ((void)0)
#define ALOGW(...) ((void)0)
#define LOG_ALWAYS_FATAL_IF(x, ...) assert(!(x))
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
int pcmRead(int*, void* dst, size_t, unsigned) {
    if (dst && result > 0) std::memset(dst, 42, result);
    return result;
}
}
#ifdef GENERATED_PRODUCER
namespace util { void setThreadPriority(int, int) {} }
constexpr int SP_AUDIO_SYS = 0, PRIORITY_AUDIO = 0;
struct Ring {
    bool &running;
    bool wrapped = false;
    uint8_t data[320]{};
    size_t published = 0;
    struct Chunk { uint8_t *data; size_t size; };
    size_t makeRoomForProduce(size_t) { return 0; }
    Chunk getProduceChunk() {
        running = false; // one iteration
        return {data, wrapped ? 16u : 320u};
    }
    size_t produce(size_t n) { return produce(data, n); }
    size_t produce(const uint8_t *buf, size_t n) {
        assert(n == 80);
        for (size_t i=0; i<n; ++i) assert(buf[i] == 42);
        return published = n;
    }
};
#endif
struct Source {
    unsigned mCard=3, mDevice=4, mFrameSize=2, mSampleRateHz=8000, mReadSizeFrames=160;
    bool mProduceThreadRunning=true;
    unsigned mFailures=0;
    std::unique_ptr<int> mPcm = std::make_unique<int>(0);
    void waitForRetry() { elapsed += 5; }
#ifdef GENERATED_PRODUCER
    Ring mRingBuffer{mProduceThreadRunning};
    unsigned mFramesLost=0;
#include "producer.inc"
#else
#include "recovery.inc"
#endif
};
int main() {
#ifdef GENERATED_PRODUCER
    for (bool wrapped : {false, true}) {
        for (int count : {-1, 80}) {
            Source probe;
            result = count;
            probe.mRingBuffer.wrapped = wrapped;
            probe.producerThread();
            assert(probe.mRingBuffer.published == (count > 0 ? 80 : 0));
        }
    }
#endif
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
