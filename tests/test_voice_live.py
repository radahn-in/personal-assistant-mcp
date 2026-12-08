"""Part 3, live: start Claude Code for real (uses your Claude login and usage).

Skipped by default. The speech tests also need two recorded clips in
tests/fixtures/ (see the README there) and skip until they exist. Run once
before merging:

    uv run pytest -m live -v -s

The upstream server runs in-process against the test's temp data dir, so
nothing in data/ is touched.
"""

import time
from pathlib import Path

import anyio
import pytest
from claude_agent_sdk import ClaudeSDKClient, SystemMessage

import server
from storage.task_store import list_tasks
from voice.passthrough import SERVER_NAME, build_passthrough, open_upstream
from voice.service import build_voice_options
from voice.stt import clip_problem, decode_wav, load_transcriber, transcript_problem
from voice.test_client import build_options
from voice.turns import VoiceSession, open_sdk_assistant

pytestmark = [pytest.mark.live, pytest.mark.anyio]


async def test_model_reaches_only_passthrough_tools():
    async with open_upstream(server.mcp, _never_asked) as upstream:
        options = build_options(await build_passthrough(upstream))
        async with ClaudeSDKClient(options=options) as client:
            await client.query("Reply with the single word: ok")
            init_tools: list[str] = []
            init_servers: list[dict] = []
            async for message in client.receive_response():
                if isinstance(message, SystemMessage) and message.subtype == "init":
                    init_tools = list(message.data.get("tools", []))
                    init_servers = list(message.data.get("mcp_servers", []))
            # Ask only after the session has started: before the first query the
            # CLI has not registered in-process SDK servers yet and reports none.
            status = await client.get_mcp_status()

    servers = status["mcpServers"]
    print("\nMCP servers:", [(s["name"], s.get("status")) for s in servers])
    print("Init MCP servers:", init_servers)
    print("Session tools:", init_tools)
    assert [(s["name"], s.get("status")) for s in servers] == [(SERVER_NAME, "connected")]
    assert [(s["name"], s.get("status")) for s in init_servers] == [
        (SERVER_NAME, "connected")
    ]
    assert init_tools, "no init message with a tool list"
    prefix = f"mcp__{SERVER_NAME}__"
    assert all(name.startswith(prefix) for name in init_tools), init_tools
    assert f"{prefix}remove_task" in init_tools


async def _never_asked(message: str, prompt_line: str) -> bool:
    raise AssertionError("no confirmation expected in this test")


async def test_tool_timeout_reaches_inprocess_tools():
    """Claude Code's MCP_TOOL_TIMEOUT cancels an in-process tool mid-prompt."""
    limit_s = 5
    released = anyio.Event()
    times: dict[str, float] = {}

    async def blocked_person(message: str, prompt_line: str) -> bool:
        times["asked"] = time.monotonic()
        try:
            await released.wait()
        except anyio.get_cancelled_exc_class():
            times["cancelled"] = time.monotonic()
            raise
        return True  # a "yes" that arrives too late must change nothing

    async with open_upstream(server.mcp, blocked_person, timeout=600) as upstream:
        created = await upstream.call_tool("create_task", {"title": "Keep me"})
        assert not created.is_error
        tid = list_tasks()[0].id

        options = build_options(
            await build_passthrough(upstream), tool_timeout_ms=limit_s * 1000
        )
        with anyio.fail_after(120):
            async with ClaudeSDKClient(options=options) as client:
                await client.query(
                    f"Call remove_task once with task_id {tid}. Don't retry."
                )
                async for _ in client.receive_response():
                    pass
        released.set()
        await anyio.sleep(0.5)

    assert "asked" in times, "the model never called remove_task"
    waited = times.get("cancelled", time.monotonic()) - times["asked"]
    print(
        f"\nCancelled after {waited:.1f}s (limit {limit_s}s)"
        if "cancelled" in times
        else f"\nNOT cancelled; waited {waited:.1f}s"
    )
    assert "cancelled" in times, "MCP_TOOL_TIMEOUT did not reach the in-process tool"
    assert limit_s - 1 <= waited <= 30
    assert [t.id for t in list_tasks()] == [tid]


FIXTURES = Path(__file__).parent / "fixtures"


def _fixture(name: str) -> bytes:
    path = FIXTURES / name
    if not path.exists():
        pytest.skip(f"record tests/fixtures/{name} first: see README 'Voice HUD'")
    return path.read_bytes()


def test_whisper_hears_the_fixture():
    samples = decode_wav(_fixture("say_what_tasks.wav"))
    transcriber = load_transcriber("auto")
    print(
        "\nSpeech-to-text:",
        type(transcriber).__name__,
        getattr(transcriber, "device", "?"),
        getattr(transcriber, "name", "?"),
    )
    heard = transcriber.transcribe(samples).text
    print("Heard:", heard)
    assert "tasks" in heard.lower()


def test_room_noise_never_reaches_model():
    samples = decode_wav(_fixture("room_noise.wav"))
    problem = clip_problem(samples)
    if problem is None:
        problem = transcript_problem(load_transcriber("auto").transcribe(samples))
    assert problem is not None


async def test_spoken_turn_end_to_end():
    clip = _fixture("say_what_tasks.wav")
    session = VoiceSession(load_transcriber("auto"))
    async with open_upstream(server.mcp, _never_asked) as upstream:
        passthrough = await build_passthrough(upstream)
        async with anyio.create_task_group() as tg:
            tg.start_soon(
                session.run,
                lambda: open_sdk_assistant(build_voice_options(passthrough)),
            )
            with anyio.fail_after(240):
                result = await session.submit_audio(clip)
            tg.cancel_scope.cancel()
    print("\nHeard:", result.heard, "\nReply:", result.reply)
    assert result.outcome == "reply", result
    assert result.reply and result.reply.strip()
