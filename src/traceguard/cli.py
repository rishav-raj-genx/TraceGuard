"""Local command surface with explicit configuration and bounded diagnostics."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import platform
import sqlite3
import sys
import webbrowser
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path, PureWindowsPath
from typing import Annotated, Literal, NoReturn, TextIO
from uuid import uuid4

import typer
from pydantic import SecretStr, ValidationError

from traceguard import __version__
from traceguard.config import (
    JUDGE_TIMEOUT_SECONDS,
    MAX_CONTAINER_ITEMS,
    MAX_JSONL_LINE_BYTES,
    Settings,
    SettingsError,
    load_settings,
)
from traceguard.models import (
    CalibrationCohort,
    CalibrationReport,
    IngestResult,
    Provider,
    Trace,
    TraceDetail,
)
from traceguard.storage import SCHEMA_VERSION, ConflictError, Storage, StorageError, get_storage

app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
    pretty_exceptions_show_locals=False,
)


@dataclass(frozen=True)
class _Options:
    db: str | None


class _Format(StrEnum):
    OTLP = "otlp"
    GEMINI = "gemini"
    CODEX = "codex"


def _fail(message: str, code: int = 1) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(code)


def _json(value: object) -> None:
    typer.echo(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False))


@dataclass
class _Warnings:
    messages: list[str] = field(default_factory=list)

    def emit(self, message: str) -> None:
        if len(self.messages) >= MAX_CONTAINER_ITEMS:
            return
        text = (
            "Diagnostic limit reached"
            if len(self.messages) == MAX_CONTAINER_ITEMS - 1
            else message.replace("\r", " ").replace("\n", " ")[:500]
        )
        self.messages.append(text)
        typer.echo(f"Warning: {text}", err=True)


@contextmanager
def _operation() -> Iterator[None]:
    from traceguard.evals.exporter import ExportValidationError

    try:
        yield
    except typer.Exit:
        raise
    except (SettingsError, ValidationError):
        _fail("Invalid configuration or input", 2)
    except ExportValidationError:
        _fail("No eligible BAD reviews to export", 2)
    except KeyboardInterrupt:
        _fail("Interrupted", 1)
    except (StorageError, OSError, sqlite3.Error, UnicodeError):
        _fail("Operation failed; check local storage, input, or output readiness", 1)
    except Exception:
        # The process boundary must not print exception bodies containing captured data or keys.
        _fail("Unexpected command failure", 1)


def _settings(ctx: typer.Context, **updates: object) -> Settings:
    options = ctx.obj
    if not isinstance(options, _Options):
        raise RuntimeError("Missing CLI context")
    env_file = Path.cwd() / ".env"
    settings = load_settings(env_file if env_file.is_file() else None)
    if options.db is not None:
        updates["db_path"] = options.db
    if "port" in updates and "cors_origins" not in settings.model_fields_set:
        updates["cors_origins"] = ()
    return _replace_settings(settings, **updates)


def _replace_settings(settings: Settings, **updates: object) -> Settings:
    data = settings.model_dump()
    if (
        "cors_origins" not in settings.model_fields_set
        and "allowed_origins" not in settings.model_fields_set
    ):
        data["cors_origins"] = ()
    return Settings.model_validate(
        {
            **data,
            "gemini_api_key": settings.gemini_api_key,
            "groq_api_key": settings.groq_api_key,
            **updates,
        }
    )


def _path(value: Path) -> Path:
    if os.name != "nt":
        if PureWindowsPath(value).drive or str(value).startswith("\\"):
            _fail("Foreign absolute paths require their native platform", 2)
        value = Path(str(value).replace("\\", "/"))
    return value.expanduser()


@contextmanager
def _store(settings: Settings) -> Iterator[Storage]:
    storage = get_storage(settings.db_path)
    try:
        storage.initialize()
        yield storage
    finally:
        storage.close()


@app.callback()
def main(
    ctx: typer.Context,
    db: Annotated[
        str | None, typer.Option("--db", metavar="PATH", help="SQLite database path")
    ] = None,
) -> None:
    """Capture, review, and evaluate traces locally."""
    ctx.obj = _Options(db)


def _lines(stream: TextIO) -> Iterator[str]:
    while True:
        line = stream.readline(MAX_JSONL_LINE_BYTES + 1)
        if not line:
            return
        if len(line) > MAX_JSONL_LINE_BYTES and not line.endswith("\n"):
            remainder = line
            while remainder and not remainder.endswith("\n"):
                remainder = stream.readline(MAX_JSONL_LINE_BYTES + 1)
        yield line


@app.command()
def ingest(
    ctx: typer.Context,
    file: Annotated[str, typer.Argument(metavar="FILE", help="UTF-8 JSONL file, or - for stdin")],
    format: Annotated[_Format, typer.Option("--format", help="Producer JSONL format")],
) -> None:
    """Stream a JSONL producer export into SQLite."""
    from traceguard.adapters import Format, get_adapter

    with _operation():
        settings = _settings(ctx)
        formats: dict[_Format, Format] = {
            _Format.OTLP: "otlp",
            _Format.GEMINI: "gemini",
            _Format.CODEX: "codex",
        }
        adapter = get_adapter(formats[format])
        warnings = _Warnings()
        inserted, duplicates = 0, 0

        def report() -> None:
            _json(
                IngestResult(
                    inserted=inserted,
                    duplicates=duplicates,
                    warnings=warnings.messages,
                ).model_dump(mode="json")
            )

        try:
            source = (
                nullcontext(sys.stdin)
                if file == "-"
                else _path(Path(file)).open(encoding="utf-8-sig")
            )
            with source as stream, _store(settings) as storage:
                for bundle in adapter.parse_lines(_lines(stream), warn=warnings.emit):
                    if storage.insert_bundle(bundle):
                        inserted += 1
                    else:
                        duplicates += 1
        except (FileNotFoundError, IsADirectoryError):
            report()
            _fail("Input file is unavailable", 2)
        except UnicodeError:
            report()
            _fail(
                "Input is not valid UTF-8; earlier records remain committed",
                1 if inserted + duplicates else 2,
            )
        except (ConflictError, StorageError, OSError):
            report()
            _fail(
                f"Ingest failed after inserted={inserted}, duplicates={duplicates}; "
                "earlier records remain committed"
            )
        report()
        if inserted + duplicates == 0:
            _fail("No usable input traces", 2)


@app.command()
def seed(ctx: typer.Context) -> None:
    """Insert fifteen deterministic demos without replacing existing records."""
    from traceguard.seed import seed_demo

    with _operation():
        with _store(_settings(ctx)) as storage:
            result = seed_demo(storage)
        warnings = _Warnings()
        for warning in result.warnings:
            warnings.emit(warning)
        _json(result.model_dump(mode="json"))


def _export(ctx: typer.Context, out: Path, force: bool, kind: Literal["tests", "dataset"]) -> None:
    from traceguard.evals.exporter import export_dataset, export_tests

    with _operation():
        destination = _path(out)
        with _store(_settings(ctx)) as storage:
            details = storage.list_reviewed_traces()
            destination.parent.mkdir(parents=True, exist_ok=True)
            exporter = export_tests if kind == "tests" else export_dataset
            try:
                result = exporter(details, destination, force=force)
            except FileExistsError:
                _fail("Export destination exists; use --force to replace it", 2)
        warnings = _Warnings()
        for warning in result.warnings:
            warnings.emit(warning)
        _json(result.model_dump(mode="json"))


@app.command("export-tests")
def export_tests_command(
    ctx: typer.Context,
    out: Annotated[Path, typer.Option("--out", help="Standalone pytest destination")] = Path(
        "tests/generated/test_traceguard_regressions.py"
    ),
    force: Annotated[bool, typer.Option("--force", help="Replace an existing destination")] = False,
) -> None:
    """Export eligible BAD reviews as fixture/live pytest regressions."""
    _export(ctx, out, force, "tests")


@app.command("export-dataset")
def export_dataset_command(
    ctx: typer.Context,
    out: Annotated[Path, typer.Option("--out", help="Golden JSONL destination")] = Path(
        "traceguard-golden.jsonl"
    ),
    force: Annotated[bool, typer.Option("--force", help="Replace an existing destination")] = False,
) -> None:
    """Export eligible BAD reviews as sorted UTF-8 JSONL."""
    _export(ctx, out, force, "dataset")


def _synthetic_detail() -> TraceDetail:
    stamp = datetime(2000, 1, 1, tzinfo=timezone.utc)
    return TraceDetail(
        trace=Trace(
            trace_id="0" * 32,
            source="sdk",
            name="Synthetic readiness probe",
            started_at=stamp,
            ended_at=stamp,
            status="ok",
            user_input="Synthetic question",
            output="Synthetic answer",
            input_tokens=0,
            output_tokens=0,
            total_tokens=0,
            latency_ms=0,
            created_at=stamp,
        ),
        spans=[],
    )


async def _judge_reviewed(
    storage: Storage, rubric: str, settings: Settings, warnings: _Warnings
) -> int:
    from traceguard.evals.judge import judge_trace

    failed = 0
    for detail in storage.list_reviewed_traces():
        run = await judge_trace(detail, rubric, settings)
        storage.save_judge_run(run)
        if run.error_code is not None:
            failed += 1
            warnings.emit(f"Judge result unavailable: {run.error_code}")
    return failed


@app.command()
def calibrate(
    ctx: typer.Context,
    rubric_file: Annotated[Path, typer.Option("--rubric-file", help="UTF-8 rubric file")],
    run_judge: Annotated[
        bool, typer.Option("--run-judge", help="Explicitly judge reviewed traces first")
    ] = False,
) -> None:
    """Report stored agreement separately for each rubric/provider/model cohort."""
    from traceguard.evals.calibration import calibrate as metrics
    from traceguard.evals.calibration import select_calibration_pairs
    from traceguard.evals.judge import normalize_rubric

    with _operation():
        settings = _settings(ctx)
        try:
            with _path(rubric_file).open(encoding="utf-8-sig") as stream:
                rubric = stream.read(MAX_JSONL_LINE_BYTES + 1)
        except (OSError, UnicodeError):
            _fail("Cannot read rubric file", 2)
        if len(rubric) > MAX_JSONL_LINE_BYTES:
            _fail("Rubric file is too large", 2)
        rubric_text = normalize_rubric(rubric)
        rubric_hash = hashlib.sha256(rubric_text.encode("utf-8")).hexdigest()
        warnings = _Warnings()
        failed = 0
        with _store(settings) as storage:
            if run_judge:
                failed = asyncio.run(
                    _judge_reviewed(storage, rubric_text, settings, warnings)
                )
            details = storage.list_reviewed_traces()
            cohorts: dict[tuple[str, str, str, str | None], CalibrationCohort] = {}
            for detail in details:
                for run in detail.judge_runs:
                    if run.rubric_hash != rubric_hash or run.provider == Provider.NONE:
                        continue
                    cohort = CalibrationCohort(
                        rubric_hash=run.rubric_hash,
                        provider=run.provider,
                        model=run.model,
                        resolved_model=run.resolved_model,
                    )
                    cohorts[
                        (run.rubric_hash, run.provider.value, run.model, run.resolved_model)
                    ] = cohort
            reports: list[CalibrationReport] = []
            for key in sorted(
                cohorts, key=lambda item: (item[:3], item[3] is not None, item[3] or "")
            ):
                cohort = cohorts[key]
                pairs, excluded = select_calibration_pairs(details, cohort)
                report = CalibrationReport.model_validate(
                    {
                        **metrics(pairs).model_dump(),
                        "cohort": cohort,
                        "excluded_count": excluded,
                    }
                )
                reports.append(report)
                for warning in report.warnings:
                    warnings.emit(warning)
        if not reports:
            warnings.emit("No matching stored judge cohorts")
        _json([report.model_dump(mode="json") for report in reports])
        if failed:
            raise typer.Exit(1)


def _ui_available(settings: Settings) -> bool:
    try:
        index = (settings.ui_dist / "index.html").resolve()
        return index.is_relative_to(settings.ui_dist) and index.is_file()
    except (OSError, RuntimeError):
        return False


@app.command()
def ui(
    ctx: typer.Context,
    host: Annotated[str | None, typer.Option("--host", help="Bind host")] = None,
    port: Annotated[int | None, typer.Option("--port", help="Local HTTP port")] = None,
    no_open: Annotated[bool, typer.Option("--no-open", help="Do not open a browser")] = False,
) -> None:
    """Serve the local API and built reviewer; never build or download assets."""
    import socket

    import uvicorn

    from traceguard.server import create_app

    with _operation():
        updates: dict[str, object] = {}
        if host is not None:
            updates["host"] = host
        if port is not None:
            updates["port"] = port
        settings = _settings(ctx, **updates)
        warnings = _Warnings()
        if not _ui_available(settings):
            warnings.emit("UI build unavailable; run pnpm --dir ui build; API remains available")
        url_host = (
            f"[{settings.host}]"
            if ":" in settings.host and not settings.host.startswith("[")
            else settings.host
        )
        url = f"http://{url_host}:{settings.port}"

        class BrowserServer(uvicorn.Server):
            async def startup(self, sockets: list[socket.socket] | None = None) -> None:
                await super().startup(sockets=sockets)
                if self.started and not no_open:
                    try:
                        opened = await asyncio.to_thread(webbrowser.open, url)
                    except (OSError, webbrowser.Error):
                        opened = False
                    if not opened:
                        warnings.emit(
                            "Browser could not be opened; use the configured loopback URL"
                        )

        server = BrowserServer(
            uvicorn.Config(
                create_app(settings),
                host=settings.host,
                port=settings.port,
                log_level="warning",
                access_log=False,
                proxy_headers=False,
            )
        )
        try:
            server.run()
        except SystemExit as error:
            if error.code not in (None, 0):
                _fail("UI server failed to start", 1)


@dataclass
class _ProviderCheck:
    provider: Provider
    key_present: bool | None
    configured: bool
    model_caveat: str
    probe_status: Literal["unchecked", "unavailable", "passed"] = "unchecked"
    error_code: str | None = None


def _provider_checks(settings: Settings, warnings: _Warnings) -> list[_ProviderCheck]:
    checks: list[_ProviderCheck] = []
    for provider, key, model, default in (
        (Provider.GEMINI, settings.gemini_api_key, settings.gemini_model, "gemini-2.5-flash"),
        (Provider.GROQ, settings.groq_api_key, settings.groq_model, "llama-3.3-70b-versatile"),
    ):
        present = bool(key.get_secret_value().strip())
        caveat = "default_model_disabled" if model == default else "override_requires_preflight"
        checks.append(_ProviderCheck(provider, present, present, caveat))
        if not present:
            warnings.emit(f"{provider.value}: optional API key missing")
        if model == default:
            warnings.emit(f"{provider.value}: example model disabled by preflight; no substitution")
    checks.append(
        _ProviderCheck(
            Provider.OLLAMA,
            None,
            bool(settings.ollama_model),
            "installed_model_not_verified" if settings.ollama_model else "missing_model",
        )
    )
    if not settings.ollama_model:
        warnings.emit("ollama: optional installed-model setting missing")
    warnings.emit("Provider account eligibility and billing tier are unverified")
    return checks


async def _probe_providers(
    settings: Settings, checks: list[_ProviderCheck], warnings: _Warnings
) -> None:
    from traceguard.evals.judge import judge_trace

    try:
        async with asyncio.timeout(JUDGE_TIMEOUT_SECONDS):
            for check in checks:
                if not check.configured or (
                    check.provider != Provider.OLLAMA and not settings.allow_remote_judge
                ):
                    check.probe_status = "unavailable"
                    check.error_code = (
                        "not_configured" if not check.configured else "remote_judging_disabled"
                    )
                    continue
                isolated = _replace_settings(
                    settings,
                    gemini_api_key=settings.gemini_api_key
                    if check.provider == Provider.GEMINI
                    else SecretStr(""),
                    groq_api_key=settings.groq_api_key
                    if check.provider == Provider.GROQ
                    else SecretStr(""),
                    ollama_model=settings.ollama_model if check.provider == Provider.OLLAMA else "",
                )
                run = await judge_trace(
                    _synthetic_detail(), "Evaluate this synthetic readiness check", isolated
                )
                check.probe_status = "passed" if run.status == "ok" else "unavailable"
                check.error_code = run.error_code
                if run.error_code is not None:
                    warnings.emit(f"{check.provider.value}: probe unavailable ({run.error_code})")
    except TimeoutError:
        for check in checks:
            if check.probe_status == "unchecked":
                check.probe_status = "unavailable"
                check.error_code = "deadline_exhausted"
        warnings.emit("Provider probe deadline exhausted")


def _database_probe(storage: Storage) -> dict[str, str | int]:
    connection = sqlite3.connect(storage.path, timeout=5, isolation_level=None)
    try:
        for statement in (
            "PRAGMA journal_mode=WAL",
            "PRAGMA synchronous=NORMAL",
            "PRAGMA foreign_keys=ON",
            "PRAGMA busy_timeout=5000",
        ):
            connection.execute(statement).close()
        values: dict[str, str | int] = {}
        for name in ("journal_mode", "synchronous", "foreign_keys", "busy_timeout", "user_version"):
            cursor = connection.execute("PRAGMA " + name)
            row = cursor.fetchone()
            cursor.close()
            if row is None or type(row[0]) not in (str, int):
                raise StorageError()
            values[name] = row[0]
        if values != {
            "journal_mode": "wal",
            "synchronous": 1,
            "foreign_keys": 1,
            "busy_timeout": 5000,
            "user_version": SCHEMA_VERSION,
        }:
            raise StorageError()
        table = "doctor_probe_" + uuid4().hex
        connection.execute("BEGIN IMMEDIATE").close()
        connection.execute(f'CREATE TABLE "{table}" (value INTEGER NOT NULL)').close()
        connection.execute(f'INSERT INTO "{table}" VALUES (1)').close()
        connection.rollback()
        return values
    finally:
        try:
            if connection.in_transaction:
                connection.rollback()
        finally:
            connection.close()


@app.command()
def doctor(
    ctx: typer.Context,
    ping: Annotated[
        bool, typer.Option("--ping", help="Probe configured providers with synthetic data")
    ] = False,
) -> None:
    """Check the local installation offline, with optional bounded provider probes."""
    with _operation():
        settings = _settings(ctx)
        warnings = _Warnings()
        providers = _provider_checks(settings, warnings)
        required = {
            "python": sys.version_info >= (3, 11),
            "database": False,
            "ui_build": _ui_available(settings),
        }
        pragmas: dict[str, str | int] = {}
        try:
            with _store(settings) as storage:
                pragmas = _database_probe(storage)
            required["database"] = True
        except (StorageError, sqlite3.Error, OSError):
            warnings.emit("Database readiness check failed")
        if not required["ui_build"]:
            warnings.emit("UI build unavailable; run pnpm --dir ui build")
        if ping:
            asyncio.run(_probe_providers(settings, providers, warnings))
        _json(
            {
                "version": __version__,
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
                "platform": platform.system(),
                "required_checks": required,
                "pragmas": pragmas,
                "remote_judge_enabled": settings.allow_remote_judge,
                "providers": [asdict(check) for check in providers],
                "warnings": warnings.messages,
            }
        )
        if not all(required.values()):
            raise typer.Exit(1)


if __name__ == "__main__":
    app()
