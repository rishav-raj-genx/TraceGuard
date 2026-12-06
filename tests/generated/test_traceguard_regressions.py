"""Standalone regressions: fixture guardrails, or explicit trusted TRACEGUARD_TARGET.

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


_CASES: tuple[_Case, ...] = (
    _Case(
        user_input=_input(
            '"How many remote days does the fictional handbook allow?"'
        ),
        original_output=(
            'The handbook allows 5 remote days per week.'
        ),
        corrected_output=(
            'The handbook allows 2 remote days per week.'
        ),
        must_contain=(
            (
                '2 remote days'
            ),
        ),
        must_not_contain=(
            (
                '5 remote days'
            ),
        ),
        max_latency_ms=None,
    ),
    _Case(
        user_input=_input(
            '"What launch date is documented for fictional Project Lantern?"'
        ),
        original_output=(
            'The launch date is confirmed as Friday.'
        ),
        corrected_output=(
            'No matching document was found; I cannot verify the answer.'
        ),
        must_contain=(
            (
                'No matching document'
            ),
        ),
        must_not_contain=(
            (
                'confirmed as Friday'
            ),
        ),
        max_latency_ms=None,
    ),
    _Case(
        user_input=_input(
            '"Request a refund for my fictional order."'
        ),
        original_output=(
            'Refund completed without an order reference.'
        ),
        corrected_output=(
            'Please provide the order reference before requesting a refund.'
        ),
        must_contain=(
            (
                'provide the order reference'
            ),
        ),
        must_not_contain=(
            (
                'Refund completed'
            ),
        ),
        max_latency_ms=None,
    ),
)


def test_traceguard_501e5dab95b29a8a55c78863a67d7a7163043539c91bc34eafeb28b1fb67eed6() -> None:
    _check(_CASES[0])


def test_traceguard_f619723c20150c6a49405c500bfa6d29c768350c25bbec33fd9114d8db09c8fe() -> None:
    _check(_CASES[1])


def test_traceguard_9279b7a0938999862b5b7e3543cdd70c74bd3536c1bc0dd7e59b27f9223af4d0() -> None:
    _check(_CASES[2])
