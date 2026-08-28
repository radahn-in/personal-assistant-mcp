from dataclasses import dataclass


@dataclass
class ApprovalResult:
    approved: bool
    reason: str


def check_approval(
    action: str,
    tool: str,
    payload: dict,
    has_conflict: bool = False,
    is_reschedule: bool = False,
    confirmed: bool = False,
) -> ApprovalResult:
    """
    Central policy: decides whether a write should proceed automatically
    or needs to be surfaced back to the user.

    Current rules (tune as needed):
    - Any conflict (calendar double booking) always requires approval.
    - Delete always requires approval.
    - Update requires approval only when it reschedules (moves start/end);
      title/notes-only edits auto-approve.
    - `confirmed=True` overrides delete/reschedule blocks (but NOT conflicts —
      a conflict must be resolved, not just confirmed away blindly).
    - Everything else auto-approves.
    """
    if has_conflict:
        return ApprovalResult(approved=False, reason="conflict with existing event")

    if action == "delete":
        if confirmed:
            return ApprovalResult(approved=True, reason="delete confirmed")
        return ApprovalResult(
            approved=False, reason="deletes require explicit confirmation"
        )

    if action == "update" and is_reschedule:
        if confirmed:
            return ApprovalResult(approved=True, reason="reschedule confirmed")
        return ApprovalResult(
            approved=False, reason="reschedules require explicit confirmation"
        )

    return ApprovalResult(approved=True, reason="auto-approved")
