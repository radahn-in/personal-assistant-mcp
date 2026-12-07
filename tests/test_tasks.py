"""Task tools: errors the model can read, and vault sync failures surfaced."""

import pytest

import tools.tasks
from core.errors import ToolError
from storage.task_store import list_tasks
from tools.tasks import create_task, get_tasks, mark_task_done


def test_create_and_complete():
    task = create_task("Write part 2")
    assert get_tasks("pending")[0]["id"] == task["id"]
    done = mark_task_done(task["id"])
    assert done["status"] == "done" and done["completed_at"].endswith("Z")
    assert get_tasks("done")[0]["id"] == task["id"]


def test_bad_status_lists_the_allowed_values():
    with pytest.raises(
        ToolError, match=r"status must be one of: pending, done \(got 'finished'\)"
    ):
        get_tasks("finished")


def test_unknown_id_is_an_error_not_null():
    with pytest.raises(ToolError, match="No task with id 'missing'. Call get_tasks"):
        mark_task_done("missing")


def test_vault_failure_is_reported_not_swallowed(monkeypatch):
    def broken(**_):
        raise OSError("disk full")

    monkeypatch.setattr(tools.tasks, "create_note", broken)
    task = create_task("Still created")
    assert task["warning"] == "vault note not updated: disk full"
    assert len(list_tasks()) == 1


def test_task_without_vault_note_still_completes():
    """Tasks can legitimately have no note; completing one shouldn't fail."""
    task = create_task("Noteless")
    from tools.vault import remove_note

    remove_note("task", task["id"])  # archive it, so there's no active note
    done = mark_task_done(task["id"])
    assert done["status"] == "done"
    assert "warning" in done
