import json
from pathlib import Path

from schemas.task_schemas import Task, TaskCreate, TaskStatus, TaskUpdate
from schemas.timeutil import now_utc

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "tasks.json"


def _read_all() -> list[Task]:
    if not DATA_PATH.exists():
        return []
    content = DATA_PATH.read_text().strip()
    if not content:
        return []
    raw = json.loads(content)
    return [Task(**item) for item in raw]


def _write_all(tasks: list[Task]) -> None:
    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    DATA_PATH.write_text(
        json.dumps([t.model_dump(mode="json") for t in tasks], indent=2)
    )


def add_task(payload: TaskCreate) -> Task:
    tasks = _read_all()
    new_task = Task(title=payload.title, notes=payload.notes)
    tasks.append(new_task)
    _write_all(tasks)
    return new_task


def list_tasks(status: TaskStatus | None = None) -> list[Task]:
    tasks = _read_all()
    if status is not None:
        tasks = [t for t in tasks if t.status == status]
    return tasks


def get_task(task_id: str) -> Task | None:
    for t in _read_all():
        if t.id == task_id:
            return t
    return None


def complete_task(task_id: str) -> Task | None:
    tasks = _read_all()
    for t in tasks:
        if t.id == task_id:
            t.status = TaskStatus.done
            t.completed_at = now_utc()
            _write_all(tasks)
            return t
    return None


def update_task(task_id: str, payload: TaskUpdate) -> Task | None:
    tasks = _read_all()
    for t in tasks:
        if t.id == task_id:
            if payload.status is not None:
                t.status = payload.status
            _write_all(tasks)
            return t
    return None


def delete_task(task_id: str) -> bool:
    tasks = _read_all()
    remaining = [t for t in tasks if t.id != task_id]
    if len(remaining) == len(tasks):
        return False
    _write_all(remaining)
    return True
