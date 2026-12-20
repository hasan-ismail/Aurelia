# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The speech engine's own process: owns the WhisperPipeline and answers requests over a pipe.

Why a separate process: openvino_genai's WhisperPipeline constructor holds Python's GIL for the
whole load (measured: a 0.6 s warm load stalled every other thread for 0.6 s; a first NPU compile
takes 17–54 s). In-process, that freezes the overlay and — worse — the microphone callback, so a
cold hotkey press would lose what the user says during the load (SPEC §10.3). generate() does
release the GIL, but the load can't be fixed from Python. In a child process the load blocks only
the child. As a bonus, an idle unload frees every byte by ending the process, and a crash in the
NPU stack can't take the app down.

Protocol (pickled tuples over a multiprocessing Pipe):
    parent → ("load", model_dir, device, cache_dir, language) | ("generate", audio, prompt, language) | ("quit",)
    child  → ("loaded", info) | ("failed", short, details) | ("result", text, ms) | ("error", details)
"""
from __future__ import annotations

import time
import traceback
from pathlib import Path

import numpy as np

MAX_NEW_TOKENS = 220        # 30 s of fast speech is ~150 tokens; caps runaway repetition loops
PROMPT_CHARS = 200


def whisper_language(code: str | None) -> str | None:
    """'en' -> '<|en|>'; None/'' -> None (auto-detect)."""
    if not code:
        return None
    code = code.strip()
    return code if code.startswith("<|") else f"<|{code.lower()}|>"


def gen_kwargs(multilingual: bool, language: str | None) -> dict:
    kwargs: dict = {"return_timestamps": False, "max_new_tokens": MAX_NEW_TOKENS}
    if multilingual:
        kwargs["task"] = "transcribe"
        lang = whisper_language(language)
        if lang:
            kwargs["language"] = lang
    return kwargs


def _rss_mb() -> float:
    try:
        from . import win32
        return win32.process_rss_bytes() / 2**20
    except Exception:
        return 0.0


def _engine_log():
    """The engine process's own small log (speech-engine.log beside npu-dictate.log)."""
    import logging
    import logging.handlers
    from .config import log_dir
    log = logging.getLogger("npu_dictate.engine_process")
    if not log.handlers:
        try:
            folder = log_dir()
            folder.mkdir(parents=True, exist_ok=True)
            handler = logging.handlers.RotatingFileHandler(folder / "speech-engine.log", maxBytes=500_000,
                                                           backupCount=2, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s"))
            log.addHandler(handler)
        except OSError:
            log.addHandler(logging.NullHandler())
        log.setLevel(logging.INFO)
        log.propagate = False
    return log


def serve(conn) -> None:
    """Child process main loop. Returns (and so exits) on quit or when the parent goes away."""
    import os
    log = _engine_log()
    log.info("speech engine started (pid %d)", os.getpid())
    pipe = None
    multilingual = True
    prompt_ok = False
    while True:
        try:
            msg = conn.recv()
        except (EOFError, OSError):
            return                       # the app has gone: so do we
        kind = msg[0]
        try:
            if kind == "quit":
                log.info("speech engine stopping")
                return
            if kind == "load":
                _, model_dir, device, cache_dir, language = msg
                log.info("loading %s on %s", model_dir, device)
                t0 = time.perf_counter()
                try:
                    import openvino_genai as ov_genai

                    Path(cache_dir).mkdir(parents=True, exist_ok=True)
                    pipe = ov_genai.WhisperPipeline(model_dir, device, CACHE_DIR=cache_dir)
                    multilingual = bool(getattr(pipe.get_generation_config(), "is_multilingual", True))
                    silence = np.zeros(16000, dtype=np.float32)
                    kwargs = gen_kwargs(multilingual, language)
                    pipe.generate(silence, **kwargs)   # warm-up: forces the compile, fills the cache
                    # initial_prompt exists in openvino_genai 2026.5 but crashes on the NPU's static
                    # pipeline ("KV slice out of range"); the pipeline stays usable, so probe once.
                    # TODO: re-check on the NPU with newer openvino_genai releases.
                    prompt_ok, prompt_error = False, None
                    try:
                        pipe.generate(silence, initial_prompt="Hello.", **kwargs)
                        prompt_ok = True
                    except Exception as exc:
                        prompt_error = str(exc).splitlines()[0][:160]
                        pipe.generate(silence, **kwargs)   # healthy after the probe?
                except Exception:
                    pipe = None
                    log.exception("load failed")
                    conn.send(("failed", f"{device} load failed — see log", traceback.format_exc()))
                    continue
                log.info("loaded in %.1f s", time.perf_counter() - t0)
                conn.send(("loaded", {"seconds": time.perf_counter() - t0, "rss_mb": _rss_mb(),
                                      "prompt": prompt_ok, "prompt_error": prompt_error,
                                      "multilingual": multilingual}))
            elif kind == "generate":
                _, audio, prompt, language = msg
                if pipe is None:
                    conn.send(("error", "no model loaded"))
                    continue
                kwargs = gen_kwargs(multilingual, language)
                if prompt_ok and prompt:
                    kwargs["initial_prompt"] = prompt[-PROMPT_CHARS:]
                t0 = time.perf_counter()
                try:
                    result = pipe.generate(audio, **kwargs)
                except Exception:
                    conn.send(("error", traceback.format_exc()))
                    continue
                text = (result.texts[0] if result.texts else "").strip()
                conn.send(("result", text, (time.perf_counter() - t0) * 1000))
        except (BrokenPipeError, EOFError, OSError):
            return
