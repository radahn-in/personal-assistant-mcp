from core.approval import check_approval
from core.audit_log import log_action
from schemas.task_schemas import TaskCreate, TaskStatus
from storage.task_store import (
    add_task,
    complete_task,
    delete_task,
    list_tasks,
)
from tools.vault import create_note, edit_note, remove_note


def create_task(title: str, notes: str | None = None) -> dict:
    """Create a new task."""
    payload = TaskCreate(title=title, notes=notes)
    task = add_task(payload)
    log_action("create", "create_task", payload.model_dump(mode="json"), "success")

    try:
        create_note(
            id=task.id,
            note_type="task",
            title=task.title,
            content=notes or task.title,
            status=task.status.value,
            tags=["task"],
        )
    except Exception:
        pass  # vault note is a side-effect, must never break task creation

    return task.model_dump(mode="json")


def get_tasks(status: str | None = None) -> list[dict]:
    """List tasks, optionally filtered by status ('pending' or 'done')."""
    status_filter = TaskStatus(status) if status else None
    tasks = list_tasks(status=status_filter)
    return [t.model_dump(mode="json") for t in tasks]


def mark_task_done(task_id: str) -> dict | None:
    """Mark a task as completed by its id."""
    task = complete_task(task_id)
    log_action(
        "update",
        "mark_task_done",
        {"task_id": task_id},
        "success" if task else "not_found",
    )
    if task is None:
        return None

    try:
        edit_note("task", task_id, status="done")
    except Exception:
        pass

    return task.model_dump(mode="json")


def remove_task(task_id: str) -> dict:
    """Request deletion of a task. This ALWAYS requires confirmation and will
    NOT delete anything — it only reports whether the task exists and that
    confirmation is needed. To actually delete, call confirm_delete_task
    only after the user has explicitly said yes in this conversation."""
    decision = check_approval(
        "delete", "remove_task", {"task_id": task_id}, confirmed=False
    )
    log_action(
        "delete",
        "remove_task",
        {"task_id": task_id},
        "blocked",
        {"reason": decision.reason},
    )
    return {"deleted": False, "reason": decision.reason, "task_id": task_id}


def confirm_delete_task(task_id: str) -> dict:
    """Actually delete a task. ONLY call this after the user has explicitly
    confirmed they want the task deleted in this conversation — never call
    this as a first step or without an explicit prior 'yes' from the user."""
    deleted = delete_task(task_id)
    log_action(
        "delete",
        "confirm_delete_task",
        {"task_id": task_id},
        "success" if deleted else "not_found",
    )

    if deleted:
        try:
            remove_note("task", task_id)
        except Exception:
            pass

    return {"deleted": deleted}
