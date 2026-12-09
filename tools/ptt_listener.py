#!/usr/bin/env python3
"""Read new Mi PTT cache files and transcribe them to the Mac clipboard."""
import argparse
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evidence-stage1"))
from decode_opencore import HEADER, decode
from faster_whisper import WhisperModel
from opencc import OpenCC

BIN = Path("/Applications/BlueStacks.app/Contents/MacOS")
CACHE = "/sdcard/Android/data/com.ifengyu.intercom/cache/speech"
DEVICE = "127.0.0.1:5555"
FILE = re.compile(r"[0-9]{10,}")
STATE = ROOT / "state.json"
LOG = ROOT / "transcripts/live.log"


def run(command, **kwargs):
    return subprocess.run(command, text=True, capture_output=True, timeout=12,
                          check=True, **kwargs).stdout.strip()


def adb(*args):
    return run([BIN / "hd-adb", "-P", "5038", *args])


def shell(*args):
    return adb("-s", DEVICE, "shell", *args)


def scan():
    result = shell("find", CACHE, "-maxdepth", "1", "-type", "f")
    return sorted({path.rsplit("/", 1)[-1] for path in result.splitlines()
                   if path.startswith(CACHE + "/") and FILE.fullmatch(path.rsplit("/", 1)[-1])},
                  key=lambda name: (len(name), name))


def store(history):
    temporary = STATE.with_suffix(".tmp")
    temporary.write_text(json.dumps(history, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(STATE)


def now():
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def note(text):
    print(f"{now()} {text}", flush=True)


def main(limit, wait_seconds):
    model = WhisperModel(str(ROOT / ".ptt-runtime/model-small"), device="cpu",
                         compute_type="int8", cpu_threads=4, local_files_only=True)
    simplify = OpenCC("t2s")
    adb("start-server")
    try:
        adb("connect", DEVICE)
        history = {name: {"kind": "baseline"} for name in scan()}
        store(history)
        note(f"READY baseline={len(history)} pid={os.getpid()}")
        delivered = 0
        first_seen = {}
        deadline = time.monotonic() + wait_seconds if wait_seconds else float("inf")
        failures = 0
        while delivered < limit or limit == 0:
            try:
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"Test window expired after {delivered} clipboard writes")
                names = scan()
                for name in names:
                    if name in history:
                        continue
                    remote = f"{CACHE}/{name}"
                    observed = first_seen.setdefault(name, (time.monotonic(), now()))
                    size = int(shell("stat", "-c", "%s", remote))
                    time.sleep(0.35)
                    if size <= 0 or int(shell("stat", "-c", "%s", remote)) != size:
                        break
                    with tempfile.TemporaryDirectory(prefix="duijiangji-ptt-") as directory:
                        local = Path(directory)
                        adb("-s", DEVICE, "pull", remote, str(local / "raw"))
                        raw = (local / "raw").read_bytes()
                        if len(raw) != size or int(shell("stat", "-c", "%s", remote)) != size:
                            break
                        (local / "voice.amr").write_bytes(raw if raw.startswith(HEADER) else HEADER + raw)
                        decode(ROOT / ".ptt-runtime/lib/libopencore-amrnb.0.dylib",
                               local / "voice.amr", local / "voice8k.wav")
                        run([BIN / "ffmpeg", "-nostdin", "-v", "error", "-i", local / "voice8k.wav",
                             "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", local / "voice.wav"])
                        started = time.monotonic()
                        segments, _ = model.transcribe(str(local / "voice.wav"), language="zh",
                            initial_prompt="以下是普通话语音，请使用简体中文转写。",
                            beam_size=5, vad_filter=False, condition_on_previous_text=False)
                        text = simplify("".join(segment.text for segment in segments).strip())
                        seconds = round(time.monotonic() - started, 3)
                    if not text:
                        raise RuntimeError(f"Empty transcript for {name}")
                    run(["/usr/bin/pbcopy"], input=text)
                    if run(["/usr/bin/pbpaste"]).strip() != text:
                        raise RuntimeError(f"Clipboard readback mismatch for {name}")
                    record = {"kind": "delivered", "file": name, "seen_at": observed[1],
                              "clipboard_at": now(), "seen_to_clipboard_s": round(time.monotonic() - observed[0], 3),
                              "inference_s": seconds, "text": text}
                    with LOG.open("a", encoding="utf-8") as log:
                        log.write(json.dumps(record, ensure_ascii=False) + "\n")
                    history[name] = record
                    store(history)
                    note(f"CLIPBOARD_OK file={name} latency={record['seen_to_clipboard_s']}")
                    first_seen.pop(name, None)
                    delivered += 1
                    try:
                        run(["/usr/bin/afplay", "/System/Library/Sounds/Tink.aiff"])
                    except (subprocess.SubprocessError, OSError):
                        note("Local sound unavailable")
                    if limit and delivered >= limit:
                        return
                failures = 0
                time.sleep(1.2)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
                if not any("hd-adb" in str(part) for part in error.cmd):
                    raise
                failures += 1
                if failures >= 3:
                    raise RuntimeError("ADB cache read failed three consecutive times") from error
                note("ADB interrupted; attempting reconnect")
                time.sleep(1.5)
                try:
                    adb("connect", DEVICE)
                except subprocess.SubprocessError:
                    continue
    finally:
        try:
            adb("kill-server")
        except subprocess.SubprocessError:
            note("ADB server shutdown returned an error")
        note("STOPPED")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=0, help="Stop after N clipboard writes")
    parser.add_argument("--wait-seconds", type=int, default=0, help="Optional test deadline")
    options = parser.parse_args()
    if options.limit < 0 or options.wait_seconds < 0:
        parser.error("limits must be nonnegative")
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        with (ROOT / ".ptt-runtime/listener.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            main(options.limit, options.wait_seconds)
    except KeyboardInterrupt:
        pass
