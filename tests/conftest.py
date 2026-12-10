import os
import stat
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))


@pytest.fixture
def fake_tools(tmp_path, monkeypatch):
    """Put stand-in command-line tools first on PATH.

    Call the returned function with a tool name and the body of a shell script.
    Every call to a fake tool appends its arguments to calls.log.
    """
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    def make(name: str, body: str) -> None:
        script = bin_dir / name
        # printf, not echo: sh's echo would turn the "\t" in bwa's -R argument into a tab.
        script.write_text(f'#!/bin/sh\nprintf "%s %s\\n" "{name}" "$*" >> "{log}"\n{body}\n')
        script.chmod(script.stat().st_mode | stat.S_IXUSR)

    make.log = log
    return make


@pytest.fixture
def argv(monkeypatch):
    """Set the command-line arguments that init() parses."""

    def set_argv(*args: str) -> None:
        monkeypatch.setattr(sys, "argv", ["entry_script.py", *args])

    return set_argv
