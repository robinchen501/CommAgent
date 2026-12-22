    size_t doRead(void *dst, size_t sz) {
        if (!mPcm) {
            if (!mProduceThreadRunning) return 0;
            mPcm = talsa::pcmOpen(mCard, mDevice, mFrameSize / sizeof(int16_t),
                                   mSampleRateHz, mReadSizeFrames, false);
        }
        const int n = mPcm ? talsa::pcmRead(mPcm.get(), dst, sz, mFrameSize) : -1;
        if (n > 0) {
            LOG_ALWAYS_FATAL_IF(static_cast<size_t>(n) > sz);
            if (mFailures) ALOGI("CommVM capture resumed backoff stage %u", mFailures);
            mFailures = 0;
            return n;
        }
        if (mSampleRateHz == 8000) {
            // Only the producer owns the handle after construction.
            if (!mFailures) ALOGW("CommVM capture failed, reopening PCM");
            mPcm.reset();
            if (mFailures < 6) ++mFailures;
            const unsigned delayMs = 5u << (mFailures - 1);
            for (unsigned ms = 0; ms < delayMs && mProduceThreadRunning; ms += 5)
                waitForRetry();
        }
        return 0;
    }
