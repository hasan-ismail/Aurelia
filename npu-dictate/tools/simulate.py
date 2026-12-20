# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Stream a WAV file through the real pipeline at real-time speed and print commits as they happen.

    python tools\\simulate.py C:\\npu\\testaudio\\dictation.wav
    python tools\\simulate.py clip.wav --device GPU --model-dir C:\\npu\\whisper-small-int8
    python tools\\simulate.py clip.wav --measure      # per-word latency + accuracy report

What it checks (SPEC M1): commits appear about 1–1.5 s after the words are spoken, committed text
is never retracted (it is append-only by construction: we only ever print deltas), and the average
partial-pass inference time.

--measure gets reference word times from an offline pass with word timestamps (on the CPU, because
the NPU pipeline doesn't support word timestamps yet), then reports, for every committed word, how
long after it ended in the audio it was committed. If a .txt with the same name sits next to the
WAV, it also reports the word error rate against it.
"""
from __future__ import annotations

import argparse
import logging
import re
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from npu_dictate import asr as asr_mod  # noqa: E402
from npu_dictate.config import DEFAULTS  # noqa: E402
from npu_dictate.engine import DictationEngine, EngineSettings, EngineStopped, SegDiscarded, SegStarted, WavSource  # noqa: E402
from npu_dictate.joiner import TextJoiner  # noqa: E402
from npu_dictate.stabilizer import loose_key  # noqa: E402
from npu_dictate.transcript import TranscriptAssembler  # noqa: E402


def words(text: str) -> list[str]:
    return [k for k in (loose_key(w) for w in text.split()) if k]


def wer(ref: list[str], hyp: list[str]) -> float:
    d = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev, d[0] = d[0], i
        for j, h in enumerate(hyp, 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r != h))
            prev, d[j] = d[j], cur
    return d[len(hyp)] / max(1, len(ref))


def reference_word_times(wav: Path, model_dir: str, cache_dir: str) -> list[tuple[str, float]]:
    import numpy as np
    import openvino_genai as ov_genai
    src = WavSource(wav, realtime=False, tail_silence_s=0)
    audio = src.audio
    if src.sample_rate != 16000:
        import soxr
        audio = soxr.resample(audio, src.sample_rate, 16000).astype(np.float32)
    # word_timestamps must be requested when the pipeline is built (it changes the decoder graph).
    pipe = ov_genai.WhisperPipeline(model_dir, "CPU", word_timestamps=True)
    out = []
    for start in range(0, len(audio), 16000 * 28):   # stay under Whisper's 30 s window
        chunk = audio[start:start + 16000 * 28]
        res = pipe.generate(chunk, language="<|en|>", task="transcribe", word_timestamps=True)
        for w in res.words:
            key = loose_key(w.word.strip())
            if key:
                out.append((key, start / 16000 + w.end_ts))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("wav", type=Path)
    ap.add_argument("--model-dir", default=DEFAULTS["model_dir"])
    ap.add_argument("--device", default=DEFAULTS["device"])
    ap.add_argument("--cache-dir", default=DEFAULTS["cache_dir"])
    ap.add_argument("--language", default="en")
    ap.add_argument("--silence-ms", type=int, default=DEFAULTS["silence_ms"])
    ap.add_argument("--partial-ms", type=int, default=DEFAULTS["partial_interval_ms"])
    ap.add_argument("--holdback", type=int, default=0, help="stabilizer holdback words (0 = spec)")
    ap.add_argument("--measure", action="store_true", help="latency + accuracy report")
    ap.add_argument("--quiet", action="store_true", help="only the summary")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    ref_times = reference_word_times(args.wav, args.model_dir, args.cache_dir) if args.measure else []

    loaded = threading.Event()
    done = threading.Event()
    lock = threading.Lock()
    commits: list[tuple[float, str]] = []      # (audio clock when committed, words)
    partial_ms: list[float] = []
    final_ms: list[float] = []
    load_info: dict = {}

    assembler = TranscriptAssembler(TextJoiner(leading_space=False), DEFAULTS["hallucination_phrases"], args.holdback)
    source = WavSource(args.wav, realtime=True)
    t_start = [0.0]

    def clock() -> float:
        return time.perf_counter() - t_start[0]

    def show(typed: str) -> None:
        if typed:
            commits.append((clock(), typed))
            if not args.quiet:
                print(f"[{clock():6.2f}s] +{typed!r}", flush=True)

    def on_asr(ev) -> None:
        with lock:
            if isinstance(ev, asr_mod.Loaded):
                load_info.update(seconds=ev.seconds, prompt=ev.prompt_supported)
                loaded.set()
            elif isinstance(ev, asr_mod.LoadFailed):
                print("LOAD FAILED:", ev.details, file=sys.stderr)
                load_info["failed"] = True
                loaded.set()
            elif isinstance(ev, asr_mod.PartialResult):
                partial_ms.append(ev.ms)
                up = assembler.partial(ev.seg_id, ev.text, ev.avg_prob)
                if up:
                    show(up.type_text)
            elif isinstance(ev, asr_mod.FinalResult):
                final_ms.append(ev.ms)
                up = assembler.final(ev.seg_id, ev.text, ev.avg_prob)
                show(up.type_text)
                if up.dropped and not args.quiet:
                    print(f"[{clock():6.2f}s] (final dropped: {up.dropped}: {ev.text!r})")

    stopped = threading.Event()

    def on_engine(ev) -> None:
        with lock:
            if isinstance(ev, SegStarted):
                assembler.segment_started(ev.seg_id)
            elif isinstance(ev, SegDiscarded):
                assembler.segment_discarded(ev.seg_id)
            elif isinstance(ev, EngineStopped):
                stopped.set()

    worker = asr_mod.AsrWorker(on_asr)
    worker.set_language(args.language)
    worker.load(args.model_dir, args.device, args.cache_dir)
    loaded.wait()
    if load_info.get("failed"):
        return 1
    print(f"model {Path(args.model_dir).name} on {args.device}: loaded in {load_info['seconds']:.1f}s, "
          f"context prompt {'on' if load_info['prompt'] else 'off'}")

    engine = DictationEngine(worker, on_engine, prompt=assembler.prompt)
    engine.preload()
    assembler.start_session()
    t_start[0] = time.perf_counter()
    engine.start(1, source, EngineSettings(args.silence_ms, args.partial_ms))
    stopped.wait()
    deadline = time.perf_counter() + 30
    while not assembler.idle and time.perf_counter() < deadline:
        time.sleep(0.05)
    worker.stop()

    text = assembler.committed
    print("\n--- committed text ---\n" + text.strip())
    avg = lambda xs: sum(xs) / len(xs) if xs else float("nan")  # noqa: E731
    print(f"\npasses: {len(partial_ms)} partial (avg {avg(partial_ms):.0f} ms), {len(final_ms)} final (avg {avg(final_ms):.0f} ms)")

    ref_txt = args.wav.with_suffix(".txt")
    if ref_txt.exists():
        ref = words(ref_txt.read_text(encoding="utf-8-sig"))
        print(f"word error rate vs {ref_txt.name}: {wer(ref, words(text)) * 100:.1f}% ({len(ref)} words)")

    if ref_times:
        # Walk committed words in order and match each to the next reference word with the same key.
        lat, ri = [], 0
        for t, chunk in commits:
            for w in words(chunk):
                for j in range(ri, min(ri + 6, len(ref_times))):
                    if ref_times[j][0] == w:
                        lat.append(t - ref_times[j][1])
                        ri = j + 1
                        break
        if lat:
            lat.sort()
            pct = lambda p: lat[min(len(lat) - 1, int(p * len(lat)))]  # noqa: E731
            print(f"commit latency after each word ends ({len(lat)} words matched): "
                  f"mean {avg(lat):.2f}s, median {pct(0.5):.2f}s, p90 {pct(0.9):.2f}s, max {lat[-1]:.2f}s")
            print(f"words committed within 1.5 s: {sum(1 for x in lat if x <= 1.5) / len(lat) * 100:.0f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
