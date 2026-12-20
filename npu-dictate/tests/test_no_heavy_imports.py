# Copyright (c) 2026 Hasan Ismail and Aurelia contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The app must never import export-only libraries (SPEC §10.6): PyTorch alone can add 1–2 GB of RAM.

Runs in a fresh subprocess, because pytest itself (or another test) may already have imported
things into this interpreter.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
HEAVY = ("torch", "transformers", "optimum", "nncf")


def _modules_after(import_stmt: str, tmp_path: Path) -> list[str]:
    code = f"import sys, json\n{import_stmt}\nprint(json.dumps(sorted(sys.modules)))"
    env = dict(os.environ, NPU_DICTATE_HOME=str(tmp_path))
    out = subprocess.run([sys.executable, "-c", code], cwd=PROJECT, env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_app_does_not_import_export_libraries(tmp_path):
    modules = _modules_after("import npu_dictate.app", tmp_path)
    heavy = sorted(m for m in modules if m.split(".")[0] in HEAVY)
    assert heavy == [], f"heavy modules imported by npu_dictate.app: {heavy}"


def test_every_module_is_light(tmp_path):
    names = [p.stem for p in (PROJECT / "npu_dictate").glob("*.py") if p.stem != "__main__"]
    stmt = "\n".join(f"import npu_dictate.{n}" for n in names)
    modules = _modules_after(stmt, tmp_path)
    assert not [m for m in modules if m.split(".")[0] in HEAVY]


def test_openvino_waits_for_the_first_model_load(tmp_path):
    """Lean startup: OpenVINO is imported by the ASR worker when it loads a model, not at import."""
    modules = _modules_after("import npu_dictate.app", tmp_path)
    assert "openvino_genai" not in modules
