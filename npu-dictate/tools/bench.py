# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Latency per model and device (SPEC M5): load time and one pass on 3 s, 10 s and 25 s of speech.

    python tools\\bench.py                                  # every model under C:\\npu, on NPU/GPU/CPU
    python tools\\bench.py --models whisper-base-int8 --devices NPU
    python tools\\bench.py --wav C:\\npu\\testaudio\\long.wav --runs 5

Partial passes run about every 400 ms, so a model/device pair keeps up as long as a 25 s pass
stays well under that (a slower pass just skips ticks; it never queues them up).
"""
from __future__ import annotations

import argparse
import statistics
import sys
import time
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from npu_dictate.config import DEFAULTS, list_models  # noqa: E402


def load_wav(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        if w.getframerate() != 16000 or w.getsampwidth() != 2:
            raise SystemExit(f"{path} must be 16 kHz, 16-bit PCM (tools\\make_test_audio.ps1 writes these)")
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        if w.getnchannels() > 1:
            audio = audio.reshape(-1, w.getnchannels()).mean(axis=1)
    return audio


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models-root", default=DEFAULTS["models_root"])
    ap.add_argument("--models", nargs="*", help="folder names (default: every model under --models-root)")
    ap.add_argument("--devices", nargs="*", default=["NPU", "GPU", "CPU"])
    ap.add_argument("--wav", type=Path, default=Path(r"C:\npu\testaudio\long.wav"))
    ap.add_argument("--cache-dir", default=DEFAULTS["cache_dir"])
    ap.add_argument("--runs", type=int, default=3, help="passes per length; the median is reported")
    args = ap.parse_args()

    import openvino_genai as ov_genai

    audio = load_wav(args.wav)
    lengths = [s for s in (3, 10, 25) if len(audio) >= s * 16000]
    models = args.models or list_models(args.models_root)
    if not models:
        print(f"no models under {args.models_root}")
        return 1

    header = "| model | device | load | " + " | ".join(f"{s} s pass" for s in lengths) + " |"
    print(header)
    print("|" + "---|" * (3 + len(lengths)))
    for model in models:
        for device in args.devices:
            try:
                t0 = time.perf_counter()
                pipe = ov_genai.WhisperPipeline(str(Path(args.models_root) / model), device, CACHE_DIR=args.cache_dir)
                kwargs = {"language": "<|en|>", "task": "transcribe", "return_timestamps": False}
                pipe.generate(np.zeros(16000, np.float32), **kwargs)
                load = time.perf_counter() - t0
                cells = []
                for s in lengths:
                    times = []
                    for _ in range(args.runs):
                        t = time.perf_counter()
                        pipe.generate(audio[: s * 16000], **kwargs)
                        times.append((time.perf_counter() - t) * 1000)
                    cells.append(f"{statistics.median(times):.0f} ms")
                print(f"| {model} | {device} | {load:.1f} s | " + " | ".join(cells) + " |", flush=True)
                del pipe
            except Exception as exc:  # e.g. a model too big for a device
                print(f"| {model} | {device} | failed: {str(exc).splitlines()[0][:60]} |" + " |" * len(lengths), flush=True)
    print("\nLoad = construct + warm-up, from the compile cache when it's warm (the first NPU compile is much slower).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
