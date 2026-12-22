"""Compile candidate expressions in a local harness, then emit a portable source diff."""
import difflib
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from hal_candidate import build

def verify(src, out):
    with tempfile.TemporaryDirectory() as tmp:
        candidate = Path(tmp)/'candidate'
        build(src, candidate)
        primary = (candidate/'primary_device.cpp').read_text()
        talsa = (candidate/'talsa.cpp').read_text()
        util = (src/'util.cpp').read_text()
        calls = re.findall(r'util::checkAudioConfig\((false, [^;]+?),\s*config, suggestedConfig\)',primary)
        if len(calls) != 2 or calls[0] != calls[1]:
            raise ValueError('input query and stream-open paths disagree')
        funcs = [re.search(r'size_t '+n+r'\([^)]*\) \{.*?\n\}',util,re.S).group()
                 for n in ('align','getBufferSizeFrames')]
        settings = talsa.split('const bool isOut) {',1)[1].split('struct pcm_config',1)[0]
        periods = talsa[talsa.index('pcm_config.period_count ='):talsa.index('pcm_config.format =')]
        duration = re.search(r'constexpr size_t kInBufferDurationMs = [0-9]+;',primary).group()
        code = """
using size_t = __SIZE_TYPE__;
struct PcmPeriodSettings {unsigned periodCount, periodSizeMultiplier;};
static unsigned multiplier;
PcmPeriodSettings pcmGetPcmPeriodSettings() {return {4,multiplier};}
namespace talsa {using ::pcmGetPcmPeriodSettings;}
""" + duration + '\n' + '\n'.join(funcs) + """
size_t query(bool, size_t ms, unsigned periods, size_t rate) {
    return getBufferSizeFrames(ms,rate,periods);
}
bool check(size_t sampleRateHz, bool isOut, size_t expected, unsigned count) {
    struct {struct {size_t sampleRateHz;} base;} config = {{sampleRateHz}};
    size_t frameCount = isOut ? expected : query(""" + calls[0] + """,sampleRateHz);
    struct {size_t period_count, period_size;} pcm_config{};
""" + settings + periods + """
    return frameCount == expected && pcm_config.period_count == count
        && pcm_config.period_size * count == expected * multiplier;
}
int main() {
    for (multiplier=1;multiplier<=2;++multiplier) {
        if (!check(8000,false,160,2) || !check(16000,false,256,4)
            || !check(48000,false,768,4) || !check(8000,true,192,4)
            || !check(48000,true,1088,4)) return 1;
    }
    return 0;
}
"""
        exe = Path(tmp)/'test'
        subprocess.run(['clang++','-Wall','-Werror','-std=c++17','-x','c++','-','-o',exe],input=code,text=True,check=True)
        subprocess.run([exe],check=True)
        subprocess.run(['clang++','-target','aarch64-linux-android35','-std=c++17','-x','c++','-','-c','-o',str(exe)+'.o'],input=code,text=True,check=True)
        subprocess.run(['file',str(exe)+'.o'],check=True)
        # Run the generated producer, including both ring-buffer paths.
        source = (candidate/'device_port_source.cpp').read_text()
        producer = source[source.index('    void producerThread()'):source.index(
            '    static std::unique_ptr<TinyalsaSource>')]
        producer = producer.replace('static void waitForRetry()', 'static void realWaitForRetry()')
        (candidate/'producer.inc').write_text(producer)
        subprocess.run(['clang++', '-Wall', '-Werror', '-std=c++17', '-DGENERATED_PRODUCER',
                        '-I', candidate, Path(__file__).with_name('test_recovery.cpp'),
                        '-o', exe], check=True)
        subprocess.run([exe], check=True)
        print('Generated producer recovery and short-read checks passed')
        patch = []
        for name in ('primary_device.cpp','talsa.cpp','device_port_source.cpp'):
            path='device/generic/goldfish/audio/'+name
            patch.extend(difflib.unified_diff((src/name).read_text().splitlines(True),
                (candidate/name).read_text().splitlines(True),'a/'+path,'b/'+path))
        subprocess.run(['git','apply','--check','-p5','-'],input=''.join(patch),text=True,cwd=src,check=True)
        with out.open('x') as fp:
            fp.writelines(patch)
        print('10 host cases passed; Android object compiled only; patch dry run passed')

if __name__ == '__main__':
    verify(Path(sys.argv[1]),Path(sys.argv[2]))
