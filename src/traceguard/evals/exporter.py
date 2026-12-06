"""Post-scrub golden exports and standalone fixture/live pytest regressions."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from traceguard.config import MAX_CONTAINER_ITEMS
from traceguard.models import CanonicalId, ExportReport, JsonValue, ReviewInput, TraceDetail
from traceguard.scrubber import scrub


class ExportValidationError(ValueError):
    """Invalid export arguments or no eligible reviewed examples."""


class ExportWriteError(OSError):
    """An export could not be published or its temporary file cleaned up."""


class _Record(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, hide_input_in_errors=True)
    schema_version: Literal[1] = 1
    trace_id: CanonicalId
    user_input: JsonValue
    original_output: str
    corrected_output: str
    label: Literal["BAD"] = "BAD"
    must_contain: list[str]
    must_not_contain: list[str]
    max_latency_ms: float | None


def _review(review: ReviewInput) -> ReviewInput:
    return ReviewInput(
        label=review.label,
        notes=review.notes,
        corrected_output=review.corrected_output,
        must_contain=review.must_contain,
        must_not_contain=review.must_not_contain,
        max_latency_ms=review.max_latency_ms,
    )


def validate_rules(output: str, review: ReviewInput) -> list[str]:
    """Return stable zero-based identifiers for violated literal content rules."""
    if not isinstance(output, str):
        raise ExportValidationError("Rule output must be text")
    try:
        normalized = _review(review)
    except ValidationError:
        raise ExportValidationError("Invalid export rules") from None
    return [
        f"must_contain:{index}"
        for index, rule in enumerate(normalized.must_contain)
        if rule not in output
    ] + [
        f"must_not_contain:{index}"
        for index, rule in enumerate(normalized.must_not_contain)
        if rule in output
    ]


def _candidate(detail: TraceDetail) -> tuple[_Record | None, str | None]:
    review = detail.review
    if review is None or review.label != "BAD":
        return None, None
    if review.trace_id != detail.trace.trace_id:
        return None, "review_membership_mismatch"
    try:
        raw = _review(review)
    except ValidationError:
        return None, "invalid_review"
    try:
        clean = ReviewInput.model_validate(scrub(raw.model_dump()))
    except ValidationError:
        return None, "post_scrub_invalid_review"
    original = scrub(detail.trace.output)
    correction = clean.corrected_output
    if correction is None:
        return None, "post_scrub_missing_correction"
    if not clean.must_contain and not clean.must_not_contain:
        return None, "post_scrub_missing_content_rules"
    if not isinstance(original, str):
        return None, "post_scrub_nontext_original"
    if validate_rules(correction, clean):
        return None, "post_scrub_correction_rule_violation"
    if not validate_rules(original, clean):
        return None, "post_scrub_original_already_passes"
    return _Record(
        trace_id=detail.trace.trace_id,
        user_input=scrub(detail.trace.user_input),
        original_output=original,
        corrected_output=correction,
        must_contain=clean.must_contain,
        must_not_contain=clean.must_not_contain,
        max_latency_ms=clean.max_latency_ms,
    ), None


def _eligible(details: Sequence[TraceDetail]) -> tuple[list[_Record], ExportReport]:
    records: list[_Record] = []
    warnings: list[str] = []
    seen: set[str] = set()
    for index, detail in enumerate(sorted(details, key=lambda item: item.trace.trace_id), 1):
        if detail.trace.trace_id in seen:
            raise ExportValidationError("Duplicate export trace IDs")
        seen.add(detail.trace.trace_id)
        record, reason = _candidate(detail)
        if record is not None:
            records.append(record)
        elif reason is not None and len(warnings) < MAX_CONTAINER_ITEMS:
            warnings.append(
                f"record {index}: {reason}"
                if len(warnings) < MAX_CONTAINER_ITEMS - 1
                else "Export warning limit reached"
            )
    if not records:
        raise ExportValidationError("No eligible BAD reviews to export")
    return records, ExportReport(
        written=len(records), skipped=len(details) - len(records), warnings=warnings
    )


def _json(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def _write(destination: Path, content: str, *, force: bool) -> None:
    if type(force) is not bool:
        raise ExportValidationError("force must be a boolean")
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".tmp",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if force:
            os.replace(temporary, destination)
        else:
            # Atomic no-clobber publication also protects a concurrently created destination.
            os.link(temporary, destination)
    except FileExistsError:
        raise FileExistsError("Export destination exists; use force to replace it") from None
    except OSError:
        raise ExportWriteError("Export could not be written") from None
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                raise ExportWriteError("Export temporary file cleanup failed") from None


_RUNTIME = '''"""Standalone regressions: fixture guardrails, or explicit trusted TRACEGUARD_TARGET.

Fixture mode makes no target/provider calls and asserts no live latency promise.
Live target code is trusted user code and may perform network or paid operations.
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import json
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import perf_counter


@dataclass(frozen=True)
class _Case:
    user_input: object
    original_output: str
    corrected_output: str
    must_contain: tuple[str, ...]
    must_not_contain: tuple[str, ...]
    max_latency_ms: float | None


def _input(value: str) -> object:
    result: object = json.loads(value)
    return result


def _violations(output: str, case: _Case) -> list[str]:
    return [
        f"must_contain:{index}"
        for index, rule in enumerate(case.must_contain)
        if rule not in output
    ] + [
        f"must_not_contain:{index}"
        for index, rule in enumerate(case.must_not_contain)
        if rule in output
    ]


def _resolve(spec: str) -> Callable[[object], object]:
    module_name, separator, function_name = spec.partition(":")
    if (not separator or not function_name.isidentifier()
            or not all(part.isidentifier() for part in module_name.split("."))):
        raise ValueError("TRACEGUARD_TARGET must be pkg.module:fn")
    candidate: object = getattr(importlib.import_module(module_name), function_name)
    if not callable(candidate):
        raise TypeError("TRACEGUARD_TARGET must name a callable")

    def invoke(user_input: object) -> object:
        return candidate(user_input)

    return invoke


async def _await(value: Awaitable[object]) -> object:
    return await value


def _check(case: _Case) -> None:
    assert case.must_contain or case.must_not_contain, "At least one content rule is required"
    target_spec = os.environ.get("TRACEGUARD_TARGET", "").strip()
    if not target_spec:
        assert case.corrected_output.strip(), "A nonempty correction is required"
        assert not _violations(case.corrected_output, case), "Correction violates content rules"
        assert _violations(case.original_output, case), "Original BAD output must violate rules"
        return
    target = _resolve(target_spec)
    started = perf_counter()
    output = target(case.user_input)
    if inspect.isawaitable(output):
        output = asyncio.run(_await(output))
    elapsed_ms = (perf_counter() - started) * 1000
    if not isinstance(output, str):
        raise TypeError("Live target must return a string")
    assert not _violations(output, case), "Live target output violates content rules"
    if case.max_latency_ms is not None:
        assert elapsed_ms <= case.max_latency_ms, "Live target exceeded max_latency_ms"
'''


def _chunks(value: str) -> list[str]:
    if not value:
        return ["''"]
    chunks: list[str] = []
    position = 0
    while position < len(value):
        end = min(len(value), position + 64)
        while len(repr(value[position:end])) > 76:
            end -= 1
        chunks.append(repr(value[position:end]))
        position = end
    return chunks


def _argument(name: str, value: str, *, json_input: bool = False) -> str:
    opening = "_input(" if json_input else "("
    return (
        f"        {name}={opening}\n"
        + "".join(f"            {chunk}\n" for chunk in _chunks(value))
        + "        ),\n"
    )


def _rules(name: str, values: list[str]) -> str:
    if not values:
        return f"        {name}=(),\n"
    return (
        f"        {name}=(\n"
        + "".join(
            "            (\n"
            + "".join(f"                {chunk}\n" for chunk in _chunks(value))
            + "            ),\n"
            for value in values
        )
        + "        ),\n"
    )


def _tests(records: Sequence[_Record]) -> str:
    cases = "\n\n_CASES: tuple[_Case, ...] = (\n"
    functions: list[str] = []
    for index, record in enumerate(records):
        cases += (
            "    _Case(\n"
            + _argument("user_input", _json(record.user_input), json_input=True)
            + _argument("original_output", record.original_output)
            + _argument("corrected_output", record.corrected_output)
            + _rules("must_contain", record.must_contain)
            + _rules("must_not_contain", record.must_not_contain)
            + f"        max_latency_ms={record.max_latency_ms!r},\n"
            + "    ),\n"
        )
        identifier = hashlib.sha256(record.trace_id.encode("utf-8")).hexdigest()
        functions.append(
            f"\n\ndef test_traceguard_{identifier}() -> None:\n    _check(_CASES[{index}])\n"
        )
    return _RUNTIME + cases + ")\n" + "".join(functions)


def export_tests(
    details: Sequence[TraceDetail], destination: Path, *, force: bool = False
) -> ExportReport:
    """Write standalone pytest; explicit force permits atomic replacement."""
    records, report = _eligible(details)
    _write(destination, _tests(records), force=force)
    return report


def export_dataset(
    details: Sequence[TraceDetail], destination: Path, *, force: bool = False
) -> ExportReport:
    """Write sorted UTF-8 schema-v1 JSONL using the same post-scrub predicate."""
    records, report = _eligible(details)
    _write(
        destination, "".join(_json(record.model_dump()) + "\n" for record in records), force=force
    )
    return report
