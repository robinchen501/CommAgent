/*
 * CommVM local loopback capture probe for Android 35 ARM64.
 *
 * Captures 8100 bytes (506.25 ms warmup) + 96000 bytes (6.0 s window) of
 * 8 kHz mono 16-bit little-endian PCM from the default microphone via AAudio,
 * writes raw PCM to stdout, and prints "xruns=<n>\n" to stderr.
 *
 * Build with Android NDK (API 35, ARM64):
 *   aarch64-linux-android35-clang -O2 -Wall -Wextra local_probe.c -laaudio -o commvm-local-probe-0849
 */

#include <aaudio/AAudio.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

enum {
    SAMPLE_RATE = 8000,
    CHANNEL_COUNT = 1,
    FRAMES_PER_READ = 160,         /* 20 ms at 8 kHz */
    TOTAL_BYTES = 8100 + 96000,    /* 104,100 bytes (52,050 frames) */
    READ_TIMEOUT_NS = 1000000000LL /* 1 second */
};

int main(void) {
    AAudioStreamBuilder *builder = NULL;
    AAudioStream *stream = NULL;
    aaudio_result_t res = AAudio_createStreamBuilder(&builder);
    if (res != AAUDIO_OK || !builder) {
        fprintf(stderr, "createStreamBuilder failed: %d\n", res);
        return 1;
    }

    AAudioStreamBuilder_setDirection(builder, AAUDIO_DIRECTION_INPUT);
    AAudioStreamBuilder_setSampleRate(builder, SAMPLE_RATE);
    AAudioStreamBuilder_setChannelCount(builder, CHANNEL_COUNT);
    AAudioStreamBuilder_setFormat(builder, AAUDIO_FORMAT_PCM_I16);
    AAudioStreamBuilder_setSharingMode(builder, AAUDIO_SHARING_MODE_SHARED);

    res = AAudioStreamBuilder_openStream(builder, &stream);
    AAudioStreamBuilder_delete(builder);
    if (res != AAUDIO_OK || !stream) {
        fprintf(stderr, "openStream failed: %d\n", res);
        return 2;
    }

    res = AAudioStream_requestStart(stream);
    if (res != AAUDIO_OK) {
        fprintf(stderr, "requestStart failed: %d\n", res);
        AAudioStream_close(stream);
        return 3;
    }

    uint8_t *buf = (uint8_t *)malloc(TOTAL_BYTES);
    if (!buf) {
        fprintf(stderr, "malloc failed\n");
        AAudioStream_requestStop(stream);
        AAudioStream_close(stream);
        return 4;
    }

    size_t written = 0;
    while (written < TOTAL_BYTES) {
        size_t remaining_frames = (TOTAL_BYTES - written) / 2;
        int32_t want = remaining_frames < FRAMES_PER_READ ? (int32_t)remaining_frames : FRAMES_PER_READ;
        aaudio_result_t got = AAudioStream_read(stream, buf + written, want, READ_TIMEOUT_NS);
        if (got < 0) {
            fprintf(stderr, "read failed: %d\n", got);
            free(buf);
            AAudioStream_requestStop(stream);
            AAudioStream_close(stream);
            return 5;
        }
        written += (size_t)got * 2;
    }

    int32_t xruns = AAudioStream_getXRunCount(stream);
    AAudioStream_requestStop(stream);
    AAudioStream_close(stream);

    if (fwrite(buf, 1, TOTAL_BYTES, stdout) != TOTAL_BYTES || fflush(stdout) != 0) {
        fprintf(stderr, "stdout write failed\n");
        free(buf);
        return 6;
    }
    free(buf);
    fprintf(stderr, "xruns=%d\n", xruns);
    return 0;
}
