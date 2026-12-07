import os
import time

import pytest

import core.audit_log
import storage.calendar_store
import storage.obsidian_store
import storage.task_store


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    """Point every store at a temp dir so tests never touch data/."""
    monkeypatch.setattr(storage.task_store, "DATA_PATH", tmp_path / "tasks.json")
    monkeypatch.setattr(storage.calendar_store, "DATA_PATH", tmp_path / "calendar.json")
    monkeypatch.setattr(core.audit_log, "LOG_PATH", tmp_path / "audit_log.jsonl")
    vault = tmp_path / "vault"
    monkeypatch.setattr(storage.obsidian_store, "VAULT_PATH", vault)
    monkeypatch.setattr(storage.obsidian_store, "ARCHIVE_PATH", vault / "archive")
    return tmp_path


@pytest.fixture
def local_tz(monkeypatch):
    """Pin the process time zone so 'naive means local' is deterministic."""

    def use(tz: str) -> None:
        monkeypatch.setenv("TZ", tz)
        time.tzset()

    yield use
    monkeypatch.delenv("TZ", raising=False)
    os.environ.pop("TZ", None)
    time.tzset()


@pytest.fixture
def anyio_backend():
    return "asyncio"
