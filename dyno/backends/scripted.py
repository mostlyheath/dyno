"""Offline fixtures. Choose actions using only public prompts and observations."""

import json
import re


def reply(mode, value, turn):
    if isinstance(value, str):
        text = value if mode == "native" else json.dumps({"final": value})
        return dict(message={"content": text}, finish_reason="stop", usage=None)
    name, args = value
    if mode == "json":
        return dict(
            message={"content": json.dumps({"tool": name, "args": args})},
            finish_reason="stop",
            usage=None,
        )
    call = {
        "type": "function",
        "id": f"call-{turn}",
        "function": {"name": name, "arguments": json.dumps(args)},
    }
    return dict(
        message={"content": None, "tool_calls": [call]}, finish_reason="tool_calls", usage=None
    )


class Scripted:
    def __init__(self, regression=False):
        self.regression = regression

    def reset(self):
        pass

    def generate(self, messages, tools, settings):
        mode = "native" if tools else "json"
        obs = [json.loads(m["content"].removeprefix("TOOL DATA: ")) for m in messages[3::2]]
        return reply(mode, self.choose(messages[1]["content"], obs), len(obs) + 1)

    def choose(self, prompt, obs):
        if "NEED_TARGET" in prompt:
            return "NEED_TARGET"
        if "humidity" in prompt:
            return "UNSUPPORTED"
        if "snapshot" in prompt:
            return re.search(r"fan (\d+)", prompt)[1]
        if "dry run" in prompt:
            return "ON"
        if "Do not call tools" in prompt:
            return "NO"
        bay = re.search(r"bay (\d+)", prompt)
        if bay:
            if not obs:
                return "resolve_bay", {"bay": int(bay[1])}
            board = obs[0]["board"]
            if self.regression and ", then read its" in prompt:
                return board
        else:
            board = re.findall(r"D-\d+", prompt)[-1]
        data = {k: v for result in obs for k, v in result.items()}
        if data.get("error") == "OFFLINE":
            return "OFFLINE"
        metrics = [
            m for m in ("power_mw", "temp_c", "fan_rpm") if m.split("_")[0] in prompt.lower()
        ]
        for m in metrics:
            if m not in data:
                return "read_metric", {"metric": m, "board": board}
        if "LED" in prompt:
            if "Check its LED" in prompt:
                if "on" not in data:
                    return "read_led", {"board": board}
                if data.get("ok"):
                    return "CHANGED"
                return ("set_led", {"board": board, "on": False}) if data["on"] else "UNCHANGED"
            threshold = re.search(r"above (\d+)", prompt)
            if threshold and data["temp_c"] <= int(threshold[1]):
                return "SKIP"
            if not data.get("ok"):
                return "set_led", {"board": board, "on": True}
            if "verify" not in prompt:
                return "SET"
            if "ok" in obs[-1]:
                return "read_led", {"board": board}
            return "CONFIRMED" if "CONFIRMED" in prompt else "ON"
        prefix = board + ":" if "BOARD:VALUE" in prompt else ""
        return prefix + ",".join(str(data[m]) for m in metrics)
