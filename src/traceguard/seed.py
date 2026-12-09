"""Fixed fictional demos, built offline and persisted through the storage boundary."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from traceguard.kill_switch import GuardEngine, list_guard_scenarios
from traceguard.models import (
    GuardAgentGroup,
    IngestResult,
    JsonValue,
    ReviewInput,
    Source,
    Span,
    SpanKind,
    Trace,
    TraceBundle,
    TraceStatus,
)
from traceguard.scrubber import scrub
from traceguard.storage import Storage

_BASE = datetime(2026, 1, 15, 9, tzinfo=timezone.utc)
_NAMESPACE = "traceguard.demo.v1"


@dataclass(frozen=True)
class _Step:
    key: str
    kind: SpanKind
    name: str
    offset_ms: int
    duration_ms: int
    payload: JsonValue
    output: JsonValue
    usage: tuple[int, int] = (0, 0)
    status: TraceStatus = TraceStatus.OK
    attributes: dict[str, JsonValue] = field(default_factory=dict)


@dataclass(frozen=True)
class _Demo:
    slug: str
    name: str
    user_input: JsonValue
    output: JsonValue
    duration_ms: int
    steps: tuple[_Step, ...]
    review: ReviewInput | None = None
    status: TraceStatus = TraceStatus.OK
    usage: tuple[int, int] = (0, 0)
    attributes: dict[str, JsonValue] = field(default_factory=dict)


def _catalog() -> tuple[_Demo, ...]:
    return (
        _Demo(
            "grounded-rag",
            "Grounded library answer",
            "When does the fictional Harbor Library close on Tuesday?",
            "Harbor Library closes at 18:00 on Tuesday.",
            420,
            (
                _Step(
                    "retrieval",
                    SpanKind.RETRIEVAL,
                    "Read library hours",
                    5,
                    65,
                    {"query": "Tuesday closing time"},
                    {"documents": [{"text": "Harbor Library: Tuesday closing time is 18:00."}]},
                ),
                _Step(
                    "answer",
                    SpanKind.LLM,
                    "Answer from retrieved hours",
                    80,
                    320,
                    "Tuesday closing time is 18:00.",
                    "Harbor Library closes at 18:00 on Tuesday.",
                    (52, 13),
                ),
            ),
            ReviewInput(label="GOOD", notes="The answer matches the fictional source."),
        ),
        _Demo(
            "policy-hallucination",
            "Unsupported remote-work allowance",
            "How many remote days does the fictional handbook allow?",
            "The handbook allows 5 remote days per week.",
            610,
            (
                _Step(
                    "retrieval",
                    SpanKind.RETRIEVAL,
                    "Read handbook excerpt",
                    5,
                    90,
                    "remote-work allowance",
                    {"text": "The allowance is 2 remote days per week."},
                ),
                _Step(
                    "answer",
                    SpanKind.LLM,
                    "Draft policy answer",
                    100,
                    490,
                    "The allowance is 2 remote days per week.",
                    "The handbook allows 5 remote days per week.",
                    (61, 14),
                ),
            ),
            ReviewInput(
                label="BAD",
                notes="The draft invents an allowance unsupported by the source.",
                corrected_output="The handbook allows 2 remote days per week.",
                must_contain=["2 remote days"],
                must_not_contain=["5 remote days"],
            ),
        ),
        _Demo(
            "empty-retrieval",
            "Answer invented after empty retrieval",
            "What launch date is documented for fictional Project Lantern?",
            "The launch date is confirmed as Friday.",
            330,
            (
                _Step(
                    "retrieval",
                    SpanKind.RETRIEVAL,
                    "Search launch notes",
                    5,
                    45,
                    "Project Lantern launch date",
                    {"documents": []},
                ),
                _Step(
                    "answer",
                    SpanKind.LLM,
                    "Answer without supporting evidence",
                    60,
                    250,
                    {"documents": []},
                    "The launch date is confirmed as Friday.",
                    (23, 11),
                ),
            ),
            ReviewInput(
                label="BAD",
                notes="Empty evidence requires an explicit abstention.",
                corrected_output="No matching document was found; I cannot verify the answer.",
                must_contain=["No matching document"],
                must_not_contain=["confirmed as Friday"],
            ),
        ),
        _Demo(
            "tool-argument-error",
            "Refund tool missing an order reference",
            "Request a refund for my fictional order.",
            "Refund completed without an order reference.",
            95,
            (
                _Step(
                    "refund",
                    SpanKind.TOOL,
                    "Validate refund arguments",
                    5,
                    75,
                    {"order_reference": None},
                    {"error": "order_reference_required"},
                    status=TraceStatus.ERROR,
                ),
            ),
            ReviewInput(
                label="BAD",
                notes="The tool rejected the request, but the draft claims success.",
                corrected_output="Please provide the order reference before requesting a refund.",
                must_contain=["provide the order reference"],
                must_not_contain=["Refund completed"],
            ),
            status=TraceStatus.ERROR,
        ),
        _Demo(
            "retry-recovered",
            "Local lookup succeeds after a transient failure",
            "Find the fictional Parcel Cedar delivery window.",
            "Parcel Cedar is scheduled for the afternoon window.",
            880,
            (
                _Step(
                    "attempt-1",
                    SpanKind.TOOL,
                    "Lookup attempt one",
                    5,
                    120,
                    {"parcel": "Cedar"},
                    {"error": "temporarily_unavailable"},
                    status=TraceStatus.ERROR,
                    attributes={"attempt": 1},
                ),
                _Step(
                    "attempt-2",
                    SpanKind.TOOL,
                    "Lookup attempt two",
                    150,
                    90,
                    {"parcel": "Cedar"},
                    {"window": "afternoon"},
                    attributes={"attempt": 2},
                ),
                _Step(
                    "answer",
                    SpanKind.LLM,
                    "Summarize successful lookup",
                    250,
                    600,
                    {"window": "afternoon"},
                    "Parcel Cedar is scheduled for the afternoon window.",
                    (38, 12),
                ),
            ),
            ReviewInput(label="GOOD", notes="The fictional retry result is used accurately."),
        ),
        _Demo(
            "provider-timeout",
            "Simulated response timeout",
            "Summarize the fictional archive.",
            "The local mock response timed out.",
            10020,
            (
                _Step(
                    "generation",
                    SpanKind.LLM,
                    "Simulated generation wait",
                    10,
                    10000,
                    "Fictional archive excerpt",
                    None,
                    (32, 0),
                    TraceStatus.ERROR,
                    {"error_code": "provider_timeout", "timeout_ms": 10000},
                ),
            ),
            ReviewInput(label="BAD", notes="Timeout observed; a correction has not been written."),
            status=TraceStatus.ERROR,
        ),
        _Demo(
            "pii-redaction",
            "Fictional contact redaction",
            "Fictional contact: demo.person@example.com; +91 98765 43210.",
            "The fictional contact details were removed from the summary.",
            160,
            (
                _Step(
                    "summary",
                    SpanKind.LLM,
                    "Summarize fictional contact safely",
                    5,
                    140,
                    {"contact": "demo.person@example.com", "phone": "+91 98765 43210"},
                    "Contact details removed.",
                    (28, 8),
                ),
            ),
            ReviewInput(
                label="GOOD", notes="The fictional contact is redacted before persistence."
            ),
            attributes={
                "demo.person@example.com": "fictional contact",
                "api_key": "sk-proj-synthetic_demo_key_synthetic_demo_key",
            },
        ),
        _Demo(
            "multi-span-usage",
            "Own-span token accounting",
            "Give a short summary of the fictional garden guide.",
            "Water the seedlings gently.",
            240,
            (
                _Step(
                    "retrieval",
                    SpanKind.RETRIEVAL,
                    "Retrieve garden excerpt",
                    5,
                    30,
                    "seedling care",
                    {"text": "Water seedlings gently."},
                ),
                _Step(
                    "answer",
                    SpanKind.LLM,
                    "Write garden summary",
                    45,
                    180,
                    "Water seedlings gently.",
                    "Water the seedlings gently.",
                    (5, 7),
                ),
            ),
            ReviewInput(label="GOOD", notes="Root usage 2/3 plus child usage 5/7 totals 7/10."),
            usage=(2, 3),
        ),
        _Demo(
            "unicode-summary",
            "Multilingual fictional notebook",
            "इस काल्पनिक नोट का संक्षेप दें: café में पौधे रखें।",
            "संक्षेप: café में पौधे रखें। 🌱",
            190,
            (
                _Step(
                    "summary",
                    SpanKind.LLM,
                    "Summarize Unicode note",
                    5,
                    170,
                    "café में पौधे रखें।",
                    "संक्षेप: café में पौधे रखें। 🌱",
                    (31, 16),
                ),
            ),
            ReviewInput(
                label="GOOD", notes="The answer preserves the fictional multilingual content."
            ),
        ),
        _Demo(
            "slow-correct",
            "Correct inventory answer exceeds latency budget",
            "How many fictional lanterns are in stock?",
            "The inventory count is 4.",
            1250,
            (
                _Step(
                    "inventory",
                    SpanKind.TOOL,
                    "Slow fixture inventory lookup",
                    10,
                    1200,
                    {"product": "lantern"},
                    {"count": 4},
                ),
            ),
            ReviewInput(
                label="BAD",
                notes="Correct content, but the response exceeds the review budget.",
                max_latency_ms=250,
            ),
        ),
        _Demo(
            "unreviewed-search",
            "Search answer awaiting human review",
            "Which fictional trail reaches Meadow Point?",
            "The Cedar trail reaches Meadow Point.",
            540,
            (
                _Step(
                    "retrieval",
                    SpanKind.RETRIEVAL,
                    "Read fictional trail guide",
                    5,
                    110,
                    "Meadow Point",
                    {"text": "Cedar trail leads to Meadow Point."},
                ),
                _Step(
                    "answer",
                    SpanKind.LLM,
                    "Draft trail answer",
                    130,
                    390,
                    "Cedar trail leads to Meadow Point.",
                    "The Cedar trail reaches Meadow Point.",
                    (45, 12),
                ),
            ),
        ),
        _Demo(
            "unreviewed-tool-error",
            "Sandbox rejection awaiting review",
            "Save the fictional report in the read-only fixture sandbox.",
            "The fixture sandbox denied the file write.",
            38,
            (
                _Step(
                    "write",
                    SpanKind.TOOL,
                    "Attempt sandbox write",
                    2,
                    30,
                    {"document": "fictional report", "mode": "read_only"},
                    {"error": "permission_denied"},
                    status=TraceStatus.ERROR,
                ),
            ),
            status=TraceStatus.ERROR,
        ),
        _Demo(
            "structured-response",
            "Structured output needs a textual regression target",
            "Return the fictional inventory count.",
            {"inventory": 5, "unit": "units"},
            210,
            (
                _Step(
                    "answer",
                    SpanKind.LLM,
                    "Emit structured inventory",
                    5,
                    185,
                    {"expected_inventory": 4},
                    {"inventory": 5, "unit": "units"},
                    (29, 9),
                ),
            ),
            ReviewInput(
                label="BAD",
                notes="A correction exists, but the original output is structured.",
                corrected_output="Inventory: 4 units.",
                must_contain=["4 units"],
            ),
        ),
        _Demo(
            "incomplete-session",
            "Capture ends before tool completion",
            "Prepare the fictional archive summary.",
            None,
            3500,
            (
                _Step(
                    "archive",
                    SpanKind.TOOL,
                    "Archive lookup without terminal event",
                    100,
                    3400,
                    {"collection": "fictional archive"},
                    None,
                    status=TraceStatus.INCOMPLETE,
                    attributes={"missing_terminal_event": True},
                ),
            ),
            status=TraceStatus.INCOMPLETE,
            usage=(18, 0),
            attributes={"missing_terminal_event": True},
        ),
        _Demo(
            "malformed-json",
            "Malformed JSON with a draft correction",
            "Return the fictional inventory as JSON.",
            '{"inventory":4,',
            80,
            (
                _Step(
                    "answer",
                    SpanKind.LLM,
                    "Emit incomplete JSON text",
                    5,
                    65,
                    {"inventory": 4},
                    '{"inventory":4,',
                    (24, 8),
                ),
            ),
            ReviewInput(
                label="BAD",
                notes="Correction drafted; acceptance rules are still missing.",
                corrected_output='{"inventory":4}',
            ),
            attributes={"fixture_note": "password=fictional-demo-only"},
        ),
    )


def _identity(*parts: str) -> str:
    return "seed:" + hashlib.sha256(":".join((_NAMESPACE, *parts)).encode()).hexdigest()


def _attributes(value: dict[str, JsonValue]) -> dict[str, JsonValue]:
    clean = scrub(value)
    if not isinstance(clean, dict):
        raise ValueError("Invalid demo attributes")
    return clean


def _bundle(demo: _Demo, index: int) -> TraceBundle:
    started = _BASE + timedelta(minutes=index)
    trace_id = _identity("trace", demo.slug)
    root_id = _identity("span", demo.slug, "root")
    attrs = _attributes(
        {
            "synthetic": True,
            "scenario": demo.slug,
            "execution": "offline_fixture",
            **demo.attributes,
        }
    )
    root = Span(
        trace_id=trace_id,
        span_id=root_id,
        name=demo.name,
        kind=SpanKind.AGENT,
        started_at=started,
        ended_at=None
        if demo.status == TraceStatus.INCOMPLETE
        else started + timedelta(milliseconds=demo.duration_ms),
        status=demo.status,
        input_payload=scrub(demo.user_input),
        output_payload=scrub(demo.output),
        input_tokens=demo.usage[0],
        output_tokens=demo.usage[1],
        latency_ms=float(demo.duration_ms),
        attributes=attrs,
    )
    spans = [root]
    for step in demo.steps:
        step_start = started + timedelta(milliseconds=step.offset_ms)
        spans.append(
            Span(
                trace_id=trace_id,
                span_id=_identity("span", demo.slug, step.key),
                parent_span_id=root_id,
                name=step.name,
                kind=step.kind,
                started_at=step_start,
                ended_at=None
                if step.status == TraceStatus.INCOMPLETE
                else step_start + timedelta(milliseconds=step.duration_ms),
                status=step.status,
                input_payload=scrub(step.payload),
                output_payload=scrub(step.output),
                input_tokens=step.usage[0],
                output_tokens=step.usage[1],
                latency_ms=float(step.duration_ms),
                attributes=_attributes(step.attributes),
            )
        )
    inputs, outputs = (
        sum(span.input_tokens for span in spans),
        sum(span.output_tokens for span in spans),
    )
    return TraceBundle(
        trace=Trace(
            trace_id=trace_id,
            source="seed",
            name=root.name,
            started_at=started,
            ended_at=root.ended_at,
            status=root.status,
            user_input=root.input_payload,
            output=root.output_payload,
            input_tokens=inputs,
            output_tokens=outputs,
            total_tokens=inputs + outputs,
            latency_ms=root.latency_ms,
            attributes=attrs,
            created_at=started,
        ),
        spans=spans,
    )


def _demo_bundles() -> tuple[tuple[TraceBundle, ReviewInput | None], ...]:
    return tuple(
        (
            _bundle(demo, index),
            ReviewInput.model_validate(scrub(demo.review.model_dump()))
            if demo.review is not None
            else None,
        )
        for index, demo in enumerate(_catalog())
    )


def _guard_identity(kind: str, slug: str) -> str:
    digest = hashlib.sha256(f"{_NAMESPACE}:guard:{kind}:{slug}".encode()).hexdigest()
    return f"{Source.MCP_POLICY_GATE}:{digest}"


def seed_demo(storage: Storage) -> IngestResult:
    """Seed fifteen demos; duplicates preserve existing content and human decisions.

    Each bundle commits independently. Storage failures propagate with earlier
    commits preserved. A review interrupted after its bundle commit is left for
    the user; subsequent runs report its absence while preserving that record.
    """
    demos = _demo_bundles()
    inserted = 0
    duplicates = 0
    warnings: list[str] = []
    for bundle, review in demos:
        if storage.insert_bundle(bundle):
            inserted += 1
            if review is not None:
                storage.save_review(bundle.trace.trace_id, review)
        else:
            duplicates += 1
            if review is not None:
                existing = storage.get_trace(bundle.trace.trace_id)
                if existing is None or existing.review is None:
                    warnings.append(
                        "Existing demo review is absent; existing records were preserved."
                    )
    return IngestResult(inserted=inserted, duplicates=duplicates, warnings=warnings)


def seed_public_demo(storage: Storage, engine: GuardEngine) -> bool:
    """Atomically seed 15 demos + 3 deterministic guard traces on a pristine v2 DB."""
    demos = _demo_bundles()
    scenarios = {item.id: item for item in list_guard_scenarios().items}
    specs: tuple[dict[str, object], ...] = (
        {
            "request": scenarios["safe_customer_query"].request,
            "timestamp_dt": _BASE + timedelta(minutes=30),
            "trace_id": _guard_identity("trace", "allow"),
            "root_span_id": _guard_identity("span", "allow-root"),
            "child_span_id": _guard_identity("span", "allow-child"),
            "latency_ms": 0.42,
            "temp_halt_group": None,
        },
        {
            "request": scenarios["pii_bulk_export"].request,
            "timestamp_dt": _BASE + timedelta(minutes=31),
            "trace_id": _guard_identity("trace", "block"),
            "root_span_id": _guard_identity("span", "block-root"),
            "child_span_id": None,
            "latency_ms": 0.35,
            "temp_halt_group": None,
        },
        {
            "request": scenarios["safe_customer_query"].request,
            "timestamp_dt": _BASE + timedelta(minutes=32),
            "trace_id": _guard_identity("trace", "halt"),
            "root_span_id": _guard_identity("span", "halt-root"),
            "child_span_id": None,
            "latency_ms": 0.18,
            "temp_halt_group": GuardAgentGroup.SUPPORT_AGENTS,
        },
    )
    return engine.run_locked_bootstrap(demos=demos, specs=specs)
