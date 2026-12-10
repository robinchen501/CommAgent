#!/bin/zsh
set -eu
set -o pipefail
cd "$(dirname "$0")/.."

if (( $# != 1 )) || [[ ! -s "$1" ]]; then
    print -u2 'Usage: transcribe_doubao_sample.sh 48k-stereo-float.pcm'
    exit 2
fi
sample="$1"
sample_bytes=$(stat -f %z "$sample")
if (( sample_bytes > 1536000 )); then
    print -u2 'Sample must be at most 4 seconds (48 kHz stereo float PCM)'
    exit 2
fi
hot="./PTT 对讲机测试.app/Contents/Helpers/doubao_hotkey"
"$hot" --check >/dev/null
routes=$(/tmp/duijiangji-all-audio-status)
for kind in input media alerts; do
    print -r -- "$routes" | grep -q "^$kind: .*name=BlackHole 2ch" || {
        print -u2 "BlackHole route check failed: $kind"
        exit 1
    }
done
dir=$(mktemp -d /tmp/ptt-doubao.XXXXXX)
title="PTT-${dir##*.}"
touch "$dir/$title.txt"
open -a TextEdit "$dir/$title.txt"
for i in {1..20}; do
    if "$hot" --read "$title" >/dev/null 2>&1; then break; fi
    sleep 0.25
done
"$hot" --read "$title" >/dev/null
"$hot" fn 1 "$title" 6.5 &
hook=$!
sleep 1.6
if ! kill -0 "$hook" 2>/dev/null; then wait "$hook"; exit 1; fi
if ! .ptt-runtime/play_blackhole_sample "$sample" >&2; then wait "$hook"; exit 1; fi
wait "$hook"
for i in {1..25}; do
    transcript=$("$hot" --read "$title")
    if [[ -n "$transcript" ]]; then
        print -rn -- "$transcript" | /usr/bin/pbcopy
        [[ $(/usr/bin/pbpaste) == "$transcript" ]]
        print -r -- "$transcript"
        exit 0
    fi
    sleep 0.2
done
print -u2 'Doubao returned no text'
exit 3
