"""Fixture-verified Codex exec thread/turn/item events.

Item updates are snapshots merged by item.id. Messages use text; commands use
command/aggregated_output/exit_code; MCP tools use tool/arguments/result/status.
Usage is the turn's input_tokens/output_tokens, once on the root span.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator

from traceguard.adapters import (
    Event,
    Session,
    Tool,
    Warnings,
    canonical,
    event_time,
    identifier,
    obj,
    records,
    text,
    usage,
)
from traceguard.models import Source, TraceBundle

_EVENTS = frozenset(
    {
        "thread.started",
        "turn.started",
        "item.started",
        "item.updated",
        "item.completed",
        "turn.completed",
        "turn.failed",
        "error",
    }
)
_ITEMS = frozenset({"user_message", "agent_message", "command_execution", "mcp_tool_call"})


def _turn_id(event: Event) -> str | None:
    turn = event.get("turn")
    return identifier(event.get("turn_id", obj(turn).get("id") if turn is not None else None))


def _item(session: Session, event: Event, line: int, warnings: Warnings) -> None:
    item = obj(event.get("item"))
    explicit = identifier(item.get("id"))
    key = explicit or canonical(item)
    previous = session.items.get(key, {})
    merged = {**previous, **item}
    if merged.get("type") not in _ITEMS:
        raise ValueError("unsupported item type")
    if previous.get("type", merged["type"]) != merged["type"]:
        raise ValueError("conflicting item type")
    if merged.get("type") in ("user_message", "agent_message") and "text" in merged:
        text(merged["text"])
    if merged.get("type") == "mcp_tool_call" and "tool" in merged:
        text(merged["tool"])
    if merged.get("status") not in (None, "in_progress", "completed", "failed", "error"):
        raise ValueError("unsupported item status")
    stamp = event_time(event)
    session.items[key] = merged
    if key not in session.item_starts:
        session.item_starts[key] = stamp
    if event["type"] == "item.completed":
        session.item_ends[key] = stamp
    if explicit is None and event["type"] != "item.completed":
        session.incomplete = True
        warnings.emit(line, "uncorrelated item update without identity")


def _materialize_item(session: Session, key: str, item: Event) -> None:
    kind = text(item.get("type"))
    if kind in ("user_message", "agent_message"):
        target = session.inputs if kind == "user_message" else session.outputs
        target.append(text(item.get("text")))
        if key not in session.item_ends:
            session.incomplete = True
        return
    status = item.get("status")
    if status not in (None, "in_progress", "completed", "failed", "error"):
        raise ValueError("unsupported item status")
    error = status in ("failed", "error") or item.get("error") is not None
    if kind == "command_execution":
        exit_code = item.get("exit_code")
        if exit_code is not None and type(exit_code) is not int:
            raise ValueError("invalid exit code")
        error = error or exit_code not in (None, 0)
        tool = Tool(
            key,
            "command execution",
            payload=item.get("command"),
            output=item.get("aggregated_output"),
            attributes={"exit_code": exit_code},
        )
    else:
        tool = Tool(
            key,
            text(item.get("tool")),
            payload=item.get("arguments"),
            output=item.get("result"),
            attributes={"server": item.get("server"), "error": item.get("error")},
        )
    tool.started = session.item_starts[key]
    tool.ended = session.item_ends.get(key)
    tool.status = "error" if error else "ok" if key in session.item_ends else "incomplete"
    session.tools[key] = tool


def _materialize(session: Session, line: int, warnings: Warnings) -> None:
    for key, item in session.items.items():
        try:
            _materialize_item(session, key, item)
        except (ValueError, TypeError, OverflowError):
            session.incomplete = True
            warnings.emit(line, "invalid or incomplete Codex item snapshot")


def _build(
    session: Session, line: int, warnings: Warnings, event: Event | None = None
) -> TraceBundle | None:
    if session.rejected:
        return None
    _materialize(session, line, warnings)
    ended = event_time(event) if event is not None else None
    if event is not None and (event["type"] == "turn.completed" or "usage" in event):
        try:
            session.input_tokens, session.output_tokens = usage(event.get("usage"))
        except (ValueError, TypeError):
            session.incomplete = True
            warnings.emit(line, "invalid Codex turn usage")
    error = session.failed or (event is not None and event["type"] in ("turn.failed", "error"))
    if error and event is not None:
        if "error" in event or "message" in event:
            session.attributes["error"] = event.get("error", event.get("message"))
    return session.finish(line, warnings, ended=ended, error=error, complete=event is not None)


def _finish(
    session: Session,
    line: int,
    warnings: Warnings,
    event: Event | None = None,
) -> TraceBundle | None:
    try:
        return _build(session, line, warnings, event)
    except (ValueError, TypeError, OverflowError):
        warnings.emit(line, "invalid Codex turn timestamps or fields")
        return None


def parse_lines(lines: Iterable[str], *, warn: Callable[[str], None]) -> Iterator[TraceBundle]:
    warnings = Warnings(warn)
    thread: str | None = None
    session: Session | None = None
    last = 0
    for line, event in records(lines, warnings):
        last = line
        try:
            kind = text(event.get("type"))
            if kind not in _EVENTS:
                warnings.emit(line, "unsupported Codex event")
                continue
            if kind in ("thread.started", "turn.started") and session is not None:
                bundle = _finish(session, line, warnings)
                session = None
                if bundle is not None:
                    yield bundle
            if kind == "thread.started":
                thread = identifier(event.get("thread_id"))
                continue
            incoming_thread = identifier(event.get("thread_id"))
            if incoming_thread is not None:
                if session is not None and session.context not in (None, incoming_thread):
                    session.incomplete = True
                    warnings.emit(line, "mismatched Codex thread identity")
                    continue
                thread = incoming_thread
                if session is not None:
                    session.context = thread
                    if isinstance(session.explicit, list) and len(session.explicit) == 2:
                        session.explicit = [thread, session.explicit[1]]
            turn = _turn_id(event)
            if session is None:
                explicit = [thread, turn] if turn is not None else None
                session = Session(
                    Source.CODEX_CLI,
                    explicit,
                    line,
                    event_time(event),
                    initialized=kind == "turn.started",
                    context=thread,
                )
            elif turn is not None and session.explicit is None:
                session.explicit = [thread, turn]
            elif turn is not None and session.explicit != [thread, turn]:
                warnings.emit(line, "mismatched Codex turn identity")
                session.incomplete = True
                continue
            if session.add(event, line, warnings) and kind.startswith("item."):
                try:
                    _item(session, event, line, warnings)
                except (ValueError, TypeError, OverflowError):
                    session.incomplete = True
                    warnings.emit(line, "invalid or unsupported Codex item")
            if kind == "error":
                session.failed = True
                session.attributes["error"] = event.get("error", event.get("message"))
                if session.initialized:
                    continue
            if kind in ("turn.completed", "turn.failed", "error"):
                finished, session = session, None
                bundle = _finish(finished, line, warnings, event)
                if bundle is not None:
                    yield bundle
        except (ValueError, TypeError, OverflowError):
            if session is not None:
                session.incomplete = True
            warnings.emit(line, "invalid Codex event or turn")
    if session is not None:
        bundle = _finish(session, last or session.line, warnings)
        if bundle is not None:
            yield bundle
