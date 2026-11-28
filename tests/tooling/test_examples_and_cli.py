"""M16: examples and CLI must keep working from a clean interpreter."""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SRC = str(ROOT / "src")


def _run(*args):
    return subprocess.run([sys.executable, *args], capture_output=True, text=True, timeout=60,
                          env={"PYTHONPATH": SRC, "PATH": "/usr/bin:/bin"}, cwd="/")


def test_cli_smoke_and_version():
    assert _run("-m", "agent_memory", "smoke").returncode == 0
    out = _run("-m", "agent_memory", "version")
    assert out.returncode == 0 and out.stdout.strip()


@pytest.mark.parametrize("name,expect", [
    ("01_message_ledger.py", "ledger integrity: True"),
    ("02_facts_and_history.py", "PostgreSQL"),
    ("03_adaptive_retrieval.py", "abstain=True"),
])
def test_examples_run_offline(name, expect):
    r = _run(str(ROOT / "examples" / name))
    assert r.returncode == 0, r.stderr
    assert expect in r.stdout
