"""Synthetic contracts only; no producer release or live compatibility is claimed."""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from traceguard.adapters import Event, Format, array, obj
from traceguard.models import JsonValue, ReviewInput, Source, TraceBundle, TraceDetail
from traceguard.storage import Storage, close_all_storage, get_storage

STAMP = "2026-12-06T00:00:00Z"
END = "2026-12-06T00:00:01Z"
NS = "1796515200000000000"
SECRET = "sk-proj-" + "synthetic_canary_" * 4


def gemini_events() -> list[Event]:
    return [
        {"type": "init", "session_id": "session-1", "timestamp": STAMP},
        {"type": "message", "role": "user", "content": "question", "timestamp": STAMP},
        {"type": "message", "role": "assistant", "content": "Hello ", "delta": True},
        {
            "type": "tool_use",
            "tool_id": "tool-1",
            "tool_name": "lookup",
            "parameters": {"q": "query"},
            "timestamp": STAMP,
        },
        {
            "type": "tool_result",
            "tool_id": "tool-1",
            "output": "found",
            "status": "success",
            "timestamp": END,
        },
        {"type": "message", "role": "assistant", "content": "world", "delta": True},
        {
            "type": "result",
            "status": "success",
            "stats": {"input_tokens": 7, "output_tokens": 10},
            "timestamp": END,
        },
    ]


def codex_events() -> list[Event]:
    return [
        {"type": "thread.started", "thread_id": "thread-1", "timestamp": STAMP},
        {"type": "turn.started", "turn_id": "turn-1", "timestamp": STAMP},
        {
            "type": "item.completed",
            "item": {"id": "user-1", "type": "user_message", "text": "question"},
        },
        {
            "type": "item.started",
            "item": {
                "id": "command-1",
                "type": "command_execution",
                "command": "echo synthetic",
                "status": "in_progress",
            },
            "timestamp": STAMP,
        },
        {
            "type": "item.updated",
            "item": {"id": "command-1", "type": "command_execution", "aggregated_output": "part"},
        },
        {
            "type": "item.updated",
            "item": {"id": "command-1", "type": "command_execution", "aggregated_output": "part"},
        },
        {
            "type": "item.completed",
            "item": {
                "id": "command-1",
                "type": "command_execution",
                "aggregated_output": "complete",
                "exit_code": 0,
                "status": "completed",
            },
            "timestamp": END,
        },
        {
            "type": "item.completed",
            "item": {"id": "answer-1", "type": "agent_message", "text": "answer"},
        },
        {
            "type": "turn.completed",
            "turn_id": "turn-1",
            "usage": {"input_tokens": 7, "output_tokens": 10, "cached_input_tokens": 2},
            "timestamp": END,
        },
    ]


def otlp_events() -> list[Event]:
    parent = {
        "traceId": "A" * 32,
        "spanId": "B" * 16,
        "name": "chat",
        "startTimeUnixNano": NS,
        "endTimeUnixNano": str(int(NS) + 1_000_000_000),
        "status": {"code": 1},
        "attributes": [
            {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "2"}},
            {"key": "gen_ai.usage.output_tokens", "value": {"intValue": "3"}},
            {"key": "gen_ai.operation.name", "value": {"stringValue": "chat"}},
            {"key": "gen_ai.prompt", "value": {"stringValue": "question"}},
            {"key": "gen_ai.completion", "value": {"stringValue": "answer"}},
        ],
    }
    child = {
        "traceId": "a" * 32,
        "spanId": "c" * 16,
        "parentSpanId": "b" * 16,
        "name": "lookup",
        "startTimeUnixNano": NS,
        "endTimeUnixNano": str(int(NS) + 500_000_000),
        "attributes": [
            {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "5"}},
            {"key": "gen_ai.usage.output_tokens", "value": {"intValue": "7"}},
        ],
    }
    return [
        {
            "resourceSpans": [
                {
                    "resource": {
                        "attributes": [
                            {"key": "service.name", "value": {"stringValue": "synthetic"}}
                        ]
                    },
                    "scopeSpans": [{"scope": {"name": "fixture"}, "spans": [child, parent]}],
                }
            ]
        }
    ]


@pytest.fixture(autouse=True)
def cleanup() -> Iterator[None]:
    yield
    close_all_storage()


def parse(format: Format, events: list[Event]) -> tuple[list[TraceBundle], list[str]]:
    from traceguard.adapters import get_adapter

    warnings: list[str] = []
    bundles = list(
        get_adapter(format).parse_lines(
            (json.dumps(event) for event in events), warn=warnings.append
        )
    )
    return bundles, warnings


@pytest.mark.parametrize("format", ["otlp", "gemini", "codex"])
def test_locked_shapes_usage_and_durable_idempotence(format: Format, tmp_path: Path) -> None:
    events = {"otlp": otlp_events, "gemini": gemini_events, "codex": codex_events}[format]()
    bundles, warnings = parse(format, events)
    assert len(bundles) == 1 and not warnings
    bundle = bundles[0]
    assert (bundle.trace.input_tokens, bundle.trace.output_tokens, bundle.trace.total_tokens) == (
        7,
        10,
        17,
    )
    assert bundle.trace.user_input == "question"
    assert bundle.trace.output == ("Hello world" if format == "gemini" else "answer")
    assert len(bundle.spans) == 2
    if format != "otlp":
        root = next(span for span in bundle.spans if span.parent_span_id is None)
        assert (root.input_tokens, root.output_tokens) == (7, 10)
        assert (
            next(span for span in bundle.spans if span.parent_span_id is not None).input_tokens == 0
        )
    store = get_storage(tmp_path / "real.db")
    assert store.insert_bundle(bundle)
    review = store.save_review(bundle.trace.trace_id, ReviewInput(label="GOOD", notes="preserve"))
    again, _ = parse(format, events)
    assert sum(store.insert_bundle(item) for item in again) == 0
    detail = store.get_trace(bundle.trace.trace_id)
    assert detail is not None and detail.review == review and store.list_traces().total == 1


@pytest.mark.parametrize("terminal", ["turn.failed", "error"])
def test_codex_failure_events_are_locked(terminal: str) -> None:
    events = codex_events()[:2] + [
        {"type": terminal, "message": SECRET, "error": {"message": SECRET}, "timestamp": END}
    ]
    bundles, warnings = parse("codex", events)
    assert len(bundles) == 1 and bundles[0].trace.status == "error"
    assert SECRET not in bundles[0].model_dump_json() + "".join(warnings)


def test_codex_tool_item_shape_is_locked() -> None:
    events = codex_events()
    events.insert(
        -1,
        {
            "type": "item.completed",
            "timestamp": END,
            "item": {
                "id": "tool-2",
                "type": "mcp_tool_call",
                "server": "local",
                "tool": "lookup",
                "arguments": {"q": "query"},
                "result": "found",
                "status": "completed",
            },
        },
    )
    bundles, _ = parse("codex", events)
    assert len(bundles[0].spans) == 3
    assert any(span.kind == "tool" and span.output_payload == "found" for span in bundles[0].spans)


def test_otlp_legacy_nesting_and_typed_attributes_are_locked() -> None:
    event = otlp_events()[0]
    resource = obj(array(event["resourceSpans"])[0])
    resource["instrumentationLibrarySpans"] = resource.pop("scopeSpans")
    scoped = obj(array(resource["instrumentationLibrarySpans"])[0])
    child = obj(array(scoped["spans"])[0])
    attrs = array(child["attributes"])
    attrs.extend(
        [
            {"key": "boolean", "value": {"boolValue": True}},
            {"key": "number", "value": {"doubleValue": 1.5}},
            {"key": "array", "value": {"arrayValue": {"values": [{"stringValue": "one"}]}}},
            {
                "key": "object",
                "value": {
                    "kvlistValue": {"values": [{"key": "nested", "value": {"intValue": "3"}}]}
                },
            },
            {"key": "bytes", "value": {"bytesValue": "YWJj"}},
        ]
    )
    bundles, warnings = parse("otlp", [event])
    assert len(bundles) == 1 and not warnings
    child = next(span for span in bundles[0].spans if span.parent_span_id is not None)
    assert {
        key: child.attributes[key] for key in ("boolean", "number", "array", "object", "bytes")
    } == {
        "boolean": True,
        "number": 1.5,
        "array": ["one"],
        "object": {"nested": 3},
        "bytes": "[UNSUPPORTED]",
    }


def spans(event: Event) -> list[Event]:
    resource = obj(array(event["resourceSpans"])[0])
    scope = obj(array(resource["scopeSpans"])[0])
    return [obj(value) for value in array(scope["spans"])]


def reverse_keys(value: JsonValue) -> JsonValue:
    if isinstance(value, dict):
        return {key: reverse_keys(item) for key, item in reversed(list(value.items()))}
    if isinstance(value, list):
        return [reverse_keys(item) for item in value]
    return value


@pytest.mark.parametrize("format", ["otlp", "gemini", "codex"])
@pytest.mark.parametrize("missing_ids", [False, True])
def test_move_rename_key_order_and_missing_identity_stability(
    format: Format, missing_ids: bool, tmp_path: Path
) -> None:
    from traceguard.adapters import get_adapter

    events = {"otlp": otlp_events, "gemini": gemini_events, "codex": codex_events}[format]()
    if missing_ids:
        if format == "otlp":
            for span in spans(events[0]):
                span.pop("traceId")
                span.pop("spanId")
        else:
            for event in events:
                for key in ("session_id", "thread_id", "turn_id"):
                    event.pop(key, None)
    first = tmp_path / "original.jsonl"
    first.write_text("\n".join(json.dumps(event) for event in events))
    warnings: list[str] = []
    with first.open() as lines:
        initial = list(get_adapter(format).parse_lines(lines, warn=warnings.append))
    assert initial
    moved = tmp_path / "renamed.jsonl"
    first.rename(moved)
    moved.write_text("\n".join(json.dumps(reverse_keys(event)) for event in events))
    with moved.open() as lines:
        subsequent = list(get_adapter(format).parse_lines(lines, warn=warnings.append))
    assert initial == subsequent
    store = get_storage(tmp_path / "stable.db")
    for bundle in initial:
        assert store.insert_bundle(bundle)
        store.save_review(bundle.trace.trace_id, ReviewInput(label="GOOD", notes="human"))
    assert sum(store.insert_bundle(bundle) for bundle in subsequent) == 0
    for bundle in subsequent:
        detail = store.get_trace(bundle.trace.trace_id)
        assert detail is not None and detail.review is not None
        assert detail.review.notes == "human"
    if missing_ids:
        if format == "otlp":
            assert warnings and all(bundle.trace.status == "incomplete" for bundle in initial)
        else:
            assert all(bundle.trace.status == "ok" for bundle in initial)


@pytest.mark.parametrize("format", ["otlp", "gemini", "codex"])
def test_jsonl_recovery_bom_crlf_and_warning_privacy(format: Format) -> None:
    from traceguard.adapters import get_adapter

    events = {"otlp": otlp_events, "gemini": gemini_events, "codex": codex_events}[format]()
    lines = [
        "\ufeff\r\n",
        "\n",
        json.dumps(events[0]) + "\r\n",
        "{" + SECRET,
        "[]",
        "17",
        json.dumps({"type": SECRET}),
        *[json.dumps(event) for event in events[1:]],
    ]
    warnings: list[str] = []
    bundles = list(get_adapter(format).parse_lines(iter(lines), warn=warnings.append))
    assert bundles and len(warnings) >= 4
    assert all(warning.startswith("line ") for warning in warnings)
    assert SECRET not in "".join(warnings)


@pytest.mark.parametrize("format", ["otlp", "gemini", "codex"])
def test_oversized_unicode_lines_and_nonfinite_json_are_rejected(format: Format) -> None:
    from traceguard.adapters import get_adapter
    from traceguard.config import MAX_JSONL_LINE_BYTES

    warnings: list[str] = []
    lines = [
        json.dumps({"x": "界" * (MAX_JSONL_LINE_BYTES // 2)}, ensure_ascii=False),
        '{"x":NaN}',
        '{"x":Infinity}',
        "{" * 2000,
    ]
    assert list(get_adapter(format).parse_lines(lines, warn=warnings.append)) == []
    assert len(warnings) == 4


@pytest.mark.parametrize("format", ["otlp", "gemini", "codex"])
def test_warning_limit_and_failing_callback(
    format: Format, monkeypatch: pytest.MonkeyPatch
) -> None:
    from traceguard import adapters

    monkeypatch.setattr(adapters, "_MAX_WARNINGS", 3)
    warnings: list[str] = []
    assert list(adapters.get_adapter(format).parse_lines(["bad"] * 20, warn=warnings.append)) == []
    assert len(warnings) == 3 and "warning limit reached" in warnings[-1]

    def fail(message: str) -> None:
        raise RuntimeError("callback-private-canary")

    events = {"otlp": otlp_events, "gemini": gemini_events, "codex": codex_events}[format]()
    lines = ["bad", *[json.dumps(event) for event in events]]
    assert len(list(adapters.get_adapter(format).parse_lines(lines, warn=fail))) == 1


def test_gemini_interleaved_sessions_aliases_and_final_snapshot() -> None:
    events = gemini_events()
    events.insert(1, {"type": "init", "session_id": "session-2", "time": STAMP})
    for event in events:
        if event.get("session_id") != "session-2":
            event["session_id"] = "session-1"
    events.insert(
        -1,
        {
            "type": "message",
            "session_id": "session-1",
            "role": "assistant",
            "content": "final snapshot",
            "delta": False,
        },
    )
    events += [
        {"type": "message", "session_id": "session-2", "role": "user", "content": "other"},
        {
            "type": "result",
            "session_id": "session-2",
            "time": END,
            "status": "success",
            "stats": {"tokens": {"inputTokens": 2, "outputTokens": 3}},
        },
    ]
    bundles, warnings = parse("gemini", events)
    assert len(bundles) == 2 and not warnings
    assert bundles[0].trace.output == "final snapshot"
    assert sorted(bundle.trace.total_tokens for bundle in bundles) == [5, 17]


@pytest.mark.parametrize("format", ["gemini", "codex"])
def test_unfinished_eof_and_unavailable_input_are_explicit(format: Format) -> None:
    events = gemini_events()[:1] if format == "gemini" else codex_events()[:2]
    bundles, warnings = parse(format, events)
    assert len(bundles) == 1 and bundles[0].trace.status == "incomplete"
    assert bundles[0].trace.user_input is None
    assert bundles[0].trace.attributes["user_input_unavailable"] is True
    assert warnings


@pytest.mark.parametrize("format", ["gemini", "codex"])
def test_epoch_missing_timestamps_and_multiple_session_boundaries(format: Format) -> None:
    first = gemini_events() if format == "gemini" else codex_events()
    second = copy.deepcopy(first)
    for event in first:
        event.pop("timestamp", None)
    for event in second:
        for key in ("session_id", "thread_id", "turn_id"):
            if key in event:
                event[key] = str(event[key]) + "-other"
    bundles, warnings = parse(format, first + second)
    assert len(bundles) == 2
    assert bundles[0].trace.started_at.year == 1970
    assert bundles[0].trace.status == "incomplete"
    assert bundles[1].trace.status == "ok"
    assert warnings


@pytest.mark.parametrize("format", ["gemini", "codex"])
@pytest.mark.parametrize("bad", [True, -1, "17", 1.5, 1 << 64])
def test_bad_usage_marks_import_incomplete_and_warns(format: Format, bad: JsonValue) -> None:
    events = gemini_events() if format == "gemini" else codex_events()
    terminal = events[-1]
    terminal["stats" if format == "gemini" else "usage"] = {"input_tokens": bad, "output_tokens": 2}
    bundles, warnings = parse(format, events)
    assert len(bundles) == 1 and bundles[0].trace.status == "incomplete" and warnings
    assert bundles[0].trace.total_tokens == 0


@pytest.mark.parametrize("format", ["gemini", "codex"])
def test_raw_payloads_keys_and_errors_never_leave_adapter(format: Format) -> None:
    events = gemini_events() if format == "gemini" else codex_events()
    for event in events:
        if format == "gemini" and event["type"] == "tool_use":
            event["parameters"] = {"person@example.com": SECRET}
        if format == "codex" and event["type"] == "item.started":
            obj(event["item"])["command"] = SECRET
    bundles, warnings = parse(format, events)
    raw = "".join(bundle.model_dump_json() for bundle in bundles) + "".join(warnings)
    assert "[REDACTED]" in raw and SECRET not in raw and "person@example.com" not in raw


@pytest.mark.parametrize("format", ["gemini", "codex"])
def test_session_event_overflow_rejects_and_recovers(
    format: Format, monkeypatch: pytest.MonkeyPatch
) -> None:
    from traceguard import adapters

    monkeypatch.setattr(adapters, "_MAX_EVENTS", 2)
    events = gemini_events() if format == "gemini" else codex_events()
    bundles, warnings = parse(format, events)
    assert not bundles and any("accumulation limit" in warning for warning in warnings)


@pytest.mark.parametrize("format", ["gemini", "codex"])
def test_session_byte_overflow_rejects(format: Format, monkeypatch: pytest.MonkeyPatch) -> None:
    from traceguard import adapters

    monkeypatch.setattr(adapters, "_MAX_SESSION_BYTES", 10)
    events = gemini_events() if format == "gemini" else codex_events()
    bundles, warnings = parse(format, events)
    assert not bundles and any("accumulation limit" in warning for warning in warnings)


@pytest.mark.parametrize("format", ["gemini", "codex"])
def test_changed_content_under_explicit_identity_conflicts(format: Format, tmp_path: Path) -> None:
    from traceguard.storage import ConflictError

    events = gemini_events() if format == "gemini" else codex_events()
    original, _ = parse(format, events)
    if format == "gemini":
        events[1]["content"] = "changed input"
    else:
        obj(events[2]["item"])["text"] = "changed input"
    changed, _ = parse(format, events)
    store = get_storage(tmp_path / "conflict.db")
    store.insert_bundle(original[0])
    assert changed[0].trace.trace_id == original[0].trace.trace_id
    with pytest.raises(ConflictError):
        store.insert_bundle(changed[0])


def test_codex_missing_turn_id_is_scoped_by_thread_and_content() -> None:
    first = codex_events()
    for event in first:
        event.pop("turn_id", None)
    second = copy.deepcopy(first)
    second[0]["thread_id"] = "different-thread"
    a, _ = parse("codex", first)
    b, _ = parse("codex", second)
    assert a[0].trace.trace_id != b[0].trace.trace_id
    repeated, _ = parse("codex", first + first)
    assert len(repeated) == 2 and repeated[0] == repeated[1]


def test_gemini_orphan_and_failed_tool_results() -> None:
    events = gemini_events()
    events = [event for event in events if event["type"] != "tool_use"]
    next(event for event in events if event["type"] == "tool_result")["status"] = "error"
    bundles, warnings = parse("gemini", events)
    assert len(bundles) == 1 and bundles[0].trace.status == "incomplete" and warnings
    assert any(
        span.status == "error" and span.attributes.get("orphan_tool") for span in bundles[0].spans
    )


@pytest.mark.parametrize("failure", ["orphan", "cycle", "self"])
def test_otlp_parent_normalization_never_breaks_membership(failure: str) -> None:
    events = otlp_events()
    child, parent = spans(events[0])
    if failure == "orphan":
        child["parentSpanId"] = "d" * 16
    elif failure == "cycle":
        parent["parentSpanId"] = child["spanId"]
    else:
        child["parentSpanId"] = child["spanId"]
    bundles, warnings = parse("otlp", events)
    assert len(bundles) == 1 and warnings and bundles[0].trace.status == "incomplete"
    assert any(span.parent_span_id is None for span in bundles[0].spans)


@pytest.mark.parametrize("bad_field", ["traceId", "spanId", "startTimeUnixNano", "usage"])
def test_otlp_bad_span_never_claims_complete_trace(bad_field: str) -> None:
    events = otlp_events()
    child = spans(events[0])[0]
    if bad_field == "usage":
        child["attributes"] = [{"key": "gen_ai.usage.input_tokens", "value": {"intValue": "-1"}}]
    else:
        child[bad_field] = SECRET
    bundles, warnings = parse("otlp", events)
    assert warnings and all(bundle.trace.status != "ok" for bundle in bundles)
    assert SECRET not in "".join(warnings)


def test_otlp_valid_trace_survives_neighboring_invalid_trace() -> None:
    events = otlp_events()
    resource = obj(array(events[0]["resourceSpans"])[0])
    scoped = obj(array(resource["scopeSpans"])[0])
    bad = copy.deepcopy(spans(events[0])[0])
    bad["traceId"] = "e" * 32
    bad["startTimeUnixNano"] = "bad"
    array(scoped["spans"]).append(bad)
    bundles, warnings = parse("otlp", events)
    assert len(bundles) == 1 and bundles[0].trace.total_tokens == 17 and warnings


def test_line_reader_does_not_read_entire_stream() -> None:
    from traceguard.adapters import get_adapter

    class Lines:
        def __iter__(self) -> Iterator[str]:
            yield json.dumps(otlp_events()[0])
            raise AssertionError("eagerly consumed later lines")

    warnings: list[str] = []
    parsed = get_adapter("otlp").parse_lines(Lines(), warn=warnings.append)
    assert next(parsed).trace.total_tokens == 17
    parsed.close()


def test_unknown_format_is_an_explicit_error() -> None:
    from traceguard.adapters import get_adapter

    with pytest.raises(ValueError, match="Unsupported adapter"):
        get_adapter(**{"format": "unsupported"})


@pytest.mark.parametrize("format", ["gemini", "codex"])
def test_standalone_ungroupable_events_are_incomplete(format: Format) -> None:
    event: Event = (
        {"type": "tool_result", "output": "orphan", "status": "success"}
        if format == "gemini"
        else {"type": "item.completed", "item": {"type": "agent_message", "text": "answer"}}
    )
    bundles, warnings = parse(format, [event])
    assert len(bundles) == 1 and warnings and bundles[0].trace.status == "incomplete"
    assert bundles[0].trace.user_input is None
    assert bundles[0].trace.started_at.year == 1970


def test_codex_multiple_turns_message_snapshots_and_failed_command() -> None:
    first = codex_events()
    first.insert(-1, {"type": "item.updated", "item": {"id": "answer-1", "text": "final answer"}})
    obj(first[6]["item"])["exit_code"] = 1
    second = codex_events()[1:]
    second[0]["turn_id"] = "second-turn"
    second[-1]["turn_id"] = "second-turn"
    bundles, warnings = parse("codex", first + second)
    assert len(bundles) == 2 and not warnings
    assert bundles[0].trace.output == "final answer"
    assert any(span.status == "error" for span in bundles[0].spans)
    assert all(bundle.trace.total_tokens == 17 for bundle in bundles)
    assert bundles[0].trace.trace_id != bundles[1].trace.trace_id


def test_codex_bad_item_is_skipped_without_losing_valid_items() -> None:
    events = codex_events()
    events.insert(-1, {"type": "item.completed", "item": {"id": "bad", "type": "mcp_tool_call"}})
    events.insert(
        -1,
        {"type": "item.updated", "item": {"id": "answer-1", "type": "agent_message", "text": 123}},
    )
    bundles, warnings = parse("codex", events)
    assert len(bundles) == 1 and warnings and bundles[0].trace.status == "incomplete"
    assert bundles[0].trace.output == "answer" and bundles[0].trace.total_tokens == 17


@pytest.mark.parametrize("format", ["gemini", "codex"])
def test_unsupported_payload_shapes_warn_and_preserve_valid_following_stream(
    format: Format,
) -> None:
    events = gemini_events() if format == "gemini" else codex_events()
    unsupported: Event = (
        {"type": "message", "role": "assistant", "content": {"text": SECRET}}
        if format == "gemini"
        else {"type": "item.completed", "item": {"id": "bad", "type": "reasoning", "text": SECRET}}
    )
    bundles, warnings = parse(format, [unsupported, *events])
    assert bundles and bundles[-1].trace.output == (
        "Hello world" if format == "gemini" else "answer"
    )
    assert warnings and SECRET not in "".join(warnings)


@pytest.mark.parametrize("format", ["gemini", "codex"])
def test_rejected_session_does_not_poison_next_session(
    format: Format, monkeypatch: pytest.MonkeyPatch
) -> None:
    from traceguard import adapters

    first = gemini_events() if format == "gemini" else codex_events()
    second = copy.deepcopy(first)
    for event in second:
        for key in ("session_id", "thread_id", "turn_id"):
            if key in event:
                event[key] = str(event[key]) + "-next"
    limit = len(first) - (1 if format == "codex" else 0)
    monkeypatch.setattr(adapters, "_MAX_EVENTS", limit)
    first.insert(-1, copy.deepcopy(first[2]))
    bundles, warnings = parse(format, first + second)
    assert len(bundles) == 1 and bundles[0].trace.status == "ok"
    assert any("accumulation limit" in warning for warning in warnings)


def test_gemini_active_session_limit_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    from traceguard.adapters import gemini_cli

    monkeypatch.setattr(gemini_cli, "MAX_INGEST_TRACES", 1)
    events: list[Event] = [
        {"type": "init", "session_id": "one", "timestamp": STAMP},
        {"type": "init", "session_id": "two", "timestamp": STAMP},
        {
            "type": "result",
            "session_id": "two",
            "timestamp": END,
            "status": "success",
            "stats": {"input_tokens": 1, "output_tokens": 2},
        },
        {
            "type": "result",
            "session_id": "one",
            "timestamp": END,
            "status": "success",
            "stats": {"input_tokens": 1, "output_tokens": 2},
        },
    ]
    bundles, warnings = parse("gemini", events)
    assert len(bundles) == 1 and bundles[0].trace.total_tokens == 3
    assert any("active session limit" in warning for warning in warnings)


@pytest.mark.parametrize("limit", ["spans", "traces"])
def test_otlp_export_limits_reject_without_partial_success(
    limit: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from traceguard.adapters import otlp_json

    events = otlp_events()
    if limit == "spans":
        monkeypatch.setattr(otlp_json, "MAX_TRACE_SPANS", 1)
    else:
        monkeypatch.setattr(otlp_json, "MAX_INGEST_TRACES", 1)
        spans(events[0])[0]["traceId"] = "d" * 32
    bundles, warnings = parse("otlp", events)
    assert not bundles and any("limit" in warning for warning in warnings)


def test_otlp_duplicate_normalized_ids_deduplicate_and_changed_spans_reject() -> None:
    events = otlp_events()
    resource = obj(array(events[0]["resourceSpans"])[0])
    scoped = obj(array(resource["scopeSpans"])[0])
    duplicate = copy.deepcopy(spans(events[0])[1])
    duplicate["traceId"] = "a" * 32
    duplicate["spanId"] = "b" * 16
    array(scoped["spans"]).append(duplicate)
    bundles, warnings = parse("otlp", events)
    assert len(bundles) == 1 and len(bundles[0].spans) == 2 and not warnings
    duplicate["name"] = "conflicting name"
    bundles, warnings = parse("otlp", events)
    assert not bundles and any("conflicting" in warning for warning in warnings)


@pytest.mark.parametrize("code", [True, 1.0, "wrong"])
def test_otlp_bad_status_types_are_rejected(code: JsonValue) -> None:
    events = otlp_events()
    spans(events[0])[0]["status"] = {"code": code}
    bundles, warnings = parse("otlp", events)
    assert not bundles and warnings


@pytest.mark.parametrize("format", ["gemini", "codex"])
def test_explicit_identity_whitespace_normalizes(format: Format) -> None:
    events = gemini_events() if format == "gemini" else codex_events()
    original, _ = parse(format, events)
    for event in events:
        for key in ("session_id", "thread_id", "turn_id"):
            if key in event:
                event[key] = "  " + str(event[key]) + "  "
    changed, _ = parse(format, events)
    assert original == changed


def test_otlp_error_status_and_missing_times_are_truthful() -> None:
    events = otlp_events()
    spans(events[0])[0]["status"] = {"code": "STATUS_CODE_ERROR"}
    spans(events[0])[0].pop("startTimeUnixNano")
    bundles, warnings = parse("otlp", events)
    assert len(bundles) == 1 and bundles[0].trace.status == "error" and warnings
    assert bundles[0].trace.latency_ms == 0
    assert any(span.attributes.get("missing_timestamp") for span in bundles[0].spans)


def test_otlp_links_use_hashed_scoped_identities_and_scrubbed_attributes() -> None:
    events = otlp_events()
    child, parent = spans(events[0])
    child["links"] = [
        {
            "traceId": parent["traceId"],
            "spanId": parent["spanId"],
            "attributes": [{"key": "secret", "value": {"stringValue": SECRET}}],
        },
        {"traceId": "f" * 32, "spanId": "1" * 16},
    ]
    bundles, warnings = parse("otlp", events)
    assert len(bundles) == 1 and not warnings
    linked = next(span for span in bundles[0].spans if span.parent_span_id is not None)
    links = array(linked.attributes["links"])
    local = obj(links[0])
    assert local["trace_id"] == bundles[0].trace.trace_id
    assert local["span_id"] == linked.parent_span_id
    assert obj(local["attributes"])["secret"] == "[REDACTED]"
    assert "f" * 32 not in json.dumps(links)


def test_unresolved_otlp_link_marks_capture_incomplete() -> None:
    events = otlp_events()
    spans(events[0])[0]["links"] = [{"spanId": "1" * 16}]
    bundles, warnings = parse("otlp", events)
    assert len(bundles) == 1 and warnings and bundles[0].trace.status == "incomplete"
    assert any(span.attributes.get("missing_link") for span in bundles[0].spans)


@pytest.mark.parametrize("shape", ["failed", "error", "mcp", "legacy"])
def test_secondary_shapes_preserve_reviews_on_real_sqlite_reingestion(
    shape: str, tmp_path: Path
) -> None:
    format: Format = "otlp" if shape == "legacy" else "codex"
    events = otlp_events() if format == "otlp" else codex_events()
    if shape == "legacy":
        resource = obj(array(events[0]["resourceSpans"])[0])
        resource["instrumentationLibrarySpans"] = resource.pop("scopeSpans")
    elif shape in ("failed", "error"):
        events[-1]["type"] = "turn.failed" if shape == "failed" else "error"
        events[-1]["error"] = {"message": SECRET}
    else:
        events.insert(
            -1,
            {
                "type": "item.completed",
                "timestamp": END,
                "item": {
                    "id": "mcp",
                    "type": "mcp_tool_call",
                    "tool": "lookup",
                    "arguments": None,
                    "result": "found",
                    "status": "completed",
                },
            },
        )
    bundles, _ = parse(format, events)
    assert bundles
    store = get_storage(tmp_path / "secondary.db")
    reviews: dict[str, ReviewInput] = {}
    for bundle in bundles:
        assert store.insert_bundle(bundle)
        review = ReviewInput(label="BAD", notes="human decision")
        store.save_review(bundle.trace.trace_id, review)
        reviews[bundle.trace.trace_id] = review
    again, _ = parse(format, events)
    assert sum(store.insert_bundle(bundle) for bundle in again) == 0
    for bundle in again:
        detail = store.get_trace(bundle.trace.trace_id)
        assert detail is not None and detail.review is not None
        assert detail.review.notes == reviews[bundle.trace.trace_id].notes


def test_codex_error_followed_by_failed_terminal_remains_one_turn() -> None:
    events = codex_events()
    events.insert(-1, {"type": "error", "message": SECRET, "timestamp": END})
    events[-1]["type"] = "turn.failed"
    bundles, warnings = parse("codex", events)
    assert len(bundles) == 1 and bundles[0].trace.status == "error"
    assert bundles[0].trace.total_tokens == 17
    assert SECRET not in bundles[0].model_dump_json() + "".join(warnings)


def _seed_details(storage: Storage) -> list[TraceDetail]:
    result: list[TraceDetail] = []
    for summary in storage.list_traces(source=Source.SEED, limit=200).items:
        detail = storage.get_trace(summary.trace_id)
        assert detail is not None
        result.append(detail)
    return result


def _content_rules_pass(output: str, review: ReviewInput) -> bool:
    return all(rule in output for rule in review.must_contain) and all(
        rule not in output for rule in review.must_not_contain
    )


def _seed_exportable(detail: TraceDetail) -> bool:
    review = detail.review
    if (
        review is None
        or review.label != "BAD"
        or not isinstance(detail.trace.output, str)
        or review.corrected_output is None
        or not review.corrected_output.strip()
        or not (review.must_contain or review.must_not_contain)
    ):
        return False
    return _content_rules_pass(review.corrected_output, review) and not _content_rules_pass(
        detail.trace.output, review
    )


def test_seed_composition_counts_and_repeat_preserve_manual_review(tmp_path: Path) -> None:
    from collections import Counter

    from traceguard.seed import seed_demo

    storage = get_storage(tmp_path / "demo.db")
    assert not storage.path.exists()
    first = seed_demo(storage)
    assert first.model_dump() == {"inserted": 15, "duplicates": 0, "warnings": []}
    captured = _seed_details(storage)
    assert len(captured) == 15 and len({item.trace.trace_id for item in captured}) == 15
    assert Counter(
        item.review.label if item.review is not None else "UNREVIEWED" for item in captured
    ) == {"GOOD": 5, "BAD": 7, "UNREVIEWED": 3}
    assert sum(len(item.spans) for item in captured) == 37
    assert all(item.trace.source == Source.SEED and not item.judge_runs for item in captured)
    target = next(
        item for item in captured if item.review is not None and item.review.label == "BAD"
    )
    manual = storage.save_review(
        target.trace.trace_id,
        ReviewInput(label="GOOD", notes="Human reassessment; preserve this edit."),
    )
    snapshot = [item.model_dump_json() for item in _seed_details(storage)]
    second = seed_demo(storage)
    assert second.model_dump() == {"inserted": 0, "duplicates": 15, "warnings": []}
    after = storage.get_trace(target.trace.trace_id)
    assert after is not None and after.review == manual
    assert [item.model_dump_json() for item in _seed_details(storage)] == snapshot


def test_seed_exactly_three_bad_corrections_satisfy_full_export_predicate(tmp_path: Path) -> None:
    from traceguard.seed import seed_demo

    storage = get_storage(tmp_path / "eligibility.db")
    seed_demo(storage)
    captured = _seed_details(storage)
    eligible = [item for item in captured if _seed_exportable(item)]
    assert {item.trace.attributes["scenario"] for item in eligible} == {
        "policy-hallucination",
        "empty-retrieval",
        "tool-argument-error",
    }
    for item in eligible:
        review = item.review
        assert review is not None and isinstance(review.corrected_output, str)
        assert isinstance(item.trace.output, str)
        assert _content_rules_pass(review.corrected_output, review)
        assert not _content_rules_pass(item.trace.output, review)
    ineligible = {
        item.trace.attributes["scenario"]
        for item in captured
        if item.review is not None and item.review.label == "BAD" and not _seed_exportable(item)
    }
    assert ineligible == {
        "provider-timeout",
        "slow-correct",
        "structured-response",
        "malformed-json",
    }
    slow = next(item for item in captured if item.trace.attributes["scenario"] == "slow-correct")
    assert slow.review is not None and slow.review.max_latency_ms == 250
    assert (
        slow.trace.latency_ms == 1250
        and not slow.review.must_contain
        and not slow.review.must_not_contain
    )


def test_seed_two_fresh_databases_are_identical_except_review_updated_at(tmp_path: Path) -> None:
    from traceguard.seed import seed_demo

    first, second = (get_storage(tmp_path / name) for name in ("one.db", "two.db"))
    seed_demo(first)
    seed_demo(second)
    left = [
        item.model_dump_json(exclude={"review": {"updated_at"}}) for item in _seed_details(first)
    ]
    right = [
        item.model_dump_json(exclude={"review": {"updated_at"}}) for item in _seed_details(second)
    ]
    assert left == right
    assert all(
        item.trace.started_at.year == 2026 and item.trace.started_at.month == 1
        for item in _seed_details(first)
    )
    assert all(item.trace.trace_id.startswith("seed:") for item in _seed_details(first))


def test_seed_usage_status_timing_and_unicode_are_coherent(tmp_path: Path) -> None:
    from traceguard.seed import seed_demo

    storage = get_storage(tmp_path / "coherent.db")
    seed_demo(storage)
    captured = _seed_details(storage)
    for item in captured:
        assert item.trace.input_tokens == sum(span.input_tokens for span in item.spans)
        assert item.trace.output_tokens == sum(span.output_tokens for span in item.spans)
        assert item.trace.total_tokens == item.trace.input_tokens + item.trace.output_tokens
        root = next(span for span in item.spans if span.parent_span_id is None)
        assert item.trace.latency_ms == root.latency_ms
        assert root.started_at == item.trace.started_at
        for span in item.spans:
            if span.ended_at is not None:
                assert (span.ended_at - span.started_at).total_seconds() * 1000 == span.latency_ms
                assert item.trace.ended_at is not None and span.ended_at <= item.trace.ended_at
    usage = next(
        item for item in captured if item.trace.attributes["scenario"] == "multi-span-usage"
    )
    root = next(span for span in usage.spans if span.parent_span_id is None)
    assert (root.input_tokens, root.output_tokens) == (2, 3)
    assert (usage.trace.input_tokens, usage.trace.output_tokens, usage.trace.total_tokens) == (
        7,
        10,
        17,
    )
    retry = next(
        item for item in captured if item.trace.attributes["scenario"] == "retry-recovered"
    )
    assert retry.trace.status == "ok" and any(span.status == "error" for span in retry.spans)
    incomplete = next(
        item for item in captured if item.trace.attributes["scenario"] == "incomplete-session"
    )
    assert incomplete.trace.status == "incomplete" and incomplete.trace.ended_at is None
    assert all(span.ended_at is None for span in incomplete.spans)
    unicode = next(
        item for item in captured if item.trace.attributes["scenario"] == "unicode-summary"
    )
    assert (
        isinstance(unicode.trace.output, str)
        and "café" in unicode.trace.output
        and "🌱" in unicode.trace.output
        and "संक्षेप" in unicode.trace.output
    )
    assert {span.kind for item in captured for span in item.spans} >= {
        "agent",
        "llm",
        "retrieval",
        "tool",
    }
    assert min(item.trace.latency_ms for item in captured) == 38
    assert max(item.trace.latency_ms for item in captured) == 10020


def test_seed_pii_sensitive_keys_and_malformed_text_survive_safe_persistence(
    tmp_path: Path,
) -> None:
    from traceguard.seed import seed_demo

    storage = get_storage(tmp_path / "private-demo.db")
    seed_demo(storage)
    captured = _seed_details(storage)
    canaries = (
        "demo.person@example.com",
        "+91 98765 43210",
        "sk-proj-synthetic_demo_key_synthetic_demo_key",
        "fictional-demo-only",
    )
    with storage._connection() as connection:
        rows = [
            tuple(row)
            for table in ("traces", "spans", "reviews")
            for row in connection.execute(f"SELECT * FROM {table}")
        ]
        wal = storage.path.with_name(storage.path.name + "-wal")
        assert wal.is_file() and wal.stat().st_size > 0
        raw = repr(rows).encode() + storage.path.read_bytes() + wal.read_bytes()
    assert all(canary.encode() not in raw for canary in canaries)
    assert b"[REDACTED]" in raw
    malformed = next(
        item for item in captured if item.trace.attributes["scenario"] == "malformed-json"
    )
    assert malformed.trace.output == '{"inventory":4,'
    pii = next(item for item in captured if item.trace.attributes["scenario"] == "pii-redaction")
    assert pii.trace.attributes["api_key"] == "[REDACTED]"
    assert "[REDACTED]" in pii.trace.attributes
    storage.close()
    storage.initialize()
    assert _seed_details(storage) == captured


def test_seed_partial_catalog_and_unrelated_records_are_preserved(tmp_path: Path) -> None:
    from traceguard.seed import seed_demo

    storage = get_storage(tmp_path / "partial.db")
    seed_demo(storage)
    initial = _seed_details(storage)
    keep = {initial[index].trace.trace_id for index in (1, 5, 9, 14)}
    with storage._connection() as connection:
        for item in initial:
            if item.trace.trace_id not in keep:
                connection.execute("DELETE FROM traces WHERE trace_id = ?", (item.trace.trace_id,))
        connection.commit()
    snapshots = {item.trace.trace_id: item.model_dump_json() for item in _seed_details(storage)}
    bundles, _ = parse("gemini", gemini_events())
    storage.insert_bundle(bundles[0])
    unrelated = storage.save_review(
        bundles[0].trace.trace_id, ReviewInput(label="GOOD", notes="Existing import")
    )
    result = seed_demo(storage)
    assert result.inserted == 11 and result.duplicates == 4 and not result.warnings
    assert storage.list_traces().total == 16
    for identity, snapshot in snapshots.items():
        detail = storage.get_trace(identity)
        assert detail is not None and detail.model_dump_json() == snapshot
    imported = storage.get_trace(bundles[0].trace.trace_id)
    assert imported is not None and imported.review == unrelated


def test_seed_real_insert_failure_is_honest_and_restartable(tmp_path: Path) -> None:
    from traceguard.seed import seed_demo
    from traceguard.storage import StorageError

    storage = get_storage(tmp_path / "insert-failure.db")
    with storage._connection() as connection:
        connection.execute(
            "CREATE TRIGGER stop_fifth BEFORE INSERT ON traces "
            "WHEN (SELECT count(*) FROM traces) = 4 "
            "BEGIN SELECT RAISE(ABORT, 'private-seed-canary'); END"
        )
        connection.commit()
    with pytest.raises(StorageError, match="^Storage operation failed$"):
        seed_demo(storage)
    assert storage.list_traces().total == 4
    prior = [item.model_dump_json() for item in _seed_details(storage)]
    assert all(item.review is not None for item in _seed_details(storage))
    with storage._connection() as connection:
        connection.execute("DROP TRIGGER stop_fifth")
        connection.commit()
    result = seed_demo(storage)
    assert result.inserted == 11 and result.duplicates == 4 and not result.warnings
    assert set(prior) <= {item.model_dump_json() for item in _seed_details(storage)}


def test_seed_interrupted_review_warns_on_rerun_without_backfilling(tmp_path: Path) -> None:
    from traceguard.seed import seed_demo
    from traceguard.storage import StorageError

    storage = get_storage(tmp_path / "review-failure.db")
    with storage._connection() as connection:
        connection.execute(
            "CREATE TRIGGER stop_review BEFORE INSERT ON reviews "
            "WHEN (SELECT count(*) FROM reviews) = 1 "
            "BEGIN SELECT RAISE(ABORT, 'private-review-canary'); END"
        )
        connection.commit()
    with pytest.raises(StorageError, match="^Storage operation failed$"):
        seed_demo(storage)
    assert storage.list_traces().total == 2
    orphan = storage.list_traces(label="UNREVIEWED").items[0].trace_id
    with storage._connection() as connection:
        connection.execute("DROP TRIGGER stop_review")
        connection.commit()
    result = seed_demo(storage)
    assert result.inserted == 13 and result.duplicates == 2
    assert result.warnings == ["Existing demo review is absent; existing records were preserved."]
    detail = storage.get_trace(orphan)
    assert detail is not None and detail.review is None


def test_seed_keyboard_interrupt_propagates_with_committed_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from traceguard.seed import seed_demo

    storage = get_storage(tmp_path / "interrupt.db")
    original = Storage.insert_bundle
    interruption = KeyboardInterrupt()
    calls = 0

    def insert(self: Storage, bundle: TraceBundle) -> bool:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise interruption
        return original(self, bundle)

    with monkeypatch.context() as patch:
        patch.setattr(Storage, "insert_bundle", insert)
        with pytest.raises(KeyboardInterrupt) as caught:
            seed_demo(storage)
        assert caught.value is interruption
    assert storage.list_traces().total == 2
    result = seed_demo(storage)
    assert result.inserted == 13 and result.duplicates == 2


@pytest.mark.parametrize("failure", ["closed", "invalid_parent", "conflict"])
def test_seed_storage_errors_and_conflicts_propagate(tmp_path: Path, failure: str) -> None:
    from traceguard.seed import seed_demo
    from traceguard.storage import ConflictError, StorageError

    storage = get_storage(tmp_path / "errors.db")
    error_type: type[StorageError] = StorageError
    if failure == "closed":
        storage.initialize()
        storage.close()
    elif failure == "invalid_parent":
        parent = tmp_path / "parent-file"
        parent.write_text("file")
        storage = get_storage(parent / "db")
    else:
        seed_demo(storage)
        identity = storage.list_traces().items[0].trace_id
        with storage._connection() as connection:
            connection.execute(
                "UPDATE traces SET name = 'User-adjusted demo' WHERE trace_id = ?", (identity,)
            )
            connection.commit()
        error_type = ConflictError
    with pytest.raises(error_type):
        seed_demo(storage)
    if failure == "conflict":
        detail = storage.get_trace(identity)
        assert detail is not None and detail.trace.name == "User-adjusted demo"


def test_seed_requires_no_keys_provider_imports_or_network(tmp_path: Path) -> None:
    import os
    import subprocess
    import sys

    script = """
import importlib.abc
import json
import sys
from collections.abc import Sequence
from contextlib import ExitStack
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch
import httpx

class BlockProviders(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname: str, path: Sequence[str] | None = None,
                  target: ModuleType | None = None) -> ModuleSpec | None:
        if (fullname == "groq" or fullname.startswith("groq.")
                or fullname.startswith("google.genai")):
            raise AssertionError("provider import")
        return None

sys.meta_path.insert(0, BlockProviders())
blocked: list[Mock] = []
with ExitStack() as stack:
    for target in (
        "socket.create_connection", "socket.socket.connect", "socket.socket.connect_ex",
        "socket.getaddrinfo", "urllib.request.urlopen", "httpx.Client.send",
        "httpx.AsyncClient.send", "httpx.HTTPTransport.handle_request",
        "httpx.AsyncHTTPTransport.handle_async_request",
    ):
        blocked.append(stack.enter_context(
            patch(target, side_effect=AssertionError("network call"))))
    from traceguard.seed import seed_demo
    from traceguard.storage import close_all_storage, get_storage
    try:
        storage = get_storage(Path(sys.argv[1]))
        first, second = seed_demo(storage), seed_demo(storage)
        assert all(mock.call_count == 0 for mock in blocked)
        assert not any(name == "groq" or name.startswith("google.genai") for name in sys.modules)
        sys.stdout.write(json.dumps([first.model_dump(), second.model_dump()]))
    finally:
        close_all_storage()
"""
    environment = {
        name: value
        for name, value in os.environ.items()
        if name not in {"GEMINI_API_KEY", "GROQ_API_KEY"}
    }
    result = subprocess.run(
        [sys.executable, "-B", "-c", script, str(tmp_path / "offline.db")],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [
        {"inserted": 15, "duplicates": 0, "warnings": []},
        {"inserted": 0, "duplicates": 15, "warnings": []},
    ]


def test_audit_gemini_session_id_without_init_groups_following_messages() -> None:
    events = gemini_events()[1:]
    events[0]["session_id"] = "identified-without-init"
    bundles, warnings = parse("gemini", events)
    assert len(bundles) == 1 and warnings
    assert bundles[0].trace.user_input == "question" and bundles[0].trace.output == "Hello world"
    assert bundles[0].trace.status == "incomplete"


def test_audit_codex_thread_on_turn_events_is_part_of_identity() -> None:
    first = codex_events()[1:]
    first[0]["thread_id"] = "first-thread"
    second = copy.deepcopy(first)
    second[0]["thread_id"] = "second-thread"
    left, _ = parse("codex", first)
    right, _ = parse("codex", second)
    assert len(left) == len(right) == 1
    assert left[0].trace.trace_id != right[0].trace.trace_id


def test_audit_invalid_otlp_span_without_trace_id_rejects_export() -> None:
    events = otlp_events()
    resource = obj(array(events[0]["resourceSpans"])[0])
    scope = obj(array(resource["scopeSpans"])[0])
    array(scope["spans"]).append({"spanId": "invalid"})
    bundles, warnings = parse("otlp", events)
    assert not bundles and warnings


def test_audit_otlp_tagged_binary_is_not_persisted_as_encoded_pii() -> None:
    import base64

    events = otlp_events()
    encoded = base64.b64encode(b"synthetic@example.com").decode()
    child = spans(events[0])[0]
    array(child["attributes"]).append({"key": "attachment", "value": {"bytesValue": encoded}})
    bundles, _ = parse("otlp", events)
    assert len(bundles) == 1
    assert encoded not in bundles[0].model_dump_json()
    assert any(span.attributes.get("attachment") == "[UNSUPPORTED]" for span in bundles[0].spans)


def test_audit_codex_late_thread_identity_matches_explicit_thread_start() -> None:
    expected, _ = parse("codex", codex_events())
    events = codex_events()[1:]
    events[-1]["thread_id"] = "thread-1"
    actual, warnings = parse("codex", events)
    assert actual == expected and not warnings


def test_audit_codex_mismatched_thread_is_warned_without_mixing_payloads() -> None:
    events = codex_events()
    events.insert(
        2,
        {
            "type": "item.completed",
            "thread_id": "wrong-thread",
            "item": {"id": "wrong-user", "type": "user_message", "text": SECRET},
        },
    )
    bundles, warnings = parse("codex", events)
    assert len(bundles) == 1 and bundles[0].trace.status == "incomplete"
    assert bundles[0].trace.user_input == "question" and bundles[0].trace.total_tokens == 17
    assert any("mismatched Codex thread" in warning for warning in warnings)
    assert SECRET not in bundles[0].model_dump_json() + "".join(warnings)


def test_audit_invalid_otlp_binary_encoding_rejects_owning_trace() -> None:
    events = otlp_events()
    array(spans(events[0])[0]["attributes"]).append(
        {"key": "attachment", "value": {"bytesValue": "invalid%%%"}}
    )
    bundles, warnings = parse("otlp", events)
    assert not bundles and warnings and "invalid%%%" not in "".join(warnings)
