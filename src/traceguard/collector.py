"""Fail-safe function tracing. Generator iteration is unsupported and left unwrapped.

Root completion freezes unfinished children as incomplete; later completions cannot
change that snapshot. Await child work to capture its complete output and usage.
Broad Exception guards below protect telemetry only, including diagnostic handlers;
application calls stay outside those guards and BaseException is never swallowed.
"""

from __future__ import annotations

import inspect
import logging
import sys
import threading
from collections.abc import Callable, Coroutine, Mapping
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import wraps
from itertools import islice
from time import perf_counter
from typing import Literal, ParamSpec, TypeAlias, TypeGuard, TypeVar, overload
from uuid import uuid4

from traceguard.config import MAX_CONTAINER_ITEMS, MAX_TRACE_SPANS, load_settings
from traceguard.models import JsonValue, Span, SpanKind, Trace, TraceBundle
from traceguard.scrubber import scrub
from traceguard.storage import Storage, StorageError, get_storage

P = ParamSpec("P")
R = TypeVar("R")
_MAX_TOKENS = (1 << 63) - 1
_logger = logging.getLogger(__name__)
_diagnosing: ContextVar[bool] = ContextVar("traceguard_diagnosing", default=False)
_configuration_lock = threading.Lock()
_default_lock = threading.Lock()
_DEFAULT_CHECKOUT_TIMEOUT_SECONDS = 5.0
_generation = 0
_configured: Storage | None = None
_default: Storage | None = None


Diagnostic: TypeAlias = Literal[
    "setup",
    "binding",
    "usage_context",
    "usage_invalid",
    "usage_closed",
    "usage_failure",
    "write",
    "limit",
    "generator",
]
_DIAGNOSTICS: dict[Diagnostic, str] = {
    "setup": "capture_setup_failed; verify the function signature and tracing attributes",
    "binding": "argument_binding_failed; check the decorated function's call arguments",
    "usage_context": "no_active_span; call record_usage inside a traced function",
    "usage_invalid": "invalid_usage; supply nonnegative integer deltas within the token limit",
    "usage_closed": "span_closed; finish usage recording before the traced call returns",
    "usage_failure": "usage_capture_failed; verify tracing context propagation",
    "write": "capture_write_failed; check configured storage access and capture limits",
    "limit": "span_limit_exceeded; split the operation into smaller traces",
    "generator": "generator_unsupported; trace an explicit function that consumes the generator",
}


def _diagnose(code: Diagnostic = "write") -> None:
    if _diagnosing.get():
        return
    token = _diagnosing.set(True)
    try:
        _logger.warning("TraceGuard telemetry unavailable: %s", _DIAGNOSTICS[code])
    except Exception:
        # A broken logging handler must not escape the telemetry boundary.
        return
    finally:
        _diagnosing.reset(token)


def configure_tracing(storage: Storage | None) -> None:
    """Inject storage for future roots; None restores lazy default configuration."""
    global _configured, _default, _generation
    with _configuration_lock:
        _configured = storage
        _default = None
        _generation += 1


def _default_storage() -> Storage:
    global _default
    with _configuration_lock:
        if _default is not None:
            return _default
    if not _default_lock.acquire(timeout=_DEFAULT_CHECKOUT_TIMEOUT_SECONDS):
        raise StorageError()
    try:
        with _configuration_lock:
            if _default is not None:
                return _default
            generation = _generation
        store = get_storage(load_settings().db_path)
        store.initialize()
        with _configuration_lock:
            if generation == _generation:
                _default = store
        return store
    finally:
        _default_lock.release()


@dataclass
class _Node:
    identity: str
    parent: str | None
    name: str
    kind: SpanKind
    started_at: datetime
    clock: float
    payload: JsonValue
    attributes: dict[str, JsonValue]
    input_tokens: int = 0
    output_tokens: int = 0
    finished: Span | None = None


@dataclass
class _Root:
    identity: str
    storage: Storage | None
    lock: threading.RLock = field(default_factory=threading.RLock)
    nodes: list[_Node] = field(default_factory=list)
    closed: bool = False
    rejected: bool = False


@dataclass(frozen=True)
class _Active:
    root: _Root
    node: _Node | None


_current: ContextVar[_Active | None] = ContextVar("traceguard_active", default=None)


@dataclass(frozen=True)
class _Scope:
    active: _Active | None
    token: Token[_Active | None]
    owner: bool


def _json_object(value: object) -> dict[str, JsonValue]:
    clean = scrub(value)
    if not isinstance(clean, dict):
        raise ValueError("Invalid telemetry attributes")
    return clean


def _start(
    function: Callable[P, object],
    args: tuple[object, ...],
    kwargs: dict[str, object],
    name: str | None,
    kind: SpanKind,
    attributes: Mapping[str, object] | None,
) -> _Scope:
    try:
        bound = inspect.signature(function).bind(*args, **kwargs)
        bound.apply_defaults()
        payload = scrub(dict(bound.arguments))
    except (TypeError, ValueError):
        _diagnose("binding")
        payload = scrub({"binding_error": True, "args": args, "kwargs": kwargs})
    clean_name = scrub(function.__qualname__ if name is None else name)
    if not isinstance(clean_name, str):
        raise ValueError("Invalid telemetry name")
    if attributes is None:
        clean_attributes = {}
    elif issubclass(type(attributes), dict):
        clean_attributes = _json_object(attributes)
    else:
        items = list(islice(attributes.items(), MAX_CONTAINER_ITEMS + 1))
        if len(items) > MAX_CONTAINER_ITEMS:
            raise ValueError("Oversized telemetry attributes")
        clean_attributes = _json_object(dict(items))
    node = _Node(
        uuid4().hex,
        None,
        clean_name,
        SpanKind(kind),
        datetime.now(timezone.utc),
        perf_counter(),
        payload,
        clean_attributes,
    )
    parent = _current.get()
    if parent is not None:
        with parent.root.lock:
            if not parent.root.closed:
                root = parent.root
                if len(root.nodes) >= MAX_TRACE_SPANS or root.rejected:
                    root.rejected = True
                    active = _Active(root, None)
                else:
                    node.parent = parent.node.identity if parent.node is not None else None
                    root.nodes.append(node)
                    active = _Active(root, node)
                return _Scope(active, _current.set(active), False)
    with _configuration_lock:
        storage = _configured
    root = _Root(uuid4().hex, storage, nodes=[node])
    active = _Active(root, node)
    return _Scope(active, _current.set(active), True)


def _start_safe(
    function: Callable[P, object],
    args: tuple[object, ...],
    kwargs: dict[str, object],
    name: str | None,
    kind: SpanKind,
    attributes: Mapping[str, object] | None,
) -> _Scope:
    try:
        return _start(function, args, kwargs, name, kind, attributes)
    except Exception:
        # Setup, binding and normalization are telemetry, never the host call.
        _diagnose("setup")
        return _Scope(None, _current.set(None), False)


def record_usage(input_tokens: int, output_tokens: int) -> None:
    """Add nonnegative integer deltas to the active span's own usage."""
    try:
        active = _current.get()
        if active is None:
            _diagnose("usage_context")
            return
        if (
            type(input_tokens) is not int
            or type(output_tokens) is not int
            or input_tokens < 0
            or output_tokens < 0
        ):
            _diagnose("usage_invalid")
            return
        with active.root.lock:
            node = active.node
            if (
                active.root.closed
                or active.root.rejected
                or node is None
                or node.finished is not None
            ):
                _diagnose("usage_closed")
                return
            if node.input_tokens + node.output_tokens + input_tokens + output_tokens > _MAX_TOKENS:
                _diagnose("usage_invalid")
                return
            node.input_tokens += input_tokens
            node.output_tokens += output_tokens
    except Exception:
        # Usage capture cannot fail the application or expose its arguments.
        _diagnose("usage_failure")


def _span(
    root: _Root,
    node: _Node,
    output: object,
    error: BaseException | None,
    *,
    incomplete: bool = False,
) -> Span:
    attributes = dict(node.attributes)
    if error is not None:
        attributes["exception_type"] = scrub(type.__dict__["__name__"].__get__(type(error)))
        attributes["exception_args"] = scrub(BaseException.args.__get__(error))
    if incomplete:
        attributes["capture_incomplete"] = True
    return Span(
        trace_id=root.identity,
        span_id=node.identity,
        parent_span_id=node.parent,
        name=node.name,
        kind=node.kind,
        started_at=node.started_at,
        ended_at=None if incomplete else max(datetime.now(timezone.utc), node.started_at),
        status="incomplete" if incomplete else "error" if error is not None else "ok",
        input_payload=node.payload,
        output_payload=None if incomplete else scrub(output),
        attributes=attributes,
        input_tokens=node.input_tokens,
        output_tokens=node.output_tokens,
        latency_ms=max(0.0, (perf_counter() - node.clock) * 1000),
    )


def _complete(scope: _Scope, output: object, error: BaseException | None) -> None:
    if scope.active is None:
        return
    root, node = scope.active.root, scope.active.node
    with root.lock:
        if root.closed or node is None:
            return
        node.finished = _span(root, node, output, error)
        if not scope.owner:
            return
        root.closed = True
        if root.rejected:
            _diagnose("limit")
            return
        spans = [
            item.finished or _span(root, item, None, None, incomplete=True) for item in root.nodes
        ]
        first = node.finished
        inputs = sum(span.input_tokens for span in spans)
        outputs = sum(span.output_tokens for span in spans)
        bundle = TraceBundle(
            trace=Trace(
                trace_id=root.identity,
                source="sdk",
                name=first.name,
                started_at=first.started_at,
                ended_at=first.ended_at,
                status="error"
                if error is not None
                else "incomplete"
                if any(span.status == "incomplete" for span in spans)
                else "ok",
                user_input=first.input_payload,
                output=first.output_payload,
                input_tokens=inputs,
                output_tokens=outputs,
                total_tokens=inputs + outputs,
                latency_ms=first.latency_ms,
                attributes=first.attributes,
                created_at=first.started_at,
            ),
            spans=spans,
        )
    store = root.storage if root.storage is not None else _default_storage()
    store.insert_bundle(bundle)


def _finish_safe(scope: _Scope, output: object, error: BaseException | None) -> None:
    try:
        try:
            _complete(scope, output, error)
        finally:
            if scope.owner and scope.active is not None:
                with scope.active.root.lock:
                    scope.active.root.closed = True
    except Exception:
        # Serialization, validation and persistence failures stay in telemetry.
        if scope.active is not None:
            with scope.active.root.lock:
                scope.active.root.rejected = True
        _diagnose()
    finally:
        _current.reset(scope.token)


def _is_async(
    function: Callable[P, object],
) -> TypeGuard[Callable[P, Coroutine[object, object, object]]]:
    return inspect.iscoroutinefunction(function)


@dataclass(frozen=True)
class _Decorator:
    name: str | None
    kind: SpanKind
    attributes: Mapping[str, object] | None

    @overload
    def __call__(
        self, function: Callable[P, Coroutine[object, object, R]]
    ) -> Callable[P, Coroutine[object, object, R]]: ...

    @overload
    def __call__(self, function: Callable[P, R]) -> Callable[P, R]: ...

    def __call__(self, function: Callable[P, object]) -> Callable[P, object]:
        if inspect.isgeneratorfunction(function) or inspect.isasyncgenfunction(function):
            _diagnose("generator")
            return function
        if _is_async(function):

            @wraps(function)
            async def asynchronous(*args: P.args, **kwargs: P.kwargs) -> object:
                scope = _start_safe(function, args, kwargs, self.name, self.kind, self.attributes)
                output: object = None
                succeeded = False
                try:
                    output = await function(*args, **kwargs)
                    succeeded = True
                    return output
                finally:
                    _finish_safe(scope, output, None if succeeded else sys.exception())

            return asynchronous

        @wraps(function)
        def synchronous(*args: P.args, **kwargs: P.kwargs) -> object:
            scope = _start_safe(function, args, kwargs, self.name, self.kind, self.attributes)
            output: object = None
            succeeded = False
            try:
                output = function(*args, **kwargs)
                succeeded = True
                return output
            finally:
                _finish_safe(scope, output, None if succeeded else sys.exception())

        return synchronous


def trace_span(
    name: str | None = None,
    *,
    kind: SpanKind = SpanKind.OTHER,
    attributes: Mapping[str, object] | None = None,
) -> _Decorator:
    """Decorate sync/async functions without changing their call or return contract."""
    return _Decorator(name, kind, attributes)
