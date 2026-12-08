"""Part 4: the CUDA wheels' library folders go on LD_LIBRARY_PATH at launch."""

import importlib.util
import sys
from types import SimpleNamespace

from voice.libpath import ensure_lib_path, env_with_lib_dirs, nvidia_lib_dirs


def test_adds_missing_dirs():
    env = env_with_lib_dirs({"LD_LIBRARY_PATH": "/x"}, ["/a", "/b"])
    assert env == {"LD_LIBRARY_PATH": "/a:/b:/x"}


def test_empty_path():
    env = env_with_lib_dirs({}, ["/a", "/b"])
    assert env == {"LD_LIBRARY_PATH": "/a:/b"}


def test_nothing_missing_is_none():
    env = {"LD_LIBRARY_PATH": "/a:/b:/x"}
    assert env_with_lib_dirs(env, ["/a", "/b"]) is None


def test_no_dirs_is_none():
    assert env_with_lib_dirs({"LD_LIBRARY_PATH": "/x"}, []) is None


def test_nvidia_dirs_empty_when_not_installed(monkeypatch):
    def missing(name):
        raise ModuleNotFoundError(name)

    monkeypatch.setattr(importlib.util, "find_spec", missing)
    assert nvidia_lib_dirs() == []


def test_nvidia_dirs_found_when_installed(tmp_path, monkeypatch):
    for pkg in ("cublas", "cudnn"):
        (tmp_path / "nvidia" / pkg / "lib").mkdir(parents=True)

    def found(name):
        pkg = name.split(".")[-1]
        return SimpleNamespace(
            submodule_search_locations=[str(tmp_path / "nvidia" / pkg)]
        )

    monkeypatch.setattr(importlib.util, "find_spec", found)
    assert nvidia_lib_dirs() == [
        str(tmp_path / "nvidia" / "cublas" / "lib"),
        str(tmp_path / "nvidia" / "cudnn" / "lib"),
    ]


def test_ensure_execs_once(monkeypatch):
    monkeypatch.delenv("LD_LIBRARY_PATH", raising=False)
    calls = []

    def fake_execve(path, argv, env):
        calls.append((path, argv, env))

    ensure_lib_path(["server.py"], dirs=["/a"], execve=fake_execve)
    assert len(calls) == 1
    path, argv, env = calls[0]
    assert path == sys.executable
    assert argv == [sys.executable, "server.py"]
    assert env["LD_LIBRARY_PATH"] == "/a"

    # The re-exec'd process sees the env it was given: no second exec.
    monkeypatch.setenv("LD_LIBRARY_PATH", env["LD_LIBRARY_PATH"])
    ensure_lib_path(["server.py"], dirs=["/a"], execve=fake_execve)
    assert len(calls) == 1
