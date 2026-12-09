"""Transcribe a single WAV from an already downloaded local model."""
import json
import os
import sys
from pathlib import Path
from time import perf_counter

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")

from faster_whisper import WhisperModel
from opencc import OpenCC

model_dir, audio_path = (Path(name).resolve(strict=True) for name in sys.argv[1:])
started = perf_counter()
model = WhisperModel(str(model_dir), device="cpu", compute_type="int8", cpu_threads=4,
                     local_files_only=True)
loaded = perf_counter()
segments, info = model.transcribe(
    str(audio_path), language="zh", initial_prompt="以下是普通话语音，请使用简体中文转写。",
    beam_size=5, vad_filter=False, condition_on_previous_text=False
)
raw = "".join(segment.text for segment in segments).strip()
inferred = perf_counter()
print(json.dumps({
    "model": "Systran/faster-whisper-small",
    "language": info.language,
    "duration_s": round(info.duration, 3),
    "model_load_s": round(loaded - started, 3),
    "inference_s": round(inferred - loaded, 3),
    "raw_text": raw,
    "simplified_text": OpenCC("t2s").convert(raw),
}, ensure_ascii=False, indent=2))
