"""Part 4: the local voice service and its one-origin guard.

Free: the session runs on fakes; nothing starts Claude Code or loads Whisper.
"""

import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager

import anyio
import pytest
from starlette.testclient import TestClient

import hud.server
import voice.test_client
from tests.helpers import FakeAssistant, FakeOpener, FakeTranscriber, tone_wav
from voice import service
from voice.passthrough import SERVER_NAME
from voice.stt import Transcript
from voice.turns import STOPPED, VoiceSession

GOOD = {"origin": "http://localhost:8420"}
DUMMY = {"type": "sdk", "name": SERVER_NAME, "instance": object()}
GUARD_S = 5  # a bug fails a test in seconds, never hangs it


@pytest.fixture(autouse=True)
def hud_data(isolated_data, monkeypatch):
    """Point the HUD's readers at the per-test temp dir, not data/."""
    monkeypatch.setattr(hud.server, "DATA", isolated_data)
    monkeypatch.setattr(hud.server, "VAULT", isolated_data / "vault")


@contextmanager
def serving(open_fake: FakeOpener | None = None, worker=None):
    """A running app; yields (client, session, open_fake)."""
    open_fake = open_fake or FakeOpener()
    session = VoiceSession(FakeTranscriber())
    if worker is None:

        async def worker():
            await session.run(open_fake)

    app = service.create_app(session, worker)
    with TestClient(app, base_url="http://localhost:8420") as client:
        yield client, session, open_fake


def wait_for(predicate) -> None:
    deadline = time.monotonic() + GUARD_S
    while not predicate():
        assert time.monotonic() < deadline, "timed out waiting"
        time.sleep(0.005)


@contextmanager
def blocked_turn(client: TestClient, open_fake: FakeOpener):
    """A text turn held inside the fake assistant; yields its future."""
    release = client.portal.call(anyio.Event)
    open_fake.assistant.block = release
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(
            client.post, "/api/voice/turn", json={"text": "first"}, headers=GOOD
        )
        try:
            wait_for(lambda: open_fake.assistant.asked == ["first"])
            yield first
        finally:
            client.portal.call(release.set)
            first.result(timeout=GUARD_S)


# --- the guard ----------------------------------------------------------------


def test_host_is_loopback():
    assert service.HOST == "127.0.0.1"
    assert service.PORT == 8420
    assert service.ORIGIN == "http://localhost:8420"


@pytest.mark.parametrize("path", ["/", "/api/state", "/api/voice/status", "/nope"])
@pytest.mark.parametrize("host", ["evil.example:8420", "localhost", "localhost:8421"])
def test_foreign_host_403(path, host):
    with serving() as (client, _, _):
        response = client.get(path, headers={"host": host})
    assert response.status_code == 403


def test_ip_get_redirects():
    with serving() as (client, _, _):
        response = client.get(
            "http://127.0.0.1:8420/api/state?x=1", follow_redirects=False
        )
    assert response.status_code == 308
    assert response.headers["location"] == "http://localhost:8420/api/state?x=1"


def test_ip_get_redirect_without_query():
    with serving() as (client, _, _):
        response = client.get("http://127.0.0.1:8420/", follow_redirects=False)
    assert response.status_code == 308
    assert response.headers["location"] == "http://localhost:8420/"


@pytest.mark.parametrize(
    "target",
    [b"@evil.example/", b"//evil.example/", b"http://evil.example/", b"evil.example"],
)
def test_ip_get_with_odd_target_never_redirects(target):
    """A request target that isn't a plain path can't steer the Location."""
    sent = []

    async def app(scope, receive, send):  # pragma: no cover - must not be reached
        raise AssertionError("the guard let it through")

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "method": "GET",
        "path": target.decode(),
        "raw_path": target,
        "query_string": b"",
        "headers": [(b"host", b"127.0.0.1:8420")],
    }
    anyio.run(service.OriginGuard(app), scope, receive, send)
    start = sent[0]
    assert start["status"] == 403
    assert not any(name == b"location" for name, _ in start["headers"])


@pytest.mark.parametrize("path", ["/api/voice/turn", "/api/voice/reset"])
def test_ip_post_403(path):
    with serving() as (client, _, open_fake):
        response = client.post(
            f"http://127.0.0.1:8420{path}", json={"text": "hi"}, headers=GOOD
        )
    assert response.status_code == 403
    assert open_fake.assistant.asked == []


@pytest.mark.parametrize(
    "origin", [None, "http://evil.example", "http://127.0.0.1:8420", "null"]
)
def test_bad_origin_403_and_no_turn(origin):
    headers = {} if origin is None else {"origin": origin}
    with serving() as (client, session, open_fake):
        turn = client.post("/api/voice/turn", json={"text": "hi"}, headers=headers)
        reset = client.post("/api/voice/reset", headers=headers)
        history = session.status()["history"]
    assert turn.status_code == 403
    assert reset.status_code == 403
    assert open_fake.assistant.asked == []
    assert open_fake.opens == 1  # no reset reopened the conversation
    assert history == []


def test_bad_origin_403_on_unknown_path():
    with serving() as (client, _, _):
        response = client.post("/nope", headers={"origin": "http://evil.example"})
    assert response.status_code == 403


# --- turns --------------------------------------------------------------------


def test_good_origin_text_turn():
    with serving(FakeOpener(FakeAssistant(reply="Two tasks."))) as (client, _, fake):
        response = client.post("/api/voice/turn", json={"text": "hi"}, headers=GOOD)
    assert response.status_code == 200
    body = response.json()
    assert body["outcome"] == "reply"
    assert (body["heard"], body["reply"]) == ("hi", "Two tasks.")
    assert fake.assistant.asked == ["hi"]


def test_get_on_command_path_not_allowed():
    with serving() as (client, _, open_fake):
        turn = client.get("/api/voice/turn")
        reset = client.get("/api/voice/reset")
    assert turn.status_code == 405
    assert reset.status_code == 405
    assert open_fake.assistant.asked == []


def test_turn_bad_audio_is_dropped():
    with serving() as (client, _, open_fake):
        response = client.post(
            "/api/voice/turn",
            content=b"junk",
            headers={**GOOD, "content-type": "audio/wav"},
        )
    assert response.status_code == 200
    body = response.json()
    assert (body["outcome"], body["reason"]) == ("dropped", "unreadable audio")
    assert open_fake.assistant.asked == []


@pytest.mark.parametrize("content_type", ["text/plain", "audio/webm", None])
def test_wrong_content_type_415(content_type):
    headers = dict(GOOD)
    if content_type is not None:
        headers["content-type"] = content_type
    with serving() as (client, _, open_fake):
        response = client.post("/api/voice/turn", content=b"hi", headers=headers)
    assert response.status_code == 415
    assert open_fake.assistant.asked == []


@pytest.mark.parametrize("body", [b"not json", b'{"text": 5}', b"[]", b"{}"])
def test_bad_json_400(body):
    with serving() as (client, _, open_fake):
        response = client.post(
            "/api/voice/turn",
            content=body,
            headers={**GOOD, "content-type": "application/json"},
        )
    assert response.status_code == 400
    assert open_fake.assistant.asked == []


def test_busy_is_409():
    with serving() as (client, _, open_fake):
        with blocked_turn(client, open_fake) as first:
            second = client.post(
                "/api/voice/turn", json={"text": "second"}, headers=GOOD
            )
        assert first.result(timeout=GUARD_S).json()["outcome"] == "reply"
    assert second.status_code == 409
    assert second.json()["outcome"] == "busy"
    assert open_fake.assistant.asked == ["first"]


def test_reset_409_during_turn_and_ok_after():
    with serving() as (client, _, open_fake):
        with blocked_turn(client, open_fake):
            during = client.post("/api/voice/reset", headers=GOOD)
        after = client.post("/api/voice/reset", headers=GOOD)
    assert (during.status_code, during.json()) == (409, {"ok": False})
    assert (after.status_code, after.json()) == (200, {"ok": True})
    assert open_fake.opens == 2


# --- a worker that stops ------------------------------------------------------


async def failing_before_run():
    raise RuntimeError("server.py would not start")


@pytest.mark.parametrize("how", ["before run", "inside run"])
def test_stopped_worker_keeps_http_up(how, caplog):
    open_fake = FakeOpener(fail=RuntimeError("Claude Code would not start"))
    worker = failing_before_run if how == "before run" else None
    with serving(open_fake, worker) as (client, _, _):
        wait_for(lambda: "voice worker stopped" in caplog.text)
        turn = client.post("/api/voice/turn", json={"text": "hi"}, headers=GOOD)
        status = client.get("/api/voice/status")
    assert turn.status_code == 200
    assert (turn.json()["outcome"], turn.json()["reason"]) == ("error", STOPPED)
    assert status.status_code == 200
    assert "would not start" in caplog.text
    assert "Traceback" in caplog.text


def test_hanging_upstream_start_becomes_stopped(monkeypatch, caplog):
    @asynccontextmanager
    async def hanging_upstream(*args, **kwargs):
        await anyio.sleep_forever()
        yield  # pragma: no cover

    monkeypatch.setattr(service, "open_upstream", hanging_upstream)
    monkeypatch.setattr(service, "UPSTREAM_START_TIMEOUT_S", 0.1)
    monkeypatch.setattr(service, "TerminalConfirmer", lambda: None)
    session = VoiceSession(FakeTranscriber())
    app = service.create_app(session, lambda: service.real_worker(session))
    started = time.monotonic()
    with TestClient(app, base_url="http://localhost:8420") as client:
        wait_for(lambda: "voice worker stopped" in caplog.text)
        turn = client.post("/api/voice/turn", json={"text": "hi"}, headers=GOOD)
    assert time.monotonic() - started < GUARD_S
    assert turn.json()["reason"] == STOPPED
    assert "did not start within" in caplog.text


def test_uvicorn_runs_quiet(monkeypatch):
    calls = []
    monkeypatch.setattr(service.uvicorn, "run", lambda app, **kw: calls.append(kw))
    monkeypatch.setattr(service, "ensure_lib_path", lambda argv: None)
    monkeypatch.setattr(service, "load_transcriber", lambda device: FakeTranscriber())
    service.main()
    assert calls == [service.UVICORN_KWARGS]
    assert calls[0]["access_log"] is False
    assert calls[0]["log_level"] == "warning"


def test_shutdown_cancels_worker():
    started = threading.Event()
    cancelled = threading.Event()

    async def worker():
        started.set()
        try:
            await anyio.sleep_forever()
        finally:
            cancelled.set()

    with serving(worker=worker):
        assert started.wait(GUARD_S)
    assert cancelled.is_set()


# --- read-only routes ---------------------------------------------------------


def test_status_and_hud_routes():
    with serving() as (client, _, _):
        status = client.get("/api/voice/status")
        page = client.get("/")
        state = client.get("/api/state")
        graph = client.get("/api/graph")
    assert status.status_code == 200
    assert status.json()["state"] == "idle"
    assert status.json()["history"] == []
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert page.content == (hud.server.ROOT / "hud" / "index.html").read_bytes()
    assert state.json()["tasks"] == []
    assert set(state.json()) == {"tasks", "events", "log", "server_time"}
    assert graph.json() == {"nodes": [], "edges": []}


def test_unknown_path_404():
    with serving() as (client, _, _):
        assert client.get("/nope").status_code == 404


# --- options ------------------------------------------------------------------


def test_voice_options_spoken_prompt():
    options = service.build_voice_options(DUMMY)
    assert options.system_prompt == service.SPOKEN_REPLY_PROMPT
    assert options.tools == []
    assert options.mcp_servers[SERVER_NAME] is DUMMY
    assert voice.test_client.build_options(DUMMY).system_prompt is None
    assert "markdown" in service.SPOKEN_REPLY_PROMPT.lower()


def test_importing_service_does_not_load_whisper():
    # main() may still re-exec to fix LD_LIBRARY_PATH, so CTranslate2 must
    # not be loaded by the import itself.
    code = (
        "import sys, voice.service; "
        "print({'faster_whisper', 'ctranslate2'} & set(sys.modules))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        cwd=hud.server.ROOT,
    )
    assert out.stdout.strip() == "set()"


# --- the echo flag (Part 5) ---------------------------------------------------


def test_during_speech_header_reaches_session():
    fake = FakeOpener(FakeAssistant(reply="You have the dentist tomorrow at 10."))
    with serving(fake) as (client, session, _):
        client.post("/api/voice/turn", json={"text": "tomorrow?"}, headers=GOOD)
        session._transcriber.transcript = Transcript(
            "the dentist tomorrow at 10", (0.1,)
        )
        response = client.post(
            "/api/voice/turn",
            content=tone_wav(),
            headers={**GOOD, "content-type": "audio/wav", "x-during-speech": "1"},
        )
    body = response.json()
    assert (body["outcome"], body["reason"]) == ("dropped", "sounded like Jarvis")
    assert fake.assistant.asked == ["tomorrow?"]


def test_during_speech_header_ignored_on_text_turn():
    fake = FakeOpener(FakeAssistant(reply="I need your OK in the terminal"))
    with serving(fake) as (client, _, _):
        response = client.post(
            "/api/voice/turn",
            json={"text": "I need your OK in the terminal"},
            headers={**GOOD, "x-during-speech": "1"},
        )
    assert response.json()["outcome"] == "reply"
    assert fake.assistant.asked == ["I need your OK in the terminal"]


def test_status_history_carries_timings():
    with serving() as (client, _, _):
        client.post("/api/voice/turn", json={"text": "hi"}, headers=GOOD)
        history = client.get("/api/voice/status").json()["history"]
    assert isinstance(history[-1]["timings"], dict)
    assert isinstance(history[-1]["timings"]["server_ms"], int)


@pytest.mark.parametrize(("value", "early"), [("1", False), ("early", True)])
def test_during_speech_header_values(value, early):
    fake = FakeOpener(FakeAssistant(reply="Okay, want me to add it?"))
    with serving(fake) as (client, session, _):
        client.post("/api/voice/turn", json={"text": "remind me"}, headers=GOOD)
        session._transcriber.transcript = Transcript("Yeah", (0.1,))
        body = client.post(
            "/api/voice/turn",
            content=tone_wav(),
            headers={**GOOD, "content-type": "audio/wav", "x-during-speech": value},
        ).json()
    assert (body["outcome"] == "dropped") is early
