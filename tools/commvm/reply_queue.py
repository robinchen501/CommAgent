"""One offline batch of normalized final replies. No chat, audio device or radio."""
import argparse
import array
import base64
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import wave
if __package__:
    from .reply_gain import prepare_pcm
else:
    from reply_gain import prepare_pcm

LOCAL_VOICES = ("Tingting", "Eddy (中文（中国大陆）)")
VOLCENGINE_VOICES = (
    "zh_female_xiaohe_uranus_bigtts",
    "zh_female_vv_uranus_bigtts",
)
ALL_VOICES = LOCAL_VOICES + VOLCENGINE_VOICES
VOLCENGINE_URL = "https://openspeech.bytedance.com/api/v3/plan/tts/unidirectional"
VOLCENGINE_RESOURCE_ID = "seed-tts-2.0"
DEFAULT_KEY_FILE = Path(__file__).resolve().parent.parent.parent / ".ptt-runtime" / "volcengine-api-key.private.txt"


def _normalize_pcm(raw, *, compress=False):
    if not raw or len(raw) % 2 != 0:
        raise ValueError('short conversion')
    frames = len(raw) // 2
    if not 800 <= frames <= 440000:
        raise ValueError('invalid format or duration')
    import numpy as np
    samples = np.frombuffer(raw, '<i2').astype(np.float64)
    peak = float(np.max(np.abs(samples)))
    if peak < 100:
        raise ValueError('silent output')
    if compress:
        # Gentle radio speech DRC: lift soft consonants/breaths above Xiaomi AMR-NB VAD/DTX
        # threshold while strictly capping peak at 14000 (zero clipping). Also apply a smooth
        # +2.5 dB opening emphasis over the first 350ms of speech (tapering over 200ms) so
        # the first 1-2 syllables punch cleanly through radio AGC/squelch ramp-up.
        drive = 2.0
        norm = 14000.0 / math.tanh(drive)
        inv_peak = drive / peak
        loud = np.flatnonzero(np.abs(samples) >= 200)
        onset = int(loud[0]) if len(loud) else frames
        boost_end = min(frames, onset + 2800)   # 350 ms @ 8 kHz
        taper_end = min(frames, boost_end + 1600)  # 200 ms smooth taper
        gain = np.ones(frames, dtype=np.float64)
        if onset < boost_end:
            gain[onset:boost_end] = 1.33
        if boost_end < taper_end:
            t = np.arange(taper_end - boost_end, dtype=np.float64)
            gain[boost_end:taper_end] = 1.33 - 0.33 * t / 1600.0
        shaped = np.tanh(samples * gain * inv_peak) * norm
        raw = np.clip(np.rint(shaped), -14000, 14000).astype('<i2').tobytes()
    elif peak > 14000:
        raw = np.rint(samples * (14000.0 / peak)).astype('<i2').tobytes()
    return bytes(3200) + raw + bytes(4000)


def load_volcengine_key(key_path=None):
    env_key = os.environ.get("VOLCENGINE_TTS_API_KEY", "").strip()
    if env_key:
        return env_key
    path = Path(key_path) if key_path is not None else DEFAULT_KEY_FILE
    try:
        key = path.read_text(encoding="utf-8").strip()
        return key or None
    except OSError:
        return None


def render_volcengine(text, speaker, api_key, *, timeout=20, opener=None):
    if speaker not in VOLCENGINE_VOICES:
        raise ValueError("unsupported volcengine speaker")
    if not api_key:
        raise ValueError("missing volcengine api key")
    body = {
        "req_params": {
            "text": text,
            "speaker": speaker,
            "audio_params": {"format": "pcm", "sample_rate": 8000},
        }
    }
    req = urllib.request.Request(
        VOLCENGINE_URL,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "X-Api-Key": api_key,
            "X-Api-Resource-Id": VOLCENGINE_RESOURCE_ID,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    # Direct connection avoids proxy latency (~3.8s direct vs ~22s proxied).
    http_opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}))
    audio = bytearray()
    completed = False
    with http_opener.open(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200)
        if status != 200:
            raise RuntimeError(f"HTTP {status}")
        for line in resp:
            if not line.strip():
                continue
            item = json.loads(line)
            code = item.get("code", 0)
            if code not in (0, 20000000):
                raise RuntimeError(f"service code {code}")
            chunk = item.get("data")
            if chunk:
                audio.extend(base64.b64decode(chunk, validate=True))
            if code == 20000000:
                completed = True
                break
    if not completed or not audio:
        raise RuntimeError("incomplete volcengine stream")
    return _normalize_pcm(bytes(audio), compress=True)


def render_local(text, voice="Tingting", rate=180):
    with tempfile.TemporaryDirectory() as folder:
        src, audio, wav = [Path(folder)/name for name in ('in.txt','out.aiff','out.wav')]
        src.write_text(text, encoding='utf-8')
        subprocess.run(['/usr/bin/say','-v',voice,'-r',str(rate),'-f',src,'-o',audio],
                       check=True, timeout=30, capture_output=True)
        subprocess.run(['/usr/bin/afconvert','-f','WAVE','-d','LEI16@8000','-c','1',audio,wav],
                       check=True, timeout=15, capture_output=True)
        with wave.open(str(wav)) as f:
            if f.getparams()[:3] != (1,2,8000):
                raise ValueError('invalid format or duration')
            raw = f.readframes(f.getnframes())
            if len(raw) != f.getnframes()*2:
                raise ValueError('short conversion')
        return _normalize_pcm(raw)


def replies(lines, *, max_chars=180):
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
        if (max_chars is not None and len(text) > max_chars) or '[[' in text or len(seen) >= 16:
            raise ValueError('unsafe markup or batch limit exceeded')
        seen.add(key)
        yield text


def render(text, voice="Tingting", rate=180, *, fallback_voice="Tingting", key_path=None):
    if voice in VOLCENGINE_VOICES:
        api_key = load_volcengine_key(key_path)
        if not api_key:
            print("火山 TTS 未配置本机 Key · 自动回退本地语音", flush=True)
            return render_local(text, fallback_voice, rate)
        try:
            return render_volcengine(text, voice, api_key)
        except Exception as exc:  # noqa: BLE001
            # Never log request headers or keys; report only exception class / sanitized status.
            reason = type(exc).__name__
            if isinstance(exc, urllib.error.HTTPError):
                reason = f"HTTP {exc.code}"
            elif isinstance(exc, RuntimeError) and str(exc):
                reason = str(exc)[:48]
            print(f"火山 TTS 失败（{reason}）· 自动回退本地语音", flush=True)
            return render_local(text, fallback_voice, rate)
    return render_local(text, voice, rate)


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
