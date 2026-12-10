"""Where the assistant keeps its data.

`PA_DATA_DIR` moves every store at once (tasks, calendar, vault, audit log).
Claude's own test runs set it to a scratch folder, so they never touch the
real data/; unset, it's the repo's data/ folder.
"""

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    return Path(os.environ.get("PA_DATA_DIR") or REPO_ROOT / "data")
