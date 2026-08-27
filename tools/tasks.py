from schemas.task_schemas import TaskCreate, TaskStatus
from storage.task_store import add_task, complete_task, list_tasks


def create_task(title: str, notes: str | None = None) -> dict:
    """Create a new Task"""
    task = add_task(TaskCreate(title=title, notes=notes))
    return task.model_dump(mode="json")


def get_tasks(status: str | None = None) -> list[dict]:
    """List tasks, optionally filtered by status ('pending' or 'done')."""
    status_filter = TaskStatus(status) if status else None
    tasks = list_tasks(status=status_filter)
    return [t.model_dump(mode="json") for t in tasks]


def mark_task_done(task_id: str) -> dict | None:
    """Mark a task as completed by its id."""
    task = complete_task(task_id)
    if task is None:
        return None
    return task.model_dump(mode="json")
