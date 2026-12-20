# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Managed mode: UTF-8 JSON lines with Aurelia over stdin/stdout (SPEC §11.3).

Aurelia owns the process. When it goes away — even by crashing — our stdin reaches end-of-file
and we quit, so the sidecar never outlives it. Nothing else may print to stdout in this mode:
logging goes to the log file.
"""
from __future__ import annotations

import ctypes
import io
import json
import logging
import msvcrt
import os
import sys
import threading
from typing import Any, BinaryIO

from PySide6.QtCore import QObject, Signal

log = logging.getLogger(__name__)

_STD_INPUT_HANDLE = -10
_STD_OUTPUT_HANDLE = -11


def _std_stream(which: int, mode: str) -> BinaryIO | None:
    """sys.stdin/stdout can be None under pythonw; fall back to the raw inherited handles."""
    stream = sys.stdin if which == _STD_INPUT_HANDLE else sys.stdout
    if stream is not None and hasattr(stream, "buffer"):
        return stream.buffer
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetStdHandle.restype = ctypes.c_void_p
    handle = kernel32.GetStdHandle(which)
    if not handle or handle == ctypes.c_void_p(-1).value:
        return None
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY if "r" in mode else os.O_WRONLY)
        return os.fdopen(fd, mode)
    except OSError:
        return None


class IpcChannel(QObject):
    command = Signal(dict)
    disconnected = Signal()

    def __init__(self) -> None:
        super().__init__()
        stdin = _std_stream(_STD_INPUT_HANDLE, "rb")
        out = _std_stream(_STD_OUTPUT_HANDLE, "wb")
        self._lock = threading.Lock()
        if stdin is None or out is None:
            raise RuntimeError("--managed needs stdin and stdout pipes (it is started by Aurelia)")
        # Keep a private, non-inheritable copy of Aurelia's stdin pipe for the reader thread, and
        # point standard input itself at NUL. The reader is always blocked in a synchronous read on
        # that pipe, and a new process that can see it (the speech engine) stalls during startup
        # until that read completes — measured: 12.6 s, i.e. until Aurelia happened to send a line.
        try:
            private = os.dup(stdin.fileno())
            null = os.open(os.devnull, os.O_RDONLY)
            os.dup2(null, stdin.fileno())
            os.close(null)
            self._in = os.fdopen(private, "rb")
        except OSError:
            log.exception("couldn't separate the protocol pipe from stdin; using it directly")
            self._in = stdin
        # Stdout is the protocol channel. Native libraries (OpenVINO, PortAudio, …) may print to
        # it, which would corrupt the JSON lines, so keep a private copy of the pipe for us and
        # point standard output itself at NUL.
        try:
            out.flush()
            private = os.dup(out.fileno())
            null = os.open(os.devnull, os.O_WRONLY)
            os.dup2(null, out.fileno())
            os.close(null)
            self._out = os.fdopen(private, "wb")
        except OSError:
            log.exception("couldn't separate the protocol pipe from stdout; using it directly")
            self._out = out
        self._reader = threading.Thread(target=self._read_loop, name="ipc-reader", daemon=True)

    def start(self) -> None:
        self._reader.start()

    def send(self, obj: dict[str, Any]) -> None:
        """Thread-safe; a broken pipe means Aurelia is gone, which the reader also notices."""
        line = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        with self._lock:
            try:
                self._out.write(line)
                self._out.flush()
            except (OSError, ValueError):
                log.warning("Aurelia's pipe is closed; dropping %s", obj.get("event"))

    def _read_loop(self) -> None:
        try:
            for raw in self._in:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    msg = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    log.warning("ignoring malformed line from Aurelia: %r", raw[:200])
                    continue
                if isinstance(msg, dict) and isinstance(msg.get("cmd"), str):
                    self.command.emit(msg)
                else:
                    log.warning("ignoring message without cmd: %r", msg)
        except (OSError, ValueError):
            log.exception("reading from Aurelia failed")
        log.info("stdin closed: Aurelia has gone, quitting")
        self.disconnected.emit()
