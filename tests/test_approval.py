from core.approval import check_approval


def test_delete_needs_confirmation():
    assert not check_approval("delete", "remove_task", {}).approved
    assert check_approval("delete", "remove_task", {}, confirmed=True).approved


def test_reschedule_needs_confirmation_but_plain_edit_does_not():
    assert not check_approval("update", "x", {}, is_reschedule=True).approved
    assert check_approval(
        "update", "x", {}, is_reschedule=True, confirmed=True
    ).approved
    assert check_approval("update", "x", {}).approved


def test_conflict_cannot_be_confirmed_away():
    decision = check_approval(
        "update", "x", {}, has_conflict=True, is_reschedule=True, confirmed=True
    )
    assert not decision.approved and "conflict" in decision.reason


def test_create_auto_approves():
    assert check_approval("create", "create_task", {}).approved
