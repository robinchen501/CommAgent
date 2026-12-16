"""One offline batch of normalized final replies. No chat, audio device or radio."""
import argparse
import array
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import wave
if __package__:
    from .reply_gain import prepare_pcm
else:
    from reply_gain import prepare_pcm


def replies(lines):
    seen = set()
    for line in lines:
        event = json.loads(line)
        if event.get('role') != 'assistant' or event.get('phase') != 'final_answer':
            continue
        key = tuple(event.get(k) for k in ('agent', 'turn_id'))
        if not all(isinstance(s, str) and s.strip() for s in key):
            raise ValueError('missing source or turn')
        if key in seen:
            continue
        text = event['text']
        if not isinstance(text, str) or len(text) > 16000:
            raise ValueError('invalid reply')
        text = re.sub(r'(?s)(```|~~~).*?(?:\1|\Z)', ' ', text)
        text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text)
        text = re.sub(r'https?://\S+|`[^`]*`', ' ', text)
        text = ' '.join(text.replace('**', '').split())
        if not text:
            continue
        if len(text) > 180 or '[[' in text or len(seen) >= 16:
            raise ValueError('unsafe markup or batch limit exceeded')
        seen.add(key)
        yield text


def render(text, voice="Tingting", rate=180):
    with tempfile.TemporaryDirectory() as folder:
        src, audio, wav = [Path(folder)/name for name in ('in.txt','out.aiff','out.wav')]
        src.write_text(text, encoding='utf-8')
        subprocess.run(['/usr/bin/say','-v',voice,'-r',str(rate),'-f',src,'-o',audio],
                       check=True, timeout=30, capture_output=True)
        subprocess.run(['/usr/bin/afconvert','-f','WAVE','-d','LEI16@8000','-c','1',audio,wav],
                       check=True, timeout=15, capture_output=True)
        with wave.open(str(wav)) as f:
            if f.getparams()[:3] != (1,2,8000) or not 800 <= f.getnframes() <= 440000:
                raise ValueError('invalid format or duration')
            raw = f.readframes(f.getnframes())
            if len(raw) != f.getnframes()*2:
                raise ValueError('short conversion')
        samples = array.array('h', raw)
        peak = max(map(abs, samples))
        if peak < 100:
            raise ValueError('silent output')
        if peak > 14000:
            raw = array.array('h', (round(v*14000/peak) for v in samples)).tobytes()
        return bytes(3200) + raw + bytes(4000)


def run(lines, feed, sink, voice="Tingting", rate=180, limit=180, *, original=False):
    # Validate the whole bounded batch before emitting the first reply.
    for index, text in enumerate(list(replies(lines)), 1):
        if len(text) > limit:
            raise ValueError("configured length exceeded")
        pcm = prepare_pcm(render(text, voice, rate), original=original)
        frames = subprocess.run([feed, '--batch'], input=pcm, capture_output=True,
                                check=True, timeout=10).stdout
        if frames != pcm + bytes(-len(pcm) % 320):
            raise ValueError('framing changed audio')
        sink.write(frames)
        sink.flush()
        print(f'reply={index} frames={len(frames)//320}', file=sys.stderr)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('feed', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--original', action='store_true', help='use original gain instead of -3 dB')
    args = parser.parse_args()
    batch = sys.stdin.buffer.read(262145)
    if len(batch) > 262144:
        parser.error('batch too large')
    with tempfile.TemporaryFile() as sink:
        run(batch.decode().splitlines(), args.feed.resolve(), sink, original=args.original)
        if not sink.tell():
            parser.error('no eligible replies')
        sink.seek(0)
        import os
        with os.fdopen(os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as out:
            out.write(sink.read())
