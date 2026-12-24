"""Stateless Chat Completions client and disposable protocol probes."""

import http.client
import json
import os
import re
import secrets
import time
from urllib.parse import urlsplit

from dyno.lab import Invalid, fields, require, strict_json
from dyno.protocol import ServiceError, capture, conversation, feedback, parse


def usage(raw):
    raw = raw if isinstance(raw, dict) else {}
    details = raw.get("completion_tokens_details")

    def count(value):
        return value if type(value) is int and value >= 0 else None

    return dict(
        prompt_tokens=count(raw.get("prompt_tokens")),
        completion_tokens=count(raw.get("completion_tokens")),
        reasoning_tokens=count(details.get("reasoning_tokens"))
        if isinstance(details, dict)
        else None,
    )


def decode(raw):
    try:
        value = strict_json(raw.decode("utf-8"))
        require(type(value) is dict, "invalid_envelope")
        return value
    except (UnicodeError, Invalid):
        raise ServiceError("invalid_envelope") from None


def choice(body):
    choices = body.get("choices")
    if type(choices) is not list or len(choices) != 1 or type(choices[0]) is not dict:
        raise ServiceError("invalid_choices")
    return choices[0]


def public_message(msg):
    if not isinstance(msg, dict) or msg.get("role", "assistant") != "assistant":
        raise ServiceError("invalid_message_envelope")
    content = msg.get("content")
    public = {"content": content if isinstance(content, str) or content is None else {}}
    calls = msg.get("tool_calls")
    if msg.get("function_call") is not None:
        # Preserve the attempt, but never invent an ID for a legacy envelope.
        calls = (calls if isinstance(calls, list) else []) + [{"function": msg["function_call"]}]
    if calls is not None:
        public["tool_calls"] = calls
    return public


PRIVATE = {
    "reasoning",
    "reasoning_content",
    "reasoning_details",
    "private_reasoning",
    "authorization",
    "api_key",
    "headers",
    "analysis",
    "password",
    "secret",
    "token",
}


def api_root(url):
    try:
        root = urlsplit(url)
        _ = root.port
    except ValueError:
        raise ValueError("invalid API root") from None
    if (
        root.scheme not in ("http", "https")
        or not root.hostname
        or root.username is not None
        or root.query
        or root.fragment
    ):
        raise ValueError("provide an HTTP(S) API root without credentials, query or fragment")
    return root


class Chat:
    def __init__(self, url, model, key_env, timeout):
        self.root = api_root(url)
        self.port = self.root.port
        self.model = model
        self.timeout = timeout
        if key_env is not None and (not isinstance(key_env, str) or not key_env):
            raise ValueError("invalid key environment variable name")
        self.key = os.environ.get(key_env) if key_env else None
        if key_env and not self.key:
            raise ValueError("named key environment variable is missing or empty")
        self.observed = set()

    def reset(self):
        pass

    def clean(self, obj):
        if isinstance(obj, str):
            if self.key:
                obj = obj.replace(self.key, "[redacted]")
            return re.sub(
                r'(?i)https?://[^\s"<>]+|(?:authorization:\s*)?bearer\s+[^\s"<>]+',
                "[redacted]",
                obj,
            )
        if isinstance(obj, list):
            return [self.clean(v) for v in obj]
        if isinstance(obj, dict):
            return {k: self.clean(v) for k, v in obj.items() if k.lower() not in PRIVATE}
        return obj

    def request(self, payload, consume, endpoint="/chat/completions"):
        connection = (
            http.client.HTTPSConnection
            if self.root.scheme == "https"
            else http.client.HTTPConnection
        )
        conn = connection(self.root.hostname, self.port, timeout=self.timeout)
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = "Bearer " + self.key
        try:
            conn.request(
                "POST",
                self.root.path.rstrip("/") + endpoint,
                json.dumps({"model": self.model, **payload}).encode(),
                headers,
            )
            response = conn.getresponse()
            if response.status != 200:
                error = response.read(65536).decode("utf-8", errors="replace").lower()
                feature = "stream(?:ing)?" if payload.get("stream") else "tools?(?: calling)?"
                unsupported = (
                    ("tools" in payload or payload.get("stream"))
                    and response.status in (400, 422, 501)
                    and re.search(
                        rf"\b{feature}\b (?:is |are )?(?:not supported|unsupported)"
                        rf"|(?:does not support|unsupported) {feature}\b",
                        error,
                    )
                )
                raise ServiceError(
                    f"http_{response.status}", "unsupported" if unsupported else "integration_error"
                )
            return consume(response)
        except (OSError, http.client.HTTPException, ValueError, OverflowError) as exc:
            raise ServiceError("transport_" + type(exc).__name__) from None
        finally:
            conn.close()

    def observe(self, body):
        model = body.get("model")
        if isinstance(model, str) and model.strip():
            self.observed.add(self.clean(model))

    def observations(self):
        return dict(
            served_models=sorted(self.observed),
            unexpected_models=sorted(self.observed - {self.clean(self.model)}),
        )

    def _completion(self, messages, tools, settings):
        payload = dict(settings, messages=messages)
        if tools:
            payload["tools"] = tools
        body = self.request(payload, lambda response: decode(response.read()))
        self.observe(body)
        ch = choice(body)
        message = public_message(ch.get("message"))
        reason = ch.get("finish_reason")
        return dict(
            message=message,
            usage=usage(body.get("usage")),
            finish_reason=self.clean(reason) if isinstance(reason, str) else None,
        )

    def generate_text(self, messages, settings):
        """Visible text for local scoring. The caller must redact it before persistence."""
        return self._completion(messages, None, settings)

    def generate(self, messages, tools, settings):
        result = self._completion(messages, tools, settings)
        message = result["message"]
        # Redaction must never turn a malformed call into an executable one.
        cleaned = self.clean(message)
        if cleaned != message and message.get("tool_calls"):
            cleaned["content"] = "[redacted invalid call]"
        return dict(result, message=cleaned)

    def stream(self, messages, settings):
        payload = dict(
            settings, messages=messages, stream=True, stream_options={"include_usage": True}
        )
        start = time.monotonic()
        return self.request(payload, lambda response: read_stream(response, start, self.observe))


class SystemOne(Chat):
    """Typed decisions only. Never turn a decision into a simulated tool call here."""

    def decide(self, prompt, questions):
        body = self.request(
            dict(state=prompt, questions=questions), lambda r: decode(r.read()), "/systemone"
        )
        self.observe(body)
        if body.get("model") != self.model:
            raise ServiceError("wrong_served_model")
        answers = body.get("answers")
        if not isinstance(answers, dict) or set(answers) != set(questions):
            raise ServiceError("invalid_decision_envelope")
        values = {}
        for key, spec in questions.items():
            item = answers[key]
            kind = spec["type"]
            if not isinstance(item, dict) or item.get("type") != kind or kind not in item:
                raise ServiceError("invalid_decision_field")
            values[key] = item[kind]
        raw = body.get("usage")
        counts = (
            usage(
                dict(
                    prompt_tokens=raw.get("input_tokens"),
                    completion_tokens=raw.get("output_tokens"),
                )
            )
            if isinstance(raw, dict)
            else usage(None)
        )
        ms = body.get("latency_ms")
        return self.clean(
            dict(
                decision=values,
                usage=counts,
                server_ms=ms if type(ms) in (float, int) and ms >= 0 else None,
            )
        )


def read_stream(response, start, observe=None):
    first = last = finish = None
    chunks = 0
    counts = usage(None)
    incompatible = False
    for line in response:
        line = line.strip()
        if not line or line.startswith(b":"):
            continue
        if not line.startswith(b"data:"):
            raise ServiceError("invalid_stream")
        raw = line[5:].strip()
        if raw == b"[DONE]":
            break
        chunk = decode(raw)
        if observe is not None:
            observe(chunk)
        if chunk.get("usage") is not None:
            counts = usage(chunk["usage"])
        if chunk.get("choices") == [] and chunk.get("usage") is not None:
            continue
        ch = choice(chunk)
        delta = ch.get("delta")
        if type(delta) is not dict:
            raise ServiceError("invalid_delta")
        if any(v and k not in ("role", "content") for k, v in delta.items()):
            incompatible = True
        content = delta.get("content")
        if content is not None and not isinstance(content, str):
            raise ServiceError("invalid_stream_content")
        if content:
            chunks += 1
            last = time.monotonic() - start
            if first is None:
                first = last
        if ch.get("finish_reason") is not None:
            finish = ch["finish_reason"]
    else:
        raise ServiceError("interrupted_stream")
    if first is None or type(finish) is not str:
        raise ServiceError("incomplete_stream")
    tokens = counts["completion_tokens"]
    reason = None
    speed = None
    if incompatible or counts["reasoning_tokens"]:
        reason = "hidden_or_nontext_output"
    elif finish not in ("length", "stop"):
        reason = "unsupported_finish"
    elif tokens is None:
        reason = "missing_usage"
    elif tokens <= 1:
        reason = "too_few_tokens"
    elif chunks <= 1:
        reason = "single_chunk"
    elif last <= first:
        reason = "no_time_interval"
    else:
        speed = (tokens - 1) / (last - first)
    return dict(
        first_visible_s=first,
        last_visible_s=last,
        duration_s=time.monotonic() - start,
        usage=counts,
        finish_reason=finish if finish in ("length", "stop") else "other",
        visible_chunks=chunks,
        decode_tokens_s=speed,
        decode_unavailable=reason,
    )


PROBE = [
    {
        "type": "function",
        "function": {
            "name": "read_slot",
            "parameters": {
                "type": "object",
                "properties": {"slot": {"type": "integer"}},
                "required": ["slot"],
                "additionalProperties": False,
            },
        },
    }
]


def doctor(backend, mode, settings):
    slot = secrets.randbelow(90000) + 10000
    token = secrets.token_hex(12)
    messages = conversation(f"Call read_slot for slot {slot}. Return only its value.", mode, PROBE)
    ids = set()
    evidence = []

    def validate(name, args):
        require(
            name == "read_slot" and fields(args, {"slot": int}) and args["slot"] == slot,
            "wrong_probe_arguments",
        )

    def step(stage):
        event = dict(stage=stage, request=messages[-1])
        evidence.append(event)
        response = backend.generate(messages, PROBE if mode == "native" else None, settings)
        event["response"] = response
        msg = response["message"]
        calls = capture(msg, len(evidence))
        final = parse(msg, response["finish_reason"], mode, calls, ids, validate)
        return msg, calls, final

    backend.reset()
    try:
        msg, calls, final = step("read")
        require(final is None, "no_probe_call")
        feedback(messages, mode, msg, calls[0], {"value": token})
        require(step("followup")[2] == token, "wrong_probe_result")
        backend.reset()
        messages = conversation("Do not call tools. Return only READY.", mode, PROBE)
        require(step("control")[2] == "READY", "control_failed")
    except Invalid as exc:
        return dict(status="unknown", reason=str(exc), evidence=evidence)
    except ServiceError as exc:
        return dict(status=exc.status, reason=exc.tag, evidence=evidence)
    return dict(status="supported", reason="correlated_read_and_control", evidence=evidence)
