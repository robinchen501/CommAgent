"""Generate an offline source candidate in a fresh directory. No device access."""
from pathlib import Path
import hashlib
import sys
import tempfile
import subprocess
import re

def build(src, dest):
    hashes = {
        'device_port_source.cpp': '8051d71ed5082d6fe206c11aaa4a79a343928f40a73547b6e10fe1771f7fcc51',
        'util.cpp': 'ade9ed108030cbac0914d16f24720c6ad94f27b2e92217f36a60608c72cc01ab',
        'primary_device.cpp': 'aa2e2eb82a690d0cc0329784902f6813ef0eb26d5d23963d25f4966bfe8d14f7',
        'talsa.cpp': '04e3d2d838949451f98aa1334d9cbe013df32fe0f6f81fc65bee052c9935954d',
    }
    for name, digest in hashes.items():
        if hashlib.sha256((src/name).read_bytes()).hexdigest() != digest:
            raise ValueError('unreviewed source: ' + name)
    primary = (src/'primary_device.cpp').read_text()
    talsa = (src/'talsa.cpp').read_text()
    util = (src/'util.cpp').read_text()
    call = 'util::checkAudioConfig(false, kInBufferDurationMs,\n                               talsa::pcmGetPcmPeriodSettings().periodCount,'
    setting = 'const PcmPeriodSettings periodSettings = pcmGetPcmPeriodSettings();'
    if primary.count(call) != 2 or talsa.count(setting) != 1:
        raise ValueError('unexpected HAL source')
    condition = 'config.base.sampleRateHz == 8000'
    primary = primary.replace(call, f'''util::checkAudioConfig(false, {condition} ? 20 : kInBufferDurationMs,
                               {condition} ? 2 : talsa::pcmGetPcmPeriodSettings().periodCount,''')
    talsa = talsa.replace(setting, setting[6:] + '''
    if (!isOut && sampleRateHz == 8000) periodSettings.periodCount = 2;''')
    end = '    return pcm;'
    if talsa.count(end) != 1:
        raise ValueError('unexpected PCM success path')
    talsa = talsa.replace(end, """
    if (!isOut && sampleRateHz == 8000) {
        ALOGI("CommVMInputV1 rate=%zu frames=%zu periods=%u size=%u buffer=%u",
              sampleRateHz, frameCount, unsigned(pcm_config.period_count),
              unsigned(pcm_config.period_size), unsigned(::pcm_get_buffer_size(pcmRaw)));
    }
""" + end)
    # Compile the reference implementation's arithmetic in isolation.
    funcs = [re.search(r'size_t '+name+r'\([^)]*\) \{.*?\n\}',util,re.S).group()
             for name in ('align','getBufferSizeFrames')]
    with tempfile.TemporaryDirectory() as d:
        program = Path(d)/'check'
        code = '#include <stddef.h>\n#include <cassert>\n'+'\n'.join(funcs)+'''
int main() {
  assert(getBufferSizeFrames(15,8000,4)==128);
  assert(getBufferSizeFrames(20,8000,4)==192);
  assert(getBufferSizeFrames(20,8000,2)==160);
  assert(getBufferSizeFrames(15,16000,4)==256);
  assert(getBufferSizeFrames(15,48000,4)==768);
}
'''
        subprocess.run(['clang++','-std=c++17','-x','c++','-','-o',program],input=code,text=True,check=True)
        subprocess.run([program],check=True)
    source = (src/'device_port_source.cpp').read_text()
    start = source.index('    size_t doRead(')
    stop = source.index('    static std::unique_ptr<TinyalsaSource>', start)
    source = source[:start] + '''    static void waitForRetry() {
        std::this_thread::sleep_for(std::chrono::milliseconds(5));
    }

''' + Path(__file__).with_name('recovery.inc').read_text() + source[stop:]
    # create() runs concurrently with the producer. Snapshot initial readiness.
    source = source.replace('false /* isOut */)) {', '''false /* isOut */))
            , mCard(pcmCard), mDevice(pcmDevice), mOpened(bool(mPcm)) {''', 1)
    source = source.replace('    talsa::PcmPtr mPcm;', '''    talsa::PcmPtr mPcm;
    const unsigned mCard, mDevice;
    const bool mOpened;
    unsigned mFailures = 0;''')
    source = source.replace('src->mPcm)', 'src->mOpened)')
    source = source.replace('mRingBuffer.produce(readBuf.size())', 'mRingBuffer.produce(sz)')
    dest.mkdir()
    (dest/'device_port_source.cpp').write_text(source)
    (dest/'primary_device.cpp').write_text(primary)
    (dest/'talsa.cpp').write_text(talsa)
    print('5 arithmetic checks passed. HAL module not built.')

if __name__ == '__main__':
    build(Path(sys.argv[1]),Path(sys.argv[2]))
