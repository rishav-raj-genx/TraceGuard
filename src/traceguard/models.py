from __future__ import annotations

import hashlib
import math
import re
from datetime import datetime, timezone
from enum import StrEnum
from typing import Annotated, Literal, Self, TypeAlias
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic import (
    JsonValue as PydanticJsonValue,
)

from traceguard.config import (
    DEFAULT_PAGE_SIZE,
    MAX_CONTAINER_ITEMS,
    MAX_INGEST_TRACES,
    MAX_PAGE_SIZE,
    MAX_TEXT_CHARACTERS,
    MAX_TRACE_SPANS,
    SCRUB_MAX_DEPTH,
)


def _check_json(value: object, depth: int, ancestors: set[int]) -> None:
    if depth > SCRUB_MAX_DEPTH:
        raise ValueError("JSON nesting exceeds the limit")
    if value is None or isinstance(value, (bool, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("JSON numbers must be finite")
        return
    if isinstance(value, str):
        if len(value) > MAX_TEXT_CHARACTERS:
            raise ValueError("JSON text exceeds the limit")
        return
    if not isinstance(value, (list, dict)):
        raise ValueError("expected a JSON value")
    if len(value) > MAX_CONTAINER_ITEMS or id(value) in ancestors:
        raise ValueError("JSON container is oversized or cyclic")
    ancestors.add(id(value))
    try:
        if isinstance(value, dict):
            for key, item in value.items():
                if not isinstance(key, str) or len(key) > MAX_TEXT_CHARACTERS:
                    raise ValueError("JSON object keys must be bounded strings")
                _check_json(item, depth + 1, ancestors)
        else:
            for item in value:
                _check_json(item, depth + 1, ancestors)
    finally:
        ancestors.remove(id(value))


def _validate_json(value: object) -> object:
    _check_json(value, 0, set())
    return value


def _utc_timestamp(value: object) -> datetime:
    if isinstance(value, str):
        if not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
            r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})",
            value,
        ):
            raise ValueError("expected an RFC3339 timestamp with timezone")
        if value[-1] != "Z" and (int(value[-5:-3]) > 23 or int(value[-2:]) > 59):
            raise ValueError("invalid RFC3339 timezone offset")
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("invalid RFC3339 timestamp") from None
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("timestamp must include a timezone")
    try:
        return value.astimezone(timezone.utc)
    except (OverflowError, ValueError):
        raise ValueError("timestamp is outside the supported range") from None


def _serialize_timestamp(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _finite_number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("expected a finite number")
    try:
        number = float(value)
    except OverflowError:
        raise ValueError("expected a finite number") from None
    if not math.isfinite(number):
        raise ValueError("expected a finite number")
    return number


def _normalize_rules(value: list[str]) -> list[str]:
    rules = [rule.strip() for rule in value]
    if any(not rule or len(rule) > 500 for rule in rules):
        raise ValueError("rules must contain 1 to 500 non-whitespace characters")
    return list(dict.fromkeys(rules))


def _normalize_rubric(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("rubric must be text")
    return value.replace("\r\n", "\n").strip()


def _nonempty_text(value: str) -> str:
    if not value.strip():
        raise ValueError("text must not be whitespace-only")
    return value


def _uuid_string(value: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", value):
        raise ValueError("expected a UUID")
    return str(UUID(value))


def _schema_version(value: object) -> int:
    if type(value) is not int or value != 1:
        raise ValueError("unsupported schema version")
    return value


JsonValue: TypeAlias = Annotated[PydanticJsonValue, BeforeValidator(_validate_json)]
Payload: TypeAlias = JsonValue
JsonObject: TypeAlias = Annotated[dict[str, JsonValue], BeforeValidator(_validate_json)]
Timestamp: TypeAlias = Annotated[
    datetime,
    BeforeValidator(_utc_timestamp),
    PlainSerializer(_serialize_timestamp, return_type=str, when_used="json"),
]
# Namespaced digests are the canonical adapter/seed representation; SDK IDs are UUID hex.
CanonicalId: TypeAlias = Annotated[
    str, Field(pattern=r"^(?:[0-9a-f]{32}|(?:otlp|gemini_cli|codex_cli|seed):[0-9a-f]{64})$")
]
Sha256: TypeAlias = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Counter: TypeAlias = Annotated[int, Field(ge=0)]
FiniteNumber: TypeAlias = Annotated[float, BeforeValidator(_finite_number)]
Duration: TypeAlias = Annotated[FiniteNumber, Field(ge=0)]
Text: TypeAlias = Annotated[str, Field(max_length=MAX_TEXT_CHARACTERS)]
NonemptyText: TypeAlias = Annotated[Text, Field(min_length=1), AfterValidator(_nonempty_text)]
Rules: TypeAlias = Annotated[list[str], Field(max_length=50), AfterValidator(_normalize_rules)]
Rubric: TypeAlias = Annotated[
    str, BeforeValidator(_normalize_rubric), Field(min_length=1, max_length=8_000)
]
Warnings: TypeAlias = Annotated[list[Text], Field(max_length=MAX_CONTAINER_ITEMS)]
ErrorCode: TypeAlias = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,99}$")]


class Source(StrEnum):
    SDK = "sdk"
    OTLP = "otlp"
    GEMINI_CLI = "gemini_cli"
    CODEX_CLI = "codex_cli"
    SEED = "seed"


class SpanKind(StrEnum):
    AGENT = "agent"
    LLM = "llm"
    TOOL = "tool"
    RETRIEVAL = "retrieval"
    OTHER = "other"


class TraceStatus(StrEnum):
    OK = "ok"
    ERROR = "error"
    INCOMPLETE = "incomplete"


class ReviewLabel(StrEnum):
    GOOD = "GOOD"
    BAD = "BAD"


class JudgeVerdict(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"


class JudgeStatus(StrEnum):
    OK = "ok"
    ERROR = "error"
    UNAVAILABLE = "unavailable"


class Provider(StrEnum):
    GEMINI = "gemini"
    GROQ = "groq"
    OLLAMA = "ollama"
    NONE = "none"


class CanonicalModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        allow_inf_nan=False,
        hide_input_in_errors=True,
        validate_default=True,
        revalidate_instances="always",
        frozen=True,
    )


class TraceMetadata(CanonicalModel):
    trace_id: CanonicalId
    source: Source = Field(strict=False)
    name: Text
    started_at: Timestamp
    ended_at: Timestamp | None = None
    status: TraceStatus = Field(strict=False)
    input_tokens: Counter
    output_tokens: Counter
    total_tokens: Counter
    latency_ms: Duration
    created_at: Timestamp

    @model_validator(mode="after")
    def validate_trace_metadata(self) -> Self:
        if self.ended_at is not None and self.ended_at < self.started_at:
            raise ValueError("trace end precedes its start")
        if self.total_tokens != self.input_tokens + self.output_tokens:
            raise ValueError("trace token total does not match input plus output")
        expected_prefix = "" if self.source == Source.SDK else f"{self.source}:"
        if not self.trace_id.startswith(expected_prefix) or (
            self.source == Source.SDK and len(self.trace_id) != 32
        ):
            raise ValueError("trace ID does not match its source namespace")
        return self


class Trace(TraceMetadata):
    user_input: Payload
    output: Payload
    attributes: JsonObject = Field(default_factory=dict)


class Span(CanonicalModel):
    trace_id: CanonicalId
    span_id: CanonicalId
    parent_span_id: CanonicalId | None = None
    name: Text
    kind: SpanKind = Field(strict=False)
    started_at: Timestamp
    ended_at: Timestamp | None = None
    status: TraceStatus = Field(strict=False)
    input_payload: Payload
    output_payload: Payload
    attributes: JsonObject = Field(default_factory=dict)
    input_tokens: Counter
    output_tokens: Counter
    latency_ms: Duration

    @model_validator(mode="after")
    def validate_span(self) -> Self:
        if self.ended_at is not None and self.ended_at < self.started_at:
            raise ValueError("span end precedes its start")
        if self.parent_span_id == self.span_id:
            raise ValueError("span cannot parent itself")
        return self


class ReviewInput(CanonicalModel):
    label: ReviewLabel = Field(strict=False)
    notes: Text = ""
    corrected_output: Text | None = None
    must_contain: Rules = Field(default_factory=list)
    must_not_contain: Rules = Field(default_factory=list)
    max_latency_ms: Annotated[FiniteNumber, Field(gt=0)] | None = None

    @field_validator("corrected_output")
    @classmethod
    def normalize_correction(cls, value: str | None) -> str | None:
        return value if value is None or value.strip() else None

    @model_validator(mode="after")
    def validate_rules(self) -> Self:
        if set(self.must_contain).intersection(self.must_not_contain):
            raise ValueError("a literal cannot be both required and forbidden")
        return self


class Review(ReviewInput):
    trace_id: CanonicalId
    updated_at: Timestamp


class JudgeDecision(CanonicalModel):
    verdict: JudgeVerdict = Field(strict=False)
    reason: Text


class JudgeRun(CanonicalModel):
    id: Annotated[str, AfterValidator(_uuid_string)]
    trace_id: CanonicalId
    provider: Provider = Field(strict=False)
    model: NonemptyText
    resolved_model: NonemptyText | None = None
    rubric_hash: Sha256
    rubric_text: Rubric
    trace_hash: Sha256
    status: JudgeStatus = Field(strict=False)
    verdict: JudgeVerdict | None = Field(default=None, strict=False)
    reason: Text | None = None
    error_code: ErrorCode | None = None
    latency_ms: Duration
    created_at: Timestamp

    @model_validator(mode="after")
    def validate_terminal_run(self) -> Self:
        if hashlib.sha256(self.rubric_text.encode("utf-8")).hexdigest() != self.rubric_hash:
            raise ValueError("rubric hash does not match the normalized rubric")
        if self.status == JudgeStatus.OK:
            if self.verdict is None or self.reason is None or self.error_code is not None:
                raise ValueError("successful judge run requires a verdict/reason and no error")
        elif self.verdict is not None or self.error_code is None:
            raise ValueError("failed judge run requires an error code and no verdict")
        if self.provider == Provider.NONE and (
            self.model != "none"
            or self.resolved_model is not None
            or self.status != JudgeStatus.UNAVAILABLE
        ):
            raise ValueError("no-provider sentinel requires an unavailable run and no model")
        if self.provider != Provider.NONE and self.model == "none":
            raise ValueError("provider requires a requested model")
        return self


class TraceBundle(CanonicalModel):
    trace: Trace
    spans: Annotated[list[Span], Field(max_length=MAX_TRACE_SPANS)]

    @model_validator(mode="after")
    def validate_bundle(self) -> Self:
        by_id = {span.span_id: span for span in self.spans}
        if len(by_id) != len(self.spans):
            raise ValueError("duplicate span IDs")
        prefix = "" if self.trace.source == Source.SDK else f"{self.trace.source}:"
        for span in self.spans:
            if span.trace_id != self.trace.trace_id:
                raise ValueError("span belongs to a different trace")
            if not span.span_id.startswith(prefix) or (
                self.trace.source == Source.SDK and len(span.span_id) != 32
            ):
                raise ValueError("span ID does not match its source namespace")
            if span.parent_span_id is not None and span.parent_span_id not in by_id:
                raise ValueError("span parent is not present in its trace")
        visited: set[str] = set()
        for span_id in by_id:
            chain: set[str] = set()
            current: str | None = span_id
            while current is not None and current not in visited:
                if current in chain:
                    raise ValueError("span parent cycle")
                chain.add(current)
                current = by_id[current].parent_span_id
            visited.update(chain)
        if (
            sum(span.input_tokens for span in self.spans) != self.trace.input_tokens
            or sum(span.output_tokens for span in self.spans) != self.trace.output_tokens
        ):
            raise ValueError("trace usage does not equal the sum of each span's own usage")
        return self


class TraceDetail(TraceBundle):
    review: Review | None = None
    judge_runs: Annotated[list[JudgeRun], Field(max_length=MAX_CONTAINER_ITEMS)] = Field(
        default_factory=list
    )

    @model_validator(mode="after")
    def validate_membership(self) -> Self:
        if self.review is not None and self.review.trace_id != self.trace.trace_id:
            raise ValueError("review belongs to a different trace")
        if any(run.trace_id != self.trace.trace_id for run in self.judge_runs):
            raise ValueError("judge run belongs to a different trace")
        if len({run.id for run in self.judge_runs}) != len(self.judge_runs):
            raise ValueError("duplicate judge run IDs")
        return self


class TraceSummary(TraceMetadata):
    review_label: ReviewLabel | None = Field(default=None, strict=False)


class TracePage(CanonicalModel):
    items: Annotated[list[TraceSummary], Field(max_length=MAX_PAGE_SIZE)]
    total: Counter
    offset: Counter = 0
    limit: Annotated[int, Field(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE

    @model_validator(mode="after")
    def validate_page(self) -> Self:
        if len(self.items) > self.limit or (
            self.items and self.offset + len(self.items) > self.total
        ):
            raise ValueError("page items exceed the page size or total")
        if len({item.trace_id for item in self.items}) != len(self.items):
            raise ValueError("duplicate trace IDs in page")
        return self


class IngestRequest(CanonicalModel):
    traces: Annotated[list[TraceBundle], Field(min_length=1, max_length=MAX_INGEST_TRACES)]


class IngestResult(CanonicalModel):
    inserted: Counter
    duplicates: Counter
    warnings: Warnings = Field(default_factory=list)


class JudgeRequest(CanonicalModel):
    rubric: Rubric


class CalibrationPair(CanonicalModel):
    trace_id: CanonicalId
    human_label: ReviewLabel = Field(strict=False)
    judge_verdict: JudgeVerdict = Field(strict=False)


class CalibrationCohort(CanonicalModel):
    rubric_hash: Sha256
    provider: Provider = Field(strict=False)
    model: NonemptyText
    resolved_model: NonemptyText | None = None

    @model_validator(mode="after")
    def reject_sentinel(self) -> Self:
        if self.provider == Provider.NONE or self.model == "none":
            raise ValueError("calibration requires an actual provider/model")
        return self


class CalibrationReport(CanonicalModel):
    n: Counter
    tp: Counter
    fn: Counter
    tn: Counter
    fp: Counter
    recall: Annotated[FiniteNumber, Field(ge=0, le=1)] | None
    specificity: Annotated[FiniteNumber, Field(ge=0, le=1)] | None
    precision: Annotated[FiniteNumber, Field(ge=0, le=1)] | None
    accuracy: Annotated[FiniteNumber, Field(ge=0, le=1)] | None
    f1: Annotated[FiniteNumber, Field(ge=0, le=1)] | None
    kappa: Annotated[FiniteNumber, Field(ge=-1, le=1)] | None
    warnings: Warnings = Field(default_factory=list)
    excluded_count: Counter = 0
    cohort: CalibrationCohort | None = None

    @model_validator(mode="after")
    def validate_counts(self) -> Self:
        if self.n != self.tp + self.fn + self.tn + self.fp:
            raise ValueError("calibration sample count does not match confusion counts")
        return self


class ExportRequest(CanonicalModel):
    trace_ids: Annotated[list[CanonicalId], Field(min_length=1, max_length=100)] | None = None

    @field_validator("trace_ids")
    @classmethod
    def validate_selection(cls, value: list[str] | None) -> list[str] | None:
        if value is not None and len(set(value)) != len(value):
            raise ValueError("duplicate selected trace IDs")
        return value


class ExportReport(CanonicalModel):
    written: Counter
    skipped: Counter
    warnings: Warnings = Field(default_factory=list)


class ErrorDetail(CanonicalModel):
    code: ErrorCode
    message: NonemptyText


class ErrorResponse(CanonicalModel):
    error: ErrorDetail

    @classmethod
    def from_validation_error(cls, error: ValidationError) -> Self:
        return cls(error=ErrorDetail(code="validation_error", message="Input validation failed"))


class JudgeErrorResponse(ErrorResponse):
    run: JudgeRun

    @model_validator(mode="after")
    def reject_successful_run(self) -> Self:
        if self.run.status == JudgeStatus.OK:
            raise ValueError("judge error response requires an unsuccessful run")
        return self


class HealthResponse(CanonicalModel):
    status: Literal["ok"] = "ok"
    schema_version: Annotated[Literal[1], BeforeValidator(_schema_version)] = 1
    ui_available: bool
    remote_judge_enabled: bool
