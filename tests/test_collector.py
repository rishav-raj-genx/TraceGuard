from __future__ import annotations

import asyncio
import contextvars
import inspect
import logging
import sqlite3
import threading
from collections.abc import AsyncIterator, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NoReturn

import pytest

from traceguard import collector as module
from traceguard import configure_tracing, record_usage, trace_span
from traceguard.models import SpanKind, TraceDetail
from traceguard.storage import Storage, close_all_storage, get_storage


@pytest.fixture(autouse=True)
def store(tmp_path: Path) -> Iterator[Storage]:
    storage = get_storage(tmp_path / "capture.db")
    configure_tracing(storage)
    yield storage
    configure_tracing(None)
    close_all_storage()
    assert module._current.get() is None


def details(store: Storage) -> list[TraceDetail]:
    result: list[TraceDetail] = []
    for summary in store.list_traces(limit=200).items:
        detail = store.get_trace(summary.trace_id)
        assert detail is not None
        result.append(detail)
    return result


def test_sync_usage_metadata_arguments_and_context(store: Storage) -> None:
    @trace_span(kind=SpanKind.TOOL)
    def child(value: int) -> int:
        record_usage(5, 7)
        return value + 1

    @trace_span("root", attributes={"API_KEY": "private-canary", "safe": 1})
    def root(value: int = 4) -> int:
        """Preserved documentation."""
        record_usage(1, 1)
        record_usage(1, 2)
        return child(value)

    assert root() == 5
    assert root.__name__ == "root" and root.__doc__ == "Preserved documentation."
    assert str(inspect.signature(root)) == "(value: 'int' = 4) -> 'int'"
    detail = details(store)[0]
    assert (detail.trace.input_tokens, detail.trace.output_tokens, detail.trace.total_tokens) == (
        7,
        10,
        17,
    )
    root_span = next(span for span in detail.spans if span.parent_span_id is None)
    child_span = next(span for span in detail.spans if span.parent_span_id is not None)
    assert (root_span.input_tokens, root_span.output_tokens) == (2, 3)
    assert child_span.parent_span_id == root_span.span_id
    assert child_span.kind == SpanKind.TOOL
    assert root_span.input_payload == {"value": 4} and root_span.output_payload == 5
    assert detail.trace.attributes == {"API_KEY": "[REDACTED]", "safe": 1}
    assert detail.trace.latency_ms >= 0 and root_span.ended_at is not None
    assert module._current.get() is None


def test_gather_and_mixed_sync_async_nesting(store: Storage) -> None:
    @trace_span()
    def leaf() -> None:
        record_usage(1, 2)

    @trace_span()
    async def child(gate: asyncio.Event) -> None:
        await gate.wait()
        record_usage(5, 7)
        leaf()

    @trace_span()
    async def root() -> None:
        record_usage(2, 3)
        gate = asyncio.Event()
        tasks = [asyncio.create_task(child(gate)) for _ in range(3)]
        gate.set()
        await asyncio.gather(*tasks)
        record_usage(1, 1)

    assert inspect.iscoroutinefunction(root)
    asyncio.run(root())
    detail = details(store)[0]
    assert len(detail.spans) == 7
    assert (detail.trace.input_tokens, detail.trace.output_tokens) == (21, 31)
    assert sum(span.parent_span_id is None for span in detail.spans) == 1


def test_sync_parent_can_run_async_child(store: Storage) -> None:
    @trace_span()
    async def child() -> None:
        record_usage(5, 7)

    @trace_span()
    def parent() -> None:
        record_usage(2, 3)
        asyncio.run(child())

    parent()
    assert details(store)[0].trace.total_tokens == 17


def test_async_concurrent_roots_are_isolated(store: Storage) -> None:
    @trace_span()
    async def root(value: int, barrier: asyncio.Barrier) -> None:
        record_usage(value, value)
        await barrier.wait()
        record_usage(value, value)

    async def run() -> None:
        barrier = asyncio.Barrier(4)
        await asyncio.gather(*(root(index, barrier) for index in range(1, 5)))

    asyncio.run(run())
    captured = details(store)
    assert len(captured) == 4
    assert sorted(item.trace.total_tokens for item in captured) == [4, 8, 12, 16]
    assert all(len(item.spans) == 1 for item in captured)


def test_thread_roots_and_propagated_worker_context(store: Storage) -> None:
    barrier = threading.Barrier(4, timeout=5)

    @trace_span()
    def root(index: int) -> int:
        barrier.wait()
        record_usage(index, index)
        return index

    with ThreadPoolExecutor(max_workers=4) as executor:
        assert list(executor.map(root, range(1, 5))) == [1, 2, 3, 4]
    assert len(details(store)) == 4

    @trace_span()
    def child() -> None:
        record_usage(5, 7)

    @trace_span()
    async def parent() -> None:
        record_usage(2, 3)
        await asyncio.to_thread(child)

    asyncio.run(parent())
    assert any(item.trace.total_tokens == 17 and len(item.spans) == 2 for item in details(store))


def test_recursion_records_each_own_usage_once(store: Storage) -> None:
    @trace_span()
    def recursive(depth: int) -> int:
        record_usage(1, 2)
        return recursive(depth - 1) + 1 if depth else 0

    assert recursive(5) == 5
    detail = details(store)[0]
    assert len(detail.spans) == 6 and detail.trace.total_tokens == 18


@pytest.mark.parametrize("counts", [(True, 1), (-1, 2), (1, -2), (1.0, 2), (1, "2"), (1 << 64, 0)])
def test_invalid_usage_and_no_active_span_are_safe(
    store: Storage, counts: tuple[object, object], caplog: pytest.LogCaptureFixture
) -> None:
    record_usage(1, 2)

    @trace_span()
    def root() -> None:
        record_usage(**dict(zip(("input_tokens", "output_tokens"), counts, strict=True)))
        record_usage(2, 3)

    root()
    assert details(store)[0].trace.total_tokens == 5
    assert "TraceGuard telemetry unavailable" in caplog.text


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize(
    "exception",
    [ValueError("secret-canary"), KeyboardInterrupt(), SystemExit(7), asyncio.CancelledError()],
)
def test_original_exception_identity_and_context_restoration(
    store: Storage, asynchronous: bool, exception: BaseException
) -> None:
    @trace_span()
    def fail() -> NoReturn:
        raise exception

    @trace_span()
    async def async_fail() -> NoReturn:
        raise exception

    with pytest.raises(type(exception)) as caught:
        if asynchronous:
            asyncio.run(async_fail())
        else:
            fail()
    assert caught.value is exception
    assert module._current.get() is None
    assert details(store)[0].trace.status == "error"


def test_actual_task_cancellation_is_preserved(store: Storage) -> None:
    started = asyncio.Event()

    @trace_span()
    async def wait() -> None:
        started.set()
        await asyncio.Event().wait()

    async def run() -> None:
        task = asyncio.create_task(wait())
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert task.cancelled() and module._current.get() is None

    asyncio.run(run())
    assert details(store)[0].trace.status == "error"


def test_host_exception_is_not_confused_with_callers_handled_error(store: Storage) -> None:
    @trace_span()
    def healthy() -> object:
        return marker

    marker = object()
    try:
        raise ValueError("outer handled error")
    except ValueError:
        assert healthy() is marker
    assert details(store)[0].trace.status == "ok"


@pytest.mark.parametrize(
    "failure", ["insert", "initialize", "settings", "scrub", "binding", "diagnostics"]
)
@pytest.mark.parametrize("host_fails", [False, True])
@pytest.mark.parametrize("asynchronous", [False, True])
def test_telemetry_failures_preserve_host_identity(
    store: Storage,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
    host_fails: bool,
    asynchronous: bool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    error = LookupError("private-host-canary")
    marker = object()

    def broken(*args: object, **kwargs: object) -> NoReturn:
        raise RuntimeError("private-telemetry-canary")

    if failure == "insert":
        monkeypatch.setattr(Storage, "insert_bundle", broken)
    elif failure == "initialize":
        configure_tracing(None)

        def factory(path: Path) -> Storage:
            return store

        monkeypatch.setattr(module, "get_storage", factory)
        monkeypatch.setattr(Storage, "initialize", broken)
    elif failure == "settings":
        configure_tracing(None)
        monkeypatch.setattr(module, "load_settings", broken)
    elif failure == "scrub":
        monkeypatch.setattr(module, "scrub", broken)
    elif failure == "binding":
        monkeypatch.setattr(module.inspect, "signature", broken)
    else:
        monkeypatch.setattr(Storage, "insert_bundle", broken)
        monkeypatch.setattr(module._logger, "warning", broken)

    @trace_span()
    def host() -> object:
        if host_fails:
            raise error
        return marker

    @trace_span()
    async def async_host() -> object:
        if host_fails:
            raise error
        return marker

    def invoke() -> object:
        return asyncio.run(async_host()) if asynchronous else host()

    if host_fails:
        with pytest.raises(LookupError) as caught:
            invoke()
        assert caught.value is error
    else:
        assert invoke() is marker
    assert module._current.get() is None
    assert "private-telemetry-canary" not in caplog.text
    assert "private-host-canary" not in caplog.text


def test_failed_nested_setup_does_not_charge_parent_usage(
    store: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    @trace_span(attributes={"safe": 1})
    def child() -> None:
        record_usage(50, 70)

    @trace_span()
    def parent() -> None:
        record_usage(2, 3)
        with monkeypatch.context() as patch:

            def broken_attributes(value: object) -> NoReturn:
                raise ValueError("invalid telemetry attributes")

            patch.setattr(module, "_json_object", broken_attributes)
            child()
        record_usage(1, 1)

    parent()
    assert details(store)[0].trace.total_tokens == 7


def test_bad_binding_keeps_host_typeerror_and_parent_context(store: Storage) -> None:
    @trace_span()
    def child(required: int) -> int:
        return required

    @trace_span()
    def parent() -> None:
        with pytest.raises(TypeError, match="required"):
            child(**{})
        record_usage(2, 3)

    parent()
    detail = details(store)[0]
    assert detail.trace.total_tokens == 5
    assert any(span.status == "error" for span in detail.spans)


def test_hostile_payloads_and_exception_arguments_are_scrubbed(store: Storage) -> None:
    class Hostile:
        def __repr__(self) -> str:
            raise AssertionError("repr executed")

        def __str__(self) -> str:
            raise AssertionError("str executed")

    class Failure(Exception):
        def __str__(self) -> str:
            raise AssertionError("exception str executed")

    cyclic: list[object] = ["person@example.com"]
    cyclic.append(cyclic)
    hostile = Hostile()

    @trace_span(attributes={"secret": hostile})
    def host(value: object) -> object:
        return value

    assert host(cyclic) is cyclic
    assert host(hostile) is hostile
    error = Failure(hostile, "sk-proj-" + "private" * 10)

    @trace_span()
    def fail() -> NoReturn:
        raise error

    with pytest.raises(Failure):
        fail()
    data = "".join(item.model_dump_json() for item in details(store))
    assert "person@example.com" not in data and "private" * 10 not in data
    assert "[CIRCULAR]" in data and "[REDACTED]" in data


def test_detached_calls_after_root_close_start_new_trace(store: Storage) -> None:
    @trace_span()
    async def child(gate: asyncio.Event) -> None:
        await gate.wait()
        record_usage(5, 7)

    async def run() -> None:
        gate = asyncio.Event()

        async def later() -> None:
            await gate.wait()
            await child(gate)

        @trace_span()
        async def parent() -> asyncio.Task[None]:
            record_usage(2, 3)
            return asyncio.create_task(later())

        task = await parent()
        frozen = details(store)[0].model_dump_json()
        gate.set()
        await task
        captured = details(store)
        assert len(captured) == 2
        assert frozen in [item.model_dump_json() for item in captured]
        assert sorted(item.trace.total_tokens for item in captured) == [5, 12]
        assert all(item.spans[0].parent_span_id is None for item in captured)

    asyncio.run(run())


def test_running_detached_child_is_frozen_incomplete(store: Storage) -> None:
    async def run() -> None:
        started, release = asyncio.Event(), asyncio.Event()

        @trace_span()
        async def child() -> None:
            record_usage(1, 2)
            started.set()
            await release.wait()
            record_usage(50, 70)

        @trace_span()
        async def parent() -> asyncio.Task[None]:
            task = asyncio.create_task(child())
            await started.wait()
            return task

        task = await parent()
        frozen = details(store)[0]
        assert frozen.trace.status == "incomplete" and frozen.trace.total_tokens == 3
        assert any(span.status == "incomplete" for span in frozen.spans)
        release.set()
        await task
        assert details(store) == [frozen]

    asyncio.run(run())


def test_copied_context_racing_root_persistence_starts_new_root(
    store: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    committing, release = threading.Event(), threading.Event()
    copied: list[contextvars.Context] = []
    original = Storage.insert_bundle

    def insert(self: Storage, bundle: module.TraceBundle) -> bool:
        if bundle.trace.name.endswith(".<locals>.parent"):
            committing.set()
            assert release.wait(5)
        return original(self, bundle)

    monkeypatch.setattr(Storage, "insert_bundle", insert)

    @trace_span()
    def parent() -> None:
        copied.append(contextvars.copy_context())
        record_usage(2, 3)

    @trace_span()
    def child() -> None:
        record_usage(5, 7)

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(parent)
        try:
            assert committing.wait(5)
            copied[0].run(child)
        finally:
            release.set()
        future.result(timeout=5)
    assert sorted(item.trace.total_tokens for item in details(store)) == [5, 12]


def test_default_storage_is_lazy_initialized_once_and_snapshots_configuration(
    store: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure_tracing(None)
    calls: list[Path] = []
    monkeypatch.setenv("TRACEGUARD_DB_PATH", str(store.path))

    def factory(path: Path) -> Storage:
        calls.append(path)
        return store

    monkeypatch.setattr(module, "get_storage", factory)

    @trace_span()
    def root() -> int:
        return 4

    assert calls == [] and not store.path.exists()
    assert root() == root() == 4
    assert calls == [store.path] and len(details(store)) == 2


def test_explicit_store_is_pinned_for_active_root(store: Storage, tmp_path: Path) -> None:
    other = get_storage(tmp_path / "other.db")

    @trace_span()
    def child() -> None:
        record_usage(1, 2)

    @trace_span()
    def parent() -> None:
        configure_tracing(other)
        child()

    parent()
    child()
    assert len(details(store)[0].spans) == 2 and len(details(other)[0].spans) == 1


def test_closed_busy_and_unwritable_stores_do_not_fail_host(store: Storage, tmp_path: Path) -> None:
    marker = object()

    @trace_span()
    def host() -> object:
        return marker

    store.initialize()
    store.close()
    assert host() is marker
    store.initialize()
    with store._connection() as connection:
        connection.execute(
            "CREATE TRIGGER refuse BEFORE INSERT ON traces "
            "BEGIN SELECT RAISE(ABORT, 'private'); END"
        )
        connection.commit()
    assert host() is marker
    invalid = tmp_path / "file"
    invalid.write_text("file")
    configure_tracing(get_storage(invalid / "no.db"))
    assert host() is marker
    configure_tracing(store)
    # A real second connection holds the writer lock; lower only this test's timeout.
    with store._connection() as held:
        held.execute("DROP TRIGGER refuse")
        held.commit()
        held.execute("PRAGMA busy_timeout=1")
    blocker = sqlite3.connect(store.path)
    try:
        blocker.execute("BEGIN IMMEDIATE")
        assert host() is marker
    finally:
        blocker.rollback()
        blocker.close()


def test_span_limit_rejects_whole_trace_without_charging_parent(
    store: Storage, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(module, "MAX_TRACE_SPANS", 2)

    @trace_span()
    def child() -> None:
        record_usage(1, 2)

    @trace_span()
    def parent() -> None:
        child()
        child()

    parent()
    assert details(store) == [] and "telemetry unavailable" in caplog.text


def test_generator_functions_are_left_unconsumed(store: Storage) -> None:
    @trace_span()
    def generate() -> Iterator[int]:
        yield 1

    @trace_span()
    async def async_generate() -> AsyncIterator[int]:
        yield 2

    assert inspect.isgeneratorfunction(generate) and inspect.isasyncgenfunction(async_generate)
    assert list(generate()) == [1]

    async def run() -> list[int]:
        return [item async for item in async_generate()]

    assert asyncio.run(run()) == [2] and details(store) == []


def test_reentrant_broken_diagnostic_handler_cannot_recurse(store: Storage) -> None:
    class Handler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            record_usage(-1, 0)
            raise RuntimeError("private-handler-error")

    handler = Handler()
    module._logger.addHandler(handler)
    try:
        record_usage(1, 1)
    finally:
        module._logger.removeHandler(handler)
    assert module._diagnosing.get() is False and details(store) == []


def test_usage_updates_on_shared_span_are_thread_safe(store: Storage) -> None:
    gate = threading.Barrier(4, timeout=5)

    def work() -> None:
        gate.wait()
        for _ in range(10):
            record_usage(2, 3)

    @trace_span()
    def parent() -> None:
        with ThreadPoolExecutor(max_workers=4) as executor:
            contexts = [contextvars.copy_context() for _ in range(4)]
            futures = [executor.submit(context.run, work) for context in contexts]
            for future in futures:
                future.result(timeout=5)

    parent()
    detail = details(store)[0]
    assert len(detail.spans) == 1
    assert (detail.trace.input_tokens, detail.trace.output_tokens) == (80, 120)


def test_duration_uses_monotonic_clock_and_timestamps_are_utc(
    store: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    clocks = iter([10.0, 10.125])

    def clock() -> float:
        return next(clocks)

    monkeypatch.setattr(module, "perf_counter", clock)

    @trace_span()
    def host() -> None:
        return None

    host()
    detail = details(store)[0]
    assert detail.trace.latency_ms == detail.spans[0].latency_ms == 125.0
    assert detail.trace.started_at.utcoffset() == module.timezone.utc.utcoffset(None)
    assert detail.trace.ended_at is not None
    assert detail.trace.ended_at >= detail.trace.started_at


def test_concurrent_default_initialization_happens_once(
    store: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure_tracing(None)
    gate = threading.Barrier(4, timeout=5)
    calls: list[Path] = []

    def factory(path: Path) -> Storage:
        calls.append(path)
        return store

    monkeypatch.setattr(module, "get_storage", factory)
    monkeypatch.setenv("TRACEGUARD_DB_PATH", str(store.path))

    @trace_span()
    def host() -> None:
        gate.wait()

    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(host) for _ in range(4)]
        for future in futures:
            future.result(timeout=10)
    assert calls == [store.path] and len(details(store)) == 4


def test_mapping_attributes_follow_mapping_semantics(store: Storage) -> None:
    from types import MappingProxyType

    @trace_span(attributes=MappingProxyType({"API_KEY": "secret-canary", "safe": 1}))
    def host() -> None:
        return None

    host()
    assert details(store)[0].trace.attributes == {"API_KEY": "[REDACTED]", "safe": 1}


def test_audit_default_initialization_does_not_block_other_host_calls(
    store: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure_tracing(None)
    initializing, release, second_host = threading.Event(), threading.Event(), threading.Event()
    original = Storage.initialize

    def factory(path: Path) -> Storage:
        return store

    def initialize(self: Storage) -> None:
        initializing.set()
        assert release.wait(5)
        original(self)

    monkeypatch.setattr(module, "get_storage", factory)
    monkeypatch.setattr(Storage, "initialize", initialize)

    @trace_span()
    def host(index: int) -> int:
        if index == 2:
            second_host.set()
        return index

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(host, 1)
        assert initializing.wait(5)
        second = executor.submit(host, 2)
        try:
            assert second_host.wait(1), "default initialization blocked the host call"
        finally:
            release.set()
        assert first.result(timeout=5) == 1 and second.result(timeout=5) == 2


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("host_fails", [False, True])
def test_audit_finalization_failure_preserves_host_and_resets_context(
    store: Storage,
    monkeypatch: pytest.MonkeyPatch,
    asynchronous: bool,
    host_fails: bool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    marker = object()
    error = LookupError("private-host-finalization")

    def broken(value: object) -> NoReturn:
        raise RuntimeError("private-finalization-canary")

    def body() -> object:
        monkeypatch.setattr(module, "scrub", broken)
        if host_fails:
            raise error
        return marker

    @trace_span()
    def host() -> object:
        return body()

    @trace_span()
    async def async_host() -> object:
        return body()

    if host_fails:
        with pytest.raises(LookupError) as caught:
            asyncio.run(async_host()) if asynchronous else host()
        assert caught.value is error
    else:
        assert (asyncio.run(async_host()) if asynchronous else host()) is marker
    assert module._current.get() is None and details(store) == []
    assert "private-finalization-canary" not in caplog.text


def test_audit_usage_boundary_contains_context_read_failure(
    store: Storage, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    class BrokenContext:
        def get(self) -> NoReturn:
            raise RuntimeError("private-usage-canary")

    with monkeypatch.context() as patch:
        patch.setattr(module, "_current", BrokenContext())
        record_usage(1, 2)
    assert "telemetry unavailable" in caplog.text and "private-usage-canary" not in caplog.text


def test_audit_default_store_checkout_has_a_bounded_timeout(
    store: Storage, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    configure_tracing(None)
    monkeypatch.setattr(module, "_DEFAULT_CHECKOUT_TIMEOUT_SECONDS", 0.02)
    marker = object()

    @trace_span()
    def host() -> object:
        return marker

    with module._default_lock:
        assert host() is marker
    assert "capture_write_failed" in caplog.text
    assert module._current.get() is None


def test_audit_reconfiguration_during_default_initialization_does_not_cache_old_store(
    store: Storage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure_tracing(None)
    other = get_storage(tmp_path / "reconfigured.db")
    initializing, release = threading.Event(), threading.Event()
    original = Storage.initialize
    monkeypatch.setenv("TRACEGUARD_DB_PATH", str(store.path))

    def initialize(self: Storage) -> None:
        if self.path == store.path:
            initializing.set()
            assert release.wait(5)
        original(self)

    monkeypatch.setattr(Storage, "initialize", initialize)

    @trace_span()
    def host() -> int:
        return 7

    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(host)
        try:
            assert initializing.wait(5)
            monkeypatch.setenv("TRACEGUARD_DB_PATH", str(other.path))
            configure_tracing(None)
        finally:
            release.set()
        assert first.result(timeout=5) == 7
    assert module._default is None
    assert host() == 7
    assert store.list_traces().total == other.list_traces().total == 1


@pytest.mark.parametrize(
    "exception", [KeyboardInterrupt(), SystemExit(9), asyncio.CancelledError()]
)
@pytest.mark.parametrize("asynchronous", [False, True])
def test_audit_baseexception_identity_survives_persistence_failure(
    store: Storage,
    monkeypatch: pytest.MonkeyPatch,
    exception: BaseException,
    asynchronous: bool,
) -> None:
    def broken(self: Storage, bundle: module.TraceBundle) -> NoReturn:
        raise RuntimeError("private-persistence-failure")

    monkeypatch.setattr(Storage, "insert_bundle", broken)

    @trace_span()
    def host() -> NoReturn:
        raise exception

    @trace_span()
    async def async_host() -> NoReturn:
        raise exception

    with pytest.raises(type(exception)) as caught:
        asyncio.run(async_host()) if asynchronous else host()
    assert caught.value is exception and module._current.get() is None


def test_audit_diagnostics_give_constant_codes_and_recovery_guidance(
    store: Storage, caplog: pytest.LogCaptureFixture
) -> None:
    record_usage(1, 2)
    assert "no_active_span; call record_usage inside a traced function" in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


def test_audit_async_signature_metadata_and_return_identity(store: Storage) -> None:
    marker = object()

    async def original(value: object, *, flag: bool = True) -> object:
        """Original async documentation."""
        return value

    wrapped = trace_span()(original)
    assert inspect.signature(wrapped) == inspect.signature(original)
    assert inspect.unwrap(wrapped) is original
    assert wrapped.__name__ == original.__name__ and wrapped.__doc__ == original.__doc__
    assert asyncio.run(wrapped(marker)) is marker


def test_audit_custom_objects_and_error_metadata_leave_no_raw_db_wal_canaries(
    store: Storage, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "sk-proj-collector_private_canary_collector_private_canary"
    email = "collector.synthetic@example.com"

    class Payload:
        def __init__(self) -> None:
            self.data = {email: secret}

        def __repr__(self) -> str:
            raise AssertionError("repr executed")

    @trace_span(email, attributes={email: secret, "API_KEY": secret})
    def host(value: object) -> object:
        return value

    payload = Payload()
    assert host(payload) is payload
    failure = ValueError(secret, email)

    @trace_span()
    def fail() -> NoReturn:
        raise failure

    with pytest.raises(ValueError) as caught:
        fail()
    assert caught.value is failure
    captured = details(store)
    with store._connection() as connection:
        rows = [
            tuple(row)
            for table in ("traces", "spans")
            for row in connection.execute(f"SELECT * FROM {table}")
        ]
        wal = store.path.with_name(store.path.name + "-wal")
        assert wal.is_file() and wal.stat().st_size > 0
        raw = repr(rows).encode() + store.path.read_bytes() + wal.read_bytes()
    assert secret.encode() not in raw and email.encode() not in raw
    assert b"[REDACTED]" in raw
    assert secret not in caplog.text and email not in caplog.text
    store.close()
    store.initialize()
    assert details(store) == captured
