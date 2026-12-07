"""Part B: destructive actions need the *user's* answer, not the model's."""

import pytest
from mcp.shared.exceptions import MCPError

from storage.calendar_store import list_events
from storage.task_store import list_tasks
from tests.helpers import PROTOCOLS, FakeUser, call, connect

pytestmark = pytest.mark.anyio

MODEL_FACING_TOOLS_THAT_SKIP_CONFIRMATION = {
    "confirm_delete_task",
    "confirm_delete_event",
    "confirm_reschedule_event",
}


async def test_no_bypass_tools_and_no_confirm_argument():
    async with connect("legacy") as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert not MODEL_FACING_TOOLS_THAT_SKIP_CONFIRMATION & tools.keys()
    for name in ("remove_task", "remove_event", "reschedule_event"):
        props = tools[name].input_schema["properties"]
        assert "answer" not in props, f"{name} exposes the confirmation to the model"


@pytest.mark.parametrize("mode", PROTOCOLS)
async def test_delete_task_after_user_says_yes(mode):
    user = FakeUser("accept", confirm=True)
    async with connect(mode, user) as client:
        _, task = await call(client, "create_task", title="Renew passport")
        err, result = await call(client, "remove_task", task_id=task["id"])
    assert not err and result["deleted"] is True
    assert user.questions == [
        f'Delete the task "Renew passport" ({task["id"]})? This can\'t be undone.'
    ]
    assert list_tasks() == []


@pytest.mark.parametrize("mode", PROTOCOLS)
@pytest.mark.parametrize(
    ("action", "confirm"),
    [("decline", True), ("cancel", True), ("accept", False)],
)
async def test_delete_task_kept_unless_user_confirms(mode, action, confirm):
    user = FakeUser(action, confirm=confirm)
    async with connect(mode, user) as client:
        _, task = await call(client, "create_task", title="Keep me")
        err, result = await call(client, "remove_task", task_id=task["id"])
    assert not err and result["deleted"] is False
    assert (
        "nothing was changed" in result["reason"] or "do not retry" in result["reason"]
    )
    assert [t.id for t in list_tasks()] == [task["id"]]


@pytest.mark.parametrize("mode", PROTOCOLS)
async def test_client_without_elicitation_fails_closed(mode):
    async with connect(mode, user=None) as client:
        _, task = await call(client, "create_task", title="Keep me")
        # Refused at the protocol layer, before the tool body can run.
        with pytest.raises(MCPError, match="elicitation capability"):
            await call(client, "remove_task", task_id=task["id"])
    assert len(list_tasks()) == 1


@pytest.mark.parametrize("mode", PROTOCOLS)
async def test_unknown_task_is_an_error_without_asking(mode):
    user = FakeUser()
    async with connect(mode, user) as client:
        err, text = await call(client, "remove_task", task_id="nope")
    assert err and "No task with id 'nope'" in text
    assert user.questions == []


@pytest.mark.parametrize("mode", PROTOCOLS)
async def test_delete_event_after_user_says_yes(mode):
    user = FakeUser()
    async with connect(mode, user) as client:
        _, created = await call(
            client,
            "create_event",
            title="Dentist",
            start="2026-12-10T09:00:00+00:00",
            end="2026-12-10T10:00:00+00:00",
        )
        err, result = await call(
            client, "remove_event", event_id=created["event"]["id"]
        )
    assert not err and result["deleted"] is True
    assert "Dentist" in user.questions[0]
    assert list_events() == []


@pytest.mark.parametrize("mode", PROTOCOLS)
async def test_reschedule_asks_and_moves(mode, local_tz):
    local_tz("UTC")
    user = FakeUser()
    async with connect(mode, user) as client:
        _, created = await call(
            client,
            "create_event",
            title="Standup",
            start="2026-12-10T09:00:00Z",
            end="2026-12-10T09:15:00Z",
        )
        eid = created["event"]["id"]
        err, result = await call(
            client,
            "reschedule_event",
            event_id=eid,
            start="2026-12-11T09:00:00Z",
            end="2026-12-11T09:15:00Z",
        )
    assert not err and result["updated"] is True
    assert user.questions == [
        'Move "Standup" from Thu 10 Dec 2026 09:00-09:15 UTC to Fri 11 Dec 2026 09:00-09:15 UTC?'
    ]
    assert list_events()[0].start.day == 11


@pytest.mark.parametrize("mode", PROTOCOLS)
async def test_reschedule_declined_leaves_event(mode):
    async with connect(mode, FakeUser("decline")) as client:
        _, created = await call(
            client,
            "create_event",
            title="Standup",
            start="2026-12-10T09:00:00Z",
            end="2026-12-10T09:15:00Z",
        )
        err, result = await call(
            client,
            "reschedule_event",
            event_id=created["event"]["id"],
            start="2026-12-11T09:00:00Z",
            end="2026-12-11T09:15:00Z",
        )
    assert not err and result["updated"] is False
    assert list_events()[0].start.day == 10


@pytest.mark.parametrize("mode", PROTOCOLS)
async def test_reschedule_into_conflict_refused_without_asking(mode):
    user = FakeUser()
    async with connect(mode, user) as client:
        await call(
            client,
            "create_event",
            title="Lunch",
            start="2026-12-11T12:00:00Z",
            end="2026-12-11T13:00:00Z",
        )
        _, created = await call(
            client,
            "create_event",
            title="Call",
            start="2026-12-10T12:00:00Z",
            end="2026-12-10T12:30:00Z",
        )
        err, text = await call(
            client,
            "reschedule_event",
            event_id=created["event"]["id"],
            start="2026-12-11T12:15:00Z",
            end="2026-12-11T12:45:00Z",
        )
    assert err and "overlaps" in text and "Lunch" in text
    assert user.questions == []


async def test_edit_event_no_longer_moves_events():
    async with connect("legacy") as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools["edit_event"].input_schema["properties"]) == {
        "event_id",
        "title",
        "notes",
    }
