"""Part 4: the CUDA wheels' library folders go on LD_LIBRARY_PATH at launch."""

import sys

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


def test_nvidia_dirs_empty_when_not_installed():
    # The CUDA wheels are not installed in this environment.
    assert nvidia_lib_dirs() == []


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
