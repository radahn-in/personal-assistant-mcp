"""Confirmations the model can't skip.

Destructive tools take a parameter annotated
`Annotated[ElicitationResult[...], Resolve(asker)]`. MCPServer fills it by
running the asker *before* the tool body. When the asker returns `Elicit(...)`,
the question goes to the user through the MCP client (Claude Code shows a
dialog), never through the model:

- on protocol <= 2025-11-25 the server sends `elicitation/create` mid-call;
- on 2026-07-28 the call returns `InputRequiredResult`; the client asks the
  user and retries the call with the answer. Progress rides `request_state`,
  which MCPServer seals (AES-GCM, per-process key), so it can't be edited
  in transit, and the model never sees it.

The parameter isn't part of the tool's input schema, so the model has no
argument it could pass to pretend the user agreed. A client without
elicitation support gets an error and nothing is changed: fail closed.
"""

from typing import Any

from mcp.server.mcpserver import (
    AcceptedElicitation,
    CancelledElicitation,
    DeclinedElicitation,
)
from pydantic import BaseModel, Field


class ConfirmDelete(BaseModel):
    confirm: bool = Field(
        title="Yes, delete it",
        description="Tick to confirm. Deleting can't be undone.",
    )


class ConfirmReschedule(BaseModel):
    confirm: bool = Field(
        title="Yes, move it",
        description="Tick to confirm the new time.",
    )


def user_said_yes(answer: Any) -> bool:
    """True only for an accepted form with the box ticked."""
    return isinstance(answer, AcceptedElicitation) and bool(
        getattr(answer.data, "confirm", False)
    )


def refusal_reason(answer: Any) -> str:
    """Why nothing happened, phrased for the model to relay (not retry)."""
    if isinstance(answer, DeclinedElicitation):
        return "the user declined - do not retry unless they ask again"
    if isinstance(answer, CancelledElicitation):
        return (
            "the user dismissed the confirmation - do not retry unless they ask again"
        )
    return "the user didn't tick the confirmation box - nothing was changed"
