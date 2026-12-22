"""
Shared test setup. Nothing here or in the tests touches your real files, settings or history:

  - every test works in its own temporary folder, with its own config.json, history.db and dups folder;
  - the app's own folder is swapped for a temporary one, so an old dups/manifest.csv is never imported;
  - no browser tab is opened.
"""

import json
import os
import sys
import webbrowser

import pytest

sys.dont_write_bytecode = True

import dedup  # noqa: E402
import dedup_config  # noqa: E402
import dedup_history  # noqa: E402


@pytest.fixture(autouse=True)
def app_folder(tmp_path, monkeypatch):
    """A temporary stand-in for the folder that holds the app and its config.json."""
    folder = tmp_path / "app"
    folder.mkdir()
    monkeypatch.setattr(dedup_config, "DEFAULT_CONFIG_FILE", folder / "config.json")
    monkeypatch.setattr(dedup_history, "__file__", str(folder / "dedup_history.py"))
    monkeypatch.delenv("DEDUP_CONFIG", raising=False)
    monkeypatch.setattr(webbrowser, "open", lambda *a, **k: pytest.fail("a test tried to open a browser"))
    return folder


@pytest.fixture
def dups(app_folder):
    return app_folder / "dups"


@pytest.fixture
def pics(tmp_path):
    """The folder the tests scan."""
    folder = tmp_path / "pics"
    folder.mkdir()
    return folder


@pytest.fixture
def make(pics):
    """make("a/b.jpg", "content", mtime=100) writes a file under pics/ and returns its path."""
    def _make(name, content="same content", mtime=None, base=pics):
        path = base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path
    return _make


@pytest.fixture
def config(app_folder):
    """config(keep="newest") writes config.json."""
    def _config(**values):
        (app_folder / "config.json").write_text(json.dumps(values), encoding="utf-8")
    return _config


@pytest.fixture
def run(capsys):
    """run("--history") runs the command line; returns (exit code, stdout, stderr)."""
    def _run(*args):
        try:
            code = dedup.main([str(a) for a in args])
        except SystemExit as exc:          # argparse
            code = exc.code
        out = capsys.readouterr()
        return code, out.out, out.err
    return _run


@pytest.fixture
def hist():
    """The history the command line and web page write to."""
    return lambda: dedup_history.open_history(dedup_config.load_config())
