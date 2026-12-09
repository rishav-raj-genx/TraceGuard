from __future__ import annotations

import hashlib
import json
import multiprocessing
import os
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from multiprocessing.connection import Connection
from multiprocessing.synchronize import Event as ProcessEvent
from pathlib import Path

import pytest

from traceguard import storage as module
from traceguard.models import (
    JsonValue,
    JudgeRun,
    Review,
    ReviewInput,
    Source,
    Span,
    Trace,
    TraceBundle,
)
from traceguard.storage import (
    ConflictError,
    NotFoundError,
    ReviewValidationError,
    Storage,
    StorageError,
    close_all_storage,
    get_storage,
)

_STAMP = "2026-12-06T00:00:00Z"


@pytest.fixture(autouse=True)
def clean_pools() -> Iterator[None]:
    close_all_storage()
    yield
    close_all_storage()


def _trace(identity: str = "1" * 32) -> dict[str, object]:
    return {
        "trace_id": identity,
        "source": "sdk",
        "name": "synthetic lifecycle fixture",
        "started_at": _STAMP,
        "ended_at": _STAMP,
        "status": "ok",
        "user_input": '"safe"',
        "output": '"safe"',
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "latency_ms": 0.0,
        "attributes": "{}",
        "created_at": _STAMP,
    }


def _span(
    identity: str = "2" * 32, *, trace_id: str = "1" * 32, parent: str | None = None
) -> dict[str, object]:
    return {
        "trace_id": trace_id,
        "span_id": identity,
        "parent_span_id": parent,
        "name": "step",
        "kind": "tool",
        "started_at": _STAMP,
        "ended_at": _STAMP,
        "status": "ok",
        "input_payload": "null",
        "output_payload": "null",
        "attributes": "{}",
        "input_tokens": 0,
        "output_tokens": 0,
        "latency_ms": 0.0,
    }


def _review() -> dict[str, object]:
    return {
        "trace_id": "1" * 32,
        "label": "BAD",
        "notes": "synthetic",
        "corrected_output": None,
        "must_contain": "[]",
        "must_not_contain": "[]",
        "max_latency_ms": None,
        "updated_at": _STAMP,
    }


def _judge() -> dict[str, object]:
    return {
        "id": "12345678-1234-4234-8234-123456789abc",
        "trace_id": "1" * 32,
        "provider": "groq",
        "model": "fixture",
        "resolved_model": None,
        "rubric_hash": hashlib.sha256(b"fixture").hexdigest(),
        "rubric_text": "fixture",
        "trace_hash": "a" * 64,
        "status": "ok",
        "verdict": "PASS",
        "reason": "fixture",
        "error_code": None,
        "latency_ms": 0.0,
        "created_at": _STAMP,
    }


def _insert(connection: sqlite3.Connection, table: str, data: Mapping[str, object]) -> None:
    columns = ", ".join(data)
    parameters = ", ".join("?" for _ in data)
    connection.execute(
        f"INSERT INTO {table} ({columns}) VALUES ({parameters})", tuple(data.values())
    ).close()


@contextmanager
def _raw(path: Path) -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(path)
    try:
        yield connection
    finally:
        connection.close()


def test_factory_is_lazy_and_resolved_aliases_share_one_pool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "missing" / "trace.db"
    store = get_storage(path)
    assert get_storage(Path("missing/../missing/trace.db")) is store
    assert Storage(path)._pool is store._pool
    assert store.path == path.resolve()
    assert not path.parent.exists()
    store.initialize()
    assert path.is_file()
    store.initialize()
    alias = tmp_path / "alias.db"
    alias.symlink_to(path)
    assert get_storage(alias) is store


def test_schema_contains_all_canonical_columns_keys_and_required_indexes(tmp_path: Path) -> None:
    store = get_storage(tmp_path / "schema.db")
    with store._connection() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert tables == {
            "traces",
            "spans",
            "reviews",
            "judge_runs",
            "guard_controls",
            "guard_policies",
            "guard_audit_log",
            "sqlite_sequence",
        }
        for table, model in [
            ("traces", Trace),
            ("spans", Span),
            ("reviews", Review),
            ("judge_runs", JudgeRun),
        ]:
            columns = list(connection.execute(f"PRAGMA table_info({table})"))
            assert {row[1] for row in columns} == set(model.model_fields)
            expected = (
                ["trace_id", "span_id"]
                if table == "spans"
                else ["id" if table == "judge_runs" else "trace_id"]
            )
            assert [row[1] for row in sorted(columns, key=lambda row: row[5]) if row[5]] == expected
            assert all(row[3] == 1 for row in columns if row[5])
        indexes = {
            row[0]: row[1]
            for row in connection.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL"
            )
        }
        assert set(indexes) == {
            "traces_order_idx",
            "spans_parent_idx",
            "reviews_label_idx",
            "judge_runs_cohort_idx",
            "guard_audit_timestamp_idx",
            "guard_audit_decision_idx",
        }
        assert "started_at DESC, trace_id ASC" in indexes["traces_order_idx"]
        assert "trace_id, parent_span_id" in indexes["spans_parent_idx"]
        assert (
            "rubric_hash, provider, model, resolved_model, created_at DESC"
            in indexes["judge_runs_cohort_idx"]
        )


def test_all_four_pooled_connections_have_real_file_backed_pragmas(tmp_path: Path) -> None:
    path = tmp_path / "pragmas.db"
    store = get_storage(path)
    with ExitStack() as stack:
        connections = [stack.enter_context(store._connection()) for _ in range(4)]
        assert len({id(connection) for connection in connections}) == 4
        for connection in connections:
            for name, expected in [
                ("journal_mode", "wal"),
                ("synchronous", 1),
                ("foreign_keys", 1),
                ("busy_timeout", 5000),
                ("user_version", 2),
            ]:
                assert connection.execute(f"PRAGMA {name}").fetchone()[0] == expected
            assert connection.execute("PRAGMA database_list").fetchone()[2] == str(path.resolve())
        assert path.with_name(path.name + "-wal").exists()
    store.close()
    for connection in connections:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            connection.execute("SELECT 1")
    assert not path.with_name(path.name + "-wal").exists()
    assert not path.with_name(path.name + "-shm").exists()
    path.unlink()
    assert not path.exists()


def test_different_paths_have_isolated_data_and_pools(tmp_path: Path) -> None:
    first, second = (get_storage(tmp_path / name) for name in ("one.db", "two.db"))
    assert first._pool is not second._pool
    with first._connection() as connection:
        _insert(connection, "traces", _trace())
        connection.commit()
    with second._connection() as connection:
        assert connection.execute("SELECT count(*) FROM traces").fetchone()[0] == 0
    first.close()
    with second._connection() as connection:
        assert connection.execute("SELECT 1").fetchone()[0] == 1


@pytest.mark.parametrize("raises", [False, True])
def test_uncommitted_work_is_rolled_back_before_reuse(tmp_path: Path, raises: bool) -> None:
    store = get_storage(tmp_path / "rollback.db")
    handle: sqlite3.Connection | None = None
    try:
        with store._connection() as connection:
            handle = connection
            _insert(connection, "traces", _trace())
            assert connection.in_transaction
            if raises:
                raise LookupError("fixture failure")
    except LookupError as error:
        assert raises and str(error) == "fixture failure"
    with store._connection() as connection:
        assert connection is handle
        assert not connection.in_transaction
        assert connection.execute("SELECT count(*) FROM traces").fetchone()[0] == 0


def test_reopen_after_close_keeps_committed_records_and_closes_old_handles(tmp_path: Path) -> None:
    store = get_storage(tmp_path / "reopen.db")
    with store._connection() as first:
        _insert(first, "traces", _trace())
        first.commit()
    store.close()
    store.close()
    with pytest.raises(StorageError):
        with store._connection():
            pytest.fail("closed storage was leased")
    store.initialize()
    with store._connection() as second:
        assert second is not first
        assert second.execute("SELECT count(*) FROM traces").fetchone()[0] == 1


def test_deferred_composite_parent_fk_and_trace_cascade(tmp_path: Path) -> None:
    store = get_storage(tmp_path / "foreign-keys.db")
    with store._connection() as connection:
        _insert(connection, "traces", _trace())
        _insert(connection, "spans", _span("3" * 32, parent="2" * 32))
        _insert(connection, "spans", _span())
        _insert(connection, "reviews", _review())
        _insert(connection, "judge_runs", _judge())
        connection.commit()
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        _insert(connection, "spans", _span("4" * 32, parent="9" * 32))
        with pytest.raises(sqlite3.IntegrityError):
            connection.commit()
        connection.rollback()
        _insert(connection, "traces", _trace("5" * 32))
        _insert(connection, "spans", _span("9" * 32, trace_id="5" * 32))
        connection.commit()
        _insert(connection, "spans", _span("4" * 32, parent="9" * 32))
        with pytest.raises(sqlite3.IntegrityError):
            connection.commit()
        connection.rollback()
        connection.execute("DELETE FROM traces WHERE trace_id=?", ("1" * 32,)).close()
        connection.commit()
        for table in ("spans", "reviews", "judge_runs"):
            assert (
                connection.execute(
                    f"SELECT count(*) FROM {table} WHERE trace_id=?", ("1" * 32,)
                ).fetchone()[0]
                == 0
            )


@pytest.mark.parametrize(
    ("table", "changes"),
    [
        ("traces", {"source": "external"}),
        ("traces", {"status": "unknown"}),
        ("traces", {"trace_id": "invalid"}),
        ("traces", {"source": "seed"}),
        ("traces", {"input_tokens": -1}),
        ("traces", {"output_tokens": 1.5}),
        ("traces", {"total_tokens": 1}),
        ("traces", {"latency_ms": -1}),
        ("traces", {"latency_ms": float("inf")}),
        ("traces", {"latency_ms": None}),
        ("traces", {"name": "x" * 20_001}),
        ("traces", {"attributes": "[]"}),
        ("traces", {"user_input": "NaN"}),
        ("traces", {"started_at": "not a timestamp"}),
        ("traces", {"created_at": "2026-12-06T00:00:00+00:00"}),
        ("traces", {"ended_at": "2026-12-05T00:00:00Z"}),
        ("spans", {"kind": "unknown"}),
        ("spans", {"status": "unknown"}),
        ("spans", {"span_id": "invalid"}),
        ("spans", {"parent_span_id": "2" * 32}),
        ("spans", {"input_tokens": -1}),
        ("spans", {"output_tokens": -1}),
        ("spans", {"latency_ms": float("inf")}),
        ("reviews", {"label": "UNKNOWN"}),
        ("reviews", {"max_latency_ms": 0}),
        ("reviews", {"max_latency_ms": -1}),
        ("reviews", {"max_latency_ms": float("inf")}),
        ("reviews", {"must_contain": "{}"}),
        ("reviews", {"must_not_contain": "[NaN]"}),
        ("reviews", {"must_contain": "[" + ",".join('"x"' for _ in range(51)) + "]"}),
        ("judge_runs", {"id": "invalid"}),
        ("judge_runs", {"provider": "external"}),
        ("judge_runs", {"rubric_hash": "A" * 64}),
        ("judge_runs", {"trace_hash": "a" * 63}),
        ("judge_runs", {"verdict": "UNKNOWN"}),
        ("judge_runs", {"verdict": None}),
        ("judge_runs", {"status": "error"}),
        ("judge_runs", {"status": "unknown"}),
        ("judge_runs", {"model": " "}),
        ("judge_runs", {"resolved_model": " "}),
        ("judge_runs", {"error_code": "raw provider exception"}),
        ("judge_runs", {"provider": "none"}),
        ("judge_runs", {"model": "none"}),
    ],
)
def test_schema_rejects_invalid_enums_counts_json_and_terminal_shapes(
    tmp_path: Path, table: str, changes: dict[str, object]
) -> None:
    fixtures = {"traces": _trace(), "spans": _span(), "reviews": _review(), "judge_runs": _judge()}
    with get_storage(tmp_path / "checks.db")._connection() as connection:
        if table != "traces":
            _insert(connection, "traces", _trace())
            connection.commit()
        with pytest.raises(sqlite3.Error):
            _insert(connection, table, {**fixtures[table], **changes})
            connection.commit()


def test_atomic_migration_rolls_back_all_ddl_and_user_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "migration.db"
    monkeypatch.setattr(module, "_SCHEMA", (*module._SCHEMA, "invalid migration statement"))
    store = get_storage(path)
    with pytest.raises(StorageError, match="^Storage operation failed$"):
        store.initialize()
    with _raw(path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0
        assert connection.execute("SELECT name FROM sqlite_master").fetchall() == []


def test_failed_migration_preserves_existing_tables_and_records(tmp_path: Path) -> None:
    path = tmp_path / "legacy.db"
    with _raw(path) as connection:
        connection.execute("CREATE TABLE reviews(legacy_value TEXT)")
        connection.execute("INSERT INTO reviews VALUES ('preserve')")
        connection.commit()
    with pytest.raises(StorageError):
        get_storage(path).initialize()
    with _raw(path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0
        assert connection.execute("SELECT legacy_value FROM reviews").fetchone()[0] == "preserve"
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall() == [("reviews",)]


def test_newer_schema_is_rejected_without_changing_bytes_or_journal_mode(tmp_path: Path) -> None:
    path = tmp_path / "future-private-name.db"
    with _raw(path) as connection:
        connection.execute("CREATE TABLE future_data(value TEXT)")
        connection.execute("INSERT INTO future_data VALUES ('preserve')")
        connection.execute("PRAGMA user_version=3")
        connection.commit()
    before = path.read_bytes()
    with pytest.raises(StorageError) as error:
        get_storage(path).initialize()
    assert "private" not in str(error.value)
    assert path.read_bytes() == before
    assert sorted(item.name for item in tmp_path.iterdir()) == [path.name]
    with _raw(path) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        assert connection.execute("SELECT value FROM future_data").fetchone()[0] == "preserve"


def test_existing_version_two_schema_drift_is_rejected_without_recreation(tmp_path: Path) -> None:
    path = tmp_path / "drift.db"
    store = get_storage(path)
    store.initialize()
    store.close()
    with _raw(path) as connection:
        connection.execute("DROP INDEX spans_parent_idx")
        connection.commit()
    with pytest.raises(StorageError):
        store.initialize()
    with _raw(path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
        assert (
            connection.execute(
                "SELECT name FROM sqlite_master WHERE name='spans_parent_idx'"
            ).fetchall()
            == []
        )


def test_wal_transition_retries_busy_without_repeating_the_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_scalar = module._scalar
    original_migrate = module._migrate
    attempts: list[int] = []
    migrations: list[int] = []

    def migrate(connection: sqlite3.Connection) -> None:
        migrations.append(id(connection))
        original_migrate(connection)

    def scalar(connection: sqlite3.Connection, sql: str) -> object:
        if sql == "PRAGMA journal_mode=WAL":
            attempts.append(id(connection))
            if len(attempts) == 1:
                error = sqlite3.OperationalError("database is locked")
                error.sqlite_errorcode = sqlite3.SQLITE_BUSY
                raise error
        return original_scalar(connection, sql)

    monkeypatch.setattr(module, "_scalar", scalar)
    monkeypatch.setattr(module, "_migrate", migrate)
    store = get_storage(tmp_path / "wal-transition.db")
    store.initialize()
    assert len(attempts) == 2 and attempts[0] == attempts[1]
    assert migrations == attempts[:1]
    with store._connection() as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2


@pytest.mark.parametrize("code", [sqlite3.SQLITE_BUSY, sqlite3.SQLITE_READONLY])
def test_failed_wal_transition_is_bounded_sanitized_and_closes_its_handle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    original_scalar = module._scalar
    handles: list[sqlite3.Connection] = []

    def scalar(connection: sqlite3.Connection, sql: str) -> object:
        if sql == "PRAGMA journal_mode=WAL":
            handles.append(connection)
            error = sqlite3.OperationalError("private fixture canary")
            error.sqlite_errorcode = code
            raise error
        return original_scalar(connection, sql)

    monkeypatch.setattr(module, "_BUSY_TIMEOUT_MS", 50)
    store = get_storage(tmp_path / "failed-wal.db")
    with monkeypatch.context() as patch:
        patch.setattr(module, "_scalar", scalar)
        started = time.monotonic()
        with pytest.raises(StorageError, match="^Storage operation failed$"):
            store.initialize()
        assert time.monotonic() - started < 2
    assert len(handles) >= 2 if code == sqlite3.SQLITE_BUSY else len(handles) == 1
    assert len({id(connection) for connection in handles}) == 1
    for connection in handles:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            connection.execute("SELECT 1")
    assert store._pool.idle == [] and store._pool.opening == 0
    store.initialize()
    store.close()
    store.path.unlink()


def test_independent_openers_can_transition_to_wal_after_parallel_migrations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_migrate = module._migrate
    migrated = threading.Barrier(2, timeout=5)
    path = tmp_path / "parallel-wal.db"

    def migrate(connection: sqlite3.Connection) -> None:
        original_migrate(connection)
        migrated.wait()

    def open_connection() -> int:
        connection = module._connect(path, migrate=True)
        try:
            assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
            return id(connection)
        finally:
            connection.close()

    monkeypatch.setattr(module, "_migrate", migrate)
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(open_connection) for _ in range(2)]
        assert len({future.result(timeout=10) for future in futures}) == 2
    path.unlink()


def test_pool_checkout_limit_is_bounded_and_never_shares_a_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = get_storage(tmp_path / "bounded.db")
    monkeypatch.setattr(module, "_CHECKOUT_TIMEOUT_SECONDS", 0.05)
    with ExitStack() as stack, ThreadPoolExecutor(max_workers=1) as executor:
        connections = [stack.enter_context(store._connection()) for _ in range(4)]
        assert len({id(connection) for connection in connections}) == 4

        def checkout() -> float:
            started = time.monotonic()
            with pytest.raises(StorageError):
                with Storage(store.path)._connection():
                    pytest.fail("fifth connection was created")
            return time.monotonic() - started

        assert 0.03 <= executor.submit(checkout).result(timeout=2) < 1


def test_parallel_first_open_and_writes_reuse_at_most_four_connections(tmp_path: Path) -> None:
    path = tmp_path / "parallel.db"
    store = get_storage(path)
    start = threading.Barrier(4, timeout=5)
    leases = threading.Barrier(4, timeout=5)

    def work(index: int) -> int:
        start.wait()
        get_storage(path).initialize()
        with store._connection() as connection:
            identity = id(connection)
            leases.wait()
            _insert(connection, "traces", _trace(f"{index:032x}"))
            connection.commit()
            assert connection.execute("SELECT count(*) FROM traces").fetchone()[0] >= 1
            return identity

    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(work, index) for index in range(4)]
        identities = {future.result(timeout=10) for future in futures}
    assert len(identities) == 4
    with store._connection() as connection:
        assert connection.execute("SELECT count(*) FROM traces").fetchone()[0] == 4


def test_wal_reader_is_not_blocked_by_an_uncommitted_writer(tmp_path: Path) -> None:
    store = get_storage(tmp_path / "wal-reader.db")
    store.initialize()
    # Provision the reader connection before starting the writer transaction.
    with store._connection(), store._connection():
        pass
    written, release = threading.Event(), threading.Event()

    def writer() -> None:
        with store._connection() as connection:
            _insert(connection, "traces", _trace())
            written.set()
            assert release.wait(5)
            connection.commit()

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(writer)
        try:
            assert written.wait(5)
            with store._connection() as connection:
                assert connection.execute("SELECT count(*) FROM traces").fetchone()[0] == 0
        finally:
            release.set()
        future.result(timeout=5)
    with store._connection() as connection:
        assert connection.execute("SELECT count(*) FROM traces").fetchone()[0] == 1


def test_busy_database_honors_five_second_timeout_and_closes_failed_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "busy.db"
    store = get_storage(path)
    store.initialize()
    store.close()
    original_connect = sqlite3.connect
    connections: list[sqlite3.Connection] = []
    statements: list[str] = []

    def connect(database: Path, *, timeout: float, check_same_thread: bool) -> sqlite3.Connection:
        assert timeout == 5 and not check_same_thread
        connection = original_connect(
            database, timeout=timeout, check_same_thread=check_same_thread
        )
        connections.append(connection)
        connection.set_trace_callback(statements.append)
        return connection

    with _raw(path) as locker:
        locker.execute("BEGIN IMMEDIATE")
        monkeypatch.setattr(module.sqlite3, "connect", connect)
        started = time.monotonic()
        with pytest.raises(StorageError, match="^Storage operation failed$") as failure:
            store.initialize()
        elapsed = time.monotonic() - started
        # Wall time includes runner descheduling and filesystem setup as well as the busy wait.
        assert 4.5 <= elapsed < 15
        assert "PRAGMA busy_timeout=5000" in statements and "BEGIN IMMEDIATE" in statements
        cause = failure.value.__context__
        assert isinstance(cause, sqlite3.OperationalError)
        assert cause.sqlite_errorcode & 0xFF == sqlite3.SQLITE_BUSY
        assert len(connections) == 1
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            connections[0].execute("SELECT 1")
        locker.rollback()
    store.initialize()
    assert len(connections) == 2
    assert connections[1].execute("PRAGMA busy_timeout").fetchone()[0] == 5000


def test_close_waits_for_active_lease_without_closing_it_mid_operation(tmp_path: Path) -> None:
    store = get_storage(tmp_path / "close.db")
    entered, release, closing = threading.Event(), threading.Event(), threading.Event()

    def worker() -> sqlite3.Connection:
        with store._connection() as connection:
            entered.set()
            assert release.wait(5)
            assert connection.execute("SELECT 1").fetchone()[0] == 1
            return connection

    def closer() -> None:
        closing.set()
        store.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        active = executor.submit(worker)
        assert entered.wait(5)
        closed = executor.submit(closer)
        assert closing.wait(5)
        try:
            assert not closed.done()
        finally:
            release.set()
        connection = active.result(timeout=5)
        closed.result(timeout=5)
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")


def test_close_timeout_finishes_cleanup_when_the_lease_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = get_storage(tmp_path / "close-timeout.db")
    monkeypatch.setattr(module, "_CLOSE_TIMEOUT_SECONDS", 0.05)
    with store._connection() as connection, ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(store.close)
        with pytest.raises(StorageError):
            future.result(timeout=2)
        assert connection.execute("SELECT 1").fetchone()[0] == 1
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")
    store.initialize()


def test_reopen_cannot_race_an_unfinished_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = get_storage(tmp_path / "reopen-race.db")
    entered, release = threading.Event(), threading.Event()
    closing_wait, closing_resume = threading.Event(), threading.Event()
    original_wait = module._Pool._wait

    def paused_wait(pool: module._Pool, deadline: float) -> None:
        original_wait(pool, deadline)
        if threading.current_thread().name == "storage-closer":
            pool.condition.release()
            try:
                closing_wait.set()
                assert closing_resume.wait(5)
            finally:
                pool.condition.acquire()

    monkeypatch.setattr(module._Pool, "_wait", paused_wait)

    def lease() -> None:
        with store._connection():
            entered.set()
            assert release.wait(5)

    errors: list[BaseException] = []

    def close() -> None:
        try:
            store.close()
        except StorageError as error:
            errors.append(error)

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(lease)
        assert entered.wait(5)
        closer = threading.Thread(target=close, name="storage-closer")
        closer.start()
        # Wait until close is actually blocked on the lease before releasing it.
        with store._pool.condition:
            assert store._pool.condition.wait_for(lambda: store._pool.closers == 1, timeout=5)
        release.set()
        try:
            assert closing_wait.wait(5)
            with pytest.raises(StorageError):
                store.initialize()
        finally:
            closing_resume.set()
        future.result(timeout=5)
        closer.join(5)
        assert not closer.is_alive()
    assert errors == []
    store.initialize()
    store.close()
    assert store._pool.idle == []


def test_creation_failure_closes_every_handle_and_all_pools_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    created: list[sqlite3.Connection] = []
    original_connect = sqlite3.connect

    def tracked_connect(
        database: Path, *, timeout: float, check_same_thread: bool
    ) -> sqlite3.Connection:
        connection = original_connect(
            database, timeout=timeout, check_same_thread=check_same_thread
        )
        created.append(connection)
        return connection

    monkeypatch.setattr(module.sqlite3, "connect", tracked_connect)
    first, second = get_storage(tmp_path / "first.db"), get_storage(tmp_path / "second.db")
    first.initialize()
    second.initialize()
    with monkeypatch.context() as patch:
        patch.setattr(module, "_SCHEMA", (*module._SCHEMA, "invalid migration statement"))
        with pytest.raises(StorageError):
            get_storage(tmp_path / "broken.db").initialize()
    assert len(created) == 3
    close_all_storage()
    for connection in created:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            connection.execute("SELECT 1")
    for path in tmp_path.iterdir():
        path.unlink()
    assert list(tmp_path.iterdir()) == []


def test_close_cannot_deadlock_its_own_thread_lease(tmp_path: Path) -> None:
    store = get_storage(tmp_path / "own-lease.db")
    with store._connection() as connection:
        with pytest.raises(StorageError):
            store.close()
        assert connection.execute("SELECT 1").fetchone()[0] == 1


def test_broken_connection_is_discarded_after_failed_rollback(tmp_path: Path) -> None:
    store = get_storage(tmp_path / "broken.db")
    with pytest.raises(StorageError):
        with store._connection() as broken:
            broken.close()
    with store._connection() as replacement:
        assert replacement is not broken
        assert replacement.execute("SELECT 1").fetchone()[0] == 1


@pytest.mark.parametrize("name", [":memory:", "invalid\x00name"])
def test_non_file_or_invalid_paths_fail_with_safe_errors(tmp_path: Path, name: str) -> None:
    with pytest.raises(StorageError, match="^Storage operation failed$"):
        get_storage(tmp_path / name)


def test_file_used_as_parent_directory_is_rejected_safely(tmp_path: Path) -> None:
    parent = tmp_path / "private-value"
    parent.write_text("preserve")
    with pytest.raises(StorageError, match="^Storage operation failed$"):
        get_storage(parent / "child.db").initialize()
    assert parent.read_text() == "preserve"


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory permission test")
def test_unwritable_directory_is_rejected_and_can_be_retried(tmp_path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root bypasses filesystem permissions")
    parent = tmp_path / "restricted"
    parent.mkdir()
    parent.chmod(0o500)
    store = get_storage(parent / "trace.db")
    try:
        with pytest.raises(StorageError, match="^Storage operation failed$"):
            store.initialize()
    finally:
        parent.chmod(0o700)
    store.initialize()


def _process_open(path: str, start: ProcessEvent, channel: Connection) -> None:
    try:
        channel.send(("ready", os.getpid()))
        if not start.wait(10):
            raise RuntimeError("start event timed out")
        store = get_storage(Path(path))
        store.initialize()
        with store._connection() as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
        close_all_storage()
        channel.send(("ok", version))
    except (StorageError, RuntimeError) as error:
        channel.send(("error", str(error)))
    finally:
        channel.close()


def test_simultaneous_process_migrations_are_serialized(tmp_path: Path) -> None:
    context = multiprocessing.get_context("spawn")
    start = context.Event()
    channels: list[Connection] = []
    processes: list[multiprocessing.Process] = []
    try:
        for _ in range(3):
            parent, child = context.Pipe()
            process = context.Process(
                target=_process_open, args=(str(tmp_path / "process.db"), start, child)
            )
            process.start()
            child.close()
            channels.append(parent)
            processes.append(process)
        for channel in channels:
            assert channel.poll(10)
            assert channel.recv()[0] == "ready"
        start.set()
        for channel in channels:
            assert channel.poll(15)
            assert channel.recv() == ("ok", 2)
        for process in processes:
            process.join(5)
            assert process.exitcode == 0
    finally:
        for channel in channels:
            channel.close()
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join(5)
            process.close()


def _fork_open(store: Storage, channel: Connection) -> None:
    try:
        rejected = False
        try:
            store.initialize()
        except StorageError:
            rejected = True
        fresh = get_storage(store.path)
        fresh.initialize()
        close_all_storage()
        channel.send((rejected, fresh._pool is not store._pool))
    finally:
        channel.close()


@pytest.mark.skipif(not hasattr(os, "fork"), reason="fork unavailable on this platform")
def test_fork_invalidates_parent_stores_and_child_uses_fresh_pool(tmp_path: Path) -> None:
    context = multiprocessing.get_context("fork")
    store = get_storage(tmp_path / "fork.db")
    store.initialize()
    parent, child = context.Pipe()
    process = context.Process(target=_fork_open, args=(store, child))
    try:
        with store._connection() as connection:
            process.start()
            child.close()
            assert parent.poll(10)
            assert parent.recv() == (True, True)
            process.join(5)
            assert process.exitcode == 0
            assert connection.execute("SELECT 1").fetchone()[0] == 1
    finally:
        parent.close()
        if process.is_alive():
            process.terminate()
            process.join(5)
        process.close()


def test_storage_import_performs_no_filesystem_database_or_network_work(tmp_path: Path) -> None:
    script = """
import sys
from pathlib import Path
from unittest.mock import patch
def audit(event: str, args: tuple[object, ...]) -> None:
    if event in {'os.mkdir', 'sqlite3.connect', 'socket.connect', 'socket.getaddrinfo'}:
        raise AssertionError(event)
    if event == 'open' and isinstance(args[2], int) and args[2] & (1 | 2 | 64 | 512 | 1024):
        raise AssertionError('filesystem write')
sys.addaudithook(audit)
with patch.object(Path, 'home', side_effect=AssertionError('home at import')):
    with patch.object(Path, 'resolve', side_effect=AssertionError('resolve at import')):
        import traceguard.storage
assert not traceguard.storage._pools
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == result.stderr == ""
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("error_type", [StorageError, ConflictError, NotFoundError])
def test_domain_errors_have_stable_sanitized_messages(error_type: type[StorageError]) -> None:
    assert str(error_type()) == error_type.message
    assert issubclass(error_type, StorageError)


def _bundle(identity: str = "1" * 32, *, name: str = "fixture") -> TraceBundle:
    trace = {**_trace(identity), "name": name, "user_input": "question", "output": "answer"}
    trace["attributes"] = {"z": 1, "a": "雪"}
    span = {**_span(trace_id=identity), "input_payload": None, "output_payload": "answer"}
    span["attributes"] = {}
    return TraceBundle.model_validate({"trace": trace, "spans": [span]})


def _run(identity: str = "1" * 32) -> JudgeRun:
    return JudgeRun.model_validate({**_judge(), "trace_id": identity})


def test_public_bundle_round_trip_derives_usage_and_preserves_input(tmp_path: Path) -> None:
    store = get_storage(tmp_path / "public.db")
    original = _bundle()
    span = original.spans[0].model_copy(update={"input_tokens": 7, "output_tokens": 11})
    untrusted = TraceBundle.model_construct(trace=original.trace, spans=[span])
    before = untrusted.model_dump_json()
    assert store.insert_bundle(untrusted)
    assert untrusted.model_dump_json() == before
    detail = store.get_trace(original.trace.trace_id)
    assert detail is not None
    usage = (detail.trace.input_tokens, detail.trace.output_tokens, detail.trace.total_tokens)
    assert usage == (7, 11, 18)
    assert (detail.spans[0].input_tokens, detail.spans[0].output_tokens) == (7, 11)
    assert detail.trace.attributes == {"a": "雪", "z": 1}
    with store._connection() as connection:
        row = connection.execute("SELECT attributes, started_at FROM traces").fetchone()
        assert row[0] == '{"a":"雪","z":1}'
        assert row[1] == "2026-12-06T00:00:00.000000Z"
    store.close()
    store.initialize()
    assert store.get_trace(original.trace.trace_id) == detail
    with store._connection() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2


@pytest.mark.parametrize("empty", [False, True])
def test_incomplete_forests_and_empty_bundles_are_supported(tmp_path: Path, empty: bool) -> None:
    original = _bundle()
    trace = original.trace.model_copy(update={"status": "incomplete", "ended_at": None})
    spans = (
        []
        if empty
        else [original.spans[0], original.spans[0].model_copy(update={"span_id": "3" * 32})]
    )
    bundle = TraceBundle.model_construct(trace=trace, spans=spans)
    store = get_storage(tmp_path / "forest.db")
    assert store.insert_bundle(bundle)
    detail = store.get_trace(trace.trace_id)
    assert detail is not None and len(detail.spans) == len(spans)
    assert detail.trace.status == "incomplete" and detail.trace.ended_at is None


@pytest.mark.parametrize(
    "bad",
    [
        "foreign",
        "missing_parent",
        "cycle",
        "duplicate",
        "nan",
        "bool",
        "json_key",
        "huge_integer",
        "extra",
        "oversized",
    ],
)
def test_storage_revalidates_constructed_and_mutated_bundles(tmp_path: Path, bad: str) -> None:
    bundle = _bundle()
    trace, span = bundle.trace, bundle.spans[0]
    spans = [span]
    if bad == "foreign":
        spans = [span.model_copy(update={"trace_id": "9" * 32})]
    elif bad == "missing_parent":
        spans = [span.model_copy(update={"parent_span_id": "3" * 32})]
    elif bad == "cycle":
        spans = [
            span.model_copy(update={"parent_span_id": "3" * 32}),
            span.model_copy(update={"span_id": "3" * 32, "parent_span_id": span.span_id}),
        ]
    elif bad == "duplicate":
        spans = [span, span]
    elif bad == "nan":
        trace.attributes["bad"] = float("nan")
    elif bad == "bool":
        spans = [span.model_copy(update={"input_tokens": True})]
    elif bad == "json_key":
        trace = trace.model_copy(update={"attributes": {1: "private"}})
    elif bad == "huge_integer":
        spans = [span.model_copy(update={"input_tokens": 1 << 63})]
    elif bad == "extra":
        trace = trace.model_copy(update={"status": "private-invalid-status"})
    else:
        spans = [span] * 1001
    invalid = TraceBundle.model_construct(trace=trace, spans=spans)
    store = get_storage(tmp_path / "invalid.db")
    with pytest.raises(StorageError, match="^Storage operation failed$"):
        store.insert_bundle(invalid)
    assert store.list_traces().total == 0


def test_duplicates_ignore_created_at_and_span_order_and_preserve_reviews(tmp_path: Path) -> None:
    original = _bundle()
    parent = original.spans[0]
    child = parent.model_copy(update={"span_id": "3" * 32, "parent_span_id": parent.span_id})
    bundle = TraceBundle(trace=original.trace, spans=[child, parent])
    store = get_storage(tmp_path / "duplicates.db")
    assert store.insert_bundle(bundle)
    review = store.save_review(bundle.trace.trace_id, ReviewInput(label="BAD", notes="keep"))
    store.save_judge_run(_run())
    duplicate = TraceBundle(
        trace=bundle.trace.model_copy(update={"created_at": datetime.now(timezone.utc)}),
        spans=[parent, child],
    )
    assert store.insert_bundle(duplicate) is False
    for changed in [
        TraceBundle(
            trace=bundle.trace.model_copy(update={"name": "different"}), spans=bundle.spans
        ),
        TraceBundle(trace=bundle.trace, spans=[parent]),
    ]:
        with pytest.raises(ConflictError):
            store.insert_bundle(changed)
    detail = store.get_trace(bundle.trace.trace_id)
    assert detail is not None and detail.review == review and len(detail.judge_runs) == 1
    assert detail.trace.created_at == bundle.trace.created_at


def test_duplicate_comparison_uses_scrubbed_content(tmp_path: Path) -> None:
    store = get_storage(tmp_path / "scrub-duplicates.db")
    assert store.insert_bundle(_bundle(name="PASSWORD=one-secret"))
    assert store.insert_bundle(_bundle(name="PASSWORD=other-secret")) is False


def test_halfway_bundle_failure_rolls_back_and_hides_sql_error(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = _bundle()
    second = bundle.spans[0].model_copy(update={"span_id": "3" * 32})
    bundle = TraceBundle(trace=bundle.trace, spans=[*bundle.spans, second])
    store = get_storage(tmp_path / "atomic.db")
    with store._connection() as connection:
        connection.execute(
            "CREATE TRIGGER reject_second BEFORE INSERT ON spans "
            f"WHEN NEW.span_id = '{second.span_id}' BEGIN "
            "SELECT RAISE(ABORT, 'private-sql-canary'); END"
        ).close()
        connection.commit()
    with pytest.raises(StorageError, match="^Storage operation failed$"):
        store.insert_bundle(bundle)
    assert store.get_trace(bundle.trace.trace_id) is None
    with store._connection() as connection:
        assert connection.execute("SELECT count(*) FROM spans").fetchone()[0] == 0
        connection.execute("DROP TRIGGER reject_second").close()
        connection.commit()
    assert "private-sql-canary" not in caplog.text + capsys.readouterr().out
    assert store.insert_bundle(bundle)


@pytest.mark.parametrize("needle", ["%", "_", "\\", "' OR 1=1 --", "雪"])
def test_search_is_literal_and_parameterized(tmp_path: Path, needle: str) -> None:
    store = get_storage(tmp_path / "search.db")
    assert store.insert_bundle(_bundle(name=f"prefix {needle} suffix"))
    assert store.insert_bundle(_bundle("4" * 32, name="unrelated"))
    page = store.list_traces(q=needle)
    assert page.total == 1 and page.items[0].trace_id == "1" * 32
    assert "user_input" not in page.items[0].model_dump()


def test_filters_pagination_and_subsecond_order_are_stable(tmp_path: Path) -> None:
    store = get_storage(tmp_path / "pages.db")
    for index, stamp in [(1, _STAMP), (2, "2026-12-06T00:00:00.000001Z"), (3, _STAMP)]:
        bundle = _bundle(f"{index:032x}")
        trace = Trace.model_validate(
            {**bundle.trace.model_dump(), "started_at": stamp, "ended_at": None}
        )
        assert store.insert_bundle(TraceBundle(trace=trace, spans=bundle.spans))
    store.save_review(f"{1:032x}", ReviewInput(label="GOOD"))
    store.save_review(f"{2:032x}", ReviewInput(label="BAD"))
    page = store.list_traces(limit=2)
    assert [item.trace_id for item in page.items] == [f"{2:032x}", f"{1:032x}"]
    assert page.total == 3 and page.offset == 0 and page.limit == 2
    assert store.list_traces(offset=2).items[0].trace_id == f"{3:032x}"
    assert store.list_traces(offset=100).items == []
    assert store.list_traces(offset=100).total == 3
    for label, count in [("GOOD", 1), ("BAD", 1), ("UNREVIEWED", 1)]:
        assert store.list_traces(**{"label": label}, source=Source.SDK).total == count
    assert store.list_traces(source=Source.OTLP).total == 0
    assert store.list_traces(q="missing").total == 0


@pytest.mark.parametrize(
    "options",
    [
        {"limit": 0},
        {"limit": 201},
        {"limit": True},
        {"limit": 1.5},
        {"offset": -1},
        {"offset": True},
        {"offset": 1 << 63},
        {"source": "external"},
        {"label": "OTHER"},
        {"q": None},
        {"q": "x" * 20_001},
    ],
)
def test_invalid_query_bounds_are_rejected(tmp_path: Path, options: dict[str, object]) -> None:
    with pytest.raises(StorageError):
        get_storage(tmp_path / "query.db").list_traces(**options)


@pytest.mark.parametrize("identity", ["not-an-id", "' OR 1=1 --", "A" * 32])
def test_invalid_lookup_and_review_ids_are_rejected(tmp_path: Path, identity: str) -> None:
    store = get_storage(tmp_path / "ids.db")
    with pytest.raises(StorageError):
        store.get_trace(identity)
    with pytest.raises(StorageError):
        store.save_review(identity, ReviewInput(label="BAD"))


def test_review_replacement_and_missing_foreign_keys(tmp_path: Path) -> None:
    store = get_storage(tmp_path / "reviews.db")
    assert store.get_trace("1" * 32) is None
    with pytest.raises(NotFoundError):
        store.save_review("1" * 32, ReviewInput(label="BAD"))
    with pytest.raises(NotFoundError):
        store.save_judge_run(_run())
    assert store.insert_bundle(_bundle())
    store.save_review(
        "1" * 32,
        ReviewInput(
            label="BAD", corrected_output="correction", must_contain=["correction"], notes="old"
        ),
    )
    saved = store.save_review("1" * 32, ReviewInput(label="GOOD"))
    assert saved.corrected_output is None and saved.must_contain == [] and saved.notes == ""
    detail = store.get_trace("1" * 32)
    assert detail is not None and detail.review == saved
    # BAD remains valid without exportable correction/rules.
    assert store.save_review("1" * 32, ReviewInput(label="BAD")).corrected_output is None


def test_scrubbed_review_rules_are_revalidated_before_replacement(tmp_path: Path) -> None:
    store = get_storage(tmp_path / "rules.db")
    assert store.insert_bundle(_bundle())
    saved = store.save_review("1" * 32, ReviewInput(label="GOOD", notes="preserve"))
    invalid = ReviewInput(
        label="BAD", must_contain=["a@example.com"], must_not_contain=["b@example.com"]
    )
    with pytest.raises(ReviewValidationError):
        store.save_review("1" * 32, invalid)
    detail = store.get_trace("1" * 32)
    assert detail is not None and detail.review == saved


def test_judge_runs_are_idempotent_and_conflicts_preserve_cohort_fields(tmp_path: Path) -> None:
    store = get_storage(tmp_path / "judges.db")
    assert store.insert_bundle(_bundle())
    run = _run()
    store.save_judge_run(run)
    store.save_judge_run(run)
    with pytest.raises(ConflictError):
        store.save_judge_run(run.model_copy(update={"reason": "changed"}))
    other = run.model_copy(
        update={"id": "87654321-4321-4321-8321-cba987654321", "resolved_model": "resolved-fixture"}
    )
    store.save_judge_run(other)
    detail = store.get_trace(run.trace_id)
    assert detail is not None and detail.judge_runs == [run, other]
    assert detail.judge_runs[1].trace_hash == run.trace_hash


def test_reviewed_iteration_fetches_multiple_batches(tmp_path: Path) -> None:
    store = get_storage(tmp_path / "reviewed.db")
    for index in range(53):
        identity = f"{index:032x}"
        assert store.insert_bundle(_bundle(identity))
        if index < 52:
            store.save_review(identity, ReviewInput(label="GOOD" if index % 2 else "BAD"))
    details = store.list_reviewed_traces()
    assert len(details) == 52
    assert [detail.trace.trace_id for detail in details] == [f"{index:032x}" for index in range(52)]
    assert all(detail.review is not None and len(detail.spans) == 1 for detail in details)


def test_concurrent_duplicate_ingestion_commits_one_bundle(tmp_path: Path) -> None:
    store = get_storage(tmp_path / "concurrent-duplicates.db")
    start = threading.Barrier(4, timeout=5)
    bundle = _bundle()

    def ingest() -> bool:
        start.wait()
        return store.insert_bundle(bundle)

    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(ingest) for _ in range(4)]
        results = [future.result(timeout=10) for future in futures]
    assert sorted(results) == [False, False, False, True]
    detail = store.get_trace(bundle.trace.trace_id)
    assert store.list_traces().total == 1 and detail is not None and len(detail.spans) == 1


def test_every_write_path_scrubs_raw_rows_and_live_wal_and_survives_reopen(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    store = get_storage(tmp_path / "private.db")
    secrets = ["sk-proj-" + f"canary_{index}_" * 5 for index in range(16)]
    email = "synthetic-key@example.com"
    original = _bundle()
    trace = original.trace.model_copy(
        update={
            "name": secrets[0],
            "user_input": {email: secrets[1]},
            "output": secrets[2],
            "attributes": {"nested": [secrets[3]], "input_tokens": 9876543210},
        }
    )
    span = original.spans[0].model_copy(
        update={
            "name": secrets[4],
            "input_payload": secrets[5],
            "output_payload": {email: secrets[6]},
            "attributes": {"data": secrets[7]},
        }
    )
    assert store.insert_bundle(TraceBundle(trace=trace, spans=[span]))
    store.save_review(
        trace.trace_id,
        ReviewInput(
            label="BAD",
            notes=secrets[8],
            corrected_output="good " + secrets[9],
            must_contain=["good " + secrets[10]],
            must_not_contain=["bad " + secrets[11]],
        ),
    )
    run_data = {
        **_judge(),
        "model": secrets[12],
        "resolved_model": secrets[13],
        "rubric_text": "judge " + secrets[14],
        "reason": secrets[15],
    }
    run_data["rubric_hash"] = hashlib.sha256(str(run_data["rubric_text"]).encode()).hexdigest()
    store.save_judge_run(JudgeRun.model_validate(run_data))
    failure = JudgeRun.model_validate(
        {
            **_judge(),
            "id": "87654321-4321-4321-8321-cba987654321",
            "status": "error",
            "verdict": None,
            "reason": "provider failed " + secrets[15],
            "error_code": "provider_timeout",
        }
    )
    store.save_judge_run(failure)
    expected = store.get_trace(trace.trace_id)
    assert expected is not None and expected.review is not None
    assert expected.trace.trace_id == trace.trace_id
    assert expected.trace.attributes["input_tokens"] == 9876543210
    clean_run = expected.judge_runs[0]
    assert clean_run.rubric_text == "judge [REDACTED]"
    assert clean_run.rubric_hash == hashlib.sha256(b"judge [REDACTED]").hexdigest()
    assert clean_run.trace_hash == run_data["trace_hash"]
    with store._connection() as connection:
        rows = [
            tuple(row)
            for table in ("traces", "spans", "reviews", "judge_runs")
            for row in connection.execute(f"SELECT * FROM {table}")
        ]
        wal = store.path.with_name(store.path.name + "-wal")
        assert wal.is_file() and wal.stat().st_size > 0
        raw = repr(rows).encode() + store.path.read_bytes() + wal.read_bytes()
        assert b"[REDACTED]" in raw
        for secret in [*secrets, email]:
            assert secret.encode() not in raw
    output = capsys.readouterr()
    assert not any(secret in caplog.text + output.out + output.err for secret in secrets)
    store.close()
    store.initialize()
    assert store.get_trace(trace.trace_id) == expected


@pytest.mark.parametrize("payload", [None, True, 5, 1.25, "雪", [], {}, {"list": [False, None]}])
def test_storage_preserves_json_root_types(tmp_path: Path, payload: JsonValue) -> None:
    original = _bundle()
    bundle = TraceBundle(
        trace=original.trace.model_copy(update={"user_input": payload, "output": payload}),
        spans=[original.spans[0].model_copy(update={"input_payload": payload})],
    )
    store = get_storage(tmp_path / "json-types.db")
    assert store.insert_bundle(bundle)
    detail = store.get_trace(bundle.trace.trace_id)
    assert detail is not None and detail.trace.user_input == detail.trace.output == payload
    assert detail.spans[0].input_payload == payload
    with store._connection() as connection:
        text = connection.execute("SELECT output FROM traces").fetchone()[0]
        assert json.loads(text) == payload


def test_namespaced_numeric_ids_and_hashes_are_not_scrubbed(tmp_path: Path) -> None:
    original = _bundle()
    identity, span_id = "seed:" + "9" * 64, "seed:" + "8" * 64
    trace = original.trace.model_copy(update={"trace_id": identity, "source": Source.SEED})
    span = original.spans[0].model_copy(update={"trace_id": identity, "span_id": span_id})
    store = get_storage(tmp_path / "structural.db")
    assert store.insert_bundle(TraceBundle(trace=trace, spans=[span]))
    store.save_review(identity, ReviewInput(label="GOOD"))
    run = _run(identity).model_copy(update={"trace_hash": "7" * 64})
    store.save_judge_run(run)
    detail = store.get_trace(identity)
    assert detail is not None and detail.trace.trace_id == identity
    assert detail.spans[0].span_id == span_id and detail.judge_runs[0] == run
    assert store.list_traces(label="GOOD", source=Source.SEED).items[0].trace_id == identity


def test_secret_error_codes_are_rejected_without_persistence(tmp_path: Path) -> None:
    store = get_storage(tmp_path / "error-code.db")
    assert store.insert_bundle(_bundle())
    run = JudgeRun.model_validate(
        {
            **_judge(),
            "status": "error",
            "verdict": None,
            "error_code": "gsk_private_canary_1234567890",
        }
    )
    with pytest.raises(StorageError, match="^Storage operation failed$"):
        store.save_judge_run(run)
    detail = store.get_trace(run.trace_id)
    assert detail is not None and detail.judge_runs == []


def test_no_provider_sentinel_round_trips(tmp_path: Path) -> None:
    store = get_storage(tmp_path / "unavailable.db")
    assert store.insert_bundle(_bundle())
    run = JudgeRun.model_validate(
        {
            **_judge(),
            "provider": "none",
            "model": "none",
            "status": "unavailable",
            "verdict": None,
            "reason": None,
            "error_code": "no_provider",
        }
    )
    store.save_judge_run(run)
    detail = store.get_trace(run.trace_id)
    assert detail is not None and detail.judge_runs == [run]


def test_judge_history_bound_allows_duplicate_retry_but_rejects_new_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "MAX_CONTAINER_ITEMS", 2)
    store = get_storage(tmp_path / "judge-bound.db")
    assert store.insert_bundle(_bundle())
    first = _run()
    second = first.model_copy(update={"id": "87654321-4321-4321-8321-cba987654321"})
    store.save_judge_run(first)
    store.save_judge_run(second)
    store.save_judge_run(first)
    with pytest.raises(StorageError):
        store.save_judge_run(first.model_copy(update={"id": "1" * 32}))
    detail = store.get_trace(first.trace_id)
    assert detail is not None and detail.judge_runs == [first, second]


def test_list_page_uses_one_snapshot_during_concurrent_ingestion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = get_storage(tmp_path / "snapshot.db")
    assert store.insert_bundle(_bundle())
    original_rows = module._rows
    counting, committed = threading.Event(), threading.Event()

    def rows(
        connection: sqlite3.Connection, sql: str, parameters: tuple[module.SqlValue, ...] = ()
    ) -> list[sqlite3.Row]:
        if "r.label AS review_label" in sql:
            counting.set()
            assert committed.wait(5)
        return original_rows(connection, sql, parameters)

    def writer() -> None:
        assert counting.wait(5)
        try:
            assert store.insert_bundle(_bundle("4" * 32))
        finally:
            committed.set()

    monkeypatch.setattr(module, "_rows", rows)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(writer)
        page = store.list_traces()
        future.result(timeout=5)
    assert page.total == len(page.items) == 1
    assert store.list_traces().total == 2


def test_concurrent_conflicting_ingestion_preserves_one_winner(tmp_path: Path) -> None:
    store = get_storage(tmp_path / "concurrent-conflict.db")
    start = threading.Barrier(2, timeout=5)

    def ingest(name: str) -> str:
        start.wait()
        try:
            assert store.insert_bundle(_bundle(name=name))
            return name
        except ConflictError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(ingest, name) for name in ("first", "second")]
        results = [future.result(timeout=10) for future in futures]
    assert results.count("conflict") == 1
    detail = store.get_trace("1" * 32)
    assert detail is not None and detail.trace.name in results and len(detail.spans) == 1


@pytest.mark.parametrize("table", ["reviews", "judge_runs"])
def test_failed_review_and_judge_writes_leave_previous_state(tmp_path: Path, table: str) -> None:
    store = get_storage(tmp_path / "failed-child.db")
    assert store.insert_bundle(_bundle())
    review = store.save_review("1" * 32, ReviewInput(label="GOOD", notes="keep"))
    with store._connection() as connection:
        action = "UPDATE" if table == "reviews" else "INSERT"
        connection.execute(
            f"CREATE TRIGGER reject_child BEFORE {action} ON {table} "
            "BEGIN SELECT RAISE(ABORT, 'synthetic-private-canary'); END"
        ).close()
        connection.commit()
    with pytest.raises(StorageError, match="^Storage operation failed$"):
        if table == "reviews":
            store.save_review("1" * 32, ReviewInput(label="BAD"))
        else:
            store.save_judge_run(_run())
    detail = store.get_trace("1" * 32)
    assert detail is not None and detail.review == review and detail.judge_runs == []


@pytest.mark.parametrize("opening", ["initialize", "checkout"])
def test_close_during_connection_creation_disposes_the_unleased_handle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opening: str
) -> None:
    store = get_storage(tmp_path / "opening-close.db")
    original_connect = module._connect
    created, resume = threading.Event(), threading.Event()
    handles: list[sqlite3.Connection] = []

    def delayed_connect(path: Path, *, migrate: bool) -> sqlite3.Connection:
        connection = original_connect(path, migrate=migrate)
        handles.append(connection)
        created.set()
        if not resume.wait(5):
            connection.close()
            raise AssertionError("connection creation was not released")
        return connection

    def open_store() -> None:
        if opening == "initialize":
            store.initialize()
        else:
            with store._connection():
                pytest.fail("a connection was leased after shutdown started")

    with ThreadPoolExecutor(max_workers=2) as executor, ExitStack() as stack:
        if opening == "checkout":
            stack.enter_context(store._connection())
        with monkeypatch.context() as patch:
            patch.setattr(module, "_connect", delayed_connect)
            pending = executor.submit(open_store)
            try:
                assert created.wait(5)
                closing = executor.submit(store.close)
                with store._pool.condition:
                    assert store._pool.condition.wait_for(
                        lambda: store._pool.closers == 1, timeout=5
                    )
                stack.close()
            finally:
                resume.set()
            with pytest.raises(StorageError):
                pending.result(timeout=5)
            closing.result(timeout=5)
    assert store._pool.state == "closed" and store._pool.opening == 0
    assert len(handles) == 1 and store._pool.idle == []
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        handles[0].execute("SELECT 1")
    store.initialize()
    store.close()
    store.path.unlink()


@pytest.mark.parametrize("failure", ["idle_close", "rollback_disposal"])
def test_failed_close_retains_ownership_and_shutdown_still_closes_other_pools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    original_connect = sqlite3.connect

    class CloseOnce(sqlite3.Connection):
        fail_close: bool = True
        fail_rollback: bool = False

        def rollback(self) -> None:
            if self.fail_rollback:
                raise sqlite3.OperationalError("synthetic-private-rollback")
            super().rollback()

        def close(self) -> None:
            if self.fail_close:
                self.fail_close = False
                raise sqlite3.OperationalError("synthetic-private-close")
            super().close()

    def connect(database: Path, *, timeout: float, check_same_thread: bool) -> sqlite3.Connection:
        return original_connect(
            database,
            timeout=timeout,
            check_same_thread=check_same_thread,
            factory=CloseOnce if database.name == "close-once.db" else sqlite3.Connection,
        )

    monkeypatch.setattr(module.sqlite3, "connect", connect)
    first = get_storage(tmp_path / "close-once.db")
    second = get_storage(tmp_path / "other.db")
    with first._connection() as damaged, second._connection() as healthy:
        assert isinstance(damaged, CloseOnce)
    if failure == "rollback_disposal":
        with pytest.raises(StorageError, match="^Storage operation failed$"):
            with first._connection() as connection:
                assert isinstance(connection, CloseOnce)
                connection.fail_rollback = True
        assert first._pool.state == "closing" and first._pool.idle == [damaged]
        with pytest.raises(StorageError):
            first.initialize()
    else:
        with pytest.raises(StorageError, match="^Storage operation failed$"):
            close_all_storage()
        assert first._pool.idle == [damaged]
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            healthy.execute("SELECT 1")
    close_all_storage()
    for connection in (damaged, healthy):
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            connection.execute("SELECT 1")
    assert first._pool.idle == [] and first._pool.leased == {}
    for path in tmp_path.iterdir():
        path.unlink()


def test_another_thread_cannot_release_the_owners_connection(tmp_path: Path) -> None:
    store = get_storage(tmp_path / "lease-owner.db")
    with store._connection() as connection, ThreadPoolExecutor(max_workers=1) as executor:
        with pytest.raises(StorageError):
            executor.submit(store._pool.release, connection).result(timeout=5)
        assert connection.execute("SELECT 1").fetchone()[0] == 1
        assert store._pool.leased[connection] == threading.get_ident()


def test_schema_version_is_rechecked_under_the_migration_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "concurrent-upgrade.db"
    original_migrate = module._migrate
    before: list[bytes] = []

    def upgraded(connection: sqlite3.Connection) -> None:
        connection.execute("CREATE TABLE future_data(value TEXT)").close()
        connection.execute("INSERT INTO future_data VALUES ('preserve')").close()
        connection.execute("PRAGMA user_version=3").close()
        connection.commit()
        before.append(path.read_bytes())
        original_migrate(connection)

    monkeypatch.setattr(module, "_migrate", upgraded)
    with pytest.raises(StorageError):
        get_storage(path).initialize()
    assert path.read_bytes() == before[0]
    with _raw(path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 3
        assert connection.execute("SELECT value FROM future_data").fetchone()[0] == "preserve"


@pytest.mark.parametrize("pragma", ["PRAGMA journal_mode=WAL", "PRAGMA foreign_keys"])
def test_refused_connection_settings_fail_closed_and_release_the_handle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pragma: str
) -> None:
    original_scalar = module._scalar
    handles: list[sqlite3.Connection] = []

    def refused(connection: sqlite3.Connection, sql: str) -> object:
        if sql == pragma:
            handles.append(connection)
            return "delete" if sql.endswith("WAL") else 0
        return original_scalar(connection, sql)

    store = get_storage(tmp_path / "refused-pragma.db")
    with monkeypatch.context() as patch:
        patch.setattr(module, "_scalar", refused)
        with pytest.raises(StorageError):
            store.initialize()
    assert len(handles) == 1 and store._pool.idle == [] and store._pool.opening == 0
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        handles[0].execute("SELECT 1")
    store.initialize()


@pytest.mark.parametrize("opening", ["initialize", "checkout"])
@pytest.mark.parametrize("close_failures", [1, 2])
def test_setup_failure_keeps_ownership_when_cleanup_close_also_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opening: str, close_failures: int
) -> None:
    store = get_storage(tmp_path / "setup-cleanup.db")
    original_connect, original_scalar = sqlite3.connect, module._scalar
    handles: list[sqlite3.Connection] = []

    class CloseFault(sqlite3.Connection):
        remaining: int = close_failures

        def close(self) -> None:
            if self.remaining:
                self.remaining -= 1
                raise sqlite3.OperationalError("synthetic-private-cleanup")
            super().close()

    def connect(database: Path, *, timeout: float, check_same_thread: bool) -> sqlite3.Connection:
        connection = original_connect(
            database, timeout=timeout, check_same_thread=check_same_thread, factory=CloseFault
        )
        handles.append(connection)
        return connection

    def refused(connection: sqlite3.Connection, sql: str) -> object:
        return 0 if sql == "PRAGMA foreign_keys" else original_scalar(connection, sql)

    with ExitStack() as stack:
        if opening == "checkout":
            stack.enter_context(store._connection())
        with monkeypatch.context() as patch:
            patch.setattr(module.sqlite3, "connect", connect)
            patch.setattr(module, "_scalar", refused)
            with pytest.raises(StorageError, match="^Storage operation failed$"):
                if opening == "initialize":
                    store.initialize()
                else:
                    with store._connection():
                        pytest.fail("a failed setup connection was leased")
        if close_failures == 2:
            assert store._pool.state == "closing" and handles[0] in store._pool.idle
        else:
            with pytest.raises(sqlite3.ProgrammingError, match="closed"):
                handles[0].execute("SELECT 1")
    close_all_storage()
    for connection in handles:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            connection.execute("SELECT 1")
    assert store._pool.idle == [] and store._pool.leased == {} and store._pool.opening == 0
    store.path.unlink()


def _create_genuine_v1_db(path: Path) -> None:
    """Create a genuine schema-1 database without importing v2 DDL."""
    v1_id = (
        "((length({c}) = 32 AND {c} NOT GLOB '*[^0-9a-f]*') OR "
        "(substr({c}, 1, instr({c}, ':') - 1) IN ('otlp', 'gemini_cli', 'codex_cli', 'seed') "
        "AND length(substr({c}, instr({c}, ':') + 1)) = 64 "
        "AND substr({c}, instr({c}, ':') + 1) NOT GLOB '*[^0-9a-f]*'))"
    )
    ts_fmt = "GLOB '????-??-??T??:??:??*Z' AND julianday({c}) IS NOT NULL"
    ts_req = "typeof({c}) = 'text' AND {c} " + ts_fmt
    ts_opt = "{c} IS NULL OR (" + ts_req + ")"
    num_max = "1.7976931348623157e308"
    with _raw(path) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute(
            f"""CREATE TABLE traces (
                trace_id TEXT NOT NULL PRIMARY KEY CHECK({v1_id.format(c="trace_id")}),
                source TEXT NOT NULL CHECK(
                    source IN ('sdk','otlp','gemini_cli','codex_cli','seed')
                ),
                name TEXT NOT NULL CHECK(typeof(name) = 'text' AND length(name) <= 20000),
                started_at TEXT NOT NULL CHECK({ts_req.format(c="started_at")}),
                ended_at TEXT NULL CHECK({ts_opt.format(c="ended_at")}),
                status TEXT NOT NULL CHECK(status IN ('ok','error','incomplete')),
                user_input TEXT NOT NULL CHECK(json_valid(user_input)),
                output TEXT NOT NULL CHECK(json_valid(output)),
                input_tokens INTEGER NOT NULL CHECK(
                    typeof(input_tokens) = 'integer' AND input_tokens >= 0
                ),
                output_tokens INTEGER NOT NULL CHECK(
                    typeof(output_tokens) = 'integer' AND output_tokens >= 0
                ),
                total_tokens INTEGER NOT NULL CHECK(
                    typeof(total_tokens) = 'integer' AND total_tokens >= 0
                ),
                latency_ms REAL NOT NULL CHECK(
                    typeof(latency_ms) IN ('integer', 'real')
                    AND latency_ms >= 0 AND latency_ms <= {num_max}
                ),
                attributes TEXT NOT NULL CHECK(
                    json_valid(attributes) AND json_type(attributes) = 'object'
                ),
                created_at TEXT NOT NULL CHECK({ts_req.format(c="created_at")}),
                CHECK(total_tokens = input_tokens + output_tokens),
                CHECK(ended_at IS NULL OR julianday(ended_at) >= julianday(started_at)),
                CHECK((source = 'sdk' AND length(trace_id) = 32) OR
                      (source <> 'sdk' AND substr(trace_id, 1, length(source) + 1) = source || ':'))
            )"""
        )
        conn.execute(
            f"""CREATE TABLE spans (
                trace_id TEXT NOT NULL REFERENCES traces(trace_id) ON DELETE CASCADE,
                span_id TEXT NOT NULL CHECK({v1_id.format(c="span_id")}),
                parent_span_id TEXT NULL CHECK(
                    parent_span_id IS NULL OR {v1_id.format(c="parent_span_id")}
                ),
                name TEXT NOT NULL CHECK(typeof(name) = 'text' AND length(name) <= 20000),
                kind TEXT NOT NULL CHECK(kind IN ('agent','llm','tool','retrieval','other')),
                started_at TEXT NOT NULL CHECK({ts_req.format(c="started_at")}),
                ended_at TEXT NULL CHECK({ts_opt.format(c="ended_at")}),
                status TEXT NOT NULL CHECK(status IN ('ok','error','incomplete')),
                input_payload TEXT NOT NULL CHECK(json_valid(input_payload)),
                output_payload TEXT NOT NULL CHECK(json_valid(output_payload)),
                attributes TEXT NOT NULL CHECK(
                    json_valid(attributes) AND json_type(attributes) = 'object'
                ),
                input_tokens INTEGER NOT NULL CHECK(
                    typeof(input_tokens) = 'integer' AND input_tokens >= 0
                ),
                output_tokens INTEGER NOT NULL CHECK(
                    typeof(output_tokens) = 'integer' AND output_tokens >= 0
                ),
                latency_ms REAL NOT NULL CHECK(
                    typeof(latency_ms) IN ('integer', 'real')
                    AND latency_ms >= 0 AND latency_ms <= {num_max}
                ),
                PRIMARY KEY(trace_id, span_id),
                FOREIGN KEY(trace_id, parent_span_id)
                    REFERENCES spans(trace_id, span_id) DEFERRABLE INITIALLY DEFERRED,
                CHECK(parent_span_id IS NULL OR parent_span_id <> span_id),
                CHECK(ended_at IS NULL OR julianday(ended_at) >= julianday(started_at))
            )"""
        )
        conn.execute(
            f"""CREATE TABLE reviews (
                trace_id TEXT NOT NULL PRIMARY KEY REFERENCES traces(trace_id) ON DELETE CASCADE,
                label TEXT NOT NULL CHECK(label IN ('GOOD','BAD')),
                notes TEXT NOT NULL CHECK(typeof(notes) = 'text' AND length(notes) <= 20000),
                corrected_output TEXT NULL CHECK(
                    corrected_output IS NULL
                    OR (typeof(corrected_output) = 'text' AND length(corrected_output) <= 20000)
                ),
                must_contain TEXT NOT NULL CHECK(
                    json_valid(must_contain) AND json_type(must_contain) = 'array'
                    AND json_array_length(must_contain) <= 50
                ),
                must_not_contain TEXT NOT NULL CHECK(
                    json_valid(must_not_contain) AND json_type(must_not_contain) = 'array'
                    AND json_array_length(must_not_contain) <= 50
                ),
                max_latency_ms REAL NULL CHECK(
                    max_latency_ms IS NULL OR (
                        typeof(max_latency_ms) IN ('integer', 'real')
                        AND max_latency_ms > 0 AND max_latency_ms <= {num_max}
                    )
                ),
                updated_at TEXT NOT NULL CHECK({ts_req.format(c="updated_at")})
            )"""
        )
        conn.execute(
            f"""CREATE TABLE judge_runs (
                id TEXT NOT NULL PRIMARY KEY CHECK(length(id) = 36 AND
                    substr(id,9,1) = '-' AND substr(id,14,1) = '-' AND
                    substr(id,19,1) = '-' AND substr(id,24,1) = '-' AND
                    length(replace(id,'-','')) = 32 AND replace(id,'-','') NOT GLOB '*[^0-9a-f]*'),
                trace_id TEXT NOT NULL REFERENCES traces(trace_id) ON DELETE CASCADE,
                provider TEXT NOT NULL CHECK(provider IN ('gemini','groq','ollama','none')),
                model TEXT NOT NULL CHECK(typeof(model) = 'text' AND length(model) <= 20000),
                resolved_model TEXT NULL CHECK(
                    resolved_model IS NULL
                    OR (typeof(resolved_model) = 'text' AND length(resolved_model) <= 20000)
                ),
                rubric_hash TEXT NOT NULL CHECK(
                    length(rubric_hash) = 64 AND rubric_hash NOT GLOB '*[^0-9a-f]*'
                ),
                rubric_text TEXT NOT NULL CHECK(
                    typeof(rubric_text) = 'text' AND length(rubric_text) <= 8000
                ),
                trace_hash TEXT NOT NULL CHECK(
                    length(trace_hash) = 64 AND trace_hash NOT GLOB '*[^0-9a-f]*'
                ),
                status TEXT NOT NULL CHECK(status IN ('ok','error','unavailable')),
                verdict TEXT NULL CHECK(verdict IS NULL OR verdict IN ('PASS','FAIL')),
                reason TEXT NULL CHECK(
                    reason IS NULL OR (typeof(reason) = 'text' AND length(reason) <= 20000)
                ),
                error_code TEXT NULL CHECK(error_code IS NULL OR
                    (length(error_code) BETWEEN 1 AND 100 AND error_code GLOB '[A-Za-z]*'
                     AND error_code NOT GLOB '*[^A-Za-z0-9_]*')),
                latency_ms REAL NOT NULL CHECK(
                    typeof(latency_ms) IN ('integer', 'real')
                    AND latency_ms >= 0 AND latency_ms <= {num_max}
                ),
                created_at TEXT NOT NULL CHECK({ts_req.format(c="created_at")}),
                CHECK(length(trim(model)) > 0 AND length(trim(rubric_text)) > 0),
                CHECK(resolved_model IS NULL OR length(trim(resolved_model)) > 0),
                CHECK((status = 'ok' AND verdict IS NOT NULL AND reason IS NOT NULL
                       AND error_code IS NULL) OR
                      (status <> 'ok' AND verdict IS NULL AND error_code IS NOT NULL)),
                CHECK((provider = 'none' AND model = 'none' AND resolved_model IS NULL
                       AND status = 'unavailable') OR (provider <> 'none' AND model <> 'none'))
            )"""
        )
        conn.execute("CREATE INDEX traces_order_idx ON traces(started_at DESC, trace_id ASC)")
        conn.execute("CREATE INDEX spans_parent_idx ON spans(trace_id, parent_span_id)")
        conn.execute("CREATE INDEX reviews_label_idx ON reviews(label, trace_id)")
        conn.execute(
            "CREATE INDEX judge_runs_cohort_idx ON judge_runs"
            "(trace_id, rubric_hash, provider, model, resolved_model, created_at DESC, id ASC)"
        )
        tid = "1" * 32
        sid1 = "2" * 32
        sid2 = "3" * 32
        conn.execute(
            "INSERT INTO traces VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                tid, "sdk", "legacy", "2026-12-06T00:00:00.000000Z",
                "2026-12-06T00:00:01.000000Z", "ok", '"hi"', '"bye"',
                2, 3, 5, 12.5, '{"k":1}', "2026-12-06T00:00:02.000000Z",
            ),
        )
        conn.execute(
            "INSERT INTO spans VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                tid, sid1, None, "root", "agent",
                "2026-12-06T00:00:00.000000Z", "2026-12-06T00:00:01.000000Z",
                "ok", '"hi"', '"bye"', "{}", 2, 0, 12.5,
            ),
        )
        conn.execute(
            "INSERT INTO spans VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                tid, sid2, sid1, "child", "llm",
                "2026-12-06T00:00:00.100000Z", "2026-12-06T00:00:00.900000Z",
                "ok", '"q"', '"a"', "{}", 0, 3, 8.0,
            ),
        )
        conn.execute(
            "INSERT INTO reviews VALUES (?,?,?,?,?,?,?,?)",
            (
                tid, "BAD", "needs fix", "fixed", '["fixed"]', '["bad"]',
                50.0, "2026-12-06T00:00:03.000000Z",
            ),
        )
        conn.execute(
            "INSERT INTO judge_runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "00000000-0000-4000-8000-000000000001", tid, "ollama", "m1", "m1",
                "a" * 64, "Check", "b" * 64, "ok", "FAIL", "bad", None, 4.0,
                "2026-12-06T00:00:04.000000Z",
            ),
        )
        conn.execute("PRAGMA user_version=1")
        conn.commit()


def test_populated_v1_to_v2_migration_preserves_data_and_reopen_keeps_toggles(
    tmp_path: Path,
) -> None:
    path = tmp_path / "v1-populated.db"
    _create_genuine_v1_db(path)
    with _raw(path) as conn:
        before_traces = [tuple(r) for r in conn.execute("SELECT * FROM traces ORDER BY trace_id")]
        before_spans = [tuple(r) for r in conn.execute("SELECT * FROM spans ORDER BY span_id")]
        before_reviews = [tuple(r) for r in conn.execute("SELECT * FROM reviews ORDER BY trace_id")]
        before_runs = [tuple(r) for r in conn.execute("SELECT * FROM judge_runs ORDER BY id")]
    store = get_storage(path)
    store.initialize()
    with _raw(path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
        assert [
            tuple(r) for r in conn.execute("SELECT * FROM traces ORDER BY trace_id")
        ] == before_traces
        assert [
            tuple(r) for r in conn.execute("SELECT * FROM spans ORDER BY span_id")
        ] == before_spans
        assert [
            tuple(r) for r in conn.execute("SELECT * FROM reviews ORDER BY trace_id")
        ] == before_reviews
        assert [
            tuple(r) for r in conn.execute("SELECT * FROM judge_runs ORDER BY id")
        ] == before_runs
        controls = conn.execute("SELECT scope, target, enabled FROM guard_controls").fetchall()
        assert {(r[0], r[1]): r[2] for r in controls} == {
            ("global", "*"): 0,
            ("group", "finance-agents"): 0,
            ("group", "ot-scada-agents"): 0,
            ("group", "support-agents"): 0,
        }
        policies = conn.execute("SELECT rule_id, enabled FROM guard_policies").fetchall()
        assert {r[0]: r[1] for r in policies} == {
            "block_pii_bulk_export": 1,
            "enforce_plc_safety_bounds": 1,
            "block_sql_and_prompt_injection": 1,
            "block_unauthorized_destructive_ops": 1,
        }
        conn.execute("UPDATE guard_controls SET enabled=1, reason='halt' WHERE scope='global'")
        conn.commit()
    store.close()
    store.initialize()
    with store._connection() as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
        row = conn.execute(
            "SELECT enabled, reason FROM guard_controls WHERE scope='global'"
        ).fetchone()
        assert row is not None and tuple(row) == (1, "halt")


def test_v1_to_v2_midway_failure_rolls_back_and_restores_foreign_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "v1-rollback.db"
    _create_genuine_v1_db(path)
    original_seed = module._seed_v2_defaults

    def fail_seed(connection: sqlite3.Connection, now: str) -> None:
        original_seed(connection, now)
        raise sqlite3.OperationalError("injected migration failure")

    monkeypatch.setattr(module, "_seed_v2_defaults", fail_seed)
    store = get_storage(path)
    with pytest.raises(StorageError):
        store.initialize()
    with _raw(path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM traces").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM spans").fetchone()[0] == 2
        assert conn.execute("SELECT count(*) FROM reviews").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM judge_runs").fetchone()[0] == 1
        leaked = conn.execute(
            "SELECT name FROM sqlite_master WHERE name LIKE '%_v2_rebuild'"
        ).fetchall()
        assert leaked == []


def test_r2_01_missing_v2_control_or_policy_fails_closed_even_when_empty(tmp_path: Path) -> None:
    path = tmp_path / "r2-01.db"
    store = get_storage(path)
    store.initialize()
    store.close()
    with _raw(path) as conn:
        conn.execute("DELETE FROM guard_controls WHERE scope='global'")
        conn.commit()
    with pytest.raises(StorageError):
        store.initialize()
    with _raw(path) as conn:
        row = conn.execute(
            "SELECT count(*) FROM guard_controls WHERE scope='global'"
        ).fetchone()
        assert row is not None and row[0] == 0


def test_reserved_mcp_policy_gate_rejected_by_insert_bundle_and_projected_in_summary(
    tmp_path: Path,
) -> None:
    store = get_storage(tmp_path / "gate.db")
    gate_tid = f"mcp_policy_gate:{'a' * 64}"
    gate_sid = f"mcp_policy_gate:{'b' * 64}"
    gate_bundle = TraceBundle(
        trace=Trace(
            trace_id=gate_tid,
            source=Source.MCP_POLICY_GATE,
            name="policy_gate",
            started_at=datetime(2026, 12, 6, tzinfo=timezone.utc),
            ended_at=datetime(2026, 12, 6, 0, 0, 1, tzinfo=timezone.utc),
            status="ok",
            user_input={"tool": "query_customer_db"},
            output={"decision": "ALLOW"},
            input_tokens=0,
            output_tokens=0,
            total_tokens=0,
            latency_ms=1.0,
            attributes={"simulated": True},
            created_at=datetime(2026, 12, 6, tzinfo=timezone.utc),
        ),
        spans=[
            Span(
                trace_id=gate_tid,
                span_id=gate_sid,
                parent_span_id=None,
                name="policy_gate",
                kind="agent",
                started_at=datetime(2026, 12, 6, tzinfo=timezone.utc),
                ended_at=datetime(2026, 12, 6, 0, 0, 1, tzinfo=timezone.utc),
                status="ok",
                input_payload={},
                output_payload={},
                attributes={"simulated": True},
                input_tokens=0,
                output_tokens=0,
                latency_ms=1.0,
            )
        ],
    )
    with pytest.raises(StorageError):
        store.insert_bundle(gate_bundle)
    with store._transaction(write=True) as conn:
        assert module._insert_bundle_on_connection(conn, gate_bundle) is True
        conn.execute(
            "INSERT INTO guard_audit_log (trace_id, timestamp, agent_id, agent_group, tool_name, "
            "decision, http_status, rule_id, latency_ms, payload_json, payload_sha256, "
            "prev_hash, entry_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                gate_tid, "2026-12-06T00:00:00.000000Z", "agent-1", "support-agents",
                "query_customer_db", "ALLOW", 200, "allow", 0.5, "{}", "0" * 64, "0" * 64, "1" * 64,
            ),
        ).close()
    page = store.list_traces()
    assert len(page.items) == 1
    assert page.items[0].guard is not None
    assert page.items[0].guard.decision == "ALLOW"
    assert page.items[0].guard.http_status == 200


def _spawn_append_worker(db_path: str, index: int, start_event: object, q: object) -> None:
    from datetime import datetime, timezone

    from traceguard.models import Span, SpanKind, Trace, TraceBundle, TraceStatus
    from traceguard.storage import close_all_storage, get_storage

    store = get_storage(Path(db_path))
    store.initialize()
    try:
        tid = f"mcp_policy_gate:{index:064x}"
        sid = f"mcp_policy_gate:{(index + 1000):064x}"
        ts = datetime(2026, 12, 6, 0, 0, index % 60, tzinfo=timezone.utc)
        ts_str = ts.isoformat(timespec="microseconds").replace("+00:00", "Z")
        bundle = TraceBundle(
            trace=Trace(
                trace_id=tid,
                source=Source.MCP_POLICY_GATE,
                name="guard:query_customer_db",
                started_at=ts,
                ended_at=ts,
                status=TraceStatus.ERROR,
                user_input={"agent_id": f"proc-{index}"},
                output={"decision": "BLOCK_POLICY"},
                input_tokens=0,
                output_tokens=0,
                total_tokens=0,
                latency_ms=0.5,
                attributes={"simulated": True},
                created_at=ts,
            ),
            spans=[
                Span(
                    trace_id=tid,
                    span_id=sid,
                    parent_span_id=None,
                    name="policy_gate",
                    kind=SpanKind.AGENT,
                    started_at=ts,
                    ended_at=ts,
                    status=TraceStatus.ERROR,
                    input_payload={},
                    output_payload={},
                    attributes={"simulated": True},
                    input_tokens=0,
                    output_tokens=0,
                    latency_ms=0.5,
                )
            ],
        )
        payload = json.dumps(
            {
                "hash_version": 1,
                "request": {
                    "agent_id": f"proc-{index}",
                    "agent_group": "support-agents",
                    "tool_name": "query_customer_db",
                },
                "reason": "Blocked",
                "latency_ms": 0.5,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        import hashlib

        payload_sha = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        start_event.wait(timeout=10)  # type: ignore[attr-defined]
        seq, _prev, _entry = store.append_guard_evaluation(
            bundle=bundle,
            timestamp_str=ts_str,
            agent_id=f"proc-{index}",
            agent_group="support-agents",
            tool_name="query_customer_db",
            decision="BLOCK_POLICY",
            http_status=403,
            rule_id="block_sql_and_prompt_injection",
            decision_latency_ms=0.5,
            payload_json=payload,
            payload_sha256=payload_sha,
        )
        q.put(("ok", seq))  # type: ignore[attr-defined]
    finally:
        close_all_storage()


def test_atomic_guard_append_rolls_back_on_midway_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = get_storage(tmp_path / "atomic-fail.db")
    store.initialize()
    tid = f"mcp_policy_gate:{'d' * 64}"
    sid = f"mcp_policy_gate:{'e' * 64}"
    ts = datetime(2026, 12, 6, tzinfo=timezone.utc)
    bundle = TraceBundle(
        trace=Trace(
            trace_id=tid,
            source=Source.MCP_POLICY_GATE,
            name="guard:query_customer_db",
            started_at=ts,
            ended_at=ts,
            status="error",
            user_input={},
            output={},
            input_tokens=0,
            output_tokens=0,
            total_tokens=0,
            latency_ms=0.1,
            attributes={"simulated": True},
            created_at=ts,
        ),
        spans=[
            Span(
                trace_id=tid,
                span_id=sid,
                parent_span_id=None,
                name="policy_gate",
                kind="agent",
                started_at=ts,
                ended_at=ts,
                status="error",
                input_payload={},
                output_payload={},
                attributes={"simulated": True},
                input_tokens=0,
                output_tokens=0,
                latency_ms=0.1,
            )
        ],
    )

    def fail_finalize(*_args: object, **_kwargs: object) -> None:
        raise sqlite3.OperationalError("injected midway failure")

    monkeypatch.setattr(store, "_finalize_guard_audit_row", fail_finalize)
    with pytest.raises(StorageError):
        store.append_guard_evaluation(
            bundle=bundle,
            timestamp_str="2026-12-06T00:00:00.000000Z",
            agent_id="agent-1",
            agent_group="support-agents",
            tool_name="query_customer_db",
            decision="BLOCK_POLICY",
            http_status=403,
            rule_id="block_sql_and_prompt_injection",
            decision_latency_ms=0.1,
            payload_json='{"hash_version":1,"latency_ms":0.1,"reason":"x","request":{"agent_group":"support-agents","agent_id":"agent-1","tool_name":"query_customer_db"}}',
            payload_sha256="0" * 64,
        )
    assert store.list_traces().total == 0
    assert store.verify_guard_ledger().total_entries == 0
    assert store.verify_guard_ledger().valid is True


def test_separate_process_no_fork_appenders_never_fork_chain(tmp_path: Path) -> None:
    path = tmp_path / "spawn-chain.db"
    store = get_storage(path)
    store.initialize()
    store.close()
    ctx = multiprocessing.get_context("spawn")
    start_event = ctx.Event()
    q: object = ctx.Queue()
    procs = [
        ctx.Process(target=_spawn_append_worker, args=(str(path), i + 1, start_event, q))
        for i in range(4)
    ]
    for proc in procs:
        proc.start()
    start_event.set()
    seqs: list[int] = []
    for proc in procs:
        proc.join(15)
        assert proc.exitcode == 0
        status, seq = q.get(timeout=5)  # type: ignore[attr-defined]
        assert status == "ok"
        seqs.append(seq)
    assert sorted(seqs) == [1, 2, 3, 4]
    reopened = get_storage(path)
    reopened.initialize()
    verification = reopened.verify_guard_ledger()
    assert verification.valid is True
    assert verification.total_entries == 4
