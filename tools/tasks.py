from typing import Annotated

from mcp.server.mcpserver import Elicit, ElicitationResult, Resolve

from core.approval import check_approval
from core.audit_log import log_action
from core.confirm import ConfirmDelete, refusal_reason, user_said_yes
from core.errors import ToolError, parse, side_effect
from schemas.task_schemas import TaskCreate, TaskStatus
from storage.task_store import (
    add_task,
    complete_task,
    delete_task,
    get_task,
    list_tasks,
)
from tools.vault import create_note, edit_note, remove_note


def _with_warning(result: dict, warning: str | None) -> dict:
    if warning:
        result["warning"] = warning
    return result


def create_task(title: str, notes: str | None = None) -> dict:
    """Create a new task."""
    payload = parse(TaskCreate, title=title, notes=notes)
    task = add_task(payload)
    log_action("create", "create_task", payload.model_dump(mode="json"), "success")

    warning = side_effect(
        create_note,
        id=task.id,
        note_type="task",
        title=task.title,
        content=notes or task.title,
        status=task.status.value,
        tags=["task"],
    )
    return _with_warning(task.model_dump(mode="json"), warning)


def get_tasks(status: str | None = None) -> list[dict]:
    """List tasks, optionally filtered by status ('pending' or 'done')."""
    try:
        status_filter = TaskStatus(status) if status else None
    except ValueError:
        allowed = ", ".join(s.value for s in TaskStatus)
        raise ToolError(f"status must be one of: {allowed} (got {status!r})") from None
    return [t.model_dump(mode="json") for t in list_tasks(status=status_filter)]


def mark_task_done(task_id: str) -> dict:
    """Mark a task as completed by its id."""
    task = complete_task(task_id)
    log_action(
        "update",
        "mark_task_done",
        {"task_id": task_id},
        "success" if task else "not_found",
    )
    if task is None:
        raise ToolError(f"No task with id {task_id!r}. Call get_tasks to find the id.")

    warning = side_effect(edit_note, "task", task_id, status="done")
    return _with_warning(task.model_dump(mode="json"), warning)


def ask_to_delete_task(task_id: str) -> Elicit[ConfirmDelete]:
    """Resolver: runs before remove_task's body and asks the *user*."""
    task = get_task(task_id)
    if task is None:
        raise ToolError(f"No task with id {task_id!r}. Call get_tasks to find the id.")
    return Elicit(
        f'Delete the task "{task.title}" ({task.id})? This can\'t be undone.',
        ConfirmDelete,
    )


def remove_task(
    task_id: str,
    answer: Annotated[ElicitationResult[ConfirmDelete], Resolve(ask_to_delete_task)],
) -> dict:
    """Delete a task. The user is asked to confirm directly by their MCP
    client before anything is deleted; just call this once, no separate
    confirmation step is needed. If the user says no, don't retry."""
    confirmed = user_said_yes(answer)
    decision = check_approval(
        "delete", "remove_task", {"task_id": task_id}, confirmed=confirmed
    )
    if not decision.approved:
        reason = refusal_reason(answer)
        log_action(
            "delete", "remove_task", {"task_id": task_id}, "blocked", {"reason": reason}
        )
        return {"deleted": False, "task_id": task_id, "reason": reason}

    deleted = delete_task(task_id)
    log_action(
        "delete",
        "remove_task",
        {"task_id": task_id},
        "success" if deleted else "not_found",
        {"reason": "confirmed by user via elicitation"},
    )
    warning = side_effect(remove_note, "task", task_id) if deleted else None
    return _with_warning({"deleted": deleted, "task_id": task_id}, warning)
