from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import ClassVar, Final, Literal, TypeAlias, TypeVar

from pydantic import TypeAdapter

from traceguard.config import (
    DEFAULT_PAGE_SIZE,
    MAX_CONTAINER_ITEMS,
    MAX_PAGE_SIZE,
    MAX_TEXT_CHARACTERS,
    MAX_TRACE_SPANS,
)
from traceguard.models import (
    CanonicalId,
    CanonicalModel,
    JudgeRun,
    Review,
    ReviewInput,
    Source,
    Span,
    Trace,
    TraceBundle,
    TraceDetail,
    TracePage,
    TraceSummary,
)
from traceguard.scrubber import scrub

SCHEMA_VERSION: Final = 1
_POOL_SIZE: Final = 4
_BUSY_TIMEOUT_MS: Final = 5_000
_WAL_RETRY_INTERVAL_SECONDS: Final = 0.01
_CHECKOUT_TIMEOUT_SECONDS: Final = 5.0
_CLOSE_TIMEOUT_SECONDS: Final = 5.0
_MAX_SQL_INTEGER: Final = (1 << 63) - 1
_ID_ADAPTER: Final[TypeAdapter[str]] = TypeAdapter(CanonicalId)
_JSON_FIELDS: Final = {
    "traces": ("user_input", "output", "attributes"),
    "spans": ("input_payload", "output_payload", "attributes"),
    "reviews": ("must_contain", "must_not_contain"),
    "judge_runs": (),
}
_TIMESTAMP_FIELDS: Final = frozenset({"started_at", "ended_at", "created_at", "updated_at"})
_SUMMARY_SELECT: Final = ", ".join(
    f"t.{name}" for name in TraceSummary.model_fields if name != "review_label"
)
SqlValue: TypeAlias = str | int | float | None
Table: TypeAlias = Literal["traces", "spans", "reviews", "judge_runs"]
Model = TypeVar("Model", bound=CanonicalModel)


class StorageError(RuntimeError):
    message: ClassVar[str] = "Storage operation failed"

    def __init__(self) -> None:
        super().__init__(self.message)


class ConflictError(StorageError):
    message = "Trace identity conflicts with stored content"


class NotFoundError(StorageError):
    message = "Trace not found"


class ReviewValidationError(StorageError):
    message = "Review is invalid after privacy normalization"


class _ConnectionCleanupError(StorageError):
    """Transfer a failed setup handle back to its pool when close also fails."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        super().__init__()
        self.connection = connection


def _identifier(column: str) -> str:
    digest = f"substr({column}, instr({column}, ':') + 1)"
    return (
        f"((length({column}) = 32 AND {column} NOT GLOB '*[^0-9a-f]*') OR "
        f"(substr({column}, 1, instr({column}, ':') - 1) "
        "IN ('otlp', 'gemini_cli', 'codex_cli', 'seed') AND "
        f"length({digest}) = 64 AND {digest} NOT GLOB '*[^0-9a-f]*'))"
    )


def _counter(column: str) -> str:
    return f"{column} INTEGER NOT NULL CHECK(typeof({column}) = 'integer' AND {column} >= 0)"


def _duration(column: str, *, nullable: bool = False, positive: bool = False) -> str:
    bound = ">" if positive else ">="
    valid = (
        f"typeof({column}) IN ('integer', 'real') AND {column} {bound} 0 "
        f"AND {column} <= 1.7976931348623157e308"
    )
    check = f"{column} IS NULL OR ({valid})" if nullable else valid
    return f"{column} REAL {'NULL' if nullable else 'NOT NULL'} CHECK({check})"


def _text(column: str, *, nullable: bool = False, maximum: int = MAX_TEXT_CHARACTERS) -> str:
    check = f"typeof({column}) = 'text' AND length({column}) <= {maximum}"
    if nullable:
        check = f"{column} IS NULL OR ({check})"
    return f"{column} TEXT {'NULL' if nullable else 'NOT NULL'} CHECK({check})"


def _timestamp(column: str, *, nullable: bool = False) -> str:
    valid = (
        f"typeof({column}) = 'text' AND {column} GLOB '????-??-??T??:??:??*Z' "
        f"AND julianday({column}) IS NOT NULL"
    )
    check = f"{column} IS NULL OR ({valid})" if nullable else valid
    return f"{column} TEXT {'NULL' if nullable else 'NOT NULL'} CHECK({check})"


def _json(column: str, *, kind: str | None = None, maximum: int | None = None) -> str:
    checks = [f"json_valid({column})"]
    if kind is not None:
        checks.append(f"json_type({column}) = '{kind}'")
    if maximum is not None:
        checks.append(f"json_array_length({column}) <= {maximum}")
    return f"{column} TEXT NOT NULL CHECK({' AND '.join(checks)})"


_SCHEMA: Final[tuple[str, ...]] = (
    f"""CREATE TABLE traces (
        trace_id TEXT NOT NULL PRIMARY KEY CHECK({_identifier("trace_id")}),
        source TEXT NOT NULL CHECK(source IN ('sdk','otlp','gemini_cli','codex_cli','seed')),
        {_text("name")}, {_timestamp("started_at")}, {_timestamp("ended_at", nullable=True)},
        status TEXT NOT NULL CHECK(status IN ('ok','error','incomplete')),
        {_json("user_input")}, {_json("output")},
        {_counter("input_tokens")}, {_counter("output_tokens")}, {_counter("total_tokens")},
        {_duration("latency_ms")}, {_json("attributes", kind="object")},
        {_timestamp("created_at")},
        CHECK(total_tokens = input_tokens + output_tokens),
        CHECK(ended_at IS NULL OR julianday(ended_at) >= julianday(started_at)),
        CHECK((source = 'sdk' AND length(trace_id) = 32) OR
              (source <> 'sdk' AND substr(trace_id, 1, length(source) + 1) = source || ':'))
    )""",
    f"""CREATE TABLE spans (
        trace_id TEXT NOT NULL REFERENCES traces(trace_id) ON DELETE CASCADE,
        span_id TEXT NOT NULL CHECK({_identifier("span_id")}),
        parent_span_id TEXT NULL CHECK(parent_span_id IS NULL OR {_identifier("parent_span_id")}),
        {_text("name")},
        kind TEXT NOT NULL CHECK(kind IN ('agent','llm','tool','retrieval','other')),
        {_timestamp("started_at")}, {_timestamp("ended_at", nullable=True)},
        status TEXT NOT NULL CHECK(status IN ('ok','error','incomplete')),
        {_json("input_payload")}, {_json("output_payload")}, {_json("attributes", kind="object")},
        {_counter("input_tokens")}, {_counter("output_tokens")}, {_duration("latency_ms")},
        PRIMARY KEY(trace_id, span_id),
        FOREIGN KEY(trace_id, parent_span_id) REFERENCES spans(trace_id, span_id)
            DEFERRABLE INITIALLY DEFERRED,
        CHECK(parent_span_id IS NULL OR parent_span_id <> span_id),
        CHECK(ended_at IS NULL OR julianday(ended_at) >= julianday(started_at))
    )""",
    f"""CREATE TABLE reviews (
        trace_id TEXT NOT NULL PRIMARY KEY REFERENCES traces(trace_id) ON DELETE CASCADE,
        label TEXT NOT NULL CHECK(label IN ('GOOD','BAD')),
        {_text("notes")}, {_text("corrected_output", nullable=True)},
        {_json("must_contain", kind="array", maximum=50)},
        {_json("must_not_contain", kind="array", maximum=50)},
        {_duration("max_latency_ms", nullable=True, positive=True)}, {_timestamp("updated_at")}
    )""",
    f"""CREATE TABLE judge_runs (
        id TEXT NOT NULL PRIMARY KEY CHECK(length(id) = 36 AND
            substr(id,9,1) = '-' AND substr(id,14,1) = '-' AND
            substr(id,19,1) = '-' AND substr(id,24,1) = '-' AND
            length(replace(id,'-','')) = 32 AND replace(id,'-','') NOT GLOB '*[^0-9a-f]*'),
        trace_id TEXT NOT NULL REFERENCES traces(trace_id) ON DELETE CASCADE,
        provider TEXT NOT NULL CHECK(provider IN ('gemini','groq','ollama','none')),
        {_text("model")}, {_text("resolved_model", nullable=True)},
        rubric_hash TEXT NOT NULL CHECK(length(rubric_hash) = 64 AND
            rubric_hash NOT GLOB '*[^0-9a-f]*'),
        {_text("rubric_text", maximum=8_000)},
        trace_hash TEXT NOT NULL CHECK(length(trace_hash) = 64 AND
            trace_hash NOT GLOB '*[^0-9a-f]*'),
        status TEXT NOT NULL CHECK(status IN ('ok','error','unavailable')),
        verdict TEXT NULL CHECK(verdict IS NULL OR verdict IN ('PASS','FAIL')),
        {_text("reason", nullable=True)},
        error_code TEXT NULL CHECK(error_code IS NULL OR
            (length(error_code) BETWEEN 1 AND 100 AND error_code GLOB '[A-Za-z]*'
             AND error_code NOT GLOB '*[^A-Za-z0-9_]*')),
        {_duration("latency_ms")}, {_timestamp("created_at")},
        CHECK(length(trim(model)) > 0 AND length(trim(rubric_text)) > 0),
        CHECK(resolved_model IS NULL OR length(trim(resolved_model)) > 0),
        CHECK((status = 'ok' AND verdict IS NOT NULL AND reason IS NOT NULL
               AND error_code IS NULL) OR
              (status <> 'ok' AND verdict IS NULL AND error_code IS NOT NULL)),
        CHECK((provider = 'none' AND model = 'none' AND resolved_model IS NULL
               AND status = 'unavailable') OR (provider <> 'none' AND model <> 'none'))
    )""",
    "CREATE INDEX traces_order_idx ON traces(started_at DESC, trace_id ASC)",
    "CREATE INDEX spans_parent_idx ON spans(trace_id, parent_span_id)",
    "CREATE INDEX reviews_label_idx ON reviews(label, trace_id)",
    "CREATE INDEX judge_runs_cohort_idx ON judge_runs"
    "(trace_id, rubric_hash, provider, model, resolved_model, created_at DESC, id ASC)",
)


def _scalar(connection: sqlite3.Connection, sql: str) -> object:
    cursor = connection.execute(sql)
    try:
        row = cursor.fetchone()
        if row is None:
            raise StorageError()
        return row[0]
    finally:
        cursor.close()


def _migrate(connection: sqlite3.Connection) -> None:
    connection.execute("BEGIN IMMEDIATE").close()
    try:
        version = _scalar(connection, "PRAGMA user_version")
        if type(version) is not int or version > SCHEMA_VERSION or version < 0:
            raise StorageError()
        if version == 0:
            for statement in _SCHEMA:
                connection.execute(statement).close()
            connection.execute(f"PRAGMA user_version={SCHEMA_VERSION}").close()
        # Schema version 1 has one migration: reject drift instead of repairing it destructively.
        for statement in _SCHEMA:
            cursor = connection.execute(
                "SELECT sql FROM sqlite_master WHERE name = ?", (statement.split()[2],)
            )
            try:
                row = cursor.fetchone()
                if row is None or "".join(row[0].split()) != "".join(statement.split()):
                    raise StorageError()
            finally:
                cursor.close()
        connection.commit()
    finally:
        connection.rollback()


def _enable_wal(connection: sqlite3.Connection) -> None:
    deadline = time.monotonic() + _BUSY_TIMEOUT_MS / 1_000
    retry = threading.Event()
    while True:
        try:
            if _scalar(connection, "PRAGMA journal_mode=WAL") != "wal":
                raise StorageError()
            return
        except sqlite3.OperationalError as error:
            code = getattr(error, "sqlite_errorcode", None)
            remaining = deadline - time.monotonic()
            if type(code) is not int or code & 0xFF != sqlite3.SQLITE_BUSY or remaining <= 0:
                raise
            # SQLite can skip its busy handler when concurrent openers change journal mode.
            retry.wait(min(_WAL_RETRY_INTERVAL_SECONDS, remaining))


def _connect(path: Path, *, migrate: bool) -> sqlite3.Connection:
    connection: sqlite3.Connection | None = None
    ready = False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(
            path,
            timeout=_BUSY_TIMEOUT_MS / 1_000,
            check_same_thread=False,
        )
        connection.row_factory = sqlite3.Row
        connection.execute(f"PRAGMA busy_timeout={_BUSY_TIMEOUT_MS}").close()
        version = _scalar(connection, "PRAGMA user_version")
        if type(version) is not int or version > SCHEMA_VERSION:
            raise StorageError()
        if migrate:
            _migrate(connection)
        _enable_wal(connection)
        connection.execute("PRAGMA synchronous=NORMAL").close()
        connection.execute("PRAGMA foreign_keys=ON").close()
        if _scalar(connection, "PRAGMA foreign_keys") != 1:
            raise StorageError()
        ready = True
        return connection
    except (OSError, sqlite3.Error):
        raise StorageError() from None
    finally:
        if connection is not None and not ready:
            try:
                connection.close()
            except sqlite3.Error:
                raise _ConnectionCleanupError(connection) from None


PoolState = Literal["new", "initializing", "open", "closing", "closed"]


class _Pool:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.pid = os.getpid()
        self.condition = threading.Condition()
        self.state: PoolState = "new"
        self.idle: list[sqlite3.Connection] = []
        self.leased: dict[sqlite3.Connection, int] = {}
        self.opening = 0
        self.closers = 0

    def _check_process(self) -> None:
        if self.pid != os.getpid():
            raise StorageError()

    def _wait(self, deadline: float) -> None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise StorageError()
        self.condition.wait(remaining)

    def _finish_close(self) -> None:
        if (
            self.state == "closing"
            and not self.leased
            and not self.opening
            and not self.idle
            and not self.closers
        ):
            self.state = "closed"

    def _dispose(self, connection: sqlite3.Connection) -> None:
        try:
            connection.close()
        except sqlite3.Error:
            # Retain ownership for a later close retry, never lease the damaged handle.
            self.idle.append(connection)
            self.state = "closing"
            raise StorageError() from None

    def initialize(self, *, reopen: bool = True) -> None:
        self._check_process()
        deadline = time.monotonic() + _CHECKOUT_TIMEOUT_SECONDS
        with self.condition:
            while self.state == "initializing":
                self._wait(deadline)
            if self.state == "open":
                return
            if self.state == "closing" or (self.state == "closed" and not reopen):
                raise StorageError()
            self.state = "initializing"
            self.opening += 1
        connection: sqlite3.Connection | None = None
        accepted = False
        setup_failed = False
        try:
            try:
                connection = _connect(self.path, migrate=True)
            except _ConnectionCleanupError as error:
                connection = error.connection
                setup_failed = True
        finally:
            with self.condition:
                self.opening -= 1
                if connection is not None and not setup_failed and self.state == "initializing":
                    self.idle.append(connection)
                    self.state = "open"
                    accepted = True
                else:
                    if self.state == "initializing":
                        self.state = "closed"
                    try:
                        if connection is not None:
                            self._dispose(connection)
                    finally:
                        self._finish_close()
                        self.condition.notify_all()
                self.condition.notify_all()
        if not accepted:
            raise StorageError()

    def acquire(self) -> sqlite3.Connection:
        self._check_process()
        deadline = time.monotonic() + _CHECKOUT_TIMEOUT_SECONDS
        self.initialize(reopen=False)
        with self.condition:
            while True:
                if self.state != "open":
                    raise StorageError()
                if self.idle:
                    connection = self.idle.pop()
                    self.leased[connection] = threading.get_ident()
                    return connection
                if len(self.leased) + self.opening < _POOL_SIZE:
                    self.opening += 1
                    break
                self._wait(deadline)
        connection = None
        accepted = False
        setup_failed = False
        try:
            try:
                connection = _connect(self.path, migrate=False)
            except _ConnectionCleanupError as error:
                connection = error.connection
                setup_failed = True
        finally:
            with self.condition:
                self.opening -= 1
                if connection is not None and not setup_failed and self.state == "open":
                    self.leased[connection] = threading.get_ident()
                    accepted = True
                else:
                    try:
                        if connection is not None:
                            self._dispose(connection)
                    finally:
                        self._finish_close()
                        self.condition.notify_all()
                self.condition.notify_all()
        if connection is None or not accepted:
            raise StorageError()
        return connection

    def release(self, connection: sqlite3.Connection) -> None:
        self._check_process()
        with self.condition:
            if self.leased.get(connection) != threading.get_ident():
                raise StorageError()
        usable = False
        try:
            connection.rollback()
            usable = True
        except sqlite3.Error:
            raise StorageError() from None
        finally:
            with self.condition:
                del self.leased[connection]
                try:
                    if usable and self.state == "open":
                        self.idle.append(connection)
                    else:
                        self._dispose(connection)
                finally:
                    self._finish_close()
                    self.condition.notify_all()

    def close(self) -> None:
        self._check_process()
        deadline = time.monotonic() + _CLOSE_TIMEOUT_SECONDS
        with self.condition:
            if threading.get_ident() in self.leased.values():
                raise StorageError()
            self.closers += 1
            self.state = "closing"
            self.condition.notify_all()
            try:
                for connection in tuple(self.idle):
                    try:
                        connection.close()
                    except sqlite3.Error:
                        continue
                    self.idle.remove(connection)
                while self.leased or self.opening:
                    self._wait(deadline)
                if self.idle:
                    raise StorageError()
            finally:
                self.closers -= 1
                self._finish_close()
                self.condition.notify_all()


_registry_lock = threading.RLock()
_pools: dict[str, _Pool] = {}
_storages: dict[str, Storage] = {}
_inherited_pools: list[_Pool] = []


def _after_fork() -> None:
    global _registry_lock, _pools, _storages
    # Parent SQLite mutexes may have been held by vanished threads. Never operate
    # on those handles in the child, including through a finalizer. OS exit owns
    # their inherited descriptors; fresh child stores use fresh connections.
    _inherited_pools.extend(_pools.values())
    _pools = {}
    _storages = {}
    _registry_lock = threading.RLock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork)


def _resolved(path: Path) -> Path:
    try:
        if path.name == ":memory:" or "\x00" in str(path):
            raise StorageError()
        return path.expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        raise StorageError() from None


def _canonical_json(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    )


def _clean_fields(value: Model, names: tuple[str, ...]) -> Model:
    data: dict[str, object] = value.model_dump(mode="python")
    for name in names:
        data[name] = scrub(data[name])
    return type(value).model_validate(data)


def _clean_bundle(bundle: TraceBundle) -> TraceBundle:
    try:
        if not isinstance(bundle, TraceBundle) or type(bundle.spans) is not list:
            raise StorageError()
        if len(bundle.spans) > MAX_TRACE_SPANS:
            raise StorageError()
        trace = _clean_fields(
            Trace.model_validate(bundle.trace), ("name", "user_input", "output", "attributes")
        )
        spans = [
            _clean_fields(
                Span.model_validate(span), ("name", "input_payload", "output_payload", "attributes")
            )
            for span in bundle.spans
        ]
        input_tokens = sum(span.input_tokens for span in spans)
        output_tokens = sum(span.output_tokens for span in spans)
        data = trace.model_dump()
        data.update(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=input_tokens + output_tokens,
        )
        return TraceBundle(trace=Trace.model_validate(data), spans=spans)
    except (ValueError, TypeError, OverflowError):
        raise StorageError() from None


def _clean_review(review: ReviewInput) -> ReviewInput:
    try:
        return _clean_fields(
            ReviewInput.model_validate(review),
            ("notes", "corrected_output", "must_contain", "must_not_contain"),
        )
    except (ValueError, TypeError, OverflowError):
        raise ReviewValidationError() from None


def _clean_run(run: JudgeRun) -> JudgeRun:
    try:
        validated = JudgeRun.model_validate(run)
        data: dict[str, object] = validated.model_dump()
        for name in ("model", "resolved_model", "rubric_text", "reason", "error_code"):
            data[name] = scrub(data[name])
        rubric = data["rubric_text"]
        if not isinstance(rubric, str):
            raise StorageError()
        rubric = rubric.replace("\r\n", "\n").strip()
        data["rubric_text"] = rubric
        data["rubric_hash"] = hashlib.sha256(rubric.encode("utf-8")).hexdigest()
        return JudgeRun.model_validate(data)
    except (ValueError, TypeError, OverflowError):
        raise StorageError() from None


def _validated_id(trace_id: str) -> str:
    try:
        return _ID_ADAPTER.validate_python(trace_id, strict=True)
    except (ValueError, TypeError):
        raise StorageError() from None


def _one(
    connection: sqlite3.Connection, sql: str, parameters: tuple[SqlValue, ...] = ()
) -> sqlite3.Row | None:
    cursor = connection.execute(sql, parameters)
    try:
        return cursor.fetchone()
    finally:
        cursor.close()


def _rows(
    connection: sqlite3.Connection, sql: str, parameters: tuple[SqlValue, ...] = ()
) -> list[sqlite3.Row]:
    cursor = connection.execute(sql, parameters)
    try:
        return cursor.fetchall()
    finally:
        cursor.close()


def _decode(row: sqlite3.Row, model: type[Model], table: Table) -> Model:
    data: dict[str, object] = dict(row)
    for name in _JSON_FIELDS[table]:
        text = data[name]
        if not isinstance(text, str):
            raise StorageError()
        data[name] = json.loads(text)
    return model.model_validate(data)


def _record(value: CanonicalModel, table: Table) -> tuple[tuple[str, ...], tuple[SqlValue, ...]]:
    data: dict[str, object] = value.model_dump(mode="json")
    values: list[SqlValue] = []
    for name, item in data.items():
        if name in _JSON_FIELDS[table]:
            item = _canonical_json(item)
        elif name in _TIMESTAMP_FIELDS and item is not None:
            stamp = getattr(value, name)
            if not isinstance(stamp, datetime):
                raise StorageError()
            # Fixed precision makes TEXT ordering chronological even within one second.
            item = stamp.isoformat(timespec="microseconds").replace("+00:00", "Z")
        if type(item) is int and not 0 <= item <= _MAX_SQL_INTEGER:
            raise StorageError()
        if item is not None and (type(item) is bool or not isinstance(item, (str, int, float))):
            raise StorageError()
        values.append(item)
    return tuple(data), tuple(values)


def _insert_record(connection: sqlite3.Connection, table: Table, value: CanonicalModel) -> None:
    columns, values = _record(value, table)
    connection.execute(
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
        values,
    ).close()


def _read_bundle(connection: sqlite3.Connection, trace_id: str) -> TraceBundle | None:
    row = _one(connection, "SELECT * FROM traces WHERE trace_id = ?", (trace_id,))
    if row is None:
        return None
    spans = _rows(
        connection,
        "SELECT * FROM spans WHERE trace_id = ? ORDER BY started_at, span_id LIMIT ?",
        (trace_id, MAX_TRACE_SPANS + 1),
    )
    return TraceBundle(
        trace=_decode(row, Trace, "traces"),
        spans=[_decode(span, Span, "spans") for span in spans],
    )


def _read_detail(connection: sqlite3.Connection, trace_id: str) -> TraceDetail | None:
    bundle = _read_bundle(connection, trace_id)
    if bundle is None:
        return None
    review = _one(connection, "SELECT * FROM reviews WHERE trace_id = ?", (trace_id,))
    runs = _rows(
        connection,
        "SELECT * FROM judge_runs WHERE trace_id = ? ORDER BY created_at, id LIMIT ?",
        (trace_id, MAX_CONTAINER_ITEMS + 1),
    )
    return TraceDetail(
        trace=bundle.trace,
        spans=bundle.spans,
        review=None if review is None else _decode(review, Review, "reviews"),
        judge_runs=[_decode(row, JudgeRun, "judge_runs") for row in runs],
    )


def _bundle_content(bundle: TraceBundle) -> str:
    return _canonical_json(
        {
            "trace": bundle.trace.model_dump(mode="json", exclude={"created_at"}),
            "spans": [
                span.model_dump(mode="json")
                for span in sorted(bundle.spans, key=lambda s: s.span_id)
            ],
        }
    )


class Storage:
    def __init__(self, path: Path) -> None:
        self.path = _resolved(path)
        key = os.path.normcase(str(self.path))
        with _registry_lock:
            pool = _pools.get(key)
            if pool is None:
                pool = _Pool(self.path)
                _pools[key] = pool
            self._pool = pool

    def initialize(self) -> None:
        self._pool.initialize()

    def close(self) -> None:
        self._pool.close()

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        """Internal exclusive lease; only explicit commits survive its rollback."""
        connection = self._pool.acquire()
        try:
            yield connection
        finally:
            self._pool.release(connection)

    @contextmanager
    def _transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        try:
            with self._connection() as connection:
                connection.execute("BEGIN IMMEDIATE" if write else "BEGIN").close()
                yield connection
                if write:
                    connection.commit()
        except (sqlite3.Error, ValueError, TypeError, OverflowError):
            raise StorageError() from None

    def insert_bundle(self, bundle: TraceBundle) -> bool:
        clean = _clean_bundle(bundle)
        with self._transaction(write=True) as connection:
            existing = _read_bundle(connection, clean.trace.trace_id)
            if existing is not None:
                if _bundle_content(existing) == _bundle_content(clean):
                    return False
                raise ConflictError()
            _insert_record(connection, "traces", clean.trace)
            for span in clean.spans:
                _insert_record(connection, "spans", span)
        return True

    def list_traces(
        self,
        *,
        label: Literal["GOOD", "BAD", "UNREVIEWED"] | None = None,
        source: Source | None = None,
        q: str = "",
        limit: int = DEFAULT_PAGE_SIZE,
        offset: int = 0,
    ) -> TracePage:
        if (
            label not in (None, "GOOD", "BAD", "UNREVIEWED")
            or (source is not None and not isinstance(source, Source))
            or type(q) is not str
            or len(q) > MAX_TEXT_CHARACTERS
            or type(limit) is not int
            or not 1 <= limit <= MAX_PAGE_SIZE
            or type(offset) is not int
            or not 0 <= offset <= _MAX_SQL_INTEGER
        ):
            raise StorageError()
        clauses: list[str] = []
        parameters: list[SqlValue] = []
        if label == "UNREVIEWED":
            clauses.append("r.trace_id IS NULL")
        elif label is not None:
            clauses.append("r.label = ?")
            parameters.append(label)
        if source is not None:
            clauses.append("t.source = ?")
            parameters.append(source.value)
        if q:
            clauses.append("instr(t.name, ?) > 0")
            query = scrub(q)
            if not isinstance(query, str):
                raise StorageError()
            parameters.append(query)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        tables = " FROM traces t LEFT JOIN reviews r ON r.trace_id = t.trace_id"
        with self._transaction() as connection:
            total = _one(connection, "SELECT count(*)" + tables + where, tuple(parameters))
            rows = _rows(
                connection,
                f"SELECT {_SUMMARY_SELECT}, r.label AS review_label"
                + tables
                + where
                + " ORDER BY t.started_at DESC, t.trace_id ASC LIMIT ? OFFSET ?",
                (*parameters, limit, offset),
            )
            if total is None:
                raise StorageError()
            return TracePage(
                items=[TraceSummary.model_validate(dict(row)) for row in rows],
                total=total[0],
                offset=offset,
                limit=limit,
            )

    def get_trace(self, trace_id: str) -> TraceDetail | None:
        identity = _validated_id(trace_id)
        with self._transaction() as connection:
            return _read_detail(connection, identity)

    def save_review(self, trace_id: str, review: ReviewInput) -> Review:
        identity, clean = _validated_id(trace_id), _clean_review(review)
        saved = Review(
            **clean.model_dump(), trace_id=identity, updated_at=datetime.now(timezone.utc)
        )
        columns, values = _record(saved, "reviews")
        with self._transaction(write=True) as connection:
            if _one(connection, "SELECT 1 FROM traces WHERE trace_id = ?", (identity,)) is None:
                raise NotFoundError()
            updates = ", ".join(
                f"{name} = excluded.{name}" for name in columns if name != "trace_id"
            )
            connection.execute(
                f"INSERT INTO reviews ({', '.join(columns)}) "
                f"VALUES ({', '.join('?' for _ in columns)}) "
                f"ON CONFLICT(trace_id) DO UPDATE SET {updates}",
                values,
            ).close()
        return saved

    def save_judge_run(self, run: JudgeRun) -> None:
        clean = _clean_run(run)
        with self._transaction(write=True) as connection:
            row = _one(connection, "SELECT * FROM judge_runs WHERE id = ?", (clean.id,))
            if row is not None:
                if _decode(row, JudgeRun, "judge_runs") == clean:
                    return
                raise ConflictError()
            exists = _one(connection, "SELECT 1 FROM traces WHERE trace_id = ?", (clean.trace_id,))
            if exists is None:
                raise NotFoundError()
            count = _one(
                connection, "SELECT count(*) FROM judge_runs WHERE trace_id = ?", (clean.trace_id,)
            )
            if count is None or count[0] >= MAX_CONTAINER_ITEMS:
                raise StorageError()
            _insert_record(connection, "judge_runs", clean)

    def list_reviewed_traces(self) -> list[TraceDetail]:
        details: list[TraceDetail] = []
        with self._transaction() as connection:
            cursor = connection.execute(
                "SELECT t.trace_id FROM traces t JOIN reviews r ON r.trace_id = t.trace_id "
                "ORDER BY t.started_at DESC, t.trace_id ASC"
            )
            try:
                while batch := cursor.fetchmany(DEFAULT_PAGE_SIZE):
                    for row in batch:
                        detail = _read_detail(connection, row[0])
                        if detail is None:
                            raise StorageError()
                        details.append(detail)
            finally:
                cursor.close()
        return details


def get_storage(path: Path) -> Storage:
    resolved = _resolved(path)
    key = os.path.normcase(str(resolved))
    with _registry_lock:
        storage = _storages.get(key)
        if storage is None:
            storage = Storage(resolved)
            _storages[key] = storage
        return storage


def close_all_storage() -> None:
    with _registry_lock:
        pools = tuple(_pools.values())
    failed = False
    for pool in pools:
        try:
            pool.close()
        except (StorageError, sqlite3.Error):
            failed = True
    if failed:
        raise StorageError()
