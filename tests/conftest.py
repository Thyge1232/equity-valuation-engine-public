from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def engine_cmd() -> list[str]:
    """Kanonisk kommando til valuation-motorens pakke-CLI."""
    return [sys.executable, "-m", "engine.cli"]


def audit_cmd() -> list[str]:
    """Kanonisk kommando til kildeauditten."""
    return [sys.executable, "-m", "audit.source_audit"]


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env)


@pytest.fixture(scope="session", autouse=True)
def _block_network():
    """Ingen tests må åbne netværksforbindelser."""
    original_connect = socket.socket.connect
    original_create = socket.create_connection

    def _forbudt(*args, **kwargs):
        raise RuntimeError("Netværkskald er forbudt i tests")

    socket.socket.connect = _forbudt
    socket.create_connection = _forbudt
    try:
        yield
    finally:
        socket.socket.connect = original_connect
        socket.create_connection = original_create


@pytest.fixture
def run_engine(tmp_path):
    def _run_engine(model_path: Path) -> tuple[int, dict]:
        out = tmp_path / "engine_out.json"
        r = _run(engine_cmd() + ["--model", str(model_path), "--json", str(out), "--ingen-historik"])
        assert out.exists(), f"ingen JSON fra engine: {r.stderr}\n{r.stdout[:500]}"
        return r.returncode, json.loads(out.read_text(encoding="utf-8"))

    return _run_engine


@pytest.fixture
def copy_example(tmp_path):
    import shutil

    def _copy(example: str) -> Path:
        dst = tmp_path / example.upper()
        shutil.copytree(ROOT / "examples" / example.upper(), dst)
        models = list(dst.glob("model_*.json"))
        assert len(models) == 1
        return models[0]

    return _copy


@pytest.fixture(scope="session")
def decision_fn():
    """Returnerer motorens købs-/salgsbeslutningsfunktion."""
    from engine.gates import motorens_koebsbeslutning

    return motorens_koebsbeslutning
