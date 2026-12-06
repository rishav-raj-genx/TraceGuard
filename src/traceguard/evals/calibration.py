"""Offline agreement metrics with human BAD and judge FAIL as the positive class."""

from __future__ import annotations

import hashlib
import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from traceguard.evals.judge import build_judge_payload
from traceguard.models import (
    CalibrationCohort,
    CalibrationPair,
    CalibrationReport,
    JudgeRun,
    JudgeVerdict,
    ReviewLabel,
    TraceDetail,
)


def _ratio(
    numerator: int | float, denominator: int | float, metric: str, warnings: list[str]
) -> float | None:
    if denominator == 0:
        warnings.append(f"{metric}_undefined_zero_denominator")
        return None
    value = numerator / denominator
    if not math.isfinite(value):
        raise ValueError("Nonfinite calibration metric")
    return value


def calibrate(pairs: Sequence[CalibrationPair]) -> CalibrationReport:
    """Count the supplied observations without smoothing or cohort selection."""
    counts = Counter(
        (pair.human_label, pair.judge_verdict)
        for pair in (CalibrationPair.model_validate(item) for item in pairs)
    )
    tp, fn = (
        counts[(ReviewLabel.BAD, JudgeVerdict.FAIL)],
        counts[(ReviewLabel.BAD, JudgeVerdict.PASS)],
    )
    tn, fp = (
        counts[(ReviewLabel.GOOD, JudgeVerdict.PASS)],
        counts[(ReviewLabel.GOOD, JudgeVerdict.FAIL)],
    )
    n = tp + fn + tn + fp
    warnings: list[str] = []
    if n == 0:
        warnings.append("no_samples")
    if n < 30:
        warnings.append("sample_size_below_30")
    if tp + fn < 10:
        warnings.append("human_bad_count_below_10")
    if tn + fp < 10:
        warnings.append("human_good_count_below_10")
    if n and (tp + fn == 0 or tn + fp == 0):
        warnings.append("single_human_class")
    if n and (tp + fp == 0 or tn + fn == 0):
        warnings.append("single_judge_prediction")

    recall = _ratio(tp, tp + fn, "recall", warnings)
    specificity = _ratio(tn, tn + fp, "specificity", warnings)
    precision = _ratio(tp, tp + fp, "precision", warnings)
    accuracy = _ratio(tp + tn, n, "accuracy", warnings)
    f1 = _ratio(2 * tp, 2 * tp + fp + fn, "f1", warnings)
    p_e = ((tp + fn) * (tp + fp) + (tn + fp) * (tn + fn)) / (n * n) if n else None
    kappa = (
        _ratio(accuracy - p_e, 1 - p_e, "kappa", warnings)
        if accuracy is not None and p_e is not None
        else _ratio(0, 0, "kappa", warnings)
    )
    return CalibrationReport(
        n=n,
        tp=tp,
        fn=fn,
        tn=tn,
        fp=fp,
        recall=recall,
        specificity=specificity,
        precision=precision,
        accuracy=accuracy,
        f1=f1,
        kappa=kappa,
        warnings=warnings,
        excluded_count=0,
        cohort=None,
    )


@dataclass
class _Snapshot:
    trace_hash: str
    label: ReviewLabel | None
    runs: dict[str, JudgeRun]


def select_calibration_pairs(
    details: Sequence[TraceDetail], cohort: CalibrationCohort
) -> tuple[list[CalibrationPair], int]:
    """Select one fresh successful run per unique trace, in trace-ID order.

    Exclusions count unique traces without a pair, not discarded historical runs.
    Repeated snapshots merge runs; conflicting evidence, labels or run identities
    are rejected rather than selecting an observation based on input order.
    """
    cohort = CalibrationCohort.model_validate(cohort)
    snapshots: dict[str, _Snapshot] = {}
    for detail in details:
        trace_id = detail.trace.trace_id
        label = (
            detail.review.label
            if detail.review is not None and detail.review.trace_id == trace_id
            else None
        )
        trace_hash = hashlib.sha256(build_judge_payload(detail).encode("utf-8")).hexdigest()
        snapshot = snapshots.get(trace_id)
        if snapshot is None:
            snapshot = _Snapshot(trace_hash, label, {})
            snapshots[trace_id] = snapshot
        elif snapshot.trace_hash != trace_hash or snapshot.label != label:
            raise ValueError("Conflicting calibration snapshots for a trace")
        for run in detail.judge_runs:
            previous = snapshot.runs.get(run.id)
            if previous is not None and previous != run:
                raise ValueError("Conflicting calibration judge run identity")
            snapshot.runs[run.id] = run

    pairs: list[CalibrationPair] = []
    for trace_id, snapshot in sorted(snapshots.items()):
        if snapshot.label is None:
            continue
        for run in sorted(
            snapshot.runs.values(), key=lambda run: (run.created_at, run.id), reverse=True
        ):
            if (
                run.trace_id == trace_id
                and run.status == "ok"
                and run.verdict is not None
                and run.trace_hash == snapshot.trace_hash
                and run.rubric_hash == cohort.rubric_hash
                and run.provider == cohort.provider
                and run.model == cohort.model
                and run.resolved_model == cohort.resolved_model
            ):
                pairs.append(
                    CalibrationPair(
                        trace_id=trace_id,
                        human_label=snapshot.label,
                        judge_verdict=run.verdict,
                    )
                )
                break
    return pairs, len(snapshots) - len(pairs)
