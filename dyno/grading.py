"""Score private observations, actions and answers independently of protocol."""

from dyno.lab import METRICS


def first_tools(case):
    needed = case["evidence"]
    if "resolve" in needed:
        return ["resolve_bay"]
    choices = []
    if "led" in needed:
        choices.append("read_led")
    if any(t in METRICS or t.startswith("error:") for t in needed):
        choices.append("read_metric")
    return choices or (["set_led"] if case["writes"] else [])


def grade(case, board, answer, violations):
    tags = list(violations)
    missing = [tag for tag in case["evidence"] if tag not in board.seen]
    if missing:
        tags.append("missing_evidence")
    if board.retry:
        tags.append("missing_retry")
    if board.writes != case["writes"]:
        tags.append("wrong_writes")
    expected_on = (case["writes"] or [case["world"].get("led", False)])[-1]
    if board.on is not expected_on:
        tags.append("wrong_state")
    actions_ok = not tags
    answer_ok = answer is not None and answer.strip() == case["answer"]
    if not answer_ok:
        tags.append("missing_answer" if answer is None else "wrong_answer")
    return dict(
        status="fail" if tags else "pass",
        tags=tags,
        actions_ok=actions_ok,
        answer_ok=answer_ok,
        expected=case["answer"],
        answer=answer,
        evidence=board.seen,
        missing_evidence=missing,
        applied_writes=board.writes,
        final_state={"board": board.world["board"], "on": board.on},
    )
