"""Bounded JSONL adapters. All producer shapes are synthetic-fixture-verified only.

Streams contain export objects (OTLP), sessions (Gemini), or turns (Codex).
No network transport or arbitrary producer/version compatibility is implied.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Literal, Protocol, TypeAlias

from pydantic import TypeAdapter

from traceguard.config import (
    MAX_API_BODY_BYTES,
    MAX_CONTAINER_ITEMS,
    MAX_JSONL_LINE_BYTES,
    MAX_TRACE_SPANS,
)
from traceguard.models import JsonValue, Source, Span, Timestamp, Trace, TraceBundle
from traceguard.scrubber import scrub

Event: TypeAlias = dict[str, JsonValue]
Format: TypeAlias = Literal["otlp", "gemini", "codex"]
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_TIMESTAMP = TypeAdapter(Timestamp)
_MAX_EVENTS = MAX_CONTAINER_ITEMS
_MAX_SESSION_BYTES = MAX_API_BODY_BYTES
_MAX_WARNINGS = MAX_CONTAINER_ITEMS
_MAX_INTEGER = (1 << 63) - 1


class Adapter(Protocol):
    def parse_lines(
        self, lines: Iterable[str], *, warn: Callable[[str], None]
    ) -> Iterator[TraceBundle]: ...


def get_adapter(format: Format) -> Adapter:
    if format == "otlp":
        from traceguard.adapters import otlp_json

        return otlp_json
    if format == "gemini":
        from traceguard.adapters import gemini_cli

        return gemini_cli
    if format == "codex":
        from traceguard.adapters import codex_cli

        return codex_cli
    raise ValueError("Unsupported adapter format")


def canonical(value: object) -> str:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")
    )


def identity(source: Source, value: object) -> str:
    return f"{source.value}:" + hashlib.sha256(canonical(value).encode()).hexdigest()


def obj(value: JsonValue | None) -> Event:
    if not isinstance(value, dict):
        raise ValueError("expected object")
    return value


def array(value: JsonValue | None) -> list[JsonValue]:
    if not isinstance(value, list) or len(value) > MAX_CONTAINER_ITEMS:
        raise ValueError("expected bounded array")
    return value


def text(value: JsonValue | None) -> str:
    if not isinstance(value, str):
        raise ValueError("expected text")
    return value


def identifier(value: JsonValue | None) -> str | None:
    if value is None:
        return None
    result = text(value).strip()
    return result or None


def count(value: JsonValue | None) -> int:
    if type(value) is not int or not 0 <= value <= _MAX_INTEGER:
        raise ValueError("invalid usage")
    return value


def usage(value: JsonValue | None, *, gemini: bool = False) -> tuple[int, int]:
    data = obj(value)
    if gemini and "tokens" in data:
        data = obj(data["tokens"])
    inputs = data.get("input_tokens", data.get("inputTokens") if gemini else None)
    outputs = data.get("output_tokens", data.get("outputTokens") if gemini else None)
    if inputs is None or outputs is None:
        raise ValueError("missing usage")
    result = count(inputs), count(outputs)
    if sum(result) > _MAX_INTEGER:
        raise ValueError("invalid usage")
    return result


def timestamp(value: JsonValue | None, *, nanos: bool = False) -> datetime | None:
    if value is None:
        return None
    if nanos:
        raw = str(value) if type(value) is int else text(value)
        if not raw.isascii() or not raw.isdigit() or len(raw) > 24:
            raise ValueError("invalid timestamp")
        return _EPOCH + timedelta(microseconds=int(raw) // 1000)
    return _TIMESTAMP.validate_python(value)


def event_time(event: Event) -> datetime | None:
    return timestamp(event.get("timestamp", event.get("time")))


def milliseconds(start: datetime | None, end: datetime | None) -> float:
    if start is None or end is None:
        return 0.0
    if end < start:
        raise ValueError("reversed timestamp")
    return (end - start).total_seconds() * 1000


def clean_text(value: str) -> str:
    clean = scrub(value)
    if not isinstance(clean, str):
        raise ValueError("invalid text")
    return clean


def clean_object(value: object) -> dict[str, JsonValue]:
    clean = scrub(value)
    if not isinstance(clean, dict):
        raise ValueError("oversized attributes")
    return clean


def _json(value: object, depth: int = 0) -> JsonValue:
    if depth > 32:
        raise ValueError("JSON depth limit")
    if value is None or type(value) in (str, bool):
        return value
    if type(value) is int:
        if value.bit_length() > 128:
            raise ValueError("JSON integer limit")
        return value
    if type(value) is float and math.isfinite(value):
        return value
    if isinstance(value, list) and len(value) <= MAX_CONTAINER_ITEMS:
        return [_json(item, depth + 1) for item in value]
    if isinstance(value, dict) and len(value) <= MAX_CONTAINER_ITEMS:
        result: Event = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("JSON key type")
            result[key] = _json(item, depth + 1)
        return result
    raise ValueError("invalid or oversized JSON")


@dataclass
class Warnings:
    callback: Callable[[str], None]
    emitted: int = 0

    def emit(self, line: int, reason: str) -> None:
        if self.emitted >= _MAX_WARNINGS:
            return
        self.emitted += 1
        message = (
            f"line {line}: {reason}"
            if self.emitted < _MAX_WARNINGS
            else f"line {line}: warning limit reached"
        )
        try:
            self.callback(message)
        except (OSError, RuntimeError, ValueError, TypeError, LookupError):
            # Ordinary callback failures cannot prevent valid subsequent records.
            return


def records(lines: Iterable[str], warnings: Warnings) -> Iterator[tuple[int, Event]]:
    for number, line in enumerate(lines, 1):
        try:
            if len(line) > MAX_JSONL_LINE_BYTES or len(line.encode("utf-8")) > MAX_JSONL_LINE_BYTES:
                warnings.emit(number, "line exceeds byte limit")
                continue
            raw = line.lstrip("\ufeff") if number == 1 else line
            if not raw.strip():
                continue
            decoded: object = json.loads(raw)
            yield number, obj(_json(decoded))
        except (ValueError, TypeError, RecursionError, OverflowError):
            warnings.emit(number, "invalid JSON object or bounded value")


@dataclass
class Tool:
    key: str
    name: str
    payload: JsonValue = None
    output: JsonValue = None
    started: datetime | None = None
    ended: datetime | None = None
    status: Literal["ok", "error", "incomplete"] = "incomplete"
    attributes: Event = field(default_factory=dict)


@dataclass
class Session:
    source: Source
    explicit: JsonValue
    line: int
    started: datetime | None
    initialized: bool = True
    context: JsonValue = None
    events: list[Event] = field(default_factory=list)
    size: int = 0
    rejected: bool = False
    incomplete: bool = False
    failed: bool = False
    inputs: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    tools: dict[str, Tool] = field(default_factory=dict)
    items: dict[str, Event] = field(default_factory=dict)
    item_starts: dict[str, datetime | None] = field(default_factory=dict)
    item_ends: dict[str, datetime | None] = field(default_factory=dict)
    input_tokens: int = 0
    output_tokens: int = 0
    delta_open: bool = False
    attributes: Event = field(default_factory=dict)

    def add(self, event: Event, line: int, warnings: Warnings) -> bool:
        if self.rejected:
            return False
        size = len(canonical(event).encode())
        if len(self.events) >= _MAX_EVENTS or self.size + size > _MAX_SESSION_BYTES:
            self.rejected = True
            warnings.emit(line, "session rejected: accumulation limit")
            return False
        self.events.append(event)
        self.size += size
        return True

    def finish(
        self,
        line: int,
        warnings: Warnings,
        *,
        ended: datetime | None = None,
        error: bool = False,
        complete: bool = False,
    ) -> TraceBundle | None:
        if self.rejected:
            return None
        missing = self.started is None or ended is None
        incomplete = self.incomplete or not self.initialized or not complete or missing
        attrs = dict(self.attributes)
        if missing:
            attrs["missing_timestamp"] = True
        if not self.inputs:
            attrs["user_input_unavailable"] = True
        if incomplete:
            warnings.emit(line, "incomplete session or missing timestamp")
            attrs["capture_incomplete"] = True
        trace_id = identity(
            self.source,
            ["trace", self.explicit]
            if self.explicit is not None
            else ["events", self.context, self.events],
        )
        root_id = identity(self.source, [trace_id, "root"])
        root = Span(
            trace_id=trace_id,
            span_id=root_id,
            name=f"{self.source.value} session",
            kind="agent",
            started_at=self.started or _EPOCH,
            ended_at=ended,
            status="error" if error else "incomplete" if incomplete else "ok",
            input_payload=scrub("\n".join(self.inputs)) if self.inputs else None,
            output_payload=scrub("\n".join(self.outputs)) if self.outputs else None,
            attributes=clean_object(attrs),
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            latency_ms=milliseconds(self.started, ended),
        )
        spans = [root]
        if len(self.tools) + 1 > MAX_TRACE_SPANS:
            warnings.emit(line, "session rejected: span limit")
            return None
        for tool in self.tools.values():
            attributes = dict(tool.attributes)
            if tool.started is None or tool.ended is None:
                attributes["missing_timestamp"] = True
            spans.append(
                Span(
                    trace_id=trace_id,
                    span_id=identity(self.source, [trace_id, "tool", tool.key]),
                    parent_span_id=root_id,
                    name=clean_text(tool.name),
                    kind="tool",
                    started_at=tool.started or _EPOCH,
                    ended_at=tool.ended,
                    status="incomplete"
                    if tool.status == "ok" and (tool.started is None or tool.ended is None)
                    else tool.status,
                    input_payload=scrub(tool.payload),
                    output_payload=scrub(tool.output),
                    attributes=clean_object(attributes),
                    input_tokens=0,
                    output_tokens=0,
                    latency_ms=milliseconds(tool.started, tool.ended),
                )
            )
        if any(span.status == "incomplete" for span in spans) and root.status == "ok":
            warnings.emit(line, "incomplete tool")
            root = root.model_copy(update={"status": "incomplete"})
            spans[0] = root
        return TraceBundle(
            trace=Trace(
                trace_id=trace_id,
                source=self.source,
                name=root.name,
                started_at=root.started_at,
                ended_at=root.ended_at,
                status=root.status,
                user_input=root.input_payload,
                output=root.output_payload,
                attributes=root.attributes,
                input_tokens=root.input_tokens,
                output_tokens=root.output_tokens,
                total_tokens=root.input_tokens + root.output_tokens,
                latency_ms=root.latency_ms,
                created_at=root.started_at,
            ),
            spans=spans,
        )
