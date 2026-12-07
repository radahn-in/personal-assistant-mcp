"""The server must import on macOS/Windows, not just Linux."""

import importlib
import os

import storage.calendar_store


def test_calendar_store_imports_without_linux_only_os_functions(monkeypatch):
    # os.eventfd_write exists only on Linux; part 1 imported it by accident.
    monkeypatch.delattr(os, "eventfd_write", raising=False)
    importlib.reload(storage.calendar_store)


def test_whole_server_imports(monkeypatch):
    monkeypatch.delattr(os, "eventfd_write", raising=False)
    import server

    importlib.reload(server)
