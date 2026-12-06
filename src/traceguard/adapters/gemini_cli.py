"""Fixture-verified Gemini stream events, not arbitrary Gemini CLI releases.

message.content is text; delta=True appends, a final snapshot replaces open deltas.
Usage accepts stats.{input_tokens,output_tokens} or camelCase, optionally in tokens.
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
    records,
    text,
    usage,
)
from traceguard.config import MAX_INGEST_TRACES
from traceguard.models import Source, TraceBundle

_EVENTS = frozenset({"init", "message", "tool_use", "tool_result", "result"})


def _apply(session: Session, event: Event, line: int, warnings: Warnings) -> None:
    kind = text(event.get("type"))
    if kind == "message":
        role, content = text(event.get("role")), text(event.get("content"))
        if role == "user":
            session.inputs.append(content)
            session.delta_open = False
        elif role == "assistant":
            delta = event.get("delta", False)
            if type(delta) is not bool:
                raise ValueError("invalid delta")
            if session.delta_open and session.outputs:
                session.outputs[-1] = session.outputs[-1] + content if delta else content
            else:
                session.outputs.append(content)
            session.delta_open = delta
        else:
            raise ValueError("unsupported message role")
    elif kind in ("tool_use", "tool_result"):
        explicit = identifier(event.get("tool_id"))
        key = explicit or canonical(event)
        tool = session.tools.get(key)
        if kind == "tool_use":
            if tool is not None:
                raise ValueError("duplicate tool start")
            tool = Tool(
                key,
                text(event.get("tool_name")),
                payload=event.get("parameters"),
                started=event_time(event),
            )
            session.tools[key] = tool
        else:
            if tool is None:
                warnings.emit(line, "orphan tool result normalized")
                session.incomplete = True
                tool = Tool(key, "orphan tool", attributes={"orphan_tool": True})
                session.tools[key] = tool
            status = text(event.get("status"))
            if status not in ("success", "ok", "error", "failed"):
                raise ValueError("unsupported tool status")
            tool.output = event.get("output")
            tool.ended = event_time(event)
            tool.status = "error" if status in ("error", "failed") else "ok"
        if explicit is None:
            session.incomplete = True
            tool.attributes["missing_tool_id"] = True
            warnings.emit(line, "missing tool identity")
    elif kind == "result":
        session.input_tokens, session.output_tokens = usage(event.get("stats"), gemini=True)


def _finish(
    session: Session,
    line: int,
    warnings: Warnings,
    event: Event | None = None,
) -> TraceBundle | None:
    try:
        status = event.get("status") if event is not None else None
        return session.finish(
            line,
            warnings,
            ended=event_time(event) if event is not None else None,
            complete=event is not None,
            error=status in ("error", "failed"),
        )
    except (ValueError, TypeError, OverflowError):
        warnings.emit(line, "invalid Gemini session timestamps or fields")
        return None


def parse_lines(lines: Iterable[str], *, warn: Callable[[str], None]) -> Iterator[TraceBundle]:
    warnings = Warnings(warn)
    sessions: dict[str, Session] = {}
    current = ""
    last = 0
    for line, event in records(lines, warnings):
        last = line
        try:
            kind = text(event.get("type"))
            if kind not in _EVENTS:
                warnings.emit(line, "unsupported Gemini event")
                continue
            explicit = identifier(event.get("session_id"))
            key = explicit if explicit is not None else current
            if kind == "init":
                key = explicit or ""
                if key and "" in sessions:
                    orphan = sessions.pop("")
                    bundle = _finish(orphan, line, warnings)
                    if bundle is not None:
                        yield bundle
                previous = sessions.pop(key, None)
                if previous is not None:
                    bundle = _finish(previous, line, warnings)
                    if bundle is not None:
                        yield bundle
                current = key
            session = sessions.get(key)
            if session is None:
                if len(sessions) >= MAX_INGEST_TRACES:
                    warnings.emit(line, "session rejected: active session limit")
                    continue
                session = Session(
                    Source.GEMINI_CLI, explicit, line, event_time(event), initialized=kind == "init"
                )
                sessions[key] = session
            if explicit is not None:
                current = key
            accepted = session.add(event, line, warnings)
            if accepted:
                try:
                    _apply(session, event, line, warnings)
                except (ValueError, TypeError, OverflowError):
                    session.incomplete = True
                    warnings.emit(line, "invalid Gemini event fields or usage")
            if kind == "result":
                sessions.pop(key)
                status = event.get("status")
                if status not in ("success", "ok", "error", "failed"):
                    session.incomplete = True
                    warnings.emit(line, "invalid Gemini result status")
                bundle = _finish(session, line, warnings, event)
                if bundle is not None:
                    yield bundle
        except (ValueError, TypeError, OverflowError):
            warnings.emit(line, "invalid Gemini event or session")
    for session in sessions.values():
        bundle = _finish(session, last or session.line, warnings)
        if bundle is not None:
            yield bundle
