# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Audio in, ASR jobs out: capture → 16 kHz → Silero VAD → segmenter → partial/final passes.

One engine thread per dictation session does everything between the audio source and the ASR
worker (SPEC §4: "VAD and segmenter thread"). The PortAudio callback only copies blocks into a
queue. Events go out through one callback, called on the engine thread.
"""
from __future__ import annotations

import logging
import math
import queue
import threading
import time
import wave
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Protocol

import numpy as np

from .asr import AsrWorker
from .vad import DEFAULT_MODEL, FRAME, SAMPLE_RATE, Segmenter, SegmenterSettings, SegmentDiscarded, SegmentFinalized, SegmentStarted, SileroVad

log = logging.getLogger(__name__)

BLOCK_MS = 32


class AudioError(Exception):
    """The microphone could not be opened; the message is shown to the user."""


# -- audio sources ------------------------------------------------------------------------

class AudioSource(Protocol):
    name: str
    sample_rate: int
    finished: bool

    def start(self) -> None: ...
    def read(self, timeout: float) -> np.ndarray | None: ...
    def stop(self) -> None: ...


# PortAudio takes its list of devices (and the default device) once, when it starts. To see a
# headset plugged in later, it has to be restarted — which is only safe while no stream is open.
_pa_lock = threading.Lock()
_open_streams = 0


def _refresh_portaudio_locked() -> None:
    import sounddevice as sd
    if _open_streams == 0:
        try:
            sd._terminate()
            sd._initialize()
        except Exception:
            log.exception("restarting PortAudio failed")


def _wasapi_index() -> int | None:
    import sounddevice as sd
    for i, api in enumerate(sd.query_hostapis()):
        if "WASAPI" in api["name"]:
            return i
    return None


def list_input_devices() -> list[str]:
    """Microphone names (WASAPI gives full, unique names; MME truncates them to 31 characters)."""
    try:
        import sounddevice as sd
        with _pa_lock:
            _refresh_portaudio_locked()
            api = _wasapi_index()
            names = []
            for dev in sd.query_devices():
                if dev["max_input_channels"] > 0 and (api is None or dev["hostapi"] == api) and dev["name"] not in names:
                    names.append(dev["name"])
        return names
    except Exception:
        log.exception("listing microphones failed")
        return []


class MicSource:
    """The configured microphone through WASAPI, at its native rate (resampled by the engine)."""

    def __init__(self, device_name: str | None) -> None:
        self.device_name = device_name
        self.name = device_name or "System default"
        self.sample_rate = SAMPLE_RATE
        self.finished = False
        self._q: queue.Queue[np.ndarray] = queue.Queue(maxsize=400)
        self._stream = None
        self._counted = False
        self._last_block = 0.0
        self.overflows = 0

    def _pick_device(self) -> int:
        import sounddevice as sd
        api = _wasapi_index()
        if self.device_name:
            for i, dev in enumerate(sd.query_devices()):
                if dev["max_input_channels"] > 0 and dev["name"] == self.device_name and (api is None or dev["hostapi"] == api):
                    return i
            log.warning("microphone %r not found; using the system default", self.device_name)
        if api is not None:
            default = sd.query_hostapis(api)["default_input_device"]
            if default >= 0:
                return default
        default = sd.default.device[0]
        if default is None or default < 0:
            raise AudioError("No microphone found")
        return default

    def start(self) -> None:
        global _open_streams
        import sounddevice as sd
        with _pa_lock:
            _refresh_portaudio_locked()   # pick up devices plugged in since the last session
            self._start_locked(sd)
            _open_streams += 1
            self._counted = True
        self._last_block = time.monotonic()

    def _start_locked(self, sd) -> None:
        try:
            index = self._pick_device()
            info = sd.query_devices(index)
            self.name = info["name"]
            channels = 1
            rate = SAMPLE_RATE
            try:
                sd.check_input_settings(device=index, channels=1, samplerate=SAMPLE_RATE, dtype="float32")
            except Exception:
                rate = int(info["default_samplerate"])
                try:
                    sd.check_input_settings(device=index, channels=1, samplerate=rate, dtype="float32")
                except Exception:
                    channels = max(1, min(2, int(info["max_input_channels"])))
            self.sample_rate = rate
            self._channels = channels
            self._stream = sd.InputStream(
                device=index, channels=channels, samplerate=rate, dtype="float32",
                blocksize=int(rate * BLOCK_MS / 1000), callback=self._callback,
            )
            self._stream.start()
            log.info("microphone %r open at %d Hz, %d channel(s)", self.name, rate, channels)
        except AudioError:
            raise
        except Exception as exc:
            raise AudioError(f"Microphone unavailable: {exc}") from exc

    def _callback(self, indata, frames, time_info, status) -> None:  # PortAudio thread: copy and go
        block = indata[:, 0].copy() if self._channels == 1 else indata.mean(axis=1).astype(np.float32)
        try:
            self._q.put_nowait(block)
        except queue.Full:
            self.overflows += 1

    def read(self, timeout: float) -> np.ndarray | None:
        try:
            block = self._q.get(timeout=timeout)
            self._last_block = time.monotonic()
            return block
        except queue.Empty:
            # An unplugged microphone doesn't raise: the callback just stops coming. Blocks
            # arrive every 32 ms, so two silent seconds mean the device is gone.
            if self._stream is not None and (not self._stream.active or time.monotonic() - self._last_block > 2.0):
                raise AudioError("The microphone stopped — was it unplugged?")
            return None

    def stop(self) -> None:
        global _open_streams
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                log.exception("closing the microphone failed")
            self._stream = None
        if self._counted:
            with _pa_lock:
                _open_streams -= 1
            self._counted = False


class WavSource:
    """A WAV file streamed in 32 ms blocks, in real time by default (tools/simulate.py, tests).

    Ends with a little silence so the last utterance is finalized by the pause rule, like speech.
    """

    def __init__(self, path: str | Path, realtime: bool = True, speed: float = 1.0, tail_silence_s: float = 1.5) -> None:
        self.path = Path(path)
        self.name = self.path.name
        self.realtime = realtime
        self.speed = speed
        self.finished = False
        with wave.open(str(self.path)) as w:
            self.sample_rate = w.getframerate()
            channels, width = w.getnchannels(), w.getsampwidth()
            raw = w.readframes(w.getnframes())
        if width == 2:
            audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        elif width == 4:
            audio = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
        else:
            raise ValueError(f"unsupported sample width {width}")
        if channels > 1:
            audio = audio.reshape(-1, channels).mean(axis=1)
        self.audio = np.concatenate([audio, np.zeros(int(self.sample_rate * tail_silence_s), np.float32)])
        self._block = int(self.sample_rate * BLOCK_MS / 1000)
        self._pos = 0
        self._t0 = 0.0
        self.position_s = 0.0   # audio time of the last block handed out

    def start(self) -> None:
        self._t0 = time.perf_counter()

    def read(self, timeout: float) -> np.ndarray | None:
        if self._pos >= len(self.audio):
            self.finished = True
            return None
        if self.realtime:
            due = self._t0 + (self._pos / self.sample_rate) / self.speed
            delay = due - time.perf_counter()
            if delay > 0:
                time.sleep(min(delay, timeout))
                if time.perf_counter() < due:
                    return None
        block = self.audio[self._pos:self._pos + self._block]
        self._pos += self._block
        self.position_s = self._pos / self.sample_rate
        return block

    def stop(self) -> None:
        self.finished = True


# -- engine events --------------------------------------------------------------------------

@dataclass
class SourceOpened:
    session: int
    name: str


@dataclass
class SourceFailed:
    session: int
    message: str


@dataclass
class Level:
    session: int
    level: float            # 0..1


@dataclass
class SegStarted:
    session: int
    seg_id: int


@dataclass
class SegFinalized:
    session: int
    seg_id: int
    audio_s: float
    speech_ms: int
    avg_prob: float


@dataclass
class SegDiscarded:
    session: int
    seg_id: int


@dataclass
class EngineStopped:
    session: int
    discarded: bool


EngineEvent = SourceOpened | SourceFailed | Level | SegStarted | SegFinalized | SegDiscarded | EngineStopped


@dataclass
class EngineSettings:
    silence_ms: int = 700
    partial_interval_ms: int = 400
    save_audio_dir: Path | None = None   # debug_save_audio


def level_from_rms(rms: float) -> float:
    """-60 dBFS → 0, -10 dBFS → 1, so normal speech sits around the middle of the meter."""
    db = 20 * math.log10(rms + 1e-9)
    return min(1.0, max(0.0, (db + 60) / 50))


class DictationEngine:
    def __init__(self, asr: AsrWorker, on_event: Callable[[EngineEvent], None],
                 prompt: Callable[[], str] = lambda: "", vad_model: Path = DEFAULT_MODEL) -> None:
        self._asr = asr
        self._on_event = on_event
        self._prompt = prompt
        self._vad_model = vad_model
        self._vad: SileroVad | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._discard = False
        self.session = 0

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def preload(self) -> None:
        """Create the VAD session ahead of time (it takes ~50 ms), off the hotkey's critical path."""
        if self._vad is None:
            self._vad = SileroVad(self._vad_model)

    def start(self, session: int, source: AudioSource, settings: EngineSettings) -> None:
        if self.running:
            raise RuntimeError("engine already running")
        self.session = session
        self._stop.clear()
        self._discard = False
        self._thread = threading.Thread(target=self._run, args=(session, source, settings), name="engine", daemon=True)
        self._thread.start()

    def stop(self, discard: bool = False) -> None:
        """Ask the session to end. Without discard, the open utterance is flushed to a final pass."""
        self._discard = discard
        self._stop.set()

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _emit(self, event: EngineEvent) -> None:
        try:
            self._on_event(event)
        except Exception:
            log.exception("engine event handler failed")

    def _run(self, session: int, source: AudioSource, settings: EngineSettings) -> None:
        try:
            self.preload()
            self._vad.reset()
            source.start()
        except Exception as exc:
            message = str(exc) if isinstance(exc, AudioError) else f"Microphone unavailable: {exc}"
            log.error("audio source failed: %s", exc)
            self._emit(SourceFailed(session, message))
            self._emit(EngineStopped(session, True))
            return
        self._emit(SourceOpened(session, source.name))

        segmenter = Segmenter(SegmenterSettings(silence_ms=settings.silence_ms))
        tick_samples = max(FRAME, int(SAMPLE_RATE * settings.partial_interval_ms / 1000))
        since_tick = 0
        level_every = 1.0 / 30
        last_level = 0.0
        peak_rms = 0.0
        buf = np.zeros(0, dtype=np.float32)
        resampler = None

        def handle(events) -> None:
            nonlocal since_tick
            for ev in events:
                if isinstance(ev, SegmentStarted):
                    since_tick = 0
                    self._emit(SegStarted(session, ev.id))
                elif isinstance(ev, SegmentFinalized):
                    seg = ev.segment
                    self._asr.submit_final(session, seg.id, seg.audio, seg.avg_prob, self._prompt())
                    self._emit(SegFinalized(session, seg.id, len(seg.audio) / SAMPLE_RATE, seg.speech_ms, seg.avg_prob))
                    if settings.save_audio_dir is not None:
                        _save_wav(settings.save_audio_dir, seg.id, seg.audio)
                elif isinstance(ev, SegmentDiscarded):
                    self._emit(SegDiscarded(session, ev.id))

        failed: str | None = None
        try:
            if source.sample_rate != SAMPLE_RATE:
                import soxr
                resampler = soxr.ResampleStream(source.sample_rate, SAMPLE_RATE, 1, dtype="float32", quality="HQ")
            while not self._stop.is_set():
                chunk = source.read(0.1)
                if chunk is None:
                    if source.finished:
                        break
                    continue
                if resampler is not None:
                    chunk = resampler.resample_chunk(chunk)
                buf = np.concatenate([buf, chunk.astype(np.float32, copy=False)])
                while len(buf) >= FRAME:
                    frame, buf = buf[:FRAME], buf[FRAME:]
                    rms = float(np.sqrt(np.mean(frame * frame)))
                    peak_rms = max(peak_rms, rms)
                    now = time.perf_counter()
                    if now - last_level >= level_every:
                        self._emit(Level(session, level_from_rms(peak_rms)))
                        last_level, peak_rms = now, 0.0
                    prob = self._vad(frame)
                    handle(segmenter.push(frame, prob))
                    if segmenter.open_id is not None:
                        since_tick += FRAME
                        if since_tick >= tick_samples:
                            since_tick = 0  # a busy worker skips this tick; never queue runs up
                            self._asr.submit_partial(session, segmenter.open_id, segmenter.open_audio(),
                                                     segmenter.open_avg_prob(), self._prompt())
            if self._discard:
                segmenter.reset()
            else:
                handle(segmenter.flush())
        except AudioError as exc:
            failed = str(exc)
            log.error("audio source failed mid-session: %s", exc)
            try:
                handle(segmenter.flush())   # keep what was said before the mic went away
            except Exception:
                log.exception("flushing after a mic failure failed")
        except Exception:
            failed = "Dictation stopped because of an error — see log"
            log.exception("engine failed")
        finally:
            source.stop()
            self._emit(Level(session, 0.0))
            if failed:
                self._emit(SourceFailed(session, failed))
            self._emit(EngineStopped(session, self._discard))


def _save_wav(folder: Path, seg_id: int, audio: np.ndarray) -> None:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{datetime.now():%Y%m%d-%H%M%S}-seg{seg_id}.wav"
        pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SAMPLE_RATE)
            w.writeframes(pcm.tobytes())
    except OSError:
        log.exception("saving debug audio failed")
