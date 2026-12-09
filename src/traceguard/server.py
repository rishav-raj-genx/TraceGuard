"""Loopback HTTP API and local reviewer assets; no import-time resources."""

from __future__ import annotations

import ipaddress
import json
import logging
import math
import re
import threading
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from stat import S_ISREG
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Match, Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from traceguard.config import (
    DEFAULT_PAGE_SIZE,
    MAX_API_BODY_BYTES,
    MAX_GUARD_BODY_BYTES,
    MAX_PAGE_SIZE,
    MAX_RATE_LIMIT_BUCKETS,
    MAX_TEXT_CHARACTERS,
    MUTATION_RATE_LIMIT,
    MUTATION_RATE_WINDOW_SECONDS,
    PUBLIC_AUDIT_CAPACITY,
    VERIFY_RATE_LIMIT,
    VERIFY_RATE_WINDOW_SECONDS,
    Settings,
    load_settings,
)
from traceguard.evals.calibration import calibrate, select_calibration_pairs
from traceguard.evals.exporter import ExportValidationError, export_dataset, export_tests
from traceguard.evals.judge import judge_trace
from traceguard.kill_switch import (
    GuardCapacityError,
    GuardEngine,
    GuardUnavailableError,
    list_guard_scenarios,
)
from traceguard.models import (
    CalibrationCohort,
    CalibrationReport,
    CanonicalId,
    ErrorDetail,
    ErrorResponse,
    ExportRequest,
    GuardAuditPage,
    GuardAuditVerification,
    GuardDecisionResponse,
    GuardEvaluationRequest,
    GuardKillSwitchUpdate,
    GuardPolicyUpdate,
    GuardRuleId,
    GuardScenarioList,
    GuardState,
    HealthResponse,
    IngestRequest,
    IngestResult,
    JudgeErrorResponse,
    JudgeRequest,
    JudgeRun,
    JudgeStatus,
    Review,
    ReviewInput,
    Source,
    TraceDetail,
    TracePage,
)
from traceguard.seed import seed_public_demo
from traceguard.storage import (
    ConflictError,
    NotFoundError,
    ReviewValidationError,
    Storage,
    StorageError,
    get_storage,
)

_HOST = re.compile(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::([0-9]{1,5}))?", re.IGNORECASE)
_ANY_HOST = re.compile(r"(\[[0-9a-fA-F:]+\]|[A-Za-z0-9.-]+)(?::([0-9]{1,5}))?")
_LOGGER = logging.getLogger(__name__)
_BASE_SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "font-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
        "frame-ancestors 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key")
        result[key] = value
    return result


class _SlidingWindowLimiter:
    """Bounded per-IP monotonic sliding-window rate limiter."""

    def __init__(
        self,
        *,
        limit: int,
        window_seconds: float,
        max_buckets: int = MAX_RATE_LIMIT_BUCKETS,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._limit = limit
        self._window = window_seconds
        self._max_buckets = max_buckets
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def allow(self, key: str) -> tuple[bool, int]:
        now = self._clock()
        cutoff = now - self._window
        with self._lock:
            dq = self._buckets.get(key)
            if dq is not None:
                while dq and dq[0] <= cutoff:
                    dq.popleft()
                if not dq:
                    del self._buckets[key]
                    dq = None
            if dq is None:
                if len(self._buckets) >= self._max_buckets:
                    expired = [
                        k for k, v in self._buckets.items() if not v or v[-1] <= cutoff
                    ]
                    for k in expired:
                        del self._buckets[k]
                if len(self._buckets) >= self._max_buckets:
                    return False, max(1, math.ceil(self._window))
                dq = deque()
                self._buckets[key] = dq
            if len(dq) >= self._limit:
                retry_after = max(1, math.ceil((dq[0] + self._window) - now))
                return False, retry_after
            dq.append(now)
            return True, 0


def _derive_allowed_hosts(origins: tuple[str, ...]) -> set[tuple[str, int | None]]:
    derived: set[tuple[str, int | None]] = set()
    for origin in origins:
        parts = urlsplit(origin)
        if not parts.hostname:
            continue
        host = parts.hostname.lower()
        if parts.port is not None:
            derived.add((host, parts.port))
        elif parts.scheme == "https":
            derived.add((host, None))
            derived.add((host, 443))
        elif parts.scheme == "http":
            derived.add((host, None))
            derived.add((host, 80))
    return derived


def _is_allowed_host(
    host_header: str,
    *,
    public_demo: bool,
    derived_hosts: set[tuple[str, int | None]],
) -> bool:
    loopback_match = _HOST.fullmatch(host_header)
    if loopback_match is not None:
        return loopback_match[1] is None or 1 <= int(loopback_match[1]) <= 65535
    if not public_demo:
        return False
    match = _ANY_HOST.fullmatch(host_header)
    if match is None:
        return False
    hostname = match[1].lower()
    if hostname.startswith("[") and hostname.endswith("]"):
        hostname = hostname[1:-1]
    if hostname in {"0.0.0.0", "::"}:
        return False
    port = int(match[2]) if match[2] is not None else None
    if port is not None and not 1 <= port <= 65535:
        return False
    return (hostname, port) in derived_hosts


def _resolve_client_ip(
    scope: Scope,
    headers: Headers,
    trusted_proxies: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...],
) -> str | None:
    client = scope.get("client")
    if not client or not isinstance(client[0], str) or not client[0]:
        return "127.0.0.1"
    peer_host = client[0]
    try:
        peer_ip = ipaddress.ip_address(peer_host)
    except ValueError:
        return peer_host
    if not trusted_proxies or not any(peer_ip in net for net in trusted_proxies):
        return str(peer_ip)
    xff_values = headers.getlist("x-forwarded-for")
    if not xff_values:
        return str(peer_ip)
    if len(xff_values) > 1:
        return None
    parts = [part.strip() for part in xff_values[0].split(",")]
    if not parts or len(parts) > 32 or any(not part for part in parts):
        return None
    parsed: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for part in parts:
        try:
            parsed.append(ipaddress.ip_address(part))
        except ValueError:
            return None
    for hop in reversed(parsed):
        if not any(hop in net for net in trusted_proxies):
            return str(hop)
    return str(parsed[0])


def _error(status: int, code: str, message: str) -> JSONResponse:
    body = ErrorResponse(error=ErrorDetail(code=code, message=message))
    return JSONResponse(body.model_dump(mode="json"), status_code=status)


def _download_schema(media_type: str) -> dict[int, dict[str, object]]:
    return {
        200: {
            "content": {media_type: {"schema": {"type": "string", "format": "binary"}}},
            "headers": {
                "Content-Disposition": {"schema": {"type": "string"}},
                "X-TraceGuard-Written": {"schema": {"type": "integer", "minimum": 0}},
                "X-TraceGuard-Skipped": {"schema": {"type": "integer", "minimum": 0}},
            },
        }
    }


class _LocalCORS(CORSMiddleware):
    def preflight_response(self, request_headers: Headers) -> Response:
        response = super().preflight_response(request_headers)
        if response.status_code == 400:
            return _error(400, "cors_rejected", "CORS preflight rejected")
        return response


class _LocalSecurity:
    def __init__(
        self,
        app: ASGIApp,
        origins: tuple[str, ...],
        *,
        public_demo: bool = False,
        trusted_proxy_ips: tuple[str, ...] = (),
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self.app = app
        self.origins = frozenset(origins)
        self.public_demo = public_demo
        self.derived_hosts = _derive_allowed_hosts(origins)
        self.trusted_proxies = tuple(
            ipaddress.ip_network(item, strict=False) for item in trusted_proxy_ips
        )
        self.security_headers = {
            **_BASE_SECURITY_HEADERS,
            "Referrer-Policy": (
                "strict-origin-when-cross-origin" if public_demo else "no-referrer"
            ),
        }
        self.mutation_limiter = (
            _SlidingWindowLimiter(
                limit=MUTATION_RATE_LIMIT,
                window_seconds=MUTATION_RATE_WINDOW_SECONDS,
                clock=clock,
            )
            if public_demo
            else None
        )
        self.verify_limiter = (
            _SlidingWindowLimiter(
                limit=VERIFY_RATE_LIMIT,
                window_seconds=VERIFY_RATE_WINDOW_SECONDS,
                clock=clock,
            )
            if public_demo
            else None
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def secure_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(raw=list(message.get("headers", [])))
                headers.update(self.security_headers)
                path = scope["path"]
                if path == "/api" or path.startswith("/api/") or path == "/healthz":
                    headers["Cache-Control"] = "no-store"
                message = {**message, "headers": headers.raw}
            await send(message)

        try:
            await self._dispatch(scope, receive, secure_send)
        except Exception:
            # Report a failed HTTP request without exposing exception bodies to ASGI server logs.
            if started:
                raise RuntimeError("HTTP response interrupted") from None
            _LOGGER.error("Unexpected HTTP request failure")
            response = _error(500, "internal_error", "Request could not be completed")
            origin = Headers(scope=scope).get("origin")
            if origin is not None and origin in self.origins:
                response.headers["Access-Control-Allow-Origin"] = origin
                response.headers["Vary"] = "Origin"
            await response(scope, receive, secure_send)

    async def _send_error(
        self,
        response: JSONResponse,
        scope: Scope,
        receive: Receive,
        secure_send: Send,
        origins: list[str],
    ) -> None:
        if len(origins) == 1 and origins[0] in self.origins:
            response.headers["Access-Control-Allow-Origin"] = origins[0]
            response.headers["Vary"] = "Origin"
        await response(scope, receive, secure_send)

    async def _dispatch(self, scope: Scope, receive: Receive, secure_send: Send) -> None:
        headers = Headers(scope=scope)
        hosts, origins = headers.getlist("host"), headers.getlist("origin")
        if len(hosts) != 1 or not _is_allowed_host(
            hosts[0], public_demo=self.public_demo, derived_hosts=self.derived_hosts
        ):
            await self._send_error(
                _error(400, "invalid_host", "A valid allowed Host is required"),
                scope,
                receive,
                secure_send,
                origins,
            )
            return
        if len(origins) > 1 or (origins and origins[0] not in self.origins):
            await _error(403, "origin_forbidden", "Origin is not allowed")(
                scope, receive, secure_send
            )
            return
        client_ip = _resolve_client_ip(scope, headers, self.trusted_proxies)
        if client_ip is None:
            await self._send_error(
                _error(400, "invalid_forwarded_header", "Invalid X-Forwarded-For header"),
                scope,
                receive,
                secure_send,
                origins,
            )
            return
        method = scope["method"]
        path = scope["path"]
        if self.mutation_limiter is not None and method in {"POST", "PUT", "PATCH", "DELETE"}:
            allowed, retry_after = self.mutation_limiter.allow(client_ip)
            if not allowed:
                response = _error(429, "rate_limit_exceeded", "Rate limit exceeded")
                response.headers["Retry-After"] = str(retry_after)
                await self._send_error(response, scope, receive, secure_send, origins)
                return
        if (
            self.verify_limiter is not None
            and method == "GET"
            and path == "/api/v1/guard/audit/verify"
        ):
            allowed, retry_after = self.verify_limiter.allow(client_ip)
            if not allowed:
                response = _error(429, "rate_limit_exceeded", "Rate limit exceeded")
                response.headers["Retry-After"] = str(retry_after)
                await self._send_error(response, scope, receive, secure_send, origins)
                return

        is_guard_route = path == "/api/v1/guard" or path.startswith("/api/v1/guard/")
        max_body_bytes = (
            MAX_GUARD_BODY_BYTES if (self.public_demo or is_guard_route) else MAX_API_BODY_BYTES
        )
        body_limit_label = "256 KiB" if max_body_bytes == MAX_GUARD_BODY_BYTES else "2 MiB"

        lengths = headers.getlist("content-length")
        if lengths and (len(lengths) != 1 or re.fullmatch(r"[0-9]{1,20}", lengths[0]) is None):
            await self._send_error(
                _error(400, "invalid_content_length", "Invalid Content-Length"),
                scope,
                receive,
                secure_send,
                origins,
            )
            return
        if lengths and int(lengths[0]) > max_body_bytes:
            await self._send_error(
                _error(413, "body_too_large", f"Request body exceeds {body_limit_label}"),
                scope,
                receive,
                secure_send,
                origins,
            )
            return
        writes = method in {"POST", "PUT", "PATCH"}
        if writes and (
            len(headers.getlist("content-type")) != 1
            or headers["content-type"].partition(";")[0].strip().lower() != "application/json"
            or headers.get("content-encoding", "identity").lower() != "identity"
        ):
            await self._send_error(
                _error(415, "unsupported_media_type", "Use application/json without compression"),
                scope,
                receive,
                secure_send,
                origins,
            )
            return

        buffer = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(buffer) + len(chunk) > max_body_bytes:
                await self._send_error(
                    _error(413, "body_too_large", f"Request body exceeds {body_limit_label}"),
                    scope,
                    receive,
                    secure_send,
                    origins,
                )
                return
            buffer.extend(chunk)
            if not message.get("more_body", False):
                break
        body = bytes(buffer)
        if writes:
            try:
                json.loads(body, object_pairs_hook=_reject_duplicate_keys)
            except (ValueError, UnicodeError, RecursionError):
                await self._send_error(
                    _error(422, "validation_error", "Input validation failed"),
                    scope,
                    receive,
                    secure_send,
                    origins,
                )
                return
        replayed = False

        async def buffered_receive() -> Message:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, buffered_receive, secure_send)


class _TraceQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    label: Literal["GOOD", "BAD", "UNREVIEWED"] | None = None
    source: Source | None = None
    q: str = Field(default="", max_length=MAX_TEXT_CHARACTERS)
    limit: int = Field(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE)
    offset: int = Field(default=0, ge=0, le=2**63 - 1)


def _local_path(root: Path, name: str) -> Path | None:
    if "\\" in name or "%" in name or any(ord(char) < 32 for char in name):
        return None
    if any(part.startswith(".") for part in name.split("/") if part):
        return None
    try:
        candidate = root / name
        try:
            path = candidate.resolve(strict=True)
        except FileNotFoundError:
            path = candidate.resolve()
        return path if path.is_relative_to(root) else None
    except (OSError, RuntimeError, ValueError):
        return None


def _asset(root: Path, name: str) -> Path | None:
    path = _local_path(root, name)
    try:
        return path if path is not None and path.is_file() else None
    except OSError:
        return None


def _html_navigation(accept: str) -> bool:
    for entry in accept.split(","):
        media, *parameters = entry.strip().lower().split(";")
        if media != "text/html":
            continue
        try:
            quality = next(
                (
                    float(value.partition("=")[2])
                    for value in parameters
                    if value.strip().startswith("q=")
                ),
                1.0,
            )
        except ValueError:
            continue
        if 0 < quality <= 1:
            return True
    return False


def create_app(
    settings: Settings | None = None,
    storage: Storage | None = None,
    *,
    clock: Callable[[], float] = monotonic,
) -> FastAPI:
    """Create an isolated app; injected storage remains owned by its caller."""
    settings = settings if settings is not None else load_settings()
    service = storage if storage is not None else get_storage(settings.db_path)
    owned = storage is None
    initialization_failed = False
    guard_init_failed = False
    guard_engine: GuardEngine | None = None

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        nonlocal initialization_failed, guard_init_failed, guard_engine
        guard_engine = GuardEngine(service)
        try:
            if owned:
                try:
                    await run_in_threadpool(service.initialize)
                    initialization_failed = False
                except StorageError:
                    initialization_failed = True
            if not initialization_failed:
                try:
                    await run_in_threadpool(
                        lambda: guard_engine.initialize(initialize_storage=False)
                    )
                    guard_init_failed = False
                except (GuardUnavailableError, StorageError):
                    guard_init_failed = True
                if not guard_init_failed and settings.public_demo:
                    try:
                        await run_in_threadpool(seed_public_demo, service, guard_engine)
                    except (GuardUnavailableError, StorageError):
                        guard_init_failed = True
                        initialization_failed = True
            else:
                guard_init_failed = True
            yield
        finally:
            if guard_engine is not None:
                await run_in_threadpool(guard_engine.close)
                guard_engine = None
            if owned:
                await run_in_threadpool(service.close)

    app = FastAPI(
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,
        responses={
            status: {"model": ErrorResponse}
            for status in (400, 403, 404, 405, 409, 413, 415, 422, 429, 500, 503)
        },
    )
    app.add_middleware(
        _LocalCORS,
        allow_origins=list(settings.cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT"],
        allow_headers=["Content-Type"],
        expose_headers=[
            "Content-Disposition",
            "Retry-After",
            "X-TraceGuard-Written",
            "X-TraceGuard-Skipped",
        ],
    )
    app.add_middleware(
        _LocalSecurity,
        origins=settings.cors_origins,
        public_demo=settings.public_demo,
        trusted_proxy_ips=settings.trusted_proxy_ips,
        clock=clock,
    )

    def database() -> Storage:
        if initialization_failed:
            raise StorageError()
        return service

    def guard() -> GuardEngine:
        if initialization_failed or guard_init_failed or guard_engine is None:
            raise GuardUnavailableError()
        return guard_engine

    @app.exception_handler(GuardUnavailableError)
    async def guard_unavailable_error(
        request: Request, error: GuardUnavailableError
    ) -> JSONResponse:
        return _error(503, "guard_unavailable", "Guard service is unavailable")

    @app.exception_handler(GuardCapacityError)
    async def guard_capacity_error(
        request: Request, error: GuardCapacityError
    ) -> JSONResponse:
        return _error(
            503,
            "demo_capacity_reached",
            "Public demo audit capacity (2000 entries) reached; restart with a fresh ephemeral DB",
        )

    @app.exception_handler(ValueError)
    async def value_error(request: Request, error: ValueError) -> JSONResponse:
        return _error(422, "validation_error", "Input validation failed")

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
        return _error(422, "validation_error", "Input validation failed")

    @app.exception_handler(ExportValidationError)
    async def export_error(request: Request, error: ExportValidationError) -> JSONResponse:
        return _error(422, "export_validation_error", "No eligible BAD reviews to export")

    @app.exception_handler(StorageError)
    async def storage_error(request: Request, error: StorageError) -> JSONResponse:
        if isinstance(error, ReviewValidationError):
            return _error(422, "validation_error", "Input validation failed")
        if isinstance(error, NotFoundError):
            return _error(404, "trace_not_found", "Trace not found")
        if isinstance(error, ConflictError):
            return _error(409, "trace_conflict", "Trace identity conflicts with stored content")
        return _error(503, "storage_unavailable", "Storage is unavailable")

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, error: StarletteHTTPException) -> JSONResponse:
        messages = {
            404: ("not_found", "Resource not found"),
            405: ("method_not_allowed", "Method not allowed"),
        }
        if error.status_code == 405 and (
            request.url.path == "/api" or request.url.path.startswith("/api/")
        ):
            if not api_methods(request.scope):
                return _error(404, "not_found", "Resource not found")
        code, message = messages.get(error.status_code, ("http_error", "Request failed"))
        response = _error(error.status_code, code, message)
        if error.status_code == 405 and error.headers and "Allow" in error.headers:
            response.headers["Allow"] = error.headers["Allow"]
        return response

    def api_methods(scope: Scope) -> set[str]:
        allowed: set[str] = set()
        for route in app.routes:
            if (
                isinstance(route, Route) and route.endpoint is not static
                and route.matches(scope)[0] == Match.PARTIAL
            ):
                allowed.update(route.methods or ())
        return allowed

    @app.get("/api/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        database()
        return HealthResponse(
            ui_available=_asset(settings.ui_dist, "index.html") is not None,
            remote_judge_enabled=settings.allow_remote_judge,
            public_demo=settings.public_demo,
        )

    @app.get("/api/traces", response_model=TracePage)
    def list_traces(query: Annotated[_TraceQuery, Query()]) -> TracePage:
        return database().list_traces(
            label=query.label,
            source=query.source,
            q=query.q,
            limit=query.limit,
            offset=query.offset,
        )

    @app.get("/api/traces/{trace_id}", response_model=TraceDetail)
    def get_trace(trace_id: CanonicalId) -> TraceDetail:
        detail = database().get_trace(trace_id)
        if detail is None:
            raise NotFoundError()
        return detail

    @app.post("/api/ingest", response_model=IngestResult)
    def ingest(request: IngestRequest) -> IngestResult | JSONResponse:
        if settings.public_demo:
            return _error(
                403,
                "public_demo_ingest_disabled",
                "Trace ingestion is disabled in public demo mode",
            )
        if any(bundle.trace.source == Source.MCP_POLICY_GATE for bundle in request.traces):
            return _error(422, "validation_error", "Reserved trace source cannot be ingested")
        inserted, duplicates = 0, 0
        for bundle in request.traces:
            try:
                if database().insert_bundle(bundle):
                    inserted += 1
                else:
                    duplicates += 1
            except ConflictError:
                return _error(
                    409,
                    "trace_conflict",
                    f"Trace identity conflict; inserted={inserted}, duplicates={duplicates}; "
                    "earlier bundles remain committed",
                )
        return IngestResult(inserted=inserted, duplicates=duplicates)

    @app.put("/api/traces/{trace_id}/review", response_model=Review)
    def save_review(trace_id: CanonicalId, review: ReviewInput) -> Review:
        return database().save_review(trace_id, review)

    @app.post(
        "/api/traces/{trace_id}/judge",
        response_model=JudgeRun,
        responses={503: {"model": JudgeErrorResponse}},
    )
    async def judge(trace_id: CanonicalId, request: JudgeRequest) -> JudgeRun | JSONResponse:
        if settings.public_demo and not settings.allow_live_judge:
            return _error(
                403,
                "public_demo_judge_disabled",
                "Live judging is disabled in public demo mode",
            )
        store = database()
        detail = await run_in_threadpool(store.get_trace, trace_id)
        if detail is None:
            raise NotFoundError()
        run = await judge_trace(detail, request.rubric, settings)
        await run_in_threadpool(store.save_judge_run, run)
        if run.status == JudgeStatus.OK:
            return run
        if run.error_code is None:
            raise RuntimeError("Missing terminal judge error code")
        failure = JudgeErrorResponse(
            error=ErrorDetail(code=run.error_code, message="Judge did not produce a verdict"),
            run=run,
        )
        return JSONResponse(failure.model_dump(mode="json"), status_code=503)

    @app.get("/api/calibration", response_model=CalibrationReport)
    def calibration(cohort: Annotated[CalibrationCohort, Query()]) -> CalibrationReport:
        pairs, excluded = select_calibration_pairs(database().list_reviewed_traces(), cohort)
        report = calibrate(pairs)
        return CalibrationReport.model_validate(
            {**report.model_dump(), "cohort": cohort, "excluded_count": excluded}
        )

    def render_export(selection: ExportRequest, kind: Literal["tests", "dataset"]) -> Response:
        store = database()
        if selection.trace_ids is None:
            details = store.list_reviewed_traces()
        else:
            details = []
            for trace_id in selection.trace_ids:
                detail = store.get_trace(trace_id)
                if detail is None:
                    raise NotFoundError()
                details.append(detail)
        filename = (
            "test_traceguard_regressions.py" if kind == "tests" else "traceguard-golden.jsonl"
        )
        media_type = "text/x-python" if kind == "tests" else "application/x-ndjson"
        try:
            with TemporaryDirectory(prefix="traceguard-export-") as directory:
                destination = Path(directory) / filename
                exporter = export_tests if kind == "tests" else export_dataset
                report = exporter(details, destination)
                content = destination.read_bytes()
        except OSError:
            return _error(503, "export_unavailable", "Export could not be created")
        return Response(
            content,
            media_type=media_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-TraceGuard-Written": str(report.written),
                "X-TraceGuard-Skipped": str(report.skipped),
            },
        )

    @app.post(
        "/api/export/tests", response_class=Response, responses=_download_schema("text/x-python")
    )
    def download_tests(selection: ExportRequest) -> Response:
        return render_export(selection, "tests")

    @app.post(
        "/api/export/dataset",
        response_class=Response,
        responses=_download_schema("application/x-ndjson"),
    )
    def download_dataset(selection: ExportRequest) -> Response:
        return render_export(selection, "dataset")

    @app.post(
        "/api/v1/traces/{trace_id}/judge",
        response_model=JudgeRun,
        responses={503: {"model": JudgeErrorResponse}},
    )
    async def judge_v1(trace_id: CanonicalId, request: JudgeRequest) -> JudgeRun | JSONResponse:
        return await judge(trace_id, request)

    @app.post(
        "/api/v1/export-tests",
        response_class=Response,
        responses=_download_schema("text/x-python"),
    )
    def download_tests_v1(selection: ExportRequest) -> Response:
        return download_tests(selection)

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        ui_bundled = _asset(settings.ui_dist, "index.html") is not None
        mode = "public_demo" if settings.public_demo else "local"
        db_wal = False
        audit_entries = 0
        ready = False
        if not initialization_failed and not guard_init_failed and guard_engine is not None:
            try:
                state = await run_in_threadpool(guard_engine.get_state)
                audit_entries = state.metrics.total_calls
                db_wal = True
                ready = ui_bundled
            except (GuardUnavailableError, StorageError):
                ready = False
        payload = {
            "status": "ok" if ready else "degraded",
            "mode": mode,
            "db_wal": db_wal,
            "ui_bundled": ui_bundled,
            "audit_entries": audit_entries,
        }
        return JSONResponse(payload, status_code=200 if ready else 503)

    @app.post(
        "/api/v1/guard/evaluate",
        response_model=GuardDecisionResponse,
        responses={
            403: {"model": GuardDecisionResponse},
            409: {"model": GuardDecisionResponse},
        },
    )
    async def guard_evaluate(request: GuardEvaluationRequest) -> JSONResponse:
        engine = guard()
        max_entries = PUBLIC_AUDIT_CAPACITY if settings.public_demo else None
        result = await run_in_threadpool(
            lambda: engine.evaluate(request, max_audit_entries=max_entries)
        )
        return JSONResponse(result.model_dump(mode="json"), status_code=result.http_status)

    @app.get("/api/v1/guard/state", response_model=GuardState)
    async def guard_state() -> GuardState:
        engine = guard()
        return await run_in_threadpool(engine.get_state)

    @app.post("/api/v1/guard/kill-switch", response_model=GuardState)
    async def guard_kill_switch(update: GuardKillSwitchUpdate) -> GuardState:
        engine = guard()
        return await run_in_threadpool(engine.set_kill_switch, update)

    @app.post("/api/v1/guard/policies/{rule_id}", response_model=GuardState)
    async def guard_policy(rule_id: str, update: GuardPolicyUpdate) -> GuardState | JSONResponse:
        try:
            parsed_rule = GuardRuleId(rule_id)
        except ValueError:
            return _error(404, "rule_not_found", "Guard policy rule not found")
        engine = guard()
        return await run_in_threadpool(engine.set_policy, parsed_rule, update.enabled)

    @app.get("/api/v1/guard/audit/verify", response_model=GuardAuditVerification)
    async def guard_audit_verify() -> GuardAuditVerification:
        engine = guard()
        return await run_in_threadpool(engine.verify_audit_chain)

    @app.get("/api/v1/guard/audit", response_model=GuardAuditPage)
    async def guard_audit(
        limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
        before_seq: Annotated[int | None, Query(ge=1)] = None,
    ) -> GuardAuditPage:
        engine = guard()
        return await run_in_threadpool(engine.list_audit, limit=limit, before_seq=before_seq)

    @app.get("/api/v1/guard/scenarios", response_model=GuardScenarioList)
    def guard_scenarios() -> GuardScenarioList:
        return list_guard_scenarios()

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def static(request: Request, path: str) -> Response:
        if path == "api" or path.startswith("api/"):
            allowed = api_methods(request.scope)
            if allowed:
                raise HTTPException(405, headers={"Allow": ", ".join(sorted(allowed))})
            raise HTTPException(404)
        asset = _local_path(settings.ui_dist, path)
        if asset is None:
            raise HTTPException(404)
        try:
            metadata = asset.stat()
        except OSError:
            metadata = None
        if metadata is not None and S_ISREG(metadata.st_mode) and path != "index.html":
            headers = {"Cache-Control": "public, max-age=31536000, immutable"} if re.fullmatch(
                r"assets/[A-Za-z0-9_-]+-[A-Za-z0-9_-]{8,}\.(?:js|css)", path
            ) else {}
            response = FileResponse(asset, headers=headers, stat_result=metadata)
            if headers and metadata.st_size <= 512 * 1024 and "range" not in request.headers:
                with asset.open("rb") as handle:
                    content = handle.read(512 * 1024 + 1)
                if len(content) == metadata.st_size:
                    return Response(content, headers=dict(response.headers))
                return FileResponse(asset, headers=headers)
            return response
        if (
            path.split("/", 1)[0] == "assets"
            or (Path(path).suffix and path != "index.html")
            or not _html_navigation(request.headers.get("accept", ""))
        ):
            raise HTTPException(404)
        index = _asset(settings.ui_dist, "index.html")
        if index is None:
            return _error(503, "ui_unavailable", "UI build unavailable; run pnpm --dir ui build")
        html = index.read_text(encoding="utf-8")
        marker = "<!--traceguard-bootstrap-->"
        if marker not in html:
            return FileResponse(index, headers={"Cache-Control": "no-cache"})
        snapshot = ""
        try:
            page = database().list_traces()
            detail = database().get_trace(page.items[0].trace_id) if page.items else None
            if page.items and detail is None:
                raise StorageError()
            body = {
                "health": HealthResponse(
                    status="ok", schema_version=2, ui_available=True,
                    remote_judge_enabled=settings.allow_remote_judge,
                    public_demo=settings.public_demo,
                ).model_dump(mode="json"),
                "page": page.model_dump(mode="json"),
                "detail": detail.model_dump(mode="json") if detail is not None else None,
            }
            encoded = json.dumps(body, ensure_ascii=True, separators=(",", ":"))
            encoded = encoded.replace("<", "\\u003c").replace(">", "\\u003e").replace(
                "&", "\\u0026"
            )
            snapshot = (
                '<script type="application/json" id="traceguard-bootstrap">'
                + encoded + "</script>"
            )
        except StorageError:
            # The UI still loads and reports the ordinary API's private error/retry state.
            pass
        return Response(
            html.replace(marker, snapshot, 1), media_type="text/html",
            headers={"Cache-Control": "no-store"},
        )

    return app
