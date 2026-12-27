import subprocess
import sys
from pathlib import Path

import start

ROOT = Path(start.__file__).parent


def test_a_wrong_path_is_explained_before_anything_is_installed(tmp_path):
    done = subprocess.run([sys.executable, str(ROOT / "start.py"), str(tmp_path / "missing.zip")],
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 1 and "There is nothing at" in done.stderr


def test_it_installs_once_and_again_when_the_requirements_change(tmp_path, monkeypatch):
    ran = []

    def fake_run(command, **_):
        ran.append(command)
        start.PYTHON.parent.mkdir(parents=True, exist_ok=True)
        start.PYTHON.touch()
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(start, "HERE", tmp_path)
    monkeypatch.setattr(start, "PYTHON", tmp_path / ".venv/bin/python")
    monkeypatch.setattr(start, "INSTALLED", tmp_path / ".venv/installed")
    monkeypatch.setattr(start.subprocess, "run", fake_run)
    (tmp_path / "pyproject.toml").write_text("one")
    start.install()
    start.install()
    assert len(ran) == 2  # the environment and the packages, once
    (tmp_path / "pyproject.toml").write_text("two")
    start.install()
    assert len(ran) == 4
