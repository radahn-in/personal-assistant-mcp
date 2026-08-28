import json
from datetime import datetime
from pathlib import Path

LOG_PATH = Path(__file__).resolve().parent.parent / "data" / "audit_log.jsonl"


def log_action(
    action: str, tool: str, payload: dict, result: str, details: dict | None = None
) -> None:
    """Append one audit entry. Never raises - loggin failures shouldnt break the tool call"""
    entry = {
        "timestamp": datetime.utcnow().isoformat(),
        "action": action,
        "tool": tool,
        "payload": payload,
        "result": result,
        "details": details or {},
    }
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a") as f:
            f.write(json.dumps(entry) + "\n")
    except Exception:
        pass


def read_log(limit: int | None = None) -> list[dict]:
    """Read audit entries, most recent first."""
    if not LOG_PATH.exists():
        return []
    lines = LOG_PATH.read_text().strip().splitlines()
    entries = [json.loads(line) for line in lines if line]
    entries.reverse()
    return entries[:limit] if limit else entries
