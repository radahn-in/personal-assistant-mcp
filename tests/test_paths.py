"""PA_DATA_DIR and VOICE_PORT: Claude's own test runs never share data/ or 8420."""

import json
import os
import subprocess
import sys
from pathlib import Path

import voice.test_client

REPO = Path(__file__).resolve().parent.parent


def fresh_python(code: str, **env: str) -> dict:
    """Run `code` in a new interpreter (paths are fixed at import) and read its JSON."""
    full_env = {k: v for k, v in os.environ.items() if k not in ("PA_DATA_DIR", "VOICE_PORT")}
    full_env.update(env)
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=REPO, env=full_env, capture_output=True, text=True, check=True
    )
    return json.loads(out.stdout.strip().splitlines()[-1])


PATHS = """
import json, core.audit_log as a, hud.server as h
import storage.task_store as t, storage.calendar_store as c, storage.obsidian_store as o
print(json.dumps([str(p) for p in (a.LOG_PATH, h.DATA, h.VAULT, t.DATA_PATH,
                                   c.DATA_PATH, o.VAULT_PATH, o.ARCHIVE_PATH)]))
"""


def test_data_defaults_to_repo_data():
    paths = fresh_python(PATHS)
    assert all(Path(p).is_relative_to(REPO / "data") for p in paths), paths


def test_every_store_follows_pa_data_dir(tmp_path):
    paths = fresh_python(PATHS, PA_DATA_DIR=str(tmp_path))
    assert all(Path(p).is_relative_to(tmp_path) for p in paths), paths


def test_server_py_gets_the_data_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("PA_DATA_DIR", str(tmp_path))
    assert voice.test_client.server_params().env == {"PA_DATA_DIR": str(tmp_path)}
    monkeypatch.delenv("PA_DATA_DIR")
    assert not (voice.test_client.server_params().env or {}).get("PA_DATA_DIR")


PORT = """
import json, voice.service as s
print(json.dumps([s.ORIGIN, s.CANONICAL_HOST, s.REDIRECT_HOST, s.UVICORN_KWARGS["port"]]))
"""


def test_voice_port_defaults_to_8420():
    assert fresh_python(PORT) == [
        "http://localhost:8420", "localhost:8420", "127.0.0.1:8420", 8420
    ]


def test_voice_port_moves_every_origin_check():
    assert fresh_python(PORT, VOICE_PORT="8421") == [
        "http://localhost:8421", "localhost:8421", "127.0.0.1:8421", 8421
    ]
