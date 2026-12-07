"""Turn failures into messages the model can act on.

Before: a bad datetime surfaced as a multi-line pydantic dump, an unknown id
came back as a bare `null`, and a failed vault write was swallowed. Now every
tool failure is a `ToolError` with one plain sentence, which MCPServer returns
as an `isError` result the model can read and correct.
"""

from collections.abc import Callable
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, ValidationError

__all__ = ["ToolError", "describe", "parse", "side_effect"]


def describe(exc: ValidationError) -> str:
    """One line per bad field: `start: Input should be a valid datetime`."""
    parts = []
    for err in exc.errors():
        field = ".".join(str(p) for p in err["loc"]) or "input"
        msg = err["msg"].removeprefix("Value error, ")
        parts.append(f"{field}: {msg}")
    return "; ".join(parts)


def parse[M: BaseModel](model: type[M], **fields: Any) -> M:
    """Build a schema model from tool arguments, or raise a readable ToolError."""
    try:
        return model(**fields)
    except ValidationError as exc:
        raise ToolError(f"Invalid arguments - {describe(exc)}") from None


def side_effect(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> str | None:
    """Run a best-effort side effect (vault sync). Never raises.

    Returns None on success, or a short warning to include in the tool result
    so the model can tell the user the note is out of sync instead of the
    failure vanishing silently.
    """
    try:
        fn(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - deliberately broad, see docstring
        return f"vault note not updated: {exc}"
    return None
