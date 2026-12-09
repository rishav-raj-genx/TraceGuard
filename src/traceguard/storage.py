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
    GuardAuditEntry,
    GuardAuditPage,
    GuardAuditVerification,
    GuardDecision,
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

SCHEMA_VERSION: Final = 2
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
    f"t.{name}" for name in TraceSummary.model_fields if name not in ("review_label", "guard")
)
_EXPECTED_CONTROLS: Final[tuple[tuple[str, str], ...]] = (
    ("global", "*"),
    ("group", "finance-agents"),
    ("group", "ot-scada-agents"),
    ("group", "support-agents"),
)
_EXPECTED_POLICIES: Final[tuple[str, ...]] = (
    "block_pii_bulk_export",
    "enforce_plc_safety_bounds",
    "block_sql_and_prompt_injection",
    "block_unauthorized_destructive_ops",
)
SqlValue: TypeAlias = str | int | float | None
Table: TypeAlias = Literal["traces", "spans", "reviews", "judge_runs"]
Model = TypeVar("Model", bound=CanonicalModel)


class StorageError(RuntimeError):
    message: ClassVar[str] = "Storage operation failed"

    def __init__(self) -> None:
        super().__init__(self.message)


class CapacityError(StorageError):
    message: ClassVar[str] = "Audit ledger capacity reached"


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


def _identifier_v1(column: str) -> str:
    digest = f"substr({column}, instr({column}, ':') + 1)"
    return (
        f"((length({column}) = 32 AND {column} NOT GLOB '*[^0-9a-f]*') OR "
        f"(substr({column}, 1, instr({column}, ':') - 1) "
        "IN ('otlp', 'gemini_cli', 'codex_cli', 'seed') AND "
        f"length({digest}) = 64 AND {digest} NOT GLOB '*[^0-9a-f]*'))"
    )


def _identifier(column: str) -> str:
    digest = f"substr({column}, instr({column}, ':') + 1)"
    return (
        f"((length({column}) = 32 AND {column} NOT GLOB '*[^0-9a-f]*') OR "
        f"(substr({column}, 1, instr({column}, ':') - 1) "
        "IN ('otlp', 'gemini_cli', 'codex_cli', 'seed', 'mcp_policy_gate') AND "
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


def _traces_ddl(name: str = "traces") -> str:
    return f"""CREATE TABLE {name} (
        trace_id TEXT NOT NULL PRIMARY KEY CHECK({_identifier("trace_id")}),
        source TEXT NOT NULL CHECK(
            source IN ('sdk','otlp','gemini_cli','codex_cli','seed','mcp_policy_gate')
        ),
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
    )"""


def _spans_ddl(name: str = "spans") -> str:
    return f"""CREATE TABLE {name} (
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
    )"""


_REVIEWS_DDL: Final[str] = f"""CREATE TABLE reviews (
        trace_id TEXT NOT NULL PRIMARY KEY REFERENCES traces(trace_id) ON DELETE CASCADE,
        label TEXT NOT NULL CHECK(label IN ('GOOD','BAD')),
        {_text("notes")}, {_text("corrected_output", nullable=True)},
        {_json("must_contain", kind="array", maximum=50)},
        {_json("must_not_contain", kind="array", maximum=50)},
        {_duration("max_latency_ms", nullable=True, positive=True)}, {_timestamp("updated_at")}
    )"""

_JUDGE_RUNS_DDL: Final[str] = f"""CREATE TABLE judge_runs (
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
    )"""

_GUARD_CONTROLS_DDL: Final[str] = f"""CREATE TABLE guard_controls (
        scope TEXT NOT NULL CHECK(scope IN ('global','group')),
        target TEXT NOT NULL CHECK(
            (scope = 'global' AND target = '*') OR
            (scope = 'group' AND target IN ('finance-agents','ot-scada-agents','support-agents'))
        ),
        enabled INTEGER NOT NULL CHECK(typeof(enabled) = 'integer' AND enabled IN (0, 1)),
        {_text("reason", maximum=500)},
        {_timestamp("updated_at")},
        PRIMARY KEY(scope, target)
    )"""

_GUARD_POLICIES_DDL: Final[str] = f"""CREATE TABLE guard_policies (
        rule_id TEXT NOT NULL PRIMARY KEY CHECK(rule_id IN (
            'block_pii_bulk_export',
            'enforce_plc_safety_bounds',
            'block_sql_and_prompt_injection',
            'block_unauthorized_destructive_ops'
        )),
        enabled INTEGER NOT NULL CHECK(typeof(enabled) = 'integer' AND enabled IN (0, 1)),
        {_timestamp("updated_at")}
    )"""

_GUARD_AUDIT_LOG_DDL: Final[str] = f"""CREATE TABLE guard_audit_log (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        trace_id TEXT NOT NULL UNIQUE REFERENCES traces(trace_id) ON DELETE RESTRICT,
        {_timestamp("timestamp")},
        agent_id TEXT NOT NULL CHECK(
            typeof(agent_id) = 'text' AND length(agent_id) BETWEEN 1 AND 64
        ),
        agent_group TEXT NOT NULL CHECK(
            agent_group IN ('finance-agents','ot-scada-agents','support-agents')
        ),
        tool_name TEXT NOT NULL CHECK(tool_name IN (
            'query_customer_db','export_pii_csv','modify_plc_setpoint',
            'wire_transfer','delete_records','drop_table','truncate_table'
        )),
        decision TEXT NOT NULL CHECK(decision IN ('ALLOW','BLOCK_POLICY','HALT_KILL_SWITCH')),
        http_status INTEGER NOT NULL CHECK(typeof(http_status) = 'integer' AND (
            (decision = 'ALLOW' AND http_status = 200) OR
            (decision = 'BLOCK_POLICY' AND http_status = 403) OR
            (decision = 'HALT_KILL_SWITCH' AND http_status = 409)
        )),
        rule_id TEXT NOT NULL CHECK(rule_id IN (
            'block_pii_bulk_export','enforce_plc_safety_bounds',
            'block_sql_and_prompt_injection','block_unauthorized_destructive_ops',
            'global_kill_switch','group_kill_switch','allow'
        )),
        {_duration("latency_ms")},
        {_json("payload_json", kind="object")},
        payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256) = 64 AND
            payload_sha256 NOT GLOB '*[^0-9a-f]*'),
        prev_hash TEXT NOT NULL CHECK(length(prev_hash) = 64 AND
            prev_hash NOT GLOB '*[^0-9a-f]*'),
        entry_hash TEXT NOT NULL CHECK(length(entry_hash) = 64 AND
            entry_hash NOT GLOB '*[^0-9a-f]*')
    )"""

_SCHEMA_V1: Final[tuple[str, ...]] = (
    f"""CREATE TABLE traces (
        trace_id TEXT NOT NULL PRIMARY KEY CHECK({_identifier_v1("trace_id")}),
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
        span_id TEXT NOT NULL CHECK({_identifier_v1("span_id")}),
        parent_span_id TEXT NULL CHECK(
            parent_span_id IS NULL OR {_identifier_v1("parent_span_id")}
        ),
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
    _REVIEWS_DDL,
    _JUDGE_RUNS_DDL,
    "CREATE INDEX traces_order_idx ON traces(started_at DESC, trace_id ASC)",
    "CREATE INDEX spans_parent_idx ON spans(trace_id, parent_span_id)",
    "CREATE INDEX reviews_label_idx ON reviews(label, trace_id)",
    "CREATE INDEX judge_runs_cohort_idx ON judge_runs"
    "(trace_id, rubric_hash, provider, model, resolved_model, created_at DESC, id ASC)",
)

_SCHEMA: Final[tuple[str, ...]] = (
    _traces_ddl(),
    _spans_ddl(),
    _REVIEWS_DDL,
    _JUDGE_RUNS_DDL,
    _GUARD_CONTROLS_DDL,
    _GUARD_POLICIES_DDL,
    _GUARD_AUDIT_LOG_DDL,
    "CREATE INDEX traces_order_idx ON traces(started_at DESC, trace_id ASC)",
    "CREATE INDEX spans_parent_idx ON spans(trace_id, parent_span_id)",
    "CREATE INDEX reviews_label_idx ON reviews(label, trace_id)",
    "CREATE INDEX judge_runs_cohort_idx ON judge_runs"
    "(trace_id, rubric_hash, provider, model, resolved_model, created_at DESC, id ASC)",
    "CREATE INDEX guard_audit_timestamp_idx ON guard_audit_log(timestamp, seq)",
    "CREATE INDEX guard_audit_decision_idx ON guard_audit_log(decision, seq)",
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


def _validate_schema_ddl(connection: sqlite3.Connection, schema: tuple[str, ...]) -> None:
    for statement in schema:
        name = statement.split()[2]
        cursor = connection.execute("SELECT sql FROM sqlite_master WHERE name = ?", (name,))
        try:
            row = cursor.fetchone()
            if row is None:
                raise StorageError()
            actual = row[0].replace(f'CREATE TABLE "{name}"', f"CREATE TABLE {name}", 1)
            if "".join(actual.split()) != "".join(statement.split()):
                raise StorageError()
        finally:
            cursor.close()


def _seed_v2_defaults(connection: sqlite3.Connection, now: str) -> None:
    for scope, target in _EXPECTED_CONTROLS:
        connection.execute(
            "INSERT INTO guard_controls (scope, target, enabled, reason, updated_at) "
            "VALUES (?, ?, 0, '', ?)",
            (scope, target, now),
        ).close()
    for rule_id in _EXPECTED_POLICIES:
        connection.execute(
            "INSERT INTO guard_policies (rule_id, enabled, updated_at) VALUES (?, 1, ?)",
            (rule_id, now),
        ).close()


def _validate_v2_defaults(connection: sqlite3.Connection) -> None:
    controls = _rows(connection, "SELECT scope, target FROM guard_controls")
    if [(row["scope"], row["target"]) for row in controls] != list(_EXPECTED_CONTROLS) and {
        (row["scope"], row["target"]) for row in controls
    } != set(_EXPECTED_CONTROLS):
        raise StorageError()
    if len(controls) != len(_EXPECTED_CONTROLS):
        raise StorageError()
    policies = _rows(connection, "SELECT rule_id FROM guard_policies")
    if len(policies) != len(_EXPECTED_POLICIES) or {
        row["rule_id"] for row in policies
    } != set(_EXPECTED_POLICIES):
        raise StorageError()


def _migrate(connection: sqlite3.Connection) -> None:
    version = _scalar(connection, "PRAGMA user_version")
    if type(version) is not int or version > SCHEMA_VERSION or version < 0:
        raise StorageError()
    disabled_fks = False
    if version == 1:
        connection.execute("PRAGMA foreign_keys=OFF").close()
        disabled_fks = True
    try:
        connection.execute("BEGIN IMMEDIATE").close()
        try:
            version = _scalar(connection, "PRAGMA user_version")
            if type(version) is not int or version > SCHEMA_VERSION or version < 0:
                raise StorageError()
            now = (
                datetime.now(timezone.utc)
                .isoformat(timespec="microseconds")
                .replace("+00:00", "Z")
            )
            if version == 0:
                for statement in _SCHEMA:
                    connection.execute(statement).close()
                _seed_v2_defaults(connection, now)
                connection.execute(f"PRAGMA user_version={SCHEMA_VERSION}").close()
            elif version == 1:
                _validate_schema_ddl(connection, _SCHEMA_V1)
                connection.execute(_traces_ddl("traces_v2_rebuild")).close()
                connection.execute("INSERT INTO traces_v2_rebuild SELECT * FROM traces").close()
                connection.execute("DROP TABLE traces").close()
                connection.execute("ALTER TABLE traces_v2_rebuild RENAME TO traces").close()
                connection.execute(_spans_ddl("spans_v2_rebuild")).close()
                connection.execute("INSERT INTO spans_v2_rebuild SELECT * FROM spans").close()
                connection.execute("DROP TABLE spans").close()
                connection.execute("ALTER TABLE spans_v2_rebuild RENAME TO spans").close()
                connection.execute(
                    "CREATE INDEX traces_order_idx ON traces(started_at DESC, trace_id ASC)"
                ).close()
                connection.execute(
                    "CREATE INDEX spans_parent_idx ON spans(trace_id, parent_span_id)"
                ).close()
                connection.execute(_GUARD_CONTROLS_DDL).close()
                connection.execute(_GUARD_POLICIES_DDL).close()
                connection.execute(_GUARD_AUDIT_LOG_DDL).close()
                connection.execute(
                    "CREATE INDEX guard_audit_timestamp_idx ON guard_audit_log(timestamp, seq)"
                ).close()
                connection.execute(
                    "CREATE INDEX guard_audit_decision_idx ON guard_audit_log(decision, seq)"
                ).close()
                _seed_v2_defaults(connection, now)
                connection.execute(f"PRAGMA user_version={SCHEMA_VERSION}").close()
                if _rows(connection, "PRAGMA foreign_key_check"):
                    raise StorageError()
                if _rows(
                    connection,
                    "SELECT name FROM sqlite_master WHERE name LIKE '%_v2_rebuild'",
                ):
                    raise StorageError()
            _validate_schema_ddl(connection, _SCHEMA)
            _validate_v2_defaults(connection)
            connection.commit()
        finally:
            connection.rollback()
    finally:
        if disabled_fks:
            connection.execute("PRAGMA foreign_keys=ON").close()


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


def _insert_bundle_on_connection(connection: sqlite3.Connection, clean: TraceBundle) -> bool:
    existing = _read_bundle(connection, clean.trace.trace_id)
    if existing is not None:
        if _bundle_content(existing) == _bundle_content(clean):
            return False
        raise ConflictError()
    _insert_record(connection, "traces", clean.trace)
    for span in clean.spans:
        _insert_record(connection, "spans", span)
    return True


def _save_review_on_connection(
    connection: sqlite3.Connection, identity: str, saved: Review
) -> None:
    if _one(connection, "SELECT 1 FROM traces WHERE trace_id = ?", (identity,)) is None:
        raise NotFoundError()
    columns, values = _record(saved, "reviews")
    updates = ", ".join(f"{name} = excluded.{name}" for name in columns if name != "trace_id")
    connection.execute(
        f"INSERT INTO reviews ({', '.join(columns)}) "
        f"VALUES ({', '.join('?' for _ in columns)}) "
        f"ON CONFLICT(trace_id) DO UPDATE SET {updates}",
        values,
    ).close()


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
        if bundle.trace.source == Source.MCP_POLICY_GATE:
            raise StorageError()
        clean = _clean_bundle(bundle)
        with self._transaction(write=True) as connection:
            return _insert_bundle_on_connection(connection, clean)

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
        tables = (
            " FROM traces t LEFT JOIN reviews r ON r.trace_id = t.trace_id"
            " LEFT JOIN guard_audit_log g ON g.trace_id = t.trace_id"
        )
        with self._transaction() as connection:
            total = _one(connection, "SELECT count(*)" + tables + where, tuple(parameters))
            rows = _rows(
                connection,
                f"SELECT {_SUMMARY_SELECT}, r.label AS review_label, "
                "g.decision AS guard_decision, g.http_status AS guard_http_status"
                + tables
                + where
                + " ORDER BY t.started_at DESC, t.trace_id ASC LIMIT ? OFFSET ?",
                (*parameters, limit, offset),
            )
            if total is None:
                raise StorageError()
            items: list[TraceSummary] = []
            for row in rows:
                data = dict(row)
                decision = data.pop("guard_decision")
                http_status = data.pop("guard_http_status")
                data["guard"] = (
                    None
                    if decision is None and http_status is None
                    else {"decision": decision, "http_status": http_status}
                )
                items.append(TraceSummary.model_validate(data))
            return TracePage(
                items=items,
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
        with self._transaction(write=True) as connection:
            _save_review_on_connection(connection, identity, saved)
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

    def load_guard_snapshot(
        self,
    ) -> tuple[
        dict[tuple[str, str], tuple[bool, str, datetime]],
        dict[str, tuple[bool, datetime]],
    ]:
        with self._transaction() as connection:
            control_rows = _rows(
                connection,
                "SELECT scope, target, enabled, reason, updated_at FROM guard_controls",
            )
            policy_rows = _rows(
                connection,
                "SELECT rule_id, enabled, updated_at FROM guard_policies",
            )
            if len(control_rows) != len(_EXPECTED_CONTROLS) or {
                (row["scope"], row["target"]) for row in control_rows
            } != set(_EXPECTED_CONTROLS):
                raise StorageError()
            if len(policy_rows) != len(_EXPECTED_POLICIES) or {
                row["rule_id"] for row in policy_rows
            } != set(_EXPECTED_POLICIES):
                raise StorageError()
            controls: dict[tuple[str, str], tuple[bool, str, datetime]] = {}
            for row in control_rows:
                controls[(row["scope"], row["target"])] = (
                    bool(row["enabled"]),
                    str(row["reason"]),
                    datetime.fromisoformat(str(row["updated_at"]).replace("Z", "+00:00")),
                )
            policies: dict[str, tuple[bool, datetime]] = {}
            for row in policy_rows:
                policies[str(row["rule_id"])] = (
                    bool(row["enabled"]),
                    datetime.fromisoformat(str(row["updated_at"]).replace("Z", "+00:00")),
                )
            return controls, policies

    def save_guard_control(
        self,
        *,
        scope: str,
        target: str,
        enabled: bool,
        reason: str,
        updated_at: datetime,
    ) -> str:
        clean_reason = scrub(reason)
        if not isinstance(clean_reason, str) or len(clean_reason) > 500 or not clean_reason.strip():
            raise StorageError()
        stamp = updated_at.astimezone(timezone.utc).isoformat(timespec="microseconds").replace(
            "+00:00", "Z"
        )
        with self._transaction(write=True) as connection:
            cursor = connection.execute(
                "UPDATE guard_controls SET enabled = ?, reason = ?, updated_at = ? "
                "WHERE scope = ? AND target = ?",
                (1 if enabled else 0, clean_reason, stamp, scope, target),
            )
            try:
                if cursor.rowcount != 1:
                    raise StorageError()
            finally:
                cursor.close()
        return clean_reason

    def save_guard_policy(
        self,
        *,
        rule_id: str,
        enabled: bool,
        updated_at: datetime,
    ) -> None:
        stamp = updated_at.astimezone(timezone.utc).isoformat(timespec="microseconds").replace(
            "+00:00", "Z"
        )
        with self._transaction(write=True) as connection:
            cursor = connection.execute(
                "UPDATE guard_policies SET enabled = ?, updated_at = ? WHERE rule_id = ?",
                (1 if enabled else 0, stamp, rule_id),
            )
            try:
                if cursor.rowcount != 1:
                    raise StorageError()
            finally:
                cursor.close()

    def _finalize_guard_audit_row(
        self,
        connection: sqlite3.Connection,
        *,
        seq: int,
        entry_hash: str,
        trace_id: str,
        attributes_json: str,
    ) -> None:
        connection.execute(
            "UPDATE guard_audit_log SET entry_hash = ? WHERE seq = ?",
            (entry_hash, seq),
        ).close()
        connection.execute(
            "UPDATE traces SET attributes = ? WHERE trace_id = ?",
            (attributes_json, trace_id),
        ).close()

    def _append_guard_evaluation_on_connection(
        self,
        connection: sqlite3.Connection,
        *,
        bundle: TraceBundle,
        timestamp_str: str,
        agent_id: str,
        agent_group: str,
        tool_name: str,
        decision: str,
        http_status: int,
        rule_id: str,
        decision_latency_ms: float,
        payload_json: str,
        payload_sha256: str,
        max_audit_entries: int | None = None,
    ) -> tuple[int, str, str]:
        if bundle.trace.source != Source.MCP_POLICY_GATE:
            raise StorageError()
        clean = _clean_bundle(bundle)
        if max_audit_entries is not None:
            total_row = _one(connection, "SELECT count(*) FROM guard_audit_log")
            if total_row is None or int(total_row[0]) >= max_audit_entries:
                raise CapacityError()
        tail = _one(
            connection,
            "SELECT seq, entry_hash FROM guard_audit_log ORDER BY seq DESC LIMIT 1",
        )
        prev_hash = "0" * 64 if tail is None else str(tail["entry_hash"])
        if not _insert_bundle_on_connection(connection, clean):
            raise ConflictError()
        cursor = connection.execute(
            "INSERT INTO guard_audit_log ("
            "trace_id, timestamp, agent_id, agent_group, tool_name, decision, "
            "http_status, rule_id, latency_ms, payload_json, payload_sha256, "
            "prev_hash, entry_hash"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                clean.trace.trace_id,
                timestamp_str,
                agent_id,
                agent_group,
                tool_name,
                decision,
                http_status,
                rule_id,
                decision_latency_ms,
                payload_json,
                payload_sha256,
                prev_hash,
                "0" * 64,
            ),
        )
        try:
            seq = cursor.lastrowid
        finally:
            cursor.close()
        if type(seq) is not int or seq < 1:
            raise StorageError()
        raw_entry = (
            f"{seq}|{prev_hash}|{timestamp_str}|{clean.trace.trace_id}|"
            f"{agent_group}|{tool_name}|{decision}|{http_status}|{rule_id}|{payload_sha256}"
        )
        entry_hash = hashlib.sha256(raw_entry.encode("utf-8")).hexdigest()
        attrs = dict(clean.trace.attributes)
        attrs["audit_seq"] = seq
        attrs["prev_hash"] = prev_hash
        attrs["entry_hash"] = entry_hash
        attrs["payload_sha256"] = payload_sha256
        self._finalize_guard_audit_row(
            connection,
            seq=seq,
            entry_hash=entry_hash,
            trace_id=clean.trace.trace_id,
            attributes_json=_canonical_json(attrs),
        )
        return seq, prev_hash, entry_hash

    def append_guard_evaluation(
        self,
        *,
        bundle: TraceBundle,
        timestamp_str: str,
        agent_id: str,
        agent_group: str,
        tool_name: str,
        decision: str,
        http_status: int,
        rule_id: str,
        decision_latency_ms: float,
        payload_json: str,
        payload_sha256: str,
        max_audit_entries: int | None = None,
    ) -> tuple[int, str, str]:
        with self._transaction(write=True) as connection:
            return self._append_guard_evaluation_on_connection(
                connection,
                bundle=bundle,
                timestamp_str=timestamp_str,
                agent_id=agent_id,
                agent_group=agent_group,
                tool_name=tool_name,
                decision=decision,
                http_status=http_status,
                rule_id=rule_id,
                decision_latency_ms=decision_latency_ms,
                payload_json=payload_json,
                payload_sha256=payload_sha256,
                max_audit_entries=max_audit_entries,
            )

    def bootstrap_public_demo(
        self,
        *,
        demos: tuple[tuple[TraceBundle, ReviewInput | None], ...],
        guard_entries: tuple[dict[str, object], ...],
    ) -> bool:
        """Atomically seed 15 demos + 3 guard evaluations only on a pristine v2 DB."""
        with self._transaction(write=True) as connection:
            _validate_v2_defaults(connection)
            private_row = _one(
                connection,
                "SELECT 1 FROM traces WHERE source NOT IN ('seed', 'mcp_policy_gate') LIMIT 1",
            )
            if private_row is not None:
                raise StorageError()
            trace_count = _one(connection, "SELECT count(*) FROM traces")
            audit_count = _one(connection, "SELECT count(*) FROM guard_audit_log")
            if trace_count is None or audit_count is None:
                raise StorageError()
            if int(trace_count[0]) != 0 or int(audit_count[0]) != 0:
                return False
            active_controls = _one(
                connection, "SELECT count(*) FROM guard_controls WHERE enabled != 0"
            )
            disabled_policies = _one(
                connection, "SELECT count(*) FROM guard_policies WHERE enabled != 1"
            )
            if active_controls is None or disabled_policies is None:
                raise StorageError()
            if int(active_controls[0]) != 0 or int(disabled_policies[0]) != 0:
                return False

            for bundle, review in demos:
                clean = _clean_bundle(bundle)
                if not _insert_bundle_on_connection(connection, clean):
                    raise ConflictError()
                if review is not None:
                    clean_review = _clean_review(review)
                    saved = Review(
                        **clean_review.model_dump(),
                        trace_id=clean.trace.trace_id,
                        updated_at=clean.trace.created_at,
                    )
                    _save_review_on_connection(connection, clean.trace.trace_id, saved)

            for entry in guard_entries:
                temp_group = entry.get("temp_halt_group")
                if isinstance(temp_group, str):
                    connection.execute(
                        "UPDATE guard_controls SET enabled = 1, reason = ? "
                        "WHERE scope = 'group' AND target = ?",
                        ("Temporary bootstrap halt", temp_group),
                    ).close()
                try:
                    self._append_guard_evaluation_on_connection(
                        connection,
                        bundle=entry["bundle"],  # type: ignore[arg-type]
                        timestamp_str=str(entry["timestamp_str"]),
                        agent_id=str(entry["agent_id"]),
                        agent_group=str(entry["agent_group"]),
                        tool_name=str(entry["tool_name"]),
                        decision=str(entry["decision"]),
                        http_status=int(entry["http_status"]),  # type: ignore[arg-type]
                        rule_id=str(entry["rule_id"]),
                        decision_latency_ms=float(entry["decision_latency_ms"]),  # type: ignore[arg-type]
                        payload_json=str(entry["payload_json"]),
                        payload_sha256=str(entry["payload_sha256"]),
                    )
                finally:
                    if isinstance(temp_group, str):
                        connection.execute(
                            "UPDATE guard_controls SET enabled = 0, reason = '' "
                            "WHERE scope = 'group' AND target = ?",
                            (temp_group,),
                        ).close()
        return True

    def load_guard_metrics(self) -> tuple[int, int, int, float | None]:
        with self._transaction() as connection:
            row = _one(
                connection,
                "SELECT count(*) AS total_calls, "
                "coalesce(sum(CASE WHEN decision = 'BLOCK_POLICY' THEN 1 ELSE 0 END), 0) "
                "AS blocked_count, "
                "coalesce(sum(CASE WHEN decision = 'HALT_KILL_SWITCH' THEN 1 ELSE 0 END), 0) "
                "AS halted_count "
                "FROM guard_audit_log",
            )
            if row is None:
                raise StorageError()
            total = int(row["total_calls"])
            blocked = int(row["blocked_count"])
            halted = int(row["halted_count"])
            if total == 0:
                return 0, 0, 0, None
            rank = max(0, (95 * total + 99) // 100 - 1)
            p95_row = _one(
                connection,
                "SELECT latency_ms FROM guard_audit_log ORDER BY latency_ms ASC LIMIT 1 OFFSET ?",
                (rank,),
            )
            if p95_row is None:
                raise StorageError()
            return total, blocked, halted, float(p95_row["latency_ms"])

    def list_guard_audit(
        self, *, limit: int = DEFAULT_PAGE_SIZE, before_seq: int | None = None
    ) -> GuardAuditPage:
        if (
            type(limit) is not int
            or not 1 <= limit <= MAX_PAGE_SIZE
            or (before_seq is not None and (type(before_seq) is not int or before_seq < 1))
        ):
            raise StorageError()
        with self._transaction() as connection:
            if before_seq is None:
                rows = _rows(
                    connection,
                    "SELECT seq, trace_id, timestamp, agent_id, agent_group, tool_name, "
                    "decision, http_status, rule_id, latency_ms, payload_sha256, "
                    "prev_hash, entry_hash "
                    "FROM guard_audit_log ORDER BY seq DESC LIMIT ?",
                    (limit + 1,),
                )
            else:
                rows = _rows(
                    connection,
                    "SELECT seq, trace_id, timestamp, agent_id, agent_group, tool_name, "
                    "decision, http_status, rule_id, latency_ms, payload_sha256, "
                    "prev_hash, entry_hash "
                    "FROM guard_audit_log WHERE seq < ? ORDER BY seq DESC LIMIT ?",
                    (before_seq, limit + 1),
                )
            has_more = len(rows) > limit
            selected = rows[:limit]
            items = [GuardAuditEntry.model_validate(dict(row)) for row in selected]
            next_cursor = items[-1].seq if has_more and items else None
            return GuardAuditPage(items=items, next_before_seq=next_cursor)

    def verify_guard_ledger(self) -> GuardAuditVerification:
        expected_status = {
            GuardDecision.ALLOW.value: 200,
            GuardDecision.BLOCK_POLICY.value: 403,
            GuardDecision.HALT_KILL_SWITCH.value: 409,
        }
        with self._transaction() as connection:
            total_row = _one(connection, "SELECT count(*) FROM guard_audit_log")
            if total_row is None:
                raise StorageError()
            total_entries = int(total_row[0])
            expected_seq = 1
            expected_prev = "0" * 64
            last_verified_hash = "0" * 64
            seen_traces: set[str] = set()
            cursor = connection.execute(
                "SELECT seq, trace_id, timestamp, agent_id, agent_group, tool_name, "
                "decision, http_status, rule_id, latency_ms, payload_json, "
                "payload_sha256, prev_hash, entry_hash "
                "FROM guard_audit_log ORDER BY seq ASC"
            )
            try:
                while batch := cursor.fetchmany(DEFAULT_PAGE_SIZE):
                    for row in batch:
                        seq = int(row["seq"])
                        trace_id = str(row["trace_id"])
                        if (
                            seq != expected_seq
                            or str(row["prev_hash"]) != expected_prev
                            or expected_status.get(str(row["decision"])) != int(row["http_status"])
                        ):
                            return GuardAuditVerification(
                                valid=False,
                                total_entries=total_entries,
                                latest_hash=last_verified_hash,
                                broken_at_seq=seq,
                            )
                        try:
                            payload = json.loads(str(row["payload_json"]))
                        except ValueError:
                            return GuardAuditVerification(
                                valid=False,
                                total_entries=total_entries,
                                latest_hash=last_verified_hash,
                                broken_at_seq=seq,
                            )
                        if (
                            not isinstance(payload, dict)
                            or payload.get("hash_version") != 1
                            or not isinstance(payload.get("request"), dict)
                            or payload["request"].get("agent_id") != row["agent_id"]
                            or payload["request"].get("agent_group") != row["agent_group"]
                            or payload["request"].get("tool_name") != row["tool_name"]
                            or payload.get("latency_ms") != row["latency_ms"]
                        ):
                            return GuardAuditVerification(
                                valid=False,
                                total_entries=total_entries,
                                latest_hash=last_verified_hash,
                                broken_at_seq=seq,
                            )
                        canonical_payload = _canonical_json(payload)
                        payload_hash = hashlib.sha256(canonical_payload.encode("utf-8")).hexdigest()
                        raw_payload_hash = hashlib.sha256(
                            str(row["payload_json"]).encode("utf-8")
                        ).hexdigest()
                        if (
                            payload_hash != str(row["payload_sha256"])
                            or raw_payload_hash != str(row["payload_sha256"])
                        ):
                            return GuardAuditVerification(
                                valid=False,
                                total_entries=total_entries,
                                latest_hash=last_verified_hash,
                                broken_at_seq=seq,
                            )
                        raw_entry = (
                            f"{seq}|{row['prev_hash']}|{row['timestamp']}|{trace_id}|"
                            f"{row['agent_group']}|{row['tool_name']}|{row['decision']}|"
                            f"{row['http_status']}|{row['rule_id']}|{row['payload_sha256']}"
                        )
                        expected_entry_hash = hashlib.sha256(
                            raw_entry.encode("utf-8")
                        ).hexdigest()
                        if expected_entry_hash != str(row["entry_hash"]):
                            return GuardAuditVerification(
                                valid=False,
                                total_entries=total_entries,
                                latest_hash=last_verified_hash,
                                broken_at_seq=seq,
                            )
                        bundle = _read_bundle(connection, trace_id)
                        if bundle is None or bundle.trace.source != Source.MCP_POLICY_GATE:
                            return GuardAuditVerification(
                                valid=False,
                                total_entries=total_entries,
                                latest_hash=last_verified_hash,
                                broken_at_seq=seq,
                            )
                        span_names = {span.name for span in bundle.spans}
                        expected_spans = (
                            {"policy_gate", "execute_tool"}
                            if str(row["decision"]) == GuardDecision.ALLOW.value
                            else {"policy_gate"}
                        )
                        attrs = bundle.trace.attributes
                        if (
                            span_names != expected_spans
                            or attrs.get("audit_seq") != seq
                            or attrs.get("prev_hash") != str(row["prev_hash"])
                            or attrs.get("entry_hash") != str(row["entry_hash"])
                            or attrs.get("payload_sha256") != str(row["payload_sha256"])
                        ):
                            return GuardAuditVerification(
                                valid=False,
                                total_entries=total_entries,
                                latest_hash=last_verified_hash,
                                broken_at_seq=seq,
                            )
                        seen_traces.add(trace_id)
                        expected_seq += 1
                        expected_prev = str(row["entry_hash"])
                        last_verified_hash = expected_prev
            finally:
                cursor.close()
            gate_traces = _rows(
                connection,
                "SELECT trace_id FROM traces WHERE source = ?",
                (Source.MCP_POLICY_GATE.value,),
            )
            if any(str(r["trace_id"]) not in seen_traces for r in gate_traces):
                return GuardAuditVerification(
                    valid=False,
                    total_entries=total_entries,
                    latest_hash=last_verified_hash,
                    broken_at_seq=None,
                )
            return GuardAuditVerification(
                valid=True,
                total_entries=total_entries,
                latest_hash=last_verified_hash,
                broken_at_seq=None,
            )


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
