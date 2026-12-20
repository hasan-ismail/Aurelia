# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The ASR worker: one thread that owns every speech-recognition job (SPEC §5.3, §10).

Jobs run strictly in order on one thread: load / unload / final passes queue up, while a partial
pass is accepted only when the worker is idle ("skip the tick, never queue runs up"). Finals that
arrive while the model is still loading wait in the queue — that is what lets a cold hotkey press
keep every word said during the load (§10.3).

The WhisperPipeline itself lives in a child process (asr_host.py), because its constructor holds
Python's GIL for the whole load and would otherwise freeze the overlay and the microphone.

Results are reported through a single callback, invoked on the worker thread; the Qt app turns
them into signals.
"""
from __future__ import annotations

import gc
import logging
import threading
import time
import traceback
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from . import win32
from .config import model_name

log = logging.getLogger(__name__)

MAX_QUEUED_AUDIO_S = 30.0   # cold start: keep at most this much speech waiting for the model


# -- events ----------------------------------------------------------------------------------

@dataclass
class LoadStarted:
    model: str
    device: str
    first_compile: bool
    gen: int = 0           # which load() call this answers; older ones are stale


@dataclass
class Loaded:
    model: str
    device: str
    seconds: float
    rss_mb: float
    prompt_supported: bool
    gen: int = 0


@dataclass
class LoadFailed:
    model: str
    device: str
    message: str        # short, for the overlay/toast
    details: str        # full traceback, for the log
    gen: int = 0


@dataclass
class Unloaded:
    rss_mb: float


@dataclass
class PartialResult:
    session: int
    seg_id: int
    text: str
    avg_prob: float
    audio_s: float
    ms: float


@dataclass
class FinalResult:
    session: int
    seg_id: int
    text: str
    avg_prob: float
    audio_s: float
    ms: float


@dataclass
class FinalDropped:
    """A queued final thrown away to respect MAX_QUEUED_AUDIO_S during a long cold start."""
    session: int
    seg_id: int


AsrEvent = LoadStarted | Loaded | LoadFailed | Unloaded | PartialResult | FinalResult | FinalDropped


@dataclass
class _Job:
    kind: str                       # "load" | "unload" | "final" | "partial"
    session: int = 0
    seg_id: int = 0
    audio: np.ndarray | None = None
    avg_prob: float = 0.0
    prompt: str = ""
    load_args: tuple = ()


def cache_has_blobs(cache_dir: str) -> bool:
    """Any compiled blob in the cache? Only decides which loading message to show (§10.2)."""
    try:
        return any(Path(cache_dir).glob("*.blob"))
    except OSError:
        return False


from .asr_host import MAX_NEW_TOKENS, PROMPT_CHARS, whisper_language  # noqa: E402,F401  (one definition)


class AsrWorker:
    def __init__(self, on_event: Callable[[AsrEvent], None], backend=None) -> None:
        self._on_event = on_event
        self._cv = threading.Condition()
        self._jobs: deque[_Job] = deque()
        self._partial: _Job | None = None
        self._busy = False
        self._running = True
        self._cancelled_sessions: set[int] = set()
        self._gen = 0

        # Owned by the worker thread; the public properties are read-only snapshots.
        self._backend = backend if backend is not None else ProcessBackend()
        self._prompt_supported = False
        self._language: str | None = "en"
        self._ready = False
        self._loading = False
        self._latencies: deque[float] = deque(maxlen=20)

        self._thread = threading.Thread(target=self._run, name="asr-worker", daemon=True)
        self._thread.start()

    # -- state (safe to read from any thread) -------------------------------------------------

    @property
    def ready(self) -> bool:
        return self._ready

    @property
    def loading(self) -> bool:
        return self._loading

    @property
    def avg_latency_ms(self) -> float | None:
        lat = list(self._latencies)
        return sum(lat) / len(lat) if lat else None

    # -- requests (any thread) --------------------------------------------------------------

    def set_language(self, code: str | None) -> None:
        self._language = code or None

    def load(self, model_dir: str, device: str, cache_dir: str) -> int:
        """Queue a (re)load and return its generation number. Replaces any queued load *and*
        any queued unload (an unload queued before a load would throw the new model away)."""
        with self._cv:
            self._gen += 1
            self._jobs = deque(j for j in self._jobs if j.kind not in ("load", "unload"))
            self._jobs.appendleft(_Job("load", load_args=(model_dir, device, cache_dir, self._gen)))
            self._loading = True
            self._cv.notify()
            return self._gen

    def unload(self) -> None:
        with self._cv:
            self._jobs.append(_Job("unload"))
            self._cv.notify()

    def submit_partial(self, session: int, seg_id: int, audio: np.ndarray, avg_prob: float, prompt: str = "") -> bool:
        """Run a partial pass now, or return False to skip this tick (busy, queued work, or no model)."""
        with self._cv:
            if not self._ready or self._busy or self._jobs or self._partial is not None:
                return False
            self._partial = _Job("partial", session, seg_id, audio, avg_prob, prompt)
            self._cv.notify()
            return True

    def submit_final(self, session: int, seg_id: int, audio: np.ndarray, avg_prob: float, prompt: str = "") -> None:
        """Finals are never skipped. While loading, cap the speech waiting at MAX_QUEUED_AUDIO_S."""
        dropped: list[_Job] = []
        with self._cv:
            self._jobs.append(_Job("final", session, seg_id, audio, avg_prob, prompt))
            if not self._ready:
                finals = [j for j in self._jobs if j.kind == "final" and j.session == session]
                total = sum(len(j.audio) for j in finals) / 16000
                while total > MAX_QUEUED_AUDIO_S and len(finals) > 1:
                    oldest = finals.pop(0)
                    self._jobs.remove(oldest)
                    total -= len(oldest.audio) / 16000
                    dropped.append(oldest)
            self._cv.notify()
        for job in dropped:
            log.warning("cold start: dropped %.1f s of queued speech (segment %d) to stay under %.0f s",
                        len(job.audio) / 16000, job.seg_id, MAX_QUEUED_AUDIO_S)
            self._emit(FinalDropped(job.session, job.seg_id))

    def cancel_session(self, session: int) -> None:
        """Forget every queued pass of this session (hotkey pressed again during a cold load)."""
        with self._cv:
            self._jobs = deque(j for j in self._jobs if j.session != session or j.kind in ("load", "unload"))
            if self._partial is not None and self._partial.session == session:
                self._partial = None
            self._cancelled_sessions.add(session)

    def stop(self) -> None:
        with self._cv:
            self._running = False
            self._cv.notify()
        self._thread.join(timeout=3)

    # -- worker thread ------------------------------------------------------------------------

    def _emit(self, event: AsrEvent) -> None:
        try:
            self._on_event(event)
        except Exception:
            log.exception("ASR event handler failed")

    def _next_job(self) -> _Job | None:
        with self._cv:
            while self._running and not self._jobs and self._partial is None:
                self._cv.wait()
            if not self._running:
                return None
            if self._jobs and (self._ready or self._jobs[0].kind in ("load", "unload")):
                job = self._jobs.popleft()
            elif self._partial is not None:
                job, self._partial = self._partial, None
            else:
                # Only finals queued and no model: wait for a load to be requested.
                self._cv.wait(timeout=0.5)
                return _Job("noop")
            self._busy = True
            return job

    def _run(self) -> None:
        while True:
            job = self._next_job()
            if job is None:
                break
            try:
                if job.kind == "load":
                    self._do_load(*job.load_args)
                elif job.kind == "unload":
                    self._do_unload()
                elif job.kind in ("partial", "final"):
                    if job.session in self._cancelled_sessions:
                        continue
                    self._do_generate(job)
            except Exception:
                log.exception("ASR job %s failed", job.kind)
                if job.kind == "final":
                    # Every final must get exactly one answer, or the session waits for it
                    # forever ("Finishing…" that never finishes).
                    self._emit(FinalDropped(job.session, job.seg_id))
            finally:
                with self._cv:
                    self._busy = False
        self._release()

    def _do_load(self, model_dir: str, device: str, cache_dir: str, gen: int = 0) -> None:
        name = model_name(model_dir)
        self._release()
        first = not cache_has_blobs(cache_dir) if device == "NPU" else False
        self._emit(LoadStarted(name, device, first, gen))
        log.info("loading %s on %s (cache %s, first compile: %s)", name, device, cache_dir, first)
        if not (Path(model_dir) / "openvino_encoder_model.xml").is_file():
            self._load_failed(name, device, "Model not found — see log", f"No Whisper model in {model_dir}", gen)
            return
        try:
            info = self._backend.load(model_dir, device, cache_dir, self._language)
        except BackendError as exc:
            self._backend.release()
            self._load_failed(name, device, exc.short, exc.details, gen)
            return
        if not info.get("prompt"):
            log.info("initial_prompt not supported on %s: %s", device, info.get("prompt_error"))
        self._prompt_supported = bool(info.get("prompt"))
        self._latencies.clear()
        self._ready = True
        self._loading = False
        rss = win32.process_rss_bytes() / 2**20
        engine_rss = float(info.get("rss_mb", 0.0))
        log.info("loaded %s on %s in %.1f s; RSS %.0f MB (app) + %.0f MB (speech engine); prompt %s",
                 name, device, info["seconds"], rss, engine_rss, "on" if self._prompt_supported else "off")
        self._emit(Loaded(name, device, info["seconds"], rss + engine_rss, self._prompt_supported, gen))

    def _load_failed(self, name: str, device: str, short: str, details: str, gen: int) -> None:
        self._ready = False
        self._loading = False
        log.error("load failed: %s on %s\n%s", name, device, details)
        self._emit(LoadFailed(name, device, short, details, gen))

    def _release(self) -> None:
        self._ready = False
        self._backend.release()
        gc.collect()

    def _do_unload(self) -> None:
        if not self._backend.alive:
            return
        self._release()
        rss = win32.process_rss_bytes() / 2**20
        log.info("model unloaded (speech engine process ended); RSS %.0f MB", rss)
        self._emit(Unloaded(rss))

    def _do_generate(self, job: _Job) -> None:
        if not self._ready:
            if job.kind == "final":
                raise RuntimeError("no model loaded")   # -> FinalDropped, never a silent loss
            return
        prompt = job.prompt[-PROMPT_CHARS:] if self._prompt_supported and job.prompt else ""
        try:
            text, ms = self._backend.generate(job.audio, prompt, self._language)
        except BackendError as exc:
            # The engine process died (driver crash, killed): the model is gone.
            self._ready = False
            self._backend.release()
            log.error("speech engine stopped: %s", exc.details)
            self._emit(Unloaded(win32.process_rss_bytes() / 2**20))
            raise
        self._latencies.append(ms)
        audio_s = len(job.audio) / 16000
        if job.kind == "partial":
            self._emit(PartialResult(job.session, job.seg_id, text, job.avg_prob, audio_s, ms))
        else:
            self._emit(FinalResult(job.session, job.seg_id, text, job.avg_prob, audio_s, ms))


class BackendError(Exception):
    def __init__(self, short: str, details: str) -> None:
        super().__init__(short)
        self.short = short
        self.details = details


class ProcessBackend:
    """WhisperPipeline in a child process (see asr_host for why). Used only by the ASR thread."""

    def __init__(self) -> None:
        self._proc = None
        self._conn = None

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.is_alive()

    def load(self, model_dir: str, device: str, cache_dir: str, language: str | None) -> dict:
        import multiprocessing as mp
        from . import asr_host

        self.release()
        ctx = mp.get_context("spawn")
        parent, child = ctx.Pipe()
        proc = ctx.Process(target=asr_host.serve, args=(child,), name="aurelia-voice-speech", daemon=True)
        proc.start()
        child.close()
        self._proc, self._conn = proc, parent
        parent.send(("load", model_dir, device, cache_dir, language))
        reply = self._recv()
        if reply[0] == "loaded":
            return reply[1]
        raise BackendError(reply[1], reply[2])

    def generate(self, audio: np.ndarray, prompt: str, language: str | None) -> tuple[str, float]:
        if self._conn is None:
            raise BackendError("The speech engine isn't running", "generate() with no engine process")
        try:
            self._conn.send(("generate", audio, prompt, language))
        except (BrokenPipeError, OSError) as exc:
            raise BackendError("The speech engine stopped unexpectedly — see log", repr(exc)) from exc
        reply = self._recv()
        if reply[0] == "result":
            return reply[1], reply[2]
        raise RuntimeError(f"generate failed in the speech engine:\n{reply[1]}")

    def _recv(self):
        try:
            return self._conn.recv()
        except (EOFError, OSError) as exc:
            code = self._proc.exitcode if self._proc is not None else None
            raise BackendError("The speech engine stopped unexpectedly — see log",
                               f"engine process ended (exit code {code}): {exc!r}") from exc

    def release(self) -> None:
        proc, conn = self._proc, self._conn
        self._proc = self._conn = None
        if proc is None:
            return
        try:
            conn.send(("quit",))
        except (BrokenPipeError, OSError):
            pass
        proc.join(2.0)
        if proc.is_alive():
            proc.terminate()
            proc.join(2.0)
        try:
            conn.close()
        except OSError:
            pass
