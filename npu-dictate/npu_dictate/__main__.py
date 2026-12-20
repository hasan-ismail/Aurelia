# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Entry point: `python -m npu_dictate [--console | --managed] [--config PATH] [--debug]`.

    (no flag)   the tray app on its own
    --managed   started by Aurelia: talks JSON lines on stdin/stdout (SPEC §11.3)
    --console   the streaming core from the live microphone, printing text instead of typing
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import sys
from pathlib import Path

from . import DISPLAY_NAME, __version__
from .config import Config, log_dir


def setup_logging(debug: bool, to_stderr: bool) -> None:
    folder = log_dir()
    folder.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(threadName)-12s %(name)s: %(message)s")
    file_handler = logging.handlers.RotatingFileHandler(folder / "npu-dictate.log", maxBytes=1_000_000,
                                                        backupCount=5, encoding="utf-8")
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)
    if to_stderr and sys.stderr is not None:
        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(fmt)
        console.setLevel(logging.WARNING)
        root.addHandler(console)

    def excepthook(exc_type, exc, tb):  # uncaught errors go to the log, not into the void (pythonw)
        logging.getLogger("npu_dictate").critical("uncaught exception", exc_info=(exc_type, exc, tb))

    sys.excepthook = excepthook


def main(argv: list[str] | None = None) -> int:
    import multiprocessing
    multiprocessing.freeze_support()   # the speech engine runs in a child process (asr_host)
    ap = argparse.ArgumentParser(prog="npu_dictate", description=f"{DISPLAY_NAME}: live dictation on the Intel NPU")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--console", action="store_true", help="transcribe the live mic in this console, without typing")
    mode.add_argument("--managed", action="store_true", help="run under Aurelia (JSON lines on stdin/stdout)")
    ap.add_argument("--config", type=Path, help="use this config.json instead of %%APPDATA%%\\npu-dictate\\config.json")
    ap.add_argument("--debug", action="store_true", help="debug-level logging")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = ap.parse_args(argv)

    setup_logging(args.debug, to_stderr=not args.managed)
    log = logging.getLogger("npu_dictate")
    log.info("%s %s starting (%s)", DISPLAY_NAME, __version__,
             "managed by Aurelia" if args.managed else "console" if args.console else "standalone")
    cfg = Config(args.config)

    if args.console:
        from .console import run_console
        return run_console(cfg)
    from .app import run_app
    return run_app(cfg, managed=args.managed)


if __name__ == "__main__":
    sys.exit(main())
