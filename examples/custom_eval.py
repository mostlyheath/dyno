"""Run from the source root with python3 -m examples.custom_eval."""

from dyno.sdk import evaluate

cases = [
    dict(id="motor-1", prompt="Pump motor 1 is overheating", expected="maintenance"),
    dict(id="stock-2", prompt="Order two new filters", expected="inventory"),
]


def dispatch(prompt):
    return "Maintenance" if "motor" in prompt else "Inventory"


def match(answer, expected):
    return answer.strip().casefold() == expected.casefold()


if __name__ == "__main__":
    result = evaluate(
        cases,
        dispatch,
        model="router-v1",
        suite="dispatch",
        grade=match,
        grader_id="casefold-v1",
        repeats=2,
        out="runs/dispatch",
    )
    print(result["coverage"])
