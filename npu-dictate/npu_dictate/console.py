# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""`python -m npu_dictate --console`: the streaming core from the live microphone, no UI (SPEC M1).

Prints committed text as it is committed (green) and the unstable tail (grey), and the average
partial-pass time on exit. Nothing is typed anywhere. Ctrl+C stops.
"""
from __future__ import annotations

import logging
import sys
import threading
import time

from . import asr
from .config import Config, model_name
from .engine import DictationEngine, EngineSettings, EngineStopped, MicSource, SegDiscarded, SegStarted, SourceFailed, SourceOpened
from .joiner import TextJoiner
from .transcript import TranscriptAssembler

log = logging.getLogger(__name__)

GREEN, GREY, RESET = "\x1b[32m", "\x1b[90m", "\x1b[0m"


def run_console(cfg: Config) -> int:
    from .app import HOLDBACK_WORDS
    lock = threading.Lock()
    loaded = threading.Event()
    state = {"failed": None, "partials": [], "line": ""}
    assembler = TranscriptAssembler(TextJoiner(leading_space=False, fix_mid_sentence_caps=cfg["fix_mid_sentence_caps"]),
                                    cfg["hallucination_phrases"], HOLDBACK_WORDS)

    def redraw(typed: str, pending: str) -> None:
        if typed:
            sys.stdout.write("\r\x1b[K" + GREEN + typed + RESET)
            state["line"] = ""
        sys.stdout.write("\x1b[s" + GREY + (" " + pending if pending else "") + RESET + "\x1b[K\x1b[u")
        sys.stdout.flush()

    def on_asr(ev) -> None:
        with lock:
            if isinstance(ev, asr.Loaded):
                print(f"{model_name(cfg['model_dir'])} on {ev.device}: ready in {ev.seconds:.1f} s "
                      f"(RSS {ev.rss_mb:.0f} MB). Talk; Ctrl+C to stop.\n")
                loaded.set()
            elif isinstance(ev, asr.LoadFailed):
                state["failed"] = ev.details
                loaded.set()
            elif isinstance(ev, asr.PartialResult):
                state["partials"].append(ev.ms)
                up = assembler.partial(ev.seg_id, ev.text, ev.avg_prob)
                if up:
                    redraw(up.type_text, up.pending)
            elif isinstance(ev, asr.FinalResult):
                up = assembler.final(ev.seg_id, ev.text, ev.avg_prob)
                redraw(up.type_text, "")

    stopped = threading.Event()

    def on_engine(ev) -> None:
        with lock:
            if isinstance(ev, SegStarted):
                assembler.segment_started(ev.seg_id)
            elif isinstance(ev, SegDiscarded):
                assembler.segment_discarded(ev.seg_id)
            elif isinstance(ev, SourceOpened):
                print(f"Microphone: {ev.name}")
            elif isinstance(ev, SourceFailed):
                print(ev.message, file=sys.stderr)
                stopped.set()
            elif isinstance(ev, EngineStopped):
                stopped.set()

    worker = asr.AsrWorker(on_asr)
    worker.set_language(cfg["language"])
    print(f"Loading {model_name(cfg['model_dir'])} on {cfg['device']}…")
    worker.load(cfg["model_dir"], cfg["device"], cfg["cache_dir"])
    loaded.wait()
    if state["failed"]:
        print("Model load failed:\n" + state["failed"], file=sys.stderr)
        worker.stop()
        return 1

    engine = DictationEngine(worker, on_engine, prompt=assembler.prompt)
    assembler.start_session()
    engine.start(1, MicSource(cfg["mic_device"]), EngineSettings(cfg["silence_ms"], cfg["partial_interval_ms"]))
    try:
        while not stopped.wait(0.2):
            pass
    except KeyboardInterrupt:
        engine.stop(discard=False)
        stopped.wait(5)
        deadline = time.monotonic() + 10
        while not assembler.idle and time.monotonic() < deadline:
            time.sleep(0.05)
    worker.stop()
    p = state["partials"]
    print(f"\n\n{len(p)} partial passes, average {sum(p) / len(p):.0f} ms" if p else "\n")
    return 0
