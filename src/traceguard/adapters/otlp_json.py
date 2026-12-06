"""Fixture-verified OTLP JSON export lines with scopeSpans or legacy nesting.

Each line is an independent export, grouped by trace across its resource/scope
blocks. Split exports under the same identity are storage conflicts, not merges.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field

from traceguard.adapters import (
    _EPOCH,
    Event,
    Warnings,
    array,
    clean_object,
    clean_text,
    count,
    identity,
    milliseconds,
    obj,
    records,
    text,
    timestamp,
)
from traceguard.config import MAX_INGEST_TRACES, MAX_TRACE_SPANS
from traceguard.models import JsonValue, Source, Span, Trace, TraceBundle
from traceguard.scrubber import scrub


@dataclass
class _Group:
    spans: dict[str, Span] = field(default_factory=dict)
    rejected: bool = False


def _hex(value: JsonValue | None, length: int) -> str | None:
    if value is None or value == "":
        return None
    raw = text(value).strip().lower()
    if not re.fullmatch(f"[0-9a-f]{{{length}}}", raw):
        raise ValueError("invalid OTLP hex identity")
    return None if set(raw) == {"0"} else raw


def _value(value: JsonValue | None) -> JsonValue:
    data = obj(value)
    if len(data) != 1:
        raise ValueError("invalid typed attribute")
    kind, item = next(iter(data.items()))
    if kind == "stringValue":
        return text(item)
    if kind == "bytesValue":
        return scrub(base64.b64decode(text(item), validate=True))
    if kind == "intValue":
        if isinstance(item, str):
            if not re.fullmatch(r"-?[0-9]{1,19}", item):
                raise ValueError("invalid attribute integer")
            integer = int(item)
            if not -(1 << 63) <= integer < (1 << 63):
                raise ValueError("attribute integer overflow")
            return integer
        if type(item) is int and -(1 << 63) <= item < (1 << 63):
            return item
    if kind == "boolValue" and type(item) is bool:
        return item
    if kind == "doubleValue" and type(item) in (int, float):
        return item
    if kind == "arrayValue":
        return [_value(entry) for entry in array(obj(item).get("values", []))]
    if kind == "kvlistValue":
        return _attributes(obj(item).get("values", []))
    raise ValueError("unsupported typed attribute")


def _attributes(value: JsonValue | None) -> Event:
    result: Event = {}
    for entry in array(value):
        attribute = obj(entry)
        key = text(attribute.get("key"))
        if key in result:
            raise ValueError("duplicate attribute")
        result[key] = _value(attribute.get("value"))
    return result


def _links(value: JsonValue | None, line: int, warnings: Warnings) -> tuple[list[JsonValue], bool]:
    links: list[JsonValue] = []
    missing = False
    for entry in array(value):
        try:
            link = obj(entry)
            raw_trace = _hex(link.get("traceId"), 32)
            raw_span = _hex(link.get("spanId"), 16)
            if raw_trace is None or raw_span is None:
                raise ValueError("missing link identity")
            trace_id = identity(Source.OTLP, ["trace", raw_trace])
            links.append(
                {
                    "trace_id": trace_id,
                    "span_id": identity(Source.OTLP, [trace_id, raw_span]),
                    "attributes": _attributes(link.get("attributes", [])),
                }
            )
        except (ValueError, TypeError):
            missing = True
            warnings.emit(line, "unresolved OTLP link omitted")
    return links, missing


def _status(value: JsonValue | None) -> bool:
    if value is None:
        return False
    code = obj(value).get("code", 0)
    if type(code) not in (int, str) or code not in (
        0,
        1,
        2,
        "STATUS_CODE_UNSET",
        "STATUS_CODE_OK",
        "STATUS_CODE_ERROR",
    ):
        raise ValueError("invalid OTLP status")
    return code in (2, "STATUS_CODE_ERROR")


def _span(raw: Event, resource: Event, scope: Event, line: int, warnings: Warnings) -> Span:
    raw_trace = _hex(raw.get("traceId"), 32)
    raw_id = _hex(raw.get("spanId"), 16)
    raw_parent = _hex(raw.get("parentSpanId"), 16)
    trace_id = identity(
        Source.OTLP, ["trace", raw_trace] if raw_trace else ["missing_trace", raw, resource, scope]
    )
    span_id = identity(Source.OTLP, [trace_id, raw_id] if raw_id else [trace_id, "content", raw])
    parent = identity(Source.OTLP, [trace_id, raw_parent]) if raw_parent else None
    attrs = _attributes(raw.get("attributes", []))
    inputs = count(attrs.get("gen_ai.usage.input_tokens", 0))
    outputs = count(attrs.get("gen_ai.usage.output_tokens", 0))
    attrs["resource"] = resource
    attrs["scope"] = scope
    started = timestamp(raw.get("startTimeUnixNano"), nanos=True)
    ended = timestamp(raw.get("endTimeUnixNano"), nanos=True)
    links, missing_link = _links(raw.get("links", []), line, warnings)
    if links:
        attrs["links"] = links
    if missing_link:
        attrs["missing_link"] = True
    incomplete = (
        started is None or ended is None or raw_trace is None or raw_id is None or missing_link
    )
    if started is None or ended is None:
        attrs["missing_timestamp"] = True
    if raw_trace is None or raw_id is None:
        attrs["missing_source_identity"] = True
    if parent == span_id:
        parent = None
        attrs["parent_cycle"] = True
        incomplete = True
        warnings.emit(line, "OTLP self parent normalized to root")
    if incomplete:
        warnings.emit(line, "incomplete OTLP span: missing time or identity")
    operation = attrs.get("gen_ai.operation.name")
    kind = (
        {"chat": "llm", "execute_tool": "tool", "retrieval": "retrieval"}.get(operation, "other")
        if isinstance(operation, str)
        else "other"
    )
    return Span(
        trace_id=trace_id,
        span_id=span_id,
        parent_span_id=parent,
        name=clean_text(text(raw.get("name", "OTLP span"))),
        kind=kind,
        started_at=started or _EPOCH,
        ended_at=ended,
        status="error" if _status(raw.get("status")) else "incomplete" if incomplete else "ok",
        input_payload=scrub(attrs.get("gen_ai.prompt")),
        output_payload=scrub(attrs.get("gen_ai.completion")),
        attributes=clean_object(attrs),
        input_tokens=inputs,
        output_tokens=outputs,
        latency_ms=milliseconds(started, ended),
    )


def _normalize(group: _Group, line: int, warnings: Warnings) -> list[Span]:
    normalized = dict(group.spans)
    for key, span in tuple(normalized.items()):
        if span.parent_span_id is not None and span.parent_span_id not in normalized:
            warnings.emit(line, "missing OTLP parent normalized to root")
            normalized[key] = span.model_copy(
                update={
                    "parent_span_id": None,
                    "status": "error" if span.status == "error" else "incomplete",
                    "attributes": {**span.attributes, "missing_parent": True},
                }
            )
    visited: set[str] = set()
    for key in sorted(normalized):
        chain: set[str] = set()
        current: str | None = key
        while current is not None and current not in visited:
            if current in chain:
                span = normalized[current]
                normalized[current] = span.model_copy(
                    update={
                        "parent_span_id": None,
                        "status": "error" if span.status == "error" else "incomplete",
                        "attributes": {**span.attributes, "parent_cycle": True},
                    }
                )
                warnings.emit(line, "OTLP parent cycle normalized to root")
                break
            chain.add(current)
            current = normalized[current].parent_span_id
        visited.update(chain)
    return sorted(normalized.values(), key=lambda span: (span.started_at, span.span_id))


def _bundle(group: _Group, line: int, warnings: Warnings) -> TraceBundle:
    spans = _normalize(group, line, warnings)
    root = next(span for span in spans if span.parent_span_id is None)
    started = min(span.started_at for span in spans)
    ends = [span.ended_at for span in spans if span.ended_at is not None]
    ended = max(ends) if len(ends) == len(spans) else None
    inputs, outputs = (
        sum(span.input_tokens for span in spans),
        sum(span.output_tokens for span in spans),
    )
    return TraceBundle(
        trace=Trace(
            trace_id=root.trace_id,
            source=Source.OTLP,
            name=root.name,
            started_at=started,
            ended_at=ended,
            status="error"
            if any(span.status == "error" for span in spans)
            else "incomplete"
            if any(span.status == "incomplete" for span in spans)
            else "ok",
            user_input=root.input_payload,
            output=root.output_payload,
            attributes=clean_object(
                {"format": "otlp_json", "user_input_unavailable": root.input_payload is None}
            ),
            input_tokens=inputs,
            output_tokens=outputs,
            total_tokens=inputs + outputs,
            latency_ms=milliseconds(started, ended)
            if not any(span.attributes.get("missing_timestamp") for span in spans)
            else 0.0,
            created_at=started,
        ),
        spans=spans,
    )


def parse_lines(lines: Iterable[str], *, warn: Callable[[str], None]) -> Iterator[TraceBundle]:
    warnings = Warnings(warn)
    for line, event in records(lines, warnings):
        groups: dict[str, _Group] = {}
        export_rejected = False
        uncorrelated_invalid = False
        try:
            for resource_block in array(event.get("resourceSpans")):
                block = obj(resource_block)
                resource = _attributes(obj(block.get("resource", {})).get("attributes", []))
                scopes = [
                    *array(block.get("scopeSpans", [])),
                    *array(block.get("instrumentationLibrarySpans", [])),
                ]
                for scope_block in scopes:
                    scoped = obj(scope_block)
                    scope = obj(scoped.get("scope", scoped.get("instrumentationLibrary", {})))
                    for value in array(scoped.get("spans")):
                        try:
                            raw = obj(value)
                            span = _span(raw, resource, scope, line, warnings)
                            if span.trace_id not in groups and len(groups) >= MAX_INGEST_TRACES:
                                export_rejected = True
                                continue
                            group = groups.setdefault(span.trace_id, _Group())
                            if group.rejected:
                                continue
                            if (
                                span.span_id not in group.spans
                                and len(group.spans) >= MAX_TRACE_SPANS
                            ):
                                group.rejected = True
                                warnings.emit(line, "OTLP trace rejected: span limit")
                                continue
                            if span.span_id in group.spans and group.spans[span.span_id] != span:
                                group.rejected = True
                                warnings.emit(line, "OTLP trace rejected: conflicting span content")
                            group.spans[span.span_id] = span
                        except (ValueError, TypeError, OverflowError):
                            warnings.emit(line, "invalid OTLP span or usage")
                            try:
                                invalid_trace = _hex(obj(value).get("traceId"), 32)
                                if invalid_trace is None:
                                    raise ValueError("uncorrelated invalid span")
                                invalid_id = identity(Source.OTLP, ["trace", invalid_trace])
                                if invalid_id not in groups and len(groups) >= MAX_INGEST_TRACES:
                                    export_rejected = True
                                else:
                                    groups.setdefault(invalid_id, _Group()).rejected = True
                            except (ValueError, TypeError):
                                export_rejected = True
                                uncorrelated_invalid = True
                                warnings.emit(line, "uncorrelated invalid OTLP span")
            if export_rejected:
                warnings.emit(
                    line,
                    "OTLP export rejected: uncorrelated invalid span"
                    if uncorrelated_invalid
                    else "OTLP export rejected: trace limit",
                )
                continue
            for group in groups.values():
                if not group.rejected:
                    try:
                        yield _bundle(group, line, warnings)
                    except (ValueError, TypeError, OverflowError):
                        warnings.emit(line, "invalid OTLP trace")
        except (ValueError, TypeError, OverflowError):
            warnings.emit(line, "invalid or unsupported OTLP export")
