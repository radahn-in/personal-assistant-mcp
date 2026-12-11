"""Part 4: the voice HUD service on http://localhost:8420.

    VOICE_STT_DEVICE=cpu uv run python -m voice.service   # or cuda / auto

Serves the HUD page and its JSON endpoints, plus the voice endpoints that hand
turns to the `VoiceSession`. Only the HUD page opened on this machine may start
a turn: every request passes a Host/Origin guard first (see `OriginGuard`).

Nothing at module level may load CTranslate2: `main()` may still re-exec the
process to put the CUDA libraries on LD_LIBRARY_PATH.
"""

import json
import logging
import math
import os
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress

import anyio
import uvicorn
from claude_agent_sdk import ClaudeAgentOptions, McpSdkServerConfig
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    StreamingResponse,
)
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from hud.server import _build_graph, state_payload
from voice.confirm import AnnouncingConfirmer, FirstAnswerConfirmer, terminal_for
from voice.hud_confirm import BEAT_S, DEADLINE_MARGIN_S, HudConfirmer, QuestionBoard
from voice.libpath import ensure_lib_path
from voice.passthrough import build_passthrough, open_upstream
from voice.stt import load_transcriber
from voice.test_client import CONFIRM_TIMEOUT_S, REPO_ROOT, build_options, server_params
from voice.turns import TurnResult, VoiceSession, open_sdk_assistant

log = logging.getLogger(__name__)

HOST = "127.0.0.1"
PORT = int(os.environ.get("VOICE_PORT") or 8420)
"""`VOICE_PORT` moves the service; Claude's own test runs use another port, never 8420."""
ORIGIN = f"http://localhost:{PORT}"
CANONICAL_HOST = f"localhost:{PORT}"
REDIRECT_HOST = f"127.0.0.1:{PORT}"

HUD_TIMEOUT_S = CONFIRM_TIMEOUT_S - DEADLINE_MARGIN_S
"""The board decides first, so `fail_closed`'s own deadline never overrules it."""

UPSTREAM_START_TIMEOUT_S = 60  # server.py plus its tools must be up by then
UVICORN_KWARGS = {
    "host": HOST,
    "port": PORT,
    # The page polls status twice a second while a delete waits; access lines
    # would scroll the terminal's [y/N] question away.
    "access_log": False,
    "log_level": "warning",
}

HUD_PAGE = REPO_ROOT / "hud" / "index.html"

SPOKEN_REPLY_PROMPT = (
    "You are a personal assistant answering by voice: every reply is read "
    "aloud. Answer in a few short, plain sentences. Don't use markdown, "
    "headings, bullet points, tables or code. Never read out lists of IDs; "
    "refer to tasks, events and notes by their names or titles instead."
)


def build_voice_options(passthrough: McpSdkServerConfig) -> ClaudeAgentOptions:
    """The test client's locked-down options, told that replies are spoken."""
    options = build_options(passthrough)
    options.system_prompt = SPOKEN_REPLY_PROMPT
    return options


# --- the guard ----------------------------------------------------------------


class OriginGuard:
    """Refuse anything that isn't the HUD page on this machine.

    - Host must be `localhost:8420` (or `127.0.0.1:8420`, see below), which
      stops DNS rebinding: another site's name never reaches the routes.
    - A GET to `127.0.0.1:8420` is redirected to `localhost:8420`, so there is
      one page origin; anything else sent there is refused.
    - Anything but GET must come from that origin, so another page can't make
      the browser start a turn. A missing Origin is refused too.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope["headers"])
        host = headers.get(b"host", b"").decode("latin-1")
        origin = headers.get(b"origin", b"").decode("latin-1")
        method = scope["method"]
        if host == REDIRECT_HOST and method == "GET":
            url = _canonical_url(scope)
            if url is None:
                response = _forbidden()
            else:
                response = RedirectResponse(url, status_code=308)
        elif host != CANONICAL_HOST or (method != "GET" and origin != ORIGIN):
            response = _forbidden()
        else:
            await self.app(scope, receive, send)
            return
        await response(scope, receive, send)


def _canonical_url(scope: Scope) -> str | None:
    """The same path and query on `ORIGIN`; None unless the target is a plain path.

    The server accepts any request target, so `@evil.example/` or
    `//evil.example/` must never be glued onto the origin: that would make the
    Location name another host.
    """
    path = scope.get("raw_path") or scope["path"].encode()
    if not path.startswith(b"/") or path.startswith(b"//"):
        return None
    url = ORIGIN + path.decode("latin-1")
    if scope["query_string"]:
        url += "?" + scope["query_string"].decode("latin-1")
    return url


def _forbidden() -> PlainTextResponse:
    return PlainTextResponse("forbidden", status_code=403)


# --- routes -------------------------------------------------------------------


def _turn_response(result: TurnResult) -> JSONResponse:
    return JSONResponse(
        result.to_json(), status_code=409 if result.outcome == "busy" else 200
    )


def _media_type(request: Request) -> str:
    return request.headers.get("content-type", "").split(";")[0].strip().lower()


class HoldResponse(StreamingResponse):
    """The popup's held stream; `on_exit` runs however it ends.

    Sent in full, cancelled because the client left, or a write that failed:
    the `finally` here runs in each case, so a closed tab never waits for
    Python to collect the abandoned generator before it counts as "no".
    """

    def __init__(self, content: AsyncIterator[str], on_exit: Callable[[], None]) -> None:
        super().__init__(content, media_type="application/x-ndjson")
        self._on_exit = on_exit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._on_exit()


def _routes(session: VoiceSession, board: QuestionBoard) -> list[Route]:
    def page(request: Request) -> FileResponse:
        return FileResponse(HUD_PAGE, media_type="text/html")

    def state(request: Request) -> JSONResponse:
        return JSONResponse(state_payload())

    def graph(request: Request) -> JSONResponse:
        return JSONResponse(_build_graph())

    def status(request: Request) -> JSONResponse:
        return JSONResponse({**session.status(), "question": board.public()})

    async def turn(request: Request) -> JSONResponse | PlainTextResponse:
        media_type = _media_type(request)
        if media_type == "audio/wav":
            # "1": began while he spoke; "early": and within 1 s of his start.
            flag = request.headers.get("x-during-speech")
            result = await session.submit_audio(
                await request.body(),
                during_speech=flag in ("1", "early"),
                early_cut=flag == "early",
            )
            return _turn_response(result)
        if media_type != "application/json":
            return PlainTextResponse("send audio/wav or application/json", 415)
        try:
            text = json.loads(await request.body())["text"]
        except (ValueError, TypeError, KeyError):
            text = None
        if not isinstance(text, str):
            return PlainTextResponse('expected {"text": "..."}', 400)
        return _turn_response(await session.submit_text(text))

    async def confirm_hold(request: Request) -> JSONResponse | StreamingResponse:
        """The popup's held connection: it owns the question while this stays open.

        Lines of JSON: `{"token"}` first, then `{"beat": seconds_left}` every
        BEAT_S (each write also notices a closed tab), then `{"result", "reason"}`.
        If the connection drops before a decision, the answer is "no".
        """
        qid = request.path_params["qid"]
        token = board.claim(qid)
        if token is None:
            question = board.public()
            if question is not None and question["id"] == qid and question["owned"]:
                return JSONResponse({"owned": True}, status_code=409)
            return JSONResponse({"error": "not pending"}, status_code=409)

        question = board.get(qid)  # just claimed, so this is it
        assert question is not None

        async def lines() -> AsyncIterator[str]:
            yield json.dumps({"token": token}) + "\n"
            while True:
                # Its own question, not the board's slot: a newer question
                # must never leave this stream without its result.
                result = await question.wait_result(BEAT_S)
                if result is not None:
                    yes, reason = result
                    yield json.dumps(
                        {"result": "yes" if yes else "no", "reason": reason}
                    ) + "\n"
                    return
                # Each beat is a write: on a closed tab it fails, and the
                # response ends (ASGI 2.4); under 2.3 Starlette cancels it.
                beat = round(question.seconds_left(), 1)
                yield json.dumps({"beat": beat}) + "\n"

        # However the response ends, the drop runs: a no-op once decided.
        return HoldResponse(lines(), on_exit=lambda: board.drop(qid, token))

    async def confirm_answer(request: Request) -> JSONResponse | PlainTextResponse:
        """Only the person at the HUD answers here. Claude Code, or any other
        program, must never POST to this route, not even in its own test runs:
        the Origin check stops browsers, not local programs. Tests use
        TestClient in-process.

        Body `{"token": "...", "yes": true|false}`. It counts only for the open
        question, with the owner tab's token, before the deadline; anything else
        is a 409 and changes nothing.
        """
        qid = request.path_params["qid"]
        try:
            body = json.loads(await request.body())
            token, yes = body["token"], body["yes"]
        except (ValueError, TypeError, KeyError):
            token = yes = None
        if not isinstance(token, str) or not isinstance(yes, bool):
            return PlainTextResponse('expected {"token": "...", "yes": true|false}', 400)
        ok = board.answer(qid, token, yes)
        return JSONResponse({"ok": ok}, status_code=200 if ok else 409)

    async def reset(request: Request) -> JSONResponse:
        ok = await session.reset()
        return JSONResponse({"ok": ok}, status_code=200 if ok else 409)

    return [
        Route("/", page),
        Route("/api/state", state),
        Route("/api/graph", graph),
        Route("/api/voice/status", status),
        Route("/api/voice/turn", turn, methods=["POST"]),
        Route("/api/voice/reset", reset, methods=["POST"]),
        Route("/api/voice/confirm/{qid}/hold", confirm_hold, methods=["POST"]),
        Route("/api/voice/confirm/{qid}/answer", confirm_answer, methods=["POST"]),
    ]


# --- the app ------------------------------------------------------------------


class _WorkerGone(Exception):
    pass


@asynccontextmanager
async def _worker_gone() -> AsyncIterator[None]:
    raise _WorkerGone
    yield  # pragma: no cover - makes this a generator


async def _keep_serving(session: VoiceSession, worker: Callable[[], Awaitable[None]]):
    """Run the worker; if it stops, log why and leave the HTTP side up."""
    try:
        await worker()
    except Exception:
        log.exception("voice worker stopped; the HUD stays up, turns will fail")
    else:
        log.error("voice worker stopped; the HUD stays up, turns will fail")
    # A worker that failed before `session.run` (say server.py didn't start)
    # never marked the session stopped. Running it with an opener that fails
    # does, so turns get "voice service stopped" instead of waiting forever.
    with suppress(_WorkerGone):
        await session.run(_worker_gone)


def create_app(
    session: VoiceSession,
    worker: Callable[[], Awaitable[None]],
    board: QuestionBoard | None = None,
) -> Starlette:
    board = board or QuestionBoard()

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        async with anyio.create_task_group() as tg:
            tg.start_soon(_keep_serving, session, worker)
            yield
            tg.cancel_scope.cancel()

    app = Starlette(routes=_routes(session, board), lifespan=lifespan)
    app.state.board = board
    app.add_middleware(OriginGuard)
    return app


async def real_worker(session: VoiceSession, board: QuestionBoard) -> None:
    """Connect to server.py, then hold one Claude conversation for the session."""
    asker = FirstAnswerConfirmer(
        terminal_for(), HudConfirmer(board, HUD_TIMEOUT_S)
    )
    confirmer = AnnouncingConfirmer(asker, session.on_confirm_ask, session.on_confirm_done)
    # The deadline covers start-up only; it is lifted once the session runs.
    with anyio.CancelScope(
        deadline=anyio.current_time() + UPSTREAM_START_TIMEOUT_S
    ) as startup:
        async with open_upstream(
            server_params(), confirmer, timeout=CONFIRM_TIMEOUT_S
        ) as upstream:
            passthrough = await build_passthrough(upstream)
            startup.deadline = math.inf
            await session.run(
                lambda: open_sdk_assistant(build_voice_options(passthrough))
            )
    if startup.cancelled_caught:
        raise TimeoutError(
            f"server.py did not start within {UPSTREAM_START_TIMEOUT_S} s"
        )


def main() -> None:
    # Under `python -m`, argv[0] is this file's path; re-exec as a module.
    ensure_lib_path(["-m", "voice.service", *sys.argv[1:]])
    session = VoiceSession(load_transcriber(os.environ.get("VOICE_STT_DEVICE", "auto")))
    # After loading: Hugging Face logs through its own handler during the load.
    logging.basicConfig(format="%(levelname)s %(name)s: %(message)s")
    board = QuestionBoard()
    app = create_app(session, lambda: real_worker(session, board), board)
    print(f"Voice HUD at {ORIGIN}")
    uvicorn.run(app, **UVICORN_KWARGS)


if __name__ == "__main__":
    main()
