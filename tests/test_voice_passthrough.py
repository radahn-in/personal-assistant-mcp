"""Part 3: the voice client's pass-through to the real server."""

import json
from contextlib import asynccontextmanager

import anyio
import pytest
from mcp.client import Client

import server
from storage.calendar_store import list_events
from storage.task_store import list_tasks
from tests.helpers import PROTOCOLS, ScriptedConfirmer
from voice.passthrough import (
    SERVER_NAME,
    build_passthrough,
    make_handler,
    open_upstream,
)

pytestmark = pytest.mark.anyio

DELETE_PROMPT = "Permanently delete this? [y/N]"
MOVE_PROMPT = "Move this event to the new time? [y/N]"


@asynccontextmanager
async def tools_for(mode, confirmer, timeout=60.0):
    """Yield `call(name, **args) -> (is_error, parsed)` through the pass-through."""
    async with open_upstream(server.mcp, confirmer, timeout=timeout, mode=mode) as up:

        async def call(name, **args):
            result = await make_handler(up, name)(args)
            text = result["content"][0]["text"] if result["content"] else ""
            if result["is_error"]:
                return True, text
            return False, json.loads(text) if text else None

        yield call


async def make_task(call, title="Renew passport"):
    _, task = await call("create_task", title=title)
    return task["id"]


@pytest.mark.parametrize("mode", PROTOCOLS)
async def test_tools_copied_from_server(mode):
    async with open_upstream(server.mcp, ScriptedConfirmer(), mode=mode) as up:
        upstream_tools = (await up.list_tools()).tools
        config = await build_passthrough(up)
    assert config["name"] == SERVER_NAME
    assert {"remove_task", "remove_event", "reschedule_event"} <= {
        t.name for t in upstream_tools
    }
    async with Client(config["instance"]) as sdk:
        copied = (await sdk.list_tools()).tools
    assert [t.name for t in copied] == [t.name for t in upstream_tools]
    for mine, theirs in zip(copied, upstream_tools, strict=True):
        assert mine.description == theirs.description
        assert mine.input_schema == theirs.input_schema


@pytest.mark.parametrize("mode", PROTOCOLS)
async def test_yes_deletes_task(mode):
    person = ScriptedConfirmer(True)
    async with tools_for(mode, person) as call:
        tid = await make_task(call)
        err, result = await call("remove_task", task_id=tid)
    assert not err and result["deleted"] is True
    assert list_tasks() == []
    assert person.asked[0][1] == DELETE_PROMPT
    assert "Renew passport" in person.asked[0][0]


class Boom(RuntimeError):
    pass


@pytest.mark.parametrize("mode", PROTOCOLS)
@pytest.mark.parametrize("answer", [False, "yes", 1, Boom("prompt crashed")])
async def test_no_keeps_task(mode, answer):
    async with tools_for(mode, ScriptedConfirmer(answer)) as call:
        tid = await make_task(call, "Keep me")
        err, result = await call("remove_task", task_id=tid)
    assert not err and result["deleted"] is False
    assert [t.id for t in list_tasks()] == [tid]


@pytest.mark.parametrize("mode", PROTOCOLS)
async def test_no_answer_in_time_keeps_task(mode):
    never = anyio.Event()
    async with tools_for(
        mode, ScriptedConfirmer(True, block=never), timeout=0.1
    ) as call:
        tid = await make_task(call, "Keep me")
        with anyio.fail_after(10):
            err, result = await call("remove_task", task_id=tid)
    assert not err and result["deleted"] is False
    assert [t.id for t in list_tasks()] == [tid]


@pytest.mark.parametrize("mode", PROTOCOLS)
async def test_remove_event_and_reschedule_yes_and_no(mode, local_tz):
    local_tz("UTC")
    person = ScriptedConfirmer(True)
    async with tools_for(mode, person) as call:
        _, a = await call(
            "create_event",
            title="Dentist",
            start="2026-12-10T09:00:00Z",
            end="2026-12-10T10:00:00Z",
        )
        _, b = await call(
            "create_event",
            title="Standup",
            start="2026-12-10T11:00:00Z",
            end="2026-12-10T11:15:00Z",
        )
        err, removed = await call("remove_event", event_id=a["event"]["id"])
        assert not err and removed["deleted"] is True

        move = {
            "event_id": b["event"]["id"],
            "start": "2026-12-11T11:00:00Z",
            "end": "2026-12-11T11:15:00Z",
        }
        person.answer = False
        err, kept = await call("reschedule_event", **move)
        assert not err and kept["updated"] is False
        assert list_events()[0].start.day == 10

        person.answer = True
        err, moved = await call("reschedule_event", **move)
        assert not err and moved["updated"] is True
    assert [e.title for e in list_events()] == ["Standup"]
    assert list_events()[0].start.day == 11
    assert person.asked[-1][1] == MOVE_PROMPT


@pytest.mark.parametrize("mode", PROTOCOLS)
async def test_forwards_errors_unchanged(mode):
    person = ScriptedConfirmer(True)
    async with tools_for(mode, person) as call:
        err, text = await call("remove_task", task_id="nope")
    assert err is True
    assert "No task with id 'nope'" in text
    assert person.asked == []


@pytest.mark.parametrize("mode", PROTOCOLS)
async def test_cancelled_call_never_deletes(mode):
    """Claude Code gives up mid-prompt; a yes typed afterwards changes nothing."""
    released = anyio.Event()
    person = ScriptedConfirmer(True, block=released)
    async with open_upstream(server.mcp, person, mode=mode) as up:
        await make_handler(up, "create_task")({"title": "Keep me"})
        tid = list_tasks()[0].id
        remove = make_handler(up, "remove_task")

        with anyio.fail_after(10):
            async with anyio.create_task_group() as tg:
                tg.start_soon(remove, {"task_id": tid})
                while not person.asked:
                    await anyio.sleep(0.01)
                tg.cancel_scope.cancel()

        released.set()
        await anyio.sleep(0.2)
        assert [t.id for t in list_tasks()] == [tid]
        await make_handler(up, "get_tasks")({})
    assert [t.id for t in list_tasks()] == [tid]


@pytest.mark.parametrize("mode", PROTOCOLS)
async def test_structured_results_reach_the_model_as_text(mode):
    """The SDK keeps only content and is_error, so structured_content is dropped
    on the way to the model. That loses nothing only while every structured
    result is also in the text content: one JSON block per item."""
    async with tools_for(mode, ScriptedConfirmer()) as call:
        await make_task(call, "Renew passport")
        await make_task(call, "Book dentist")
        await call(
            "create_event",
            title="Dentist",
            start="2099-01-01T10:00:00",
            end="2099-01-01T11:00:00",
        )
    async with open_upstream(server.mcp, ScriptedConfirmer(), mode=mode) as up:
        structured_tools = [
            t.name for t in (await up.list_tools()).tools if t.output_schema
        ]
        assert {"get_tasks", "get_events", "list_all_notes"} <= set(structured_tools)
        args = {"find_notes": {"query": "Dentist"}}
        for name in structured_tools:
            raw = await up.call_tool(name, args.get(name, {}))
            forwarded = await make_handler(up, name)(args.get(name, {}))
            items = [json.loads(block["text"]) for block in forwarded["content"]]
            assert raw.structured_content == {"result": items}, name
            if name != "check_links":
                assert items, f"{name} returned nothing to compare"
