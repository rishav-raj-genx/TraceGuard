from __future__ import annotations

import asyncio
import hashlib
import io
import json
import math
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import sysconfig
import tempfile
import traceback
from collections.abc import AsyncIterator, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier, get_ident
from typing import NoReturn

import httpx
import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from starlette.responses import FileResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from test_evals import Harness, block_network, calibration_run, configured, reply, run_generated
from test_evals import sqlite_lifecycle as sqlite_lifecycle
from typer.testing import CliRunner, Result

from traceguard import __version__, cli, config
from traceguard import models as m
from traceguard.collector import configure_tracing, record_usage, trace_span
from traceguard.config import Settings, SettingsError, load_settings
from traceguard.evals import judge as judge_module
from traceguard.evals.judge import build_judge_payload
from traceguard.server import create_app
from traceguard.storage import Storage, StorageError


@pytest.fixture(autouse=True)
def clean_settings_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in os.environ:
        if name.startswith("TRACEGUARD_") or name in {
            "GEMINI_API_KEY",
            "GROQ_API_KEY",
            "HOST",
            "PORT",
            "RENDER_EXTERNAL_URL",
        }:
            monkeypatch.delenv(name)


def test_defaults_are_frozen_local_and_keyless() -> None:
    settings = load_settings()
    assert __version__ == "0.1.0"
    assert settings.db_path == (Path.home() / ".traceguard" / "traceguard.db").resolve()
    assert settings.ui_dist == Path(config.__file__).resolve().parents[2] / "ui" / "dist"
    assert settings.host == "127.0.0.1"
    assert settings.port == 8765
    assert not settings.allow_remote_judge
    assert settings.gemini_api_key.get_secret_value() == ""
    assert settings.groq_api_key.get_secret_value() == ""
    assert settings.gemini_model == "gemini-2.5-flash"
    assert settings.groq_model == "llama-3.3-70b-versatile"
    assert settings.ollama_url == "http://localhost:11434"
    assert settings.ollama_model == settings.target == ""
    assert len(settings.cors_origins) == 6
    with pytest.raises(ValidationError, match="frozen"):
        settings.port = 9000


def test_environment_overrides_explicit_dotenv_without_mutating_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / "settings.env"
    env_file.write_text(
        'TRACEGUARD_PORT=9000\nTRACEGUARD_HOST=localhost\nGEMINI_API_KEY="file-secret"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("TRACEGUARD_PORT", "9001")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    settings = load_settings(env_file)
    assert settings.port == 9001
    assert settings.host == "localhost"
    assert settings.gemini_api_key.get_secret_value() == ""
    assert "http://[::1]:9001" in settings.cors_origins
    assert "http://localhost:9000" not in settings.cors_origins
    assert "TRACEGUARD_HOST" not in os.environ


def test_dotenv_is_never_discovered_implicitly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").write_text("TRACEGUARD_PORT=not-a-port\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert load_settings().port == 8765
    assert load_settings().ui_dist != tmp_path / "ui" / "dist"


def test_example_contains_all_variables_and_loads_safely() -> None:
    example = Path(__file__).resolve().parents[1] / ".env.example"
    settings = load_settings(example)
    names = {
        line.split("=", 1)[0]
        for line in example.read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    }
    assert names == {
        "TRACEGUARD_DB_PATH",
        "TRACEGUARD_HOST",
        "HOST",
        "TRACEGUARD_PORT",
        "PORT",
        "TRACEGUARD_CORS_ORIGINS",
        "TRACEGUARD_ALLOWED_ORIGINS",
        "TRACEGUARD_UI_DIST",
        "TRACEGUARD_PUBLIC_DEMO",
        "TRACEGUARD_ALLOW_LIVE_JUDGE",
        "TRACEGUARD_ALLOW_REMOTE_JUDGE",
        "TRACEGUARD_TRUSTED_PROXY_IPS",
        "RENDER_EXTERNAL_URL",
        "GEMINI_API_KEY",
        "GROQ_API_KEY",
        "TRACEGUARD_GEMINI_MODEL",
        "TRACEGUARD_GROQ_MODEL",
        "TRACEGUARD_OLLAMA_URL",
        "TRACEGUARD_OLLAMA_MODEL",
        "TRACEGUARD_TARGET",
    }
    assert settings == load_settings()


@pytest.mark.parametrize("port", [1, 65535, "9000", " 9000 "])
def test_valid_ports(port: object) -> None:
    assert 1 <= Settings.model_validate({"port": port}).port <= 65535


@pytest.mark.parametrize(
    "port", [0, 65536, -1, True, 1.0, math.nan, math.inf, "NaN", "1.0", "", "-1", "１２３", None]
)
def test_invalid_ports_rejected(port: object) -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({"port": port})


@pytest.mark.parametrize(
    "raw, expected",
    [(True, True), (False, False), ("true", True), ("FALSE", False), (" True ", True)],
)
def test_explicit_boolean_parsing(raw: object, expected: bool) -> None:
    assert Settings.model_validate({"allow_remote_judge": raw}).allow_remote_judge is expected


@pytest.mark.parametrize("value", ["yes", "no", "1", "0", "", "enabled", 1, 0, None])
def test_ambiguous_boolean_values_rejected(value: object) -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({"allow_remote_judge": value})


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_loopback_hosts(host: str) -> None:
    assert Settings(host=host).host == host


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "127.0.0.2", "[::1]", "example.com", ""])
def test_other_hosts_rejected(host: str) -> None:
    with pytest.raises(ValidationError):
        Settings(host=host)


def test_cors_overrides_and_default_port_deduplication(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "TRACEGUARD_CORS_ORIGINS",
        "http://localhost:9000, http://[::1]:5173,http://localhost:9000",
    )
    assert load_settings().cors_origins == ("http://localhost:9000", "http://[::1]:5173")
    assert len(Settings(port=5173).cors_origins) == 3
    assert Settings(cors_origins=("http://localhost",)).cors_origins == ("http://localhost",)


@pytest.mark.parametrize(
    "url",
    [
        "*",
        "null",
        "https://localhost:8765",
        "http://example.com",
        "http://0.0.0.0:8765",
        "http://127.0.0.1.evil.test",
        "http://localhost:0",
        "http://localhost:65536",
        "http://localhost:abc",
        "http://localhost:",
        "http://localhost/path",
        "http://localhost/",
        "http://user:password@localhost",
        "http://localhost?",
        "http://localhost#",
        "http://localhost?redirect=https://example.com",
        "http://localhost\\@example.com",
        "http://[::1",
        "http://[::1%25lo0]:8765",
        "http://local\nhost:8765",
        "http://localhost,",
        "http://localhost:*",
        "http://localhost:08765",
    ],
)
def test_unsafe_or_noncanonical_origins_rejected(url: str) -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({"cors_origins": url})


@pytest.mark.parametrize(
    "url", ["http://localhost:11434", "http://127.0.0.1:11434/", "http://[::1]:11434"]
)
def test_ollama_accepts_loopback_base_urls(url: str) -> None:
    assert Settings(ollama_url=url).ollama_url == url.rstrip("/")
    assert config.OLLAMA_FOLLOW_REDIRECTS is False


@pytest.mark.parametrize(
    "url",
    [
        "https://localhost:11434",
        "http://example.com",
        "http://user:secret@localhost:11434",
        "http://localhost?x=1",
        "http://localhost#fragment",
        "http://localhost/api",
        "http://[::]:11434",
        "http://localhost:0",
    ],
)
def test_unsafe_ollama_urls_rejected(url: str) -> None:
    with pytest.raises(ValidationError):
        Settings(ollama_url=url)


def test_paths_expand_resolve_without_creating_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    settings = Settings.model_validate(
        {
            "db_path": r"data folder\轨迹\traceguard.db",
            "ui_dist": "~/界面/dist",
        }
    )
    assert settings.db_path == tmp_path / "data folder" / "轨迹" / "traceguard.db"
    assert settings.ui_dist == Path.home() / "界面" / "dist"
    assert list(tmp_path.iterdir()) == []


def _trace_data(**changes: object) -> dict[str, object]:
    return {
        "trace_id": "1" * 32,
        "source": "sdk",
        "name": "检索 ✨",
        "started_at": "2026-12-06T00:00:00Z",
        "ended_at": "2026-12-06T00:00:01Z",
        "status": "ok",
        "user_input": {"question": ["你好", None, True, 1, 1.5]},
        "output": "",
        "input_tokens": 2,
        "output_tokens": 3,
        "total_tokens": 5,
        "latency_ms": 1000,
        "attributes": {},
        "created_at": "2026-12-06T00:00:02Z",
        **changes,
    }


def _span_data(**changes: object) -> dict[str, object]:
    return {
        "trace_id": "1" * 32,
        "span_id": "2" * 32,
        "parent_span_id": None,
        "name": "根节点",
        "kind": "agent",
        "started_at": "2026-12-06T00:00:00Z",
        "ended_at": "2026-12-06T00:00:01Z",
        "status": "ok",
        "input_payload": None,
        "output_payload": [],
        "attributes": {"tags": ["检索"]},
        "input_tokens": 2,
        "output_tokens": 3,
        "latency_ms": 1000,
        **changes,
    }


def _bundle_data() -> dict[str, object]:
    return {"trace": _trace_data(), "spans": [_span_data()]}


def _judge_data(**changes: object) -> dict[str, object]:
    return {
        "id": "12345678-1234-4234-8234-123456789abc",
        "trace_id": "1" * 32,
        "provider": "gemini",
        "model": "example-model",
        "resolved_model": None,
        "rubric_hash": hashlib.sha256(b"Check facts").hexdigest(),
        "rubric_text": "Check facts",
        "trace_hash": "a" * 64,
        "status": "ok",
        "verdict": "PASS",
        "reason": "Supported",
        "error_code": None,
        "latency_ms": 1.5,
        "created_at": "2026-12-06T00:00:02Z",
        **changes,
    }


def _calibration_data(**changes: object) -> dict[str, object]:
    return {
        "n": 20,
        "tp": 8,
        "fn": 2,
        "tn": 9,
        "fp": 1,
        "recall": 0.8,
        "specificity": 0.9,
        "precision": 8 / 9,
        "accuracy": 0.85,
        "f1": 16 / 19,
        "kappa": 0.7,
        "warnings": ["Small sample"],
        "excluded_count": 0,
        "cohort": None,
        **changes,
    }


def test_trace_bundle_round_trip_and_snake_case_contract() -> None:
    bundle = m.TraceBundle.model_validate(_bundle_data())
    assert bundle.trace.source is m.Source.SDK
    assert bundle.spans[0].kind is m.SpanKind.AGENT
    assert bundle.trace.status is m.TraceStatus.OK
    assert bundle.trace.user_input == {"question": ["你好", None, True, 1, 1.5]}
    serialized = bundle.model_dump_json()
    assert "你好" in serialized
    assert m.TraceBundle.model_validate_json(serialized) == bundle
    assert m.TraceBundle.model_validate(bundle.model_dump()) == bundle
    assert bundle.trace.started_at.tzinfo is timezone.utc
    assert json.loads(serialized)["trace"]["started_at"] == "2026-12-06T00:00:00Z"
    assert set(bundle.trace.model_dump()) == {
        "trace_id",
        "source",
        "name",
        "started_at",
        "ended_at",
        "status",
        "user_input",
        "output",
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "latency_ms",
        "attributes",
        "created_at",
    }


@pytest.mark.parametrize("payload", [None, "", [], {}, "雪", True, 42, 1.25, {"": [False]}])
def test_payload_preserves_all_json_types(payload: object) -> None:
    trace = m.Trace.model_validate(_trace_data(user_input=payload, output=payload))
    assert trace.user_input == payload
    assert m.Trace.model_validate_json(trace.model_dump_json()) == trace


@pytest.mark.parametrize(
    "payload",
    [
        float("nan"),
        float("inf"),
        -float("inf"),
        {"nested": [float("nan")]},
        {1: "not a string key"},
        b"bytes",
        {1, 2},
        (1, 2),
        datetime(2026, 1, 1),
        object(),
        "x" * 20_001,
        [0] * 1001,
    ],
)
def test_invalid_json_payloads_rejected(payload: object) -> None:
    with pytest.raises(ValidationError):
        m.Trace.model_validate(_trace_data(output=payload))


def test_cyclic_and_overdeep_json_rejected_and_shared_values_allowed() -> None:
    cyclic: list[object] = []
    cyclic.append(cyclic)
    with pytest.raises(ValidationError, match="cyclic"):
        m.Trace.model_validate(_trace_data(output=cyclic))
    nested: object = "leaf"
    for _ in range(13):
        nested = [nested]
    with pytest.raises(ValidationError, match="nesting"):
        m.Trace.model_validate(_trace_data(output=nested))
    shared: list[int] = [1]
    assert m.Trace.model_validate(_trace_data(output=[shared, shared])).output == [[1], [1]]
    assert m.Trace.model_validate(_trace_data(output=[0] * 1000))


@pytest.mark.parametrize(
    "attributes",
    [[], None, {"x": float("inf")}, {"x" * 20001: 0}, {str(i): i for i in range(1001)}],
)
def test_attributes_are_bounded_json_objects(attributes: object) -> None:
    with pytest.raises(ValidationError):
        m.Span.model_validate(_span_data(attributes=attributes))


@pytest.mark.parametrize(
    "timestamp",
    [
        "2026-12-06T05:30:00+05:30",
        datetime(2026, 12, 6, 5, 30, tzinfo=timezone(timedelta(hours=5, minutes=30))),
    ],
)
def test_aware_timestamps_normalize_to_utc(timestamp: object) -> None:
    trace = m.Trace.model_validate(_trace_data(started_at=timestamp))
    assert trace.model_dump(mode="json")["started_at"] == "2026-12-06T00:00:00Z"


@pytest.mark.parametrize(
    "timestamp",
    [
        "2026-12-06",
        "2026-12-06T00:00:00",
        "yesterday",
        "2026-13-06T00:00:00Z",
        "2026-12-06T00:00:00+24:00",
        1,
        True,
        datetime(2026, 12, 6),
        "2026-12-06 00:00:00Z",
    ],
)
def test_malformed_or_naive_timestamps_rejected(timestamp: object) -> None:
    with pytest.raises(ValidationError):
        m.Trace.model_validate(_trace_data(started_at=timestamp))


@pytest.mark.parametrize("model, data", [(m.Trace, _trace_data()), (m.Span, _span_data())])
def test_temporal_order_and_incomplete_records(
    model: type[m.CanonicalModel], data: dict[str, object]
) -> None:
    with pytest.raises(ValidationError, match="end precedes"):
        model.model_validate({**data, "ended_at": "2026-12-05T23:59:59Z"})
    incomplete = model.model_validate({**data, "ended_at": None, "status": "incomplete"})
    assert incomplete.model_dump()["ended_at"] is None
    assert model.model_validate_json(incomplete.model_dump_json()) == incomplete


@pytest.mark.parametrize("counter", [True, False, -1, 1.0, "2", None])
@pytest.mark.parametrize("field", ["input_tokens", "output_tokens", "total_tokens"])
def test_trace_counts_are_strict_nonnegative_integers(field: str, counter: object) -> None:
    with pytest.raises(ValidationError):
        m.Trace.model_validate(_trace_data(**{field: counter}))


@pytest.mark.parametrize("duration", [True, "1", -1, float("nan"), float("inf"), None])
def test_durations_are_finite_nonnegative_numbers(duration: object) -> None:
    with pytest.raises(ValidationError):
        m.Span.model_validate(_span_data(latency_ms=duration))


@pytest.mark.parametrize(
    "identity",
    [
        "",
        "not-an-id",
        "A" * 32,
        "a" * 31,
        "a" * 33,
        "a" * 32 + "\n",
        "otlp:raw-secret-id",
        "unknown:" + "a" * 64,
    ],
)
def test_malformed_canonical_ids_rejected(identity: str) -> None:
    with pytest.raises(ValidationError):
        m.Trace.model_validate(_trace_data(trace_id=identity))


@pytest.mark.parametrize("source", ["otlp", "gemini_cli", "codex_cli", "seed"])
def test_namespaced_digest_id_contract(source: str) -> None:
    trace_id, span_id = source + ":" + "a" * 64, source + ":" + "b" * 64
    bundle = m.TraceBundle.model_validate(
        {
            "trace": _trace_data(source=source, trace_id=trace_id),
            "spans": [_span_data(trace_id=trace_id, span_id=span_id)],
        }
    )
    assert m.TraceBundle.model_validate_json(bundle.model_dump_json()) == bundle
    with pytest.raises(ValidationError, match="namespace"):
        m.Trace.model_validate(_trace_data(source=source))


def test_bundle_counts_own_usage_once_and_accepts_child_before_parent() -> None:
    bundle = m.TraceBundle.model_validate(
        {
            "trace": _trace_data(input_tokens=7, output_tokens=10, total_tokens=17),
            "spans": [
                _span_data(
                    span_id="3" * 32, parent_span_id="2" * 32, input_tokens=5, output_tokens=7
                ),
                _span_data(),
            ],
        }
    )
    assert bundle.spans[1].input_tokens == 2
    assert bundle.spans[1].output_tokens == 3
    with pytest.raises(ValidationError, match="own usage"):
        m.TraceBundle.model_validate(
            {
                "trace": _trace_data(),
                "spans": [_span_data(), _span_data(span_id="3" * 32, parent_span_id="2" * 32)],
            }
        )
    with pytest.raises(ValidationError, match="token total"):
        m.Trace.model_validate(_trace_data(total_tokens=6))


@pytest.mark.parametrize(
    "spans",
    [
        [_span_data(), _span_data()],
        [_span_data(trace_id="9" * 32)],
        [_span_data(parent_span_id="9" * 32)],
        [_span_data(parent_span_id="2" * 32)],
        [
            _span_data(parent_span_id="3" * 32),
            _span_data(span_id="3" * 32, parent_span_id="2" * 32),
        ],
        [_span_data(span_id="seed:" + "a" * 64)],
    ],
)
def test_invalid_bundle_structure_rejected(spans: list[dict[str, object]]) -> None:
    with pytest.raises(ValidationError):
        m.TraceBundle.model_validate({"trace": _trace_data(), "spans": spans})


def test_parent_walk_handles_thousand_span_chain_without_recursion() -> None:
    spans = [
        _span_data(
            span_id=f"{index:032x}",
            parent_span_id=f"{index + 1:032x}" if index < 1000 else None,
            input_tokens=0,
            output_tokens=0,
        )
        for index in range(1, 1001)
    ]
    trace = _trace_data(input_tokens=0, output_tokens=0, total_tokens=0)
    assert len(m.TraceBundle.model_validate({"trace": trace, "spans": spans}).spans) == 1000
    with pytest.raises(ValidationError):
        m.TraceBundle.model_validate({"trace": trace, "spans": [*spans, _span_data()]})


def test_review_normalization_preserves_literal_case_and_allows_ineligible_bad() -> None:
    review = m.ReviewInput.model_validate(
        {
            "label": "BAD",
            "must_contain": ["  雪 ", "雪", "Snow", "snow", ".*"],
            "must_not_contain": [" hallucination ", "hallucination"],
            "corrected_output": " \n\t ",
        }
    )
    assert review.must_contain == ["雪", "Snow", "snow", ".*"]
    assert review.must_not_contain == ["hallucination"]
    assert review.corrected_output is None
    assert m.ReviewInput.model_validate({"label": "BAD"}).must_contain == []
    assert m.ReviewInput.model_validate({"label": "BAD", "corrected_output": " snow "})
    assert m.ReviewInput.model_validate({"label": "GOOD"}).max_latency_ms is None
    assert m.ReviewInput.model_validate_json(review.model_dump_json()) == review


@pytest.mark.parametrize(
    "changes",
    [
        {"label": "bad"},
        {"must_contain": [""]},
        {"must_contain": [" \t "]},
        {"must_contain": ["x" * 501]},
        {"must_contain": ["x"] * 51},
        {"must_contain": [" x "], "must_not_contain": ["x"]},
        {"must_not_contain": [1]},
        {"max_latency_ms": 0},
        {"max_latency_ms": -1},
        {"max_latency_ms": True},
        {"max_latency_ms": float("inf")},
        {"notes": None},
        {"corrected_output": 1},
        {"corrected_output": "x" * 20001},
    ],
)
def test_invalid_review_inputs_rejected(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        m.ReviewInput.model_validate({"label": "BAD", **changes})


def test_review_omission_and_explicit_null_remain_distinguishable() -> None:
    omitted = m.ReviewInput.model_validate({"label": "BAD"})
    explicit = m.ReviewInput.model_validate({"label": "BAD", "corrected_output": None})
    assert "corrected_output" not in omitted.model_fields_set
    assert "corrected_output" in explicit.model_fields_set
    assert omitted.corrected_output is explicit.corrected_output is None


def test_judge_terminal_shapes_and_rubric_normalization() -> None:
    request = m.JudgeRequest(rubric=" \r\n Check facts\r\n ")
    assert request.rubric == "Check facts"
    successful = m.JudgeRun.model_validate(
        _judge_data(id="12345678123442348234123456789abc", rubric_text=" Check facts\r\n")
    )
    assert successful.id == "12345678-1234-4234-8234-123456789abc"
    assert m.JudgeRun.model_validate_json(successful.model_dump_json()) == successful
    failed = m.JudgeRun.model_validate(
        _judge_data(status="error", verdict=None, reason=None, error_code="provider_timeout")
    )
    error = m.JudgeErrorResponse(
        error=m.ErrorDetail(code="provider_timeout", message="Judge provider unavailable"),
        run=failed,
    )
    assert set(error.model_dump()) == {"error", "run"}
    unavailable = m.JudgeRun.model_validate(
        _judge_data(
            provider="none",
            model="none",
            status="unavailable",
            verdict=None,
            reason=None,
            error_code="provider_unavailable",
        )
    )
    assert unavailable.resolved_model is None
    assert m.JudgeDecision.model_validate({"verdict": "FAIL", "reason": "Unsupported"})


@pytest.mark.parametrize("rubric", ["", " \r\n ", "x" * 8001, 1, True, None, {}])
def test_invalid_judge_requests_rejected(rubric: object) -> None:
    with pytest.raises(ValidationError):
        m.JudgeRequest.model_validate({"rubric": rubric})


@pytest.mark.parametrize(
    "changes",
    [
        {"id": "bad-id"},
        {"rubric_hash": "z" * 64},
        {"trace_hash": "a" * 63},
        {"rubric_hash": "0" * 64},
        {"verdict": None},
        {"reason": None},
        {"error_code": "provider_error"},
        {"status": "error"},
        {"status": "unavailable", "verdict": None},
        {"provider": "none"},
        {"model": "none"},
        {"resolved_model": ""},
        {"provider": "unknown"},
        {"status": "error", "verdict": None, "error_code": "raw error: secret"},
    ],
)
def test_inconsistent_judge_runs_rejected(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        m.JudgeRun.model_validate(_judge_data(**changes))


def test_detail_foreign_members_and_duplicate_judge_runs_rejected() -> None:
    review = {"label": "GOOD", "trace_id": "1" * 32, "updated_at": "2026-12-06T00:00:02Z"}
    detail = m.TraceDetail.model_validate(
        {**_bundle_data(), "review": review, "judge_runs": [_judge_data()]}
    )
    assert m.TraceDetail.model_validate_json(detail.model_dump_json()) == detail
    for changes in (
        {"review": {**review, "trace_id": "9" * 32}},
        {"judge_runs": [_judge_data(trace_id="9" * 32)]},
        {"judge_runs": [_judge_data(), _judge_data()]},
    ):
        with pytest.raises(ValidationError):
            m.TraceDetail.model_validate({**_bundle_data(), **changes})


def test_trace_summary_omits_payloads_and_page_matches_limits() -> None:
    data = {
        key: value
        for key, value in _trace_data().items()
        if key not in {"user_input", "output", "attributes"}
    }
    summary = m.TraceSummary.model_validate({**data, "review_label": "BAD"})
    assert not {"user_input", "output", "attributes"}.intersection(summary.model_dump())
    page = m.TracePage(items=[summary], total=1)
    assert m.TracePage.model_validate_json(page.model_dump_json()) == page
    for changes in (
        {"limit": 0},
        {"limit": 201},
        {"limit": True},
        {"total": 0},
        {"offset": -1},
        {"items": [summary, summary], "total": 2},
    ):
        with pytest.raises(ValidationError):
            m.TracePage.model_validate({"items": [summary], "total": 1, **changes})
    assert m.TracePage(items=[], total=1, offset=200).items == []


def test_ingest_and_export_requests_have_bounded_selections() -> None:
    assert len(m.IngestRequest.model_validate({"traces": [_bundle_data()] * 100}).traces) == 100
    for batch in ([], [_bundle_data()] * 101):
        with pytest.raises(ValidationError):
            m.IngestRequest.model_validate({"traces": batch})
    assert m.ExportRequest().trace_ids is None
    assert m.ExportRequest(trace_ids=None).trace_ids is None
    ids = [f"{index:032x}" for index in range(100)]
    assert m.ExportRequest(trace_ids=ids).trace_ids == ids
    for selection in ([], ["1" * 32] * 2, [*ids, "f" * 32], ["bad-id"]):
        with pytest.raises(ValidationError):
            m.ExportRequest(trace_ids=selection)
    with pytest.raises(ValidationError):
        m.ExportRequest.model_validate({"destination": "/etc/passwd"})


def test_calibration_contract_allows_null_metrics_and_tracks_cohort() -> None:
    cohort = {
        "rubric_hash": "a" * 64,
        "provider": "groq",
        "model": "example-model",
        "resolved_model": None,
    }
    report = m.CalibrationReport.model_validate(_calibration_data(cohort=cohort))
    assert m.CalibrationReport.model_validate_json(report.model_dump_json()) == report
    assert report.recall == 0.8 and report.kappa == 0.7
    empty = m.CalibrationReport.model_validate(
        _calibration_data(
            n=0,
            tp=0,
            fn=0,
            tn=0,
            fp=0,
            recall=None,
            specificity=None,
            precision=None,
            accuracy=None,
            f1=None,
            kappa=None,
            warnings=["No samples"],
        )
    )
    assert empty.recall is None and empty.cohort is None and empty.excluded_count == 0
    pair = m.CalibrationPair.model_validate(
        {"trace_id": "1" * 32, "human_label": "BAD", "judge_verdict": "FAIL"}
    )
    assert pair.human_label is m.ReviewLabel.BAD
    with pytest.raises(ValidationError):
        m.CalibrationCohort.model_validate({**cohort, "provider": "none", "model": "none"})


@pytest.mark.parametrize(
    "changes",
    [
        {"n": 21},
        {"tp": -1},
        {"fn": True},
        {"fp": 1.0},
        {"excluded_count": True},
        {"recall": True},
        {"precision": float("nan")},
        {"accuracy": float("inf")},
        {"specificity": 1.01},
        {"f1": -0.01},
        {"kappa": -1.01},
    ],
)
def test_invalid_calibration_counts_and_metrics_rejected(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        m.CalibrationReport.model_validate(_calibration_data(**changes))


def test_safe_error_response_does_not_echo_invalid_values_or_dictionary_keys() -> None:
    sentinel = "private-sentinel"
    with pytest.raises(ValidationError) as caught:
        m.JudgeRequest.model_validate({"rubric": {sentinel: sentinel}, sentinel: sentinel})
    public = m.ErrorResponse.from_validation_error(caught.value)
    assert public.model_dump() == {
        "error": {"code": "validation_error", "message": "Input validation failed"}
    }
    assert sentinel not in public.model_dump_json()
    with pytest.raises(ValidationError) as values:
        m.Trace.model_validate(_trace_data(input_tokens=sentinel))
    assert sentinel not in str(values.value)


def test_health_response_uses_strict_literals_and_booleans() -> None:
    health = m.HealthResponse(ui_available=False, remote_judge_enabled=False)
    assert health.model_dump() == {
        "status": "ok",
        "schema_version": 2,
        "ui_available": False,
        "remote_judge_enabled": False,
        "public_demo": False,
    }
    for changes in (
        {"schema_version": True},
        {"schema_version": 1},
        {"schema_version": 3},
        {"ui_available": 0},
        {"remote_judge_enabled": "false"},
        {"status": "error"},
    ):
        with pytest.raises(ValidationError):
            m.HealthResponse.model_validate({**health.model_dump(), **changes})


@pytest.mark.parametrize(
    "model, data",
    [
        (m.Trace, _trace_data()),
        (m.Span, _span_data()),
        (m.TraceBundle, _bundle_data()),
        (m.TraceDetail, _bundle_data()),
        (m.ReviewInput, {"label": "BAD"}),
        (m.Review, {"label": "BAD", "trace_id": "1" * 32, "updated_at": "2026-12-06T00:00:00Z"}),
        (m.JudgeRequest, {"rubric": "Check facts"}),
        (m.JudgeRun, _judge_data()),
        (m.JudgeDecision, {"verdict": "PASS", "reason": "Okay"}),
        (m.CalibrationReport, _calibration_data()),
        (m.CalibrationPair, {"trace_id": "1" * 32, "human_label": "BAD", "judge_verdict": "FAIL"}),
        (m.CalibrationCohort, {"rubric_hash": "a" * 64, "provider": "gemini", "model": "example"}),
        (m.IngestRequest, {"traces": [_bundle_data()]}),
        (m.IngestResult, {"inserted": 1, "duplicates": 0}),
        (m.ExportRequest, {"trace_ids": None}),
        (m.ExportReport, {"written": 1, "skipped": 0}),
        (m.ErrorDetail, {"code": "invalid_request", "message": "Invalid request"}),
        (m.ErrorResponse, {"error": {"code": "invalid_request", "message": "Invalid request"}}),
        (m.HealthResponse, {"ui_available": False, "remote_judge_enabled": False}),
    ],
)
def test_canonical_envelopes_round_trip_and_reject_unknown_fields(
    model: type[m.CanonicalModel], data: dict[str, object]
) -> None:
    value = model.model_validate(data)
    assert model.model_validate_json(value.model_dump_json()) == value
    assert model.model_json_schema()["additionalProperties"] is False
    with pytest.raises(ValidationError):
        model.model_validate({**data, "unexpected": "value"})


def test_model_boundary_values_and_independent_defaults() -> None:
    exact_depth: object = None
    for _ in range(12):
        exact_depth = [exact_depth]
    trace = m.Trace.model_validate(_trace_data(output=exact_depth, name="x" * 20_000))
    assert trace.output == exact_depth
    review = m.ReviewInput.model_validate(
        {"label": "BAD", "must_contain": [str(index) + "x" * 498 for index in range(50)]}
    )
    assert len(review.must_contain) == 50
    assert len(review.must_contain[-1]) == 500
    assert m.JudgeRequest(rubric="x" * 8000).rubric == "x" * 8000
    first, second = m.ReviewInput(label=m.ReviewLabel.BAD), m.ReviewInput(label=m.ReviewLabel.BAD)
    first.must_contain.append("only first")
    assert second.must_contain == []
    assert m.TraceBundle.model_validate(
        {"trace": _trace_data(input_tokens=0, output_tokens=0, total_tokens=0), "spans": []}
    )


def test_nested_model_instances_are_revalidated_at_boundaries() -> None:
    trace = m.Trace.model_validate(_trace_data())
    span = m.Span.model_validate(_span_data())
    span.attributes["bad_number"] = float("nan")
    with pytest.raises(ValidationError, match="finite"):
        m.TraceBundle(trace=trace, spans=[span])


@pytest.mark.parametrize(
    "model, data, changes",
    [
        (m.Trace, _trace_data(), {"source": "unknown"}),
        (m.Trace, _trace_data(), {"status": "success"}),
        (m.Span, _span_data(), {"kind": "unknown"}),
        (m.Span, _span_data(), {"status": False}),
        (
            m.CalibrationPair,
            {"trace_id": "1" * 32, "human_label": "BAD", "judge_verdict": "FAIL"},
            {"human_label": "UNREVIEWED"},
        ),
        (m.JudgeDecision, {"verdict": "PASS", "reason": "Okay"}, {"verdict": "GOOD"}),
        (m.JudgeRun, _judge_data(), {"model": " \n "}),
        (m.Trace, _trace_data(), {"started_at": "2026-12-06T00:00:00+00:60"}),
    ],
)
def test_invalid_enum_and_structural_boundary_values(
    model: type[m.CanonicalModel], data: dict[str, object], changes: dict[str, object]
) -> None:
    with pytest.raises(ValidationError):
        model.model_validate({**data, **changes})


@pytest.mark.parametrize(
    "model, data",
    [
        (m.IngestResult, {"inserted": True, "duplicates": 0}),
        (m.ExportReport, {"written": -1, "skipped": 0}),
        (m.ExportReport, {"written": 0, "skipped": "1"}),
        (m.ExportReport, {"written": 0, "skipped": 0, "warnings": ["warning"] * 1001}),
        (m.ErrorDetail, {"code": "raw: error", "message": "Invalid request"}),
        (m.ErrorDetail, {"code": "invalid_request", "message": " "}),
    ],
)
def test_invalid_counts_warnings_and_error_codes(
    model: type[m.CanonicalModel], data: dict[str, object]
) -> None:
    with pytest.raises(ValidationError):
        model.model_validate(data)


def test_page_summary_and_extended_judge_error_shapes_are_closed() -> None:
    metadata = {
        key: value
        for key, value in _trace_data().items()
        if key not in {"user_input", "output", "attributes"}
    }
    summary = m.TraceSummary.model_validate(metadata)
    with pytest.raises(ValidationError):
        m.TraceSummary.model_validate({**metadata, "output": "private-payload"})
    with pytest.raises(ValidationError):
        m.TracePage.model_validate({"items": [summary], "total": 1, "extra": True})
    error = {"code": "provider_unavailable", "message": "Judge provider unavailable"}
    failed = _judge_data(
        status="unavailable", verdict=None, reason=None, error_code="provider_unavailable"
    )
    extended = m.JudgeErrorResponse.model_validate({"error": error, "run": failed})
    assert m.JudgeErrorResponse.model_validate_json(extended.model_dump_json()) == extended
    with pytest.raises(ValidationError):
        m.JudgeErrorResponse.model_validate({"error": error, "run": _judge_data()})
    with pytest.raises(ValidationError):
        m.JudgeErrorResponse.model_validate({"error": error, "run": failed, "extra": True})
    with pytest.raises(ValidationError):
        m.ErrorResponse.model_validate({"error": error, "run": failed})


def test_models_import_without_storage_or_provider_side_effects(tmp_path: Path) -> None:
    script = """
import sys
from pathlib import Path
from unittest.mock import patch
import pydantic
import traceguard.config

def audit(event: str, args: tuple[object, ...]) -> None:
    if event in {"os.mkdir", "sqlite3.connect", "socket.connect", "socket.getaddrinfo"}:
        raise AssertionError(event)
    if event == "open":
        flags = args[2]
        if isinstance(flags, int) and flags & (1 | 2 | 64 | 512 | 1024):
            raise AssertionError("filesystem write")

sys.addaudithook(audit)
with patch.object(Path, "home", side_effect=AssertionError("home at import")):
    with patch.object(Path, "resolve", side_effect=AssertionError("resolve at import")):
        import traceguard.models
assert not {"groq", "google.genai", "sqlite3"}.intersection(sys.modules)
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == result.stderr == ""
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(os.name == "nt", reason="foreign Windows paths on POSIX")
@pytest.mark.parametrize(
    "path", [r"C:\data\trace.db", r"C:relative.db", r"\\server\share\trace.db"]
)
def test_foreign_drive_paths_fail_explicitly(path: str) -> None:
    with pytest.raises(ValidationError, match="Windows absolute paths require Windows"):
        Settings.model_validate({"db_path": path})


@pytest.mark.parametrize("field", ["db_path", "ui_dist"])
def test_invalid_paths_rejected(field: str) -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({field: "bad\x00path"})


@pytest.mark.parametrize(
    "content",
    [
        'GEMINI_API_KEY="unterminated-secret\n',
        "TRACEGUARD_PORT\n",
        "bad key=value\n",
        "TRACEGUARD_PORT=8765\nTRACEGUARD_PORT=9000\n",
    ],
)
def test_malformed_dotenv_rejected_without_logging(
    content: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    env_file = tmp_path / "bad.env"
    env_file.write_text(content, encoding="utf-8")
    with pytest.raises(SettingsError) as caught:
        load_settings(env_file)
    assert "unterminated-secret" not in str(caught.value)
    assert capsys.readouterr() == ("", "")


def test_unreadable_and_non_utf8_dotenv_fail_safely(tmp_path: Path) -> None:
    with pytest.raises(SettingsError, match="Cannot read"):
        load_settings(tmp_path / "missing.env")
    env_file = tmp_path / "bad.env"
    env_file.write_bytes(b"GEMINI_API_KEY=\xff\n")
    with pytest.raises(SettingsError, match="Cannot read"):
        load_settings(env_file)


def test_dotenv_quotes_export_and_no_variable_interpolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "process-secret")
    env_file = tmp_path / "settings.env"
    env_file.write_text(
        '\ufeff# comment\nexport TRACEGUARD_HOST="localhost" # comment\n'
        "TRACEGUARD_PORT='9000'\nGEMINI_API_KEY=${GROQ_API_KEY}\n",
        encoding="utf-8",
    )
    settings = load_settings(env_file)
    assert settings.host == "localhost"
    assert settings.port == 9000
    assert settings.gemini_api_key.get_secret_value() == "${GROQ_API_KEY}"


def test_secret_values_do_not_appear_in_representations_or_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "sentinel-api-secret"
    monkeypatch.setenv("GEMINI_API_KEY", secret)
    monkeypatch.setenv("GROQ_API_KEY", secret)
    settings = load_settings()
    assert isinstance(settings.gemini_api_key, SecretStr)
    assert secret not in repr(settings)
    assert secret not in str(settings)
    assert "gemini_api_key" not in settings.model_dump()
    assert secret not in settings.model_dump_json()
    assert not settings.allow_remote_judge
    monkeypatch.setenv("TRACEGUARD_PORT", secret)
    with pytest.raises(SettingsError, match="Invalid settings: port") as caught:
        load_settings()
    assert secret not in "".join(traceback.format_exception(caught.value))
    with pytest.raises(ValidationError) as direct:
        Settings.model_validate({"port": secret, "gemini_api_key": secret})
    assert secret not in str(direct.value)


def test_blank_remote_models_and_unknown_settings_rejected() -> None:
    for field in ("gemini_model", "groq_model"):
        with pytest.raises(ValidationError):
            Settings.model_validate({field: " "})
    with pytest.raises(ValidationError, match="Extra inputs"):
        Settings.model_validate({"unexpected": True})


def test_fixed_resource_bounds() -> None:
    assert (config.SCRUB_MAX_DEPTH, config.MAX_CONTAINER_ITEMS) == (12, 1000)
    assert config.MAX_TEXT_CHARACTERS == 20_000
    assert (config.MAX_API_BODY_BYTES, config.MAX_JSONL_LINE_BYTES) == (2 * 1024**2, 1024**2)
    assert (config.MAX_INGEST_TRACES, config.MAX_TRACE_SPANS) == (100, 1000)
    assert (config.DEFAULT_PAGE_SIZE, config.MAX_PAGE_SIZE) == (50, 200)
    assert (config.MAX_JUDGE_SPAN_CHARACTERS, config.MAX_JUDGE_SPANS) == (2000, 20)
    assert (config.MAX_JUDGE_EVIDENCE_CHARACTERS, config.MAX_JUDGE_REQUEST_CHARACTERS) == (
        30_000,
        40_000,
    )
    assert (config.PROVIDER_TIMEOUT_SECONDS, config.JUDGE_TIMEOUT_SECONDS) == (10.0, 30.0)
    assert (config.MAX_CALLS_PER_PROVIDER, config.SDK_MAX_RETRIES) == (1, 0)


def test_fresh_import_has_no_filesystem_network_or_database_side_effects(tmp_path: Path) -> None:
    script = """
import sys
from pathlib import Path
from unittest.mock import patch
import dotenv.parser
import pydantic

def audit(event: str, args: tuple[object, ...]) -> None:
    if event in {"os.mkdir", "sqlite3.connect", "socket.connect", "socket.getaddrinfo"}:
        raise AssertionError(event)
    if event == "open":
        flags = args[2]
        if isinstance(flags, int) and flags & (1 | 2 | 64 | 512 | 1024):
            raise AssertionError("filesystem write")

sys.addaudithook(audit)
with patch.object(Path, "home", side_effect=AssertionError("home at import")):
    with patch.object(Path, "resolve", side_effect=AssertionError("resolve at import")):
        import traceguard
        import traceguard.config
assert not {"groq", "google.genai", "sqlite3"}.intersection(sys.modules)
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == result.stderr == ""
    assert list(tmp_path.iterdir()) == []


def test_settings_python_and_json_round_trips_keep_secrets_redacted() -> None:
    settings = Settings(
        gemini_api_key=SecretStr("private-key"), groq_api_key=SecretStr("other-key")
    )
    public_settings = Settings()
    assert Settings.model_validate(public_settings.model_dump()) == public_settings
    assert Settings.model_validate_json(public_settings.model_dump_json()) == public_settings
    restored = Settings.model_validate_json(settings.model_dump_json())
    assert restored == public_settings
    assert "private-key" not in settings.model_dump_json()
    assert "other-key" not in settings.model_dump_json()
    assert settings.gemini_api_key.get_secret_value() == "private-key"


def test_json_settings_validate_paths_origins_and_secrets(tmp_path: Path) -> None:
    data = {
        "db_path": str(tmp_path / "轨迹.db"),
        "ui_dist": str(tmp_path / "界面"),
        "cors_origins": ["http://[::1]:5173"],
        "gemini_api_key": "private-key",
    }
    settings = Settings.model_validate_json(json.dumps(data))
    assert settings.db_path == tmp_path / "轨迹.db"
    assert settings.ui_dist == tmp_path / "界面"
    assert settings.cors_origins == ("http://[::1]:5173",)
    assert settings.gemini_api_key.get_secret_value() == "private-key"
    assert list(tmp_path.iterdir()) == []
    for field, value in (
        ("db_path", 123),
        ("ui_dist", []),
        ("gemini_api_key", None),
        ("groq_api_key", 123),
        ("cors_origins", [123]),
    ):
        with pytest.raises(ValidationError):
            Settings.model_validate_json(json.dumps({field: value}))


def test_failed_assignment_cannot_corrupt_canonical_invariants() -> None:
    review = m.ReviewInput(label=m.ReviewLabel.BAD, must_contain=["required"])
    with pytest.raises(ValidationError, match="frozen"):
        review.must_not_contain = ["required"]
    assert review.must_not_contain == []
    trace = m.Trace.model_validate(_trace_data())
    with pytest.raises(ValidationError, match="frozen"):
        trace.total_tokens = 999
    assert trace.total_tokens == trace.input_tokens + trace.output_tokens
    assert m.ReviewInput.model_validate(review.model_dump()) == review


def test_default_export_is_private_and_locks_and_regression_example_are_retained() -> None:
    root = Path(__file__).resolve().parents[1]
    for name, expected in (
        ("traceguard-golden.jsonl", 0),
        (".env", 0),
        ("ui/dist/index.html", 0),
        ("ui/node_modules/example", 0),
        ("uv.lock", 1),
        ("ui/pnpm-lock.yaml", 1),
        (".env.example", 1),
        ("tests/generated/test_traceguard_regressions.py", 1),
    ):
        result = subprocess.run(
            ["git", "check-ignore", "--quiet", name],
            cwd=root,
            check=False,
            capture_output=True,
            text=True,
        )
        assert result.returncode == expected, name


def test_timestamp_normalization_rejects_utc_overflow_safely() -> None:
    for timestamp in (
        datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=1))),
        "9999-12-31T23:59:59-01:00",
    ):
        with pytest.raises(ValidationError, match="outside the supported range"):
            m.Trace.model_validate(_trace_data(started_at=timestamp))


def test_numeric_conversion_rejects_overflow_safely() -> None:
    with pytest.raises(ValidationError, match="finite number"):
        m.Trace.model_validate(_trace_data(latency_ms=10**1000))


@pytest.fixture
def api_offline(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    attempts: list[str] = []

    def blocked(*args: object, **kwargs: object) -> NoReturn:
        attempts.append("network")
        raise AssertionError("API/static tests must not contact providers or the network")

    block_network(monkeypatch, blocked)
    yield
    assert not attempts


@pytest.fixture
def api_settings(tmp_path: Path) -> Settings:
    root = tmp_path / "UI build with spaces"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<!doctype html><h1>TraceGuard test shell</h1>")
    (root / "assets" / "reviewer file.js").write_text("export const status = 'ok';")
    (root / "assets" / "view.css").write_text("body { color: black; }")
    return Settings(db_path=tmp_path / "DB folder" / "轨迹.db", ui_dist=root)


@pytest.fixture
def api_client(api_settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(api_settings), base_url="http://127.0.0.1:8765") as client:
        yield client


def _api_bundle(index: int = 1, **changes: object) -> dict[str, object]:
    trace_id = f"{index:032x}"
    bundle = m.TraceBundle.model_validate(
        {
            "trace": _trace_data(trace_id=trace_id, name=f"Trace {index}", **changes),
            "spans": [_span_data(trace_id=trace_id, span_id=f"{index + 1000:032x}")],
        }
    )
    return bundle.model_dump(mode="json")


def _api_error(response: httpx.Response, status: int, code: str | None = None) -> m.ErrorResponse:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/json"
    error = m.ErrorResponse.model_validate_json(response.content)
    if code is not None:
        assert error.error.code == code
    assert "sensitive-canary" not in response.text
    return error


async def _raw_api_request(
    app: ASGIApp,
    chunks: Sequence[bytes],
    headers: Sequence[tuple[bytes, bytes]] = (),
    *,
    path: str = "/api/ingest",
    interrupt_send: bool = False,
) -> tuple[httpx.Response, int]:
    scope: Scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "server": ("127.0.0.1", 8765),
        "client": ("127.0.0.1", 12345),
        "headers": [(b"host", b"localhost:8765"), (b"content-type", b"application/json"), *headers],
    }
    messages: list[Message] = []
    consumed = 0

    async def receive() -> Message:
        nonlocal consumed
        if consumed == len(chunks):
            return {"type": "http.disconnect"}
        body = chunks[consumed]
        consumed += 1
        return {"type": "http.request", "body": body, "more_body": consumed < len(chunks)}

    async def send(message: Message) -> None:
        if interrupt_send and message["type"] == "http.response.start":
            raise asyncio.CancelledError
        messages.append(message)

    await app(scope, receive, send)
    start = next(message for message in messages if message["type"] == "http.response.start")
    content = b"".join(
        message.get("body", b"") for message in messages if message["type"] == "http.response.body"
    )
    return httpx.Response(start["status"], headers=start["headers"], content=content), consumed


@pytest.mark.usefixtures("api_offline")
class TestLocalAPI:
    def test_exact_api_routes_and_keyless_health(self, api_client: TestClient) -> None:
        health = m.HealthResponse.model_validate_json(api_client.get("/api/health").content)
        assert health.status == "ok" and health.schema_version == 2
        assert health.ui_available and not health.remote_judge_enabled
        assert isinstance(api_client.app, FastAPI)
        schema = api_client.app.openapi()
        assert set(schema["paths"]) == {
            "/api/health",
            "/healthz",
            "/api/traces",
            "/api/traces/{trace_id}",
            "/api/ingest",
            "/api/traces/{trace_id}/review",
            "/api/traces/{trace_id}/judge",
            "/api/v1/traces/{trace_id}/judge",
            "/api/calibration",
            "/api/export/tests",
            "/api/v1/export-tests",
            "/api/export/dataset",
            "/api/v1/guard/evaluate",
            "/api/v1/guard/state",
            "/api/v1/guard/kill-switch",
            "/api/v1/guard/policies/{rule_id}",
            "/api/v1/guard/audit",
            "/api/v1/guard/audit/verify",
            "/api/v1/guard/scenarios",
        }
        assert set(schema["paths"]["/api/traces"]["get"]["responses"]) >= {
            "200",
            "422",
        }
        validation_schema = schema["paths"]["/api/traces"]["get"]["responses"]["422"]
        assert validation_schema["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/ErrorResponse"
        }

    def test_ingest_detail_review_and_duplicate(self, api_client: TestClient) -> None:
        bundle = _api_bundle(user_input="sensitive-canary@example.com", output="original")
        result = m.IngestResult.model_validate_json(
            api_client.post("/api/ingest", json={"traces": [bundle]}).content
        )
        assert result == m.IngestResult(inserted=1, duplicates=0)
        trace_id = f"{1:032x}"
        original = m.TraceDetail.model_validate_json(
            api_client.get(f"/api/traces/{trace_id}").content
        )
        assert original.trace.user_input == "[REDACTED]"
        assert original.trace.output == "original" and len(original.spans) == 1
        assert original.review is None and original.judge_runs == []
        saved = api_client.put(
            f"/api/traces/{trace_id}/review",
            json={
                "label": "BAD",
                "notes": "sensitive-canary@example.com",
                "corrected_output": "corrected",
                "must_contain": [" corrected ", "corrected"],
            },
        )
        assert saved.status_code == 200
        review = m.Review.model_validate_json(saved.content)
        assert review.trace_id == trace_id and review.notes == "[REDACTED]"
        assert review.must_contain == ["corrected"] and review.corrected_output == "corrected"
        duplicate = m.IngestResult.model_validate_json(
            api_client.post("/api/ingest", json={"traces": [bundle]}).content
        )
        assert (duplicate.inserted, duplicate.duplicates) == (0, 1)
        assert (
            m.TraceDetail.model_validate_json(
                api_client.get(f"/api/traces/{trace_id}").content
            ).review
            == review
        )

    def test_review_survives_owned_shutdown(self, api_settings: Settings) -> None:
        path = f"/api/traces/{1:032x}"
        with TestClient(create_app(api_settings), base_url="http://localhost:8765") as client:
            assert client.post("/api/ingest", json={"traces": [_api_bundle()]}).status_code == 200
            response = client.put(path + "/review", json={"label": "BAD", "notes": "saved"})
            saved = m.Review.model_validate_json(response.content)
        with TestClient(create_app(api_settings), base_url="http://localhost:8765") as reopened:
            detail = m.TraceDetail.model_validate_json(reopened.get(path).content)
            assert detail.review == saved

    def test_stable_pagination_filters_and_literal_search(self, api_client: TestClient) -> None:
        assert (
            api_client.post(
                "/api/ingest", json={"traces": [_api_bundle(3), _api_bundle(1), _api_bundle(2)]}
            ).status_code
            == 200
        )
        assert (
            api_client.put(f"/api/traces/{1:032x}/review", json={"label": "GOOD"}).status_code
            == 200
        )
        first = m.TracePage.model_validate_json(api_client.get("/api/traces?limit=2").content)
        second = m.TracePage.model_validate_json(
            api_client.get("/api/traces?limit=2&offset=2").content
        )
        assert (first.total, first.limit, first.offset) == (3, 2, 0)
        assert [item.trace_id for item in first.items + second.items] == [
            f"{i:032x}" for i in (1, 2, 3)
        ]
        assert first.items[0].review_label == "GOOD"
        assert all(
            not {"user_input", "output", "attributes"} & set(item.model_dump())
            for item in first.items
        )
        for query, count in (
            ("label=GOOD", 1),
            ("label=BAD", 0),
            ("label=UNREVIEWED", 2),
            ("source=sdk", 3),
            ("source=seed", 0),
            ("q=Trace%202", 1),
            ("q=%25", 0),
            ("q=%27%20OR%201%3D1", 0),
            ("offset=99", 0),
        ):
            page = m.TracePage.model_validate_json(api_client.get("/api/traces?" + query).content)
            assert len(page.items) == count

    @pytest.mark.parametrize(
        "query",
        [
            "limit=0",
            "limit=201",
            "limit=1.5",
            "limit=true",
            "offset=-1",
            "offset=9223372036854775808",
            "label=INVALID",
            "source=INVALID",
            "q=" + "x" * 20001,
            "unknown=sensitive-canary",
        ],
    )
    def test_invalid_queries_are_private_422(self, api_client: TestClient, query: str) -> None:
        _api_error(api_client.get("/api/traces?" + query), 422, "validation_error")

    @pytest.mark.parametrize(
        "path",
        [
            "/api/traces/not-an-id-sensitive-canary",
            "/api/traces/not-an-id-sensitive-canary/review",
        ],
    )
    def test_invalid_ids(self, api_client: TestClient, path: str) -> None:
        response = (
            api_client.put(path, json={"label": "BAD"})
            if path.endswith("review")
            else api_client.get(path)
        )
        _api_error(response, 422, "validation_error")

    def test_unknown_trace_and_invalid_review(self, api_client: TestClient) -> None:
        path = f"/api/traces/{1:032x}"
        _api_error(api_client.get(path), 404, "trace_not_found")
        _api_error(api_client.put(path + "/review", json={"label": "BAD"}), 404, "trace_not_found")
        assert api_client.post("/api/ingest", json={"traces": [_api_bundle()]}).status_code == 200
        for review in (
            {
                "label": "BAD",
                "must_contain": ["sensitive-canary"],
                "must_not_contain": ["sensitive-canary"],
            },
            {"label": "INVALID-sensitive-canary"},
            {"label": "BAD", "unknown": "sensitive-canary"},
            {"label": "BAD", "max_latency_ms": 0},
            {"label": "BAD", "must_contain": ["x"] * 51},
        ):
            _api_error(api_client.put(path + "/review", json=review), 422, "validation_error")
        assert m.TraceDetail.model_validate_json(api_client.get(path).content).review is None

    def test_post_scrub_review_collision_is_private_422_without_replacement(
        self, api_client: TestClient, caplog: pytest.LogCaptureFixture
    ) -> None:
        assert api_client.post("/api/ingest", json={"traces": [_api_bundle()]}).status_code == 200
        path = f"/api/traces/{1:032x}"
        original = api_client.put(path + "/review", json={"label": "GOOD", "notes": "keep"})
        assert original.status_code == 200
        response = api_client.put(
            path + "/review",
            json={
                "label": "BAD",
                "corrected_output": "first-canary@example.com",
                "must_contain": ["first-canary@example.com"],
                "must_not_contain": ["second-canary@example.com"],
            },
        )
        _api_error(response, 422, "validation_error")
        assert api_client.get(path).json()["review"] == original.json()
        assert "canary" not in response.text and "canary" not in caplog.text

    @pytest.mark.parametrize(
        "body",
        [
            {"traces": []},
            {"traces": [_api_bundle()] * 101},
            {"traces": [_api_bundle()], "path": "sensitive-canary"},
            {"traces": [_api_bundle(), {"trace": {"name": "sensitive-canary"}, "spans": []}]},
        ],
    )
    def test_full_batch_is_validated_before_writes(
        self, api_client: TestClient, body: object
    ) -> None:
        _api_error(api_client.post("/api/ingest", json=body), 422, "validation_error")
        assert m.TracePage.model_validate_json(api_client.get("/api/traces").content).total == 0

    def test_conflict_documents_committed_progress_and_stops(self, api_client: TestClient) -> None:
        assert api_client.post("/api/ingest", json={"traces": [_api_bundle(1)]}).status_code == 200
        response = api_client.post(
            "/api/ingest",
            json={
                "traces": [
                    _api_bundle(2),
                    _api_bundle(1),
                    _api_bundle(1, output="conflict sensitive-canary"),
                    _api_bundle(3),
                ]
            },
        )
        error = _api_error(response, 409, "trace_conflict")
        assert "inserted=1, duplicates=1" in error.error.message
        assert "earlier bundles remain committed" in error.error.message
        page = m.TracePage.model_validate_json(api_client.get("/api/traces").content)
        assert page.total == 2 and [item.trace_id for item in page.items] == [
            f"{i:032x}" for i in (1, 2)
        ]
        assert (
            m.TraceDetail.model_validate_json(
                api_client.get(f"/api/traces/{1:032x}").content
            ).trace.output
            == ""
        )

    @pytest.mark.parametrize(
        "host",
        [
            "evil.example",
            "localhost.evil.example",
            "127.0.0.1.evil.example",
            "localhost@evil.example",
            "localhost,evil.example",
            "0.0.0.0",
            "[::]",
            "localhost:0",
            "localhost:65536",
            "localhost:bad",
            "localhost.",
            "localhost:8765/path",
            "",
            "localhost ",
        ],
    )
    def test_bad_host_rejects_without_mutation(self, api_client: TestClient, host: str) -> None:
        response = api_client.post(
            "/api/ingest", headers={"Host": host}, json={"traces": [_api_bundle()]}
        )
        _api_error(response, 400, "invalid_host")
        assert m.TracePage.model_validate_json(api_client.get("/api/traces").content).total == 0

    @pytest.mark.parametrize(
        "host", ["localhost", "LOCALHOST:8765", "127.0.0.1:8765", "[::1]:8765"]
    )
    def test_exact_loopback_hosts_work(self, api_client: TestClient, host: str) -> None:
        assert api_client.get("/api/health", headers={"Host": host}).status_code == 200

    @pytest.mark.parametrize(
        "origin",
        [
            "null",
            "https://evil.example",
            "http://localhost.evil.example:5173",
            "http://localhost:5174",
            "https://localhost:5173",
            "http://127.0.0.1:5173/",
            "http://user@localhost:5173",
            "",
        ],
    )
    def test_actual_simple_and_json_cross_origin_requests_cannot_mutate(
        self, api_client: TestClient, origin: str
    ) -> None:
        headers = {"Origin": origin}
        _api_error(
            api_client.post("/api/ingest", headers=headers, json={"traces": [_api_bundle()]}), 403
        )
        _api_error(
            api_client.post(
                "/api/ingest", headers={**headers, "Content-Type": "text/plain"}, content="{}"
            ),
            403,
        )
        assert api_client.post("/api/ingest", json={"traces": [_api_bundle()]}).status_code == 200
        _api_error(
            api_client.put(f"/api/traces/{1:032x}/review", headers=headers, json={"label": "BAD"}),
            403,
        )
        detail = m.TraceDetail.model_validate_json(api_client.get(f"/api/traces/{1:032x}").content)
        assert detail.review is None
        assert (
            "access-control-allow-origin"
            not in api_client.get("/api/health", headers=headers).headers
        )

    def test_allowed_cors_preflight_and_actual_and_absent_origin(
        self, api_client: TestClient
    ) -> None:
        origin = "http://localhost:5173"
        response = api_client.options(
            "/api/ingest",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin
        assert set(response.headers["access-control-allow-methods"].split(", ")) == {
            "GET",
            "POST",
            "PUT",
        }
        assert "access-control-allow-credentials" not in response.headers
        actual = api_client.post(
            "/api/ingest", headers={"Origin": origin}, json={"traces": [_api_bundle()]}
        )
        assert actual.status_code == 200 and actual.headers["access-control-allow-origin"] == origin
        validation = api_client.put(
            f"/api/traces/{1:032x}/review", headers={"Origin": origin}, json={"label": "invalid"}
        )
        assert (
            validation.status_code == 422
            and validation.headers["access-control-allow-origin"] == origin
        )
        assert api_client.get("/api/traces").status_code == 200

    @pytest.mark.parametrize(
        "overrides,status",
        [
            ({"Origin": "null"}, 403),
            ({"Access-Control-Request-Method": "DELETE"}, 400),
            ({"Access-Control-Request-Headers": "X-Arbitrary-Header"}, 400),
        ],
    )
    def test_cors_preflight_rejections_are_enveloped(
        self, api_client: TestClient, overrides: dict[str, str], status: int
    ) -> None:
        _api_error(
            api_client.options(
                "/api/ingest",
                headers={
                    "Origin": "http://localhost:5173",
                    "Access-Control-Request-Method": "POST",
                    **overrides,
                },
            ),
            status,
        )

    @pytest.mark.parametrize(
        "headers",
        [
            [("Host", "localhost"), ("Host", "evil.example")],
            [("Origin", "http://localhost:5173"), ("Origin", "http://localhost:5173")],
        ],
    )
    def test_duplicate_security_headers_rejected(
        self, api_client: TestClient, headers: list[tuple[str, str]]
    ) -> None:
        response = api_client.post("/api/ingest", headers=headers, json={"traces": [_api_bundle()]})
        _api_error(response, 400 if headers[0][0] == "Host" else 403)

    @pytest.mark.parametrize(
        "content_type",
        [None, "text/plain", "application/x-www-form-urlencoded", "application/problem+json"],
    )
    def test_writes_require_json(self, api_client: TestClient, content_type: str | None) -> None:
        headers = {"Content-Type": content_type} if content_type is not None else {}
        _api_error(api_client.post("/api/ingest", content='{"traces":[]}', headers=headers), 415)
        assert m.TracePage.model_validate_json(api_client.get("/api/traces").content).total == 0

    @pytest.mark.parametrize(
        "content", [b'{"sensitive-canary":', b"\xff", b"[]", b"null", b"[" * 2000 + b"]" * 2000]
    )
    def test_invalid_json_is_sanitized(self, api_client: TestClient, content: bytes) -> None:
        _api_error(
            api_client.post(
                "/api/ingest", content=content, headers={"Content-Type": "application/json"}
            ),
            422,
        )

    def test_json_charset_and_encoded_bodies(self, api_client: TestClient) -> None:
        body = json.dumps({"traces": [_api_bundle()]}).encode()
        assert (
            api_client.post(
                "/api/ingest",
                content=body,
                headers={"Content-Type": "application/json; charset=utf-8"},
            ).status_code
            == 200
        )
        _api_error(
            api_client.post(
                "/api/ingest",
                content=body,
                headers={"Content-Type": "application/json", "Content-Encoding": "gzip"},
            ),
            415,
        )

    @pytest.mark.parametrize("length", [None, b"1", b"2097153"])
    def test_streamed_oversize_body_never_reaches_storage(
        self, api_settings: Settings, length: bytes | None
    ) -> None:
        import asyncio

        app = create_app(api_settings)
        chunks = [b" " * 1048576, b" " * 1048576, b"x", b"never consumed"]
        headers = (
            [(b"content-length", length)]
            if length is not None
            else [(b"transfer-encoding", b"chunked")]
        )
        with TestClient(app, base_url="http://localhost:8765") as client:
            response, consumed = asyncio.run(_raw_api_request(app, chunks, headers))
            _api_error(response, 413, "body_too_large")
            assert consumed == (0 if length == b"2097153" else 3)
            assert m.TracePage.model_validate_json(client.get("/api/traces").content).total == 0

    def test_exact_body_limit_is_accepted(self, api_settings: Settings) -> None:
        import asyncio

        app = create_app(api_settings)
        payload = json.dumps({"traces": [_api_bundle()]}).encode()
        body = payload + b" " * (config.MAX_API_BODY_BYTES - len(payload))
        with TestClient(app, base_url="http://localhost:8765"):
            response, consumed = asyncio.run(_raw_api_request(app, [body[:1000], body[1000:]]))
            assert response.status_code == 200 and consumed == 2
            assert m.IngestResult.model_validate_json(response.content).inserted == 1

    @pytest.mark.parametrize("length", ["-1", "1.5", "not-sensitive-canary", "9" * 21])
    def test_malformed_content_length(self, api_client: TestClient, length: str) -> None:
        _api_error(
            api_client.post(
                "/api/ingest",
                content="{}",
                headers={"Content-Type": "application/json", "Content-Length": length},
            ),
            400,
        )

    @pytest.mark.parametrize(
        "path,status", [("/api/health", 200), ("/api/missing", 404), ("/api/traces?limit=0", 422)]
    )
    def test_security_headers_on_success_and_errors(
        self, api_client: TestClient, path: str, status: int
    ) -> None:
        response = api_client.get(path)
        assert response.status_code == status
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["cache-control"] == "no-store"
        policy = response.headers["content-security-policy"]
        assert "unsafe-inline" not in policy and "https:" not in policy
        for directive in (
            "script-src 'self'",
            "style-src 'self'",
            "connect-src 'self'",
            "object-src 'none'",
            "frame-ancestors 'none'",
        ):
            assert directive in policy

    @pytest.mark.parametrize("path", ["/api/health", "/api/traces", "/api/traces/" + "1" * 32])
    def test_unsupported_api_methods(self, api_client: TestClient, path: str) -> None:
        _api_error(api_client.delete(path), 405, "method_not_allowed")

    def test_owned_storage_lifecycle_and_routes_run_off_event_loop(
        self, api_settings: Settings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from traceguard import server

        store = Storage(api_settings.db_path)
        calls: list[tuple[str, int]] = []
        original_initialize, original_close = store.initialize, store.close
        original_insert, original_list = store.insert_bundle, store.list_traces
        original_get, original_review = store.get_trace, store.save_review

        def initialize() -> None:
            calls.append(("initialize", get_ident()))
            original_initialize()

        def close() -> None:
            calls.append(("close", get_ident()))
            original_close()

        def insert(bundle: m.TraceBundle) -> bool:
            calls.append(("insert", get_ident()))
            return original_insert(bundle)

        def listing(**kwargs: object) -> m.TracePage:
            calls.append(("list", get_ident()))
            return original_list()

        def get(trace_id: str) -> m.TraceDetail | None:
            calls.append(("get", get_ident()))
            return original_get(trace_id)

        def review(trace_id: str, value: m.ReviewInput) -> m.Review:
            calls.append(("review", get_ident()))
            return original_review(trace_id, value)

        monkeypatch.setattr(store, "initialize", initialize)
        monkeypatch.setattr(store, "close", close)
        monkeypatch.setattr(store, "insert_bundle", insert)
        monkeypatch.setattr(store, "list_traces", listing)
        monkeypatch.setattr(store, "get_trace", get)
        monkeypatch.setattr(store, "save_review", review)

        def selected_storage(path: Path) -> Storage:
            return store

        monkeypatch.setattr(server, "get_storage", selected_storage)
        app = create_app(api_settings)
        assert not api_settings.db_path.exists() and calls == []
        original_lifespan = app.router.lifespan_context
        loop_threads: list[int] = []

        @asynccontextmanager
        async def lifespan(application: FastAPI) -> AsyncIterator[None]:
            loop_threads.append(get_ident())
            async with original_lifespan(application):
                yield

        app.router.lifespan_context = lifespan
        with TestClient(app, base_url="http://localhost:8765") as client:
            assert api_settings.db_path.exists()
            assert client.post("/api/ingest", json={"traces": [_api_bundle()]}).status_code == 200
            assert client.get("/api/traces").status_code == 200
            assert client.get(f"/api/traces/{1:032x}").status_code == 200
            assert (
                client.put(f"/api/traces/{1:032x}/review", json={"label": "BAD"}).status_code == 200
            )
        assert [name for name, _ in calls] == [
            "initialize",
            "insert",
            "list",
            "get",
            "review",
            "close",
        ]
        assert all(thread not in loop_threads for _, thread in calls)

    def test_injected_storage_is_not_initialized_or_closed(
        self, api_settings: Settings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = Storage(api_settings.db_path)
        store.initialize()

        def unexpected() -> NoReturn:
            raise AssertionError("Injected storage belongs to its caller")

        with monkeypatch.context() as patch:
            patch.setattr(store, "initialize", unexpected)
            patch.setattr(store, "close", unexpected)
            with TestClient(
                create_app(api_settings, store), base_url="http://localhost:8765"
            ) as client:
                assert (
                    client.post("/api/ingest", json={"traces": [_api_bundle()]}).status_code == 200
                )
            assert store.list_traces().total == 1
        store.close()

    def test_unavailable_owned_database_is_a_private_503(
        self, api_settings: Settings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from traceguard import server

        store = Storage(api_settings.db_path)
        closed: list[bool] = []

        def unavailable() -> NoReturn:
            raise StorageError()

        def close() -> None:
            closed.append(True)

        monkeypatch.setattr(store, "initialize", unavailable)
        monkeypatch.setattr(store, "close", close)

        def selected_storage(path: Path) -> Storage:
            return store

        monkeypatch.setattr(server, "get_storage", selected_storage)
        with TestClient(create_app(api_settings), base_url="http://localhost:8765") as client:
            for path in ("/api/health", "/api/traces", f"/api/traces/{1:032x}"):
                _api_error(client.get(path), 503, "storage_unavailable")
            _api_error(client.post("/api/ingest", json={"traces": [_api_bundle()]}), 503)
            assert client.get("/", headers={"Accept": "text/html"}).status_code == 200
        assert closed == [True]

    def test_runtime_storage_failures_are_private_503(
        self, api_settings: Settings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = Storage(api_settings.db_path)
        store.initialize()

        def unavailable(**kwargs: object) -> NoReturn:
            raise StorageError()

        monkeypatch.setattr(store, "list_traces", unavailable)
        try:
            with TestClient(
                create_app(api_settings, store), base_url="http://localhost:8765"
            ) as client:
                _api_error(client.get("/api/traces"), 503, "storage_unavailable")
        finally:
            store.close()

    def test_unexpected_http_errors_have_private_responses_and_logs(
        self,
        api_settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        store = Storage(api_settings.db_path)
        store.initialize()

        def broken(**kwargs: object) -> NoReturn:
            raise RuntimeError("sensitive-canary programming error")

        monkeypatch.setattr(store, "list_traces", broken)
        app = create_app(api_settings, store)
        try:
            with TestClient(
                app, base_url="http://localhost:8765", raise_server_exceptions=False
            ) as client:
                response = client.get("/api/traces", headers={"Origin": "http://localhost:5173"})
                _api_error(response, 500, "internal_error")
                assert response.headers["x-content-type-options"] == "nosniff"
                assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
            with TestClient(app, base_url="http://localhost:8765") as client:
                _api_error(client.get("/api/traces"), 500, "internal_error")
            assert "sensitive-canary" not in caplog.text
            records = [record for record in caplog.records if record.name == "traceguard.server"]
            assert len(records) == 2 and all(record.exc_info is None for record in records)
        finally:
            store.close()

    def test_custom_loopback_origin_allowlist_is_exact(self, tmp_path: Path) -> None:
        settings = Settings(
            db_path=tmp_path / "custom.db",
            port=9000,
            cors_origins=("http://127.0.0.1:9001",),
        )
        with TestClient(create_app(settings), base_url="http://localhost:9000") as client:
            allowed = client.get("/api/health", headers={"Origin": "http://127.0.0.1:9001"})
            assert allowed.status_code == 200
            assert allowed.headers["access-control-allow-origin"] == "http://127.0.0.1:9001"
            _api_error(client.get("/api/health", headers={"Origin": "http://localhost:5173"}), 403)


@pytest.mark.usefixtures("api_offline")
class TestLocalStatic:
    def test_safe_internal_asset_symlink_preserves_get_head_and_range(
        self, api_settings: Settings,
    ) -> None:
        assets = api_settings.ui_dist / "assets"
        content = b"export const local = 'safe';"
        target = assets / "original-12345678.js"
        target.write_bytes(content)
        (assets / "alias-87654321.js").symlink_to(target)
        with TestClient(create_app(api_settings), base_url="http://localhost:8765") as client:
            original = client.get("/assets/original-12345678.js")
            response = client.get("/assets/alias-87654321.js")
            assert response.status_code == 200 and response.content == content
            assert response.headers["etag"] == original.headers["etag"]
            assert response.headers["content-type"] == original.headers["content-type"]
            head = client.head("/assets/alias-87654321.js")
            assert head.status_code == 200 and not head.content
            assert head.headers["content-length"] == str(len(content))
            partial = client.get("/assets/alias-87654321.js", headers={"Range": "bytes=1-3"})
            assert partial.status_code == 206 and partial.content == content[1:4]

    def test_hashed_asset_rebuild_race_uses_current_bytes_and_metadata(
        self, api_settings: Settings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from traceguard import server

        asset = api_settings.ui_dist / "assets" / "probe-12345678.js"
        asset.write_bytes(b"old")
        replacement = b"rebuilt script"

        def rebuild(
            path: Path, headers: dict[str, str], stat_result: os.stat_result | None = None
        ) -> FileResponse:
            if path == asset and stat_result is not None:
                asset.write_bytes(replacement)
            return FileResponse(path, headers=headers, stat_result=stat_result)

        monkeypatch.setattr(server, "FileResponse", rebuild)
        with TestClient(create_app(api_settings), base_url="http://localhost:8765") as client:
            response = client.get("/assets/probe-12345678.js")
            assert response.status_code == 200 and response.content == replacement
            assert response.headers["content-length"] == str(len(replacement))

    @pytest.mark.parametrize("size", [16, 512 * 1024, 512 * 1024 + 1])
    def test_hashed_asset_fast_path_preserves_bytes_head_range_and_metadata(
        self, api_settings: Settings, size: int
    ) -> None:
        path = "/assets/probe-12345678.js"
        content = b"x" * size
        (api_settings.ui_dist / path.lstrip("/")).write_bytes(content)
        with TestClient(create_app(api_settings), base_url="http://localhost:8765") as client:
            response = client.get(path)
            assert response.status_code == 200 and response.content == content
            assert response.headers["cache-control"] == "public, max-age=31536000, immutable"
            assert response.headers["content-length"] == str(size)
            head = client.head(path)
            assert head.status_code == 200 and head.content == b""
            assert head.headers["content-length"] == str(size)
            partial = client.get(path, headers={"Range": "bytes=1-3"})
            assert partial.status_code == 206 and partial.content == content[1:4]
            assert partial.headers["content-range"] == f"bytes 1-3/{size}"
            for name in ("etag", "last-modified", "content-type"):
                assert response.headers[name] == head.headers[name] == partial.headers[name]

    @pytest.mark.parametrize("path", ["/", "/index.html", "/review/nested"])
    def test_initial_snapshot_is_canonical_private_and_html_safe(
        self, api_settings: Settings, path: str
    ) -> None:
        import re

        shell = '<html><body><div id="root"></div><!--traceguard-bootstrap--></body></html>'
        (api_settings.ui_dist / "index.html").write_text(shell)
        with TestClient(create_app(api_settings), base_url="http://localhost:8765") as client:
            empty = client.get(path, headers={"Accept": "text/html"})
            match = re.search(r'id="traceguard-bootstrap">(.*?)</script>', empty.text)
            assert match is not None
            assert json.loads(match[1])["detail"] is None
            hostile = '</script><img src="/assets/canary-12345678.js" onerror="alert(1)">&\u2028'
            original = m.TraceBundle.model_validate(
                _api_bundle(output="sensitive-canary@example.com")
            )
            bundle = m.TraceBundle(
                trace=original.trace.model_copy(update={"name": hostile}), spans=original.spans
            ).model_dump(mode="json")
            assert client.post("/api/ingest", json={"traces": [bundle]}).status_code == 200
            assert client.put(
                f"/api/traces/{1:032x}/review", json={"label": "GOOD"}
            ).status_code == 200
            response = client.get(path, headers={"Accept": "text/html"})
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-store"
            assert "unsafe-inline" not in response.headers["content-security-policy"]
            match = re.search(r'id="traceguard-bootstrap">(.*?)</script>', response.text)
            assert match is not None and "<" not in match[1] and "&" not in match[1]
            value = json.loads(match[1])
            assert set(value) == {"health", "page", "detail"}
            assert value["health"] == client.get("/api/health").json()
            assert value["page"] == client.get("/api/traces").json()
            assert value["detail"] == client.get(f"/api/traces/{1:032x}").json()
            assert value["detail"]["trace"]["name"] == hostile
            assert "sensitive-canary" not in response.text
            assert str(api_settings.db_path) not in response.text

    def test_snapshot_storage_failure_leaves_ui_and_private_api_error_available(
        self, api_settings: Settings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        shell = '<html><div id="root"></div><!--traceguard-bootstrap--></html>'
        (api_settings.ui_dist / "index.html").write_text(shell)

        def unavailable(*args: object, **kwargs: object) -> NoReturn:
            raise StorageError()

        monkeypatch.setattr(Storage, "list_traces", unavailable)
        with TestClient(create_app(api_settings), base_url="http://localhost:8765") as client:
            response = client.get("/", headers={"Accept": "text/html"})
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            assert response.text == shell.replace("<!--traceguard-bootstrap-->", "")
            _api_error(client.get("/api/traces"), 503, "storage_unavailable")

    @pytest.mark.parametrize("path", ["/", "/traces/selected", "/review/nested/route"])
    def test_html_only_spa_navigation(self, api_client: TestClient, path: str) -> None:
        response = api_client.get(path, headers={"Accept": "text/html,application/xhtml+xml"})
        assert response.status_code == 200 and "TraceGuard test shell" in response.text
        assert response.headers["content-type"].startswith("text/html")
        assert response.headers["cache-control"] == "no-cache"
        assert "content-security-policy" in response.headers
        assert api_client.head(path, headers={"Accept": "text/html"}).content == b""
        _api_error(api_client.get(path, headers={"Accept": "application/json"}), 404)

    @pytest.mark.parametrize(
        "accept",
        ["*/*", "text/html;q=0", "text/html;q=bad", "application/json", "text/html;q=0.0,*/*;q=1"],
    )
    def test_non_html_accept_never_receives_spa(self, api_client: TestClient, accept: str) -> None:
        _api_error(api_client.get("/nested", headers={"Accept": accept}), 404)

    @pytest.mark.parametrize(
        "path",
        [
            "/api",
            "/api/unknown",
            "/api/unknown.js",
            "/assets",
            "/assets/missing.js",
            "/assets/extensionless",
            "/missing.css",
            "/favicon.ico",
            "/.env",
            "/%2e%2e/private",
            "/%2E%2E%2fprivate",
            "/%252e%252e/private",
            "/assets/%2e%2e/%2e%2e/private",
            "/assets/%5cprivate",
            "/%00private",
            "/%2fetc/passwd",
        ],
    )
    def test_missing_assets_api_and_unsafe_paths_never_fall_back(
        self, api_client: TestClient, path: str
    ) -> None:
        _api_error(api_client.get(path, headers={"Accept": "text/html"}), 404)

    def test_static_assets_with_spaces_and_correct_types(self, api_client: TestClient) -> None:
        response = api_client.get("/assets/reviewer%20file.js")
        assert response.status_code == 200 and response.text == "export const status = 'ok';"
        assert response.headers["content-type"].split(";")[0] in {
            "text/javascript",
            "application/javascript",
        }
        assert api_client.get("/assets/view.css").headers["content-type"].startswith("text/css")

    def test_api_wins_over_same_named_static_file(self, api_settings: Settings) -> None:
        (api_settings.ui_dist / "api").mkdir()
        (api_settings.ui_dist / "api" / "health").write_text("must not shadow API")
        (api_settings.ui_dist / "api" / "private").write_text("must not expose file")
        with TestClient(create_app(api_settings), base_url="http://localhost:8765") as client:
            assert m.HealthResponse.model_validate_json(
                client.get("/api/health").content
            ).ui_available
            _api_error(client.get("/api/private", headers={"Accept": "text/html"}), 404)
            _api_error(client.get("/api/calibration"), 422, "validation_error")
            for path in (f"/api/traces/{1:032x}/judge", "/api/export/tests"):
                _api_error(client.get(path, headers={"Accept": "text/html"}), 405)

    @pytest.mark.parametrize("kind", ["file", "directory", "loop"])
    def test_symlink_escapes_do_not_serve_files_or_spa(
        self, api_settings: Settings, tmp_path: Path, kind: str
    ) -> None:
        outside = tmp_path / "private"
        outside.mkdir()
        (outside / "secret").write_text("sensitive-canary")
        link = api_settings.ui_dist / "link"
        link.symlink_to(
            outside / "secret" if kind == "file" else outside if kind == "directory" else link
        )
        with TestClient(create_app(api_settings), base_url="http://localhost:8765") as client:
            paths = ["/link/secret"] if kind == "directory" else ["/link"]
            if kind == "loop":
                paths.append("/link/child")
            for path in paths:
                _api_error(client.get(path, headers={"Accept": "text/html"}), 404)
            safe_missing = client.get("/review/missing", headers={"Accept": "text/html"})
            assert safe_missing.status_code == 200 and "TraceGuard test shell" in safe_missing.text

    def test_symlink_index_is_not_a_build(self, api_settings: Settings, tmp_path: Path) -> None:
        outside = tmp_path / "private.html"
        outside.write_text("sensitive-canary")
        index = api_settings.ui_dist / "index.html"
        index.unlink()
        index.symlink_to(outside)
        with TestClient(create_app(api_settings), base_url="http://localhost:8765") as client:
            assert not m.HealthResponse.model_validate_json(
                client.get("/api/health").content
            ).ui_available
            _api_error(client.get("/", headers={"Accept": "text/html"}), 503, "ui_unavailable")

    def test_missing_build_preserves_api_and_reports_actionable_ui_503(
        self, api_settings: Settings, tmp_path: Path
    ) -> None:
        settings = Settings(db_path=api_settings.db_path, ui_dist=tmp_path / "missing UI")
        with TestClient(create_app(settings), base_url="http://localhost:8765") as client:
            assert not m.HealthResponse.model_validate_json(
                client.get("/api/health").content
            ).ui_available
            response = client.get("/nested/route", headers={"Accept": "text/html"})
            assert (
                "pnpm --dir ui build" in _api_error(response, 503, "ui_unavailable").error.message
            )
            assert client.post("/api/ingest", json={"traces": [_api_bundle()]}).status_code == 200
            assert m.TracePage.model_validate_json(client.get("/api/traces").content).total == 1
            _api_error(client.get("/assets/missing.js", headers={"Accept": "text/html"}), 404)

    @pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
    def test_unsupported_static_methods_never_receive_index(
        self, api_client: TestClient, method: str
    ) -> None:
        response = api_client.request(method, "/nested", json={}, headers={"Accept": "text/html"})
        _api_error(response, 405, "method_not_allowed")

    def test_real_built_assets_from_temporary_configuration_and_other_cwd(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import re

        built = Path(__file__).resolve().parents[1] / "ui" / "dist"
        root = tmp_path / "copied build with spaces"
        shutil.copytree(built, root)
        launch = tmp_path / "arbitrary launch directory"
        launch.mkdir()
        monkeypatch.chdir(launch)
        settings = Settings(db_path=tmp_path / "store.db", ui_dist=root)
        with TestClient(create_app(settings), base_url="http://localhost:8765") as client:
            index = client.get("/review/nested", headers={"Accept": "text/html"})
            assert index.status_code == 200 and index.headers["cache-control"] == "no-store"
            original = (root / "index.html").read_text()
            assert re.sub(
                r'<script type="application/json" id="traceguard-bootstrap">.*?</script>',
                "<!--traceguard-bootstrap-->", index.text,
            ) == original
            assets = re.findall(r'(?:src|href)="(/assets/[^\"]+)"', index.text)
            assert len(assets) >= 2
            assert '<script type="module" blocking="render"' in index.text
            assert '<link rel="modulepreload"' in index.text
            for asset in assets:
                response = client.get(asset)
                assert response.status_code == 200
                assert response.content == (root / asset.lstrip("/")).read_bytes()
                assert response.headers["x-content-type-options"] == "nosniff"
                assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


@pytest.fixture
def api_provider(monkeypatch: pytest.MonkeyPatch) -> Iterator[Harness]:
    harness = Harness()
    monkeypatch.setattr(judge_module, "_http_client", harness.client)
    yield harness
    assert all(client.is_closed for client in harness.clients)


def _api_judging_settings(settings: Settings, provider: str = "ollama") -> Settings:
    selected = configured(provider)
    return Settings.model_validate(
        {
            **selected.model_dump(),
            "db_path": settings.db_path,
            "ui_dist": settings.ui_dist,
            "gemini_api_key": selected.gemini_api_key,
            "groq_api_key": selected.groq_api_key,
        }
    )


def _stored_detail(store: Storage, index: int = 1) -> m.TraceDetail:
    detail = store.get_trace(f"{index:032x}")
    assert detail is not None
    return detail


def _cohort_query(run: m.JudgeRun) -> dict[str, str]:
    query = {"rubric_hash": run.rubric_hash, "provider": run.provider.value, "model": run.model}
    if run.resolved_model is not None:
        query["resolved_model"] = run.resolved_model
    return query


@pytest.fixture
def api_export_store(api_settings: Settings) -> Iterator[Storage]:
    store = Storage(api_settings.db_path)
    store.initialize()
    try:
        for index in range(1, 6):
            assert store.insert_bundle(
                m.TraceBundle.model_validate(_api_bundle(index, output="wrong"))
            )
            if index <= 2:
                store.save_review(
                    f"{index:032x}",
                    m.ReviewInput(
                        label="BAD",
                        corrected_output=f"correct {index} 🌱",
                        must_contain=[f"correct {index}", "🌱"],
                        must_not_contain=["wrong"],
                    ),
                )
            elif index <= 4:
                store.save_review(
                    f"{index:032x}", m.ReviewInput(label="BAD" if index == 3 else "GOOD")
                )
        yield store
    finally:
        store.close()


@pytest.fixture
def export_scratch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "export scratch"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    return root


@pytest.mark.usefixtures("api_offline")
class TestEvalAPI:
    @pytest.mark.parametrize("provider", ["gemini", "groq", "ollama"])
    def test_judge_uses_real_provider_parser_and_persists_exact_terminal_run(
        self, api_settings: Settings, api_provider: Harness, provider: str
    ) -> None:
        settings = _api_judging_settings(api_settings, provider)
        with TestClient(create_app(settings), base_url="http://localhost:8765") as client:
            assert client.post("/api/ingest", json={"traces": [_api_bundle()]}).status_code == 200
            response = client.post(
                f"/api/traces/{1:032x}/judge", json={"rubric": "  Check facts\r\nUse evidence  "}
            )
            assert response.status_code == 200
            run = m.JudgeRun.model_validate_json(response.content)
            assert run.provider.value == provider and run.status == "ok" and run.verdict == "FAIL"
            assert api_provider.order == [provider]
            assert run.rubric_text == "Check facts\nUse evidence"
            assert run.rubric_hash == hashlib.sha256(run.rubric_text.encode()).hexdigest()
            detail = m.TraceDetail.model_validate_json(client.get(f"/api/traces/{1:032x}").content)
            assert detail.review is None and detail.judge_runs == [run]
            assert (
                run.trace_hash == hashlib.sha256(build_judge_payload(detail).encode()).hexdigest()
            )
            assert "fixture-key" not in response.text

    def test_no_provider_returns_extended_503_and_persists_once(
        self, api_client: TestClient, api_provider: Harness
    ) -> None:
        assert api_client.post("/api/ingest", json={"traces": [_api_bundle()]}).status_code == 200
        response = api_client.post(f"/api/traces/{1:032x}/judge", json={"rubric": "Check facts"})
        assert response.status_code == 503
        failure = m.JudgeErrorResponse.model_validate_json(response.content)
        assert failure.error.code == failure.run.error_code == "remote_judging_disabled"
        assert failure.run.status == "unavailable" and failure.run.verdict is None
        assert failure.run.provider == failure.run.model == "none"
        detail = m.TraceDetail.model_validate_json(api_client.get(f"/api/traces/{1:032x}").content)
        assert detail.judge_runs == [failure.run] and not api_provider.requests
        assert (
            failure.run.trace_hash
            == hashlib.sha256(build_judge_payload(detail).encode()).hexdigest()
        )

    @pytest.mark.parametrize(
        "case,code",
        [
            ("rate_limit", "provider_rate_limited"),
            ("auth", "provider_auth"),
            ("server", "provider_server_error"),
            ("malformed_json", "invalid_json"),
            ("bad_decision", "invalid_response"),
            ("bad_envelope", "invalid_response"),
        ],
    )
    def test_provider_failures_have_extended_private_503_and_persist(
        self, api_settings: Settings, api_provider: Harness, case: str, code: str
    ) -> None:
        if case in {"rate_limit", "auth", "server"}:
            status = {"rate_limit": 429, "auth": 401, "server": 503}[case]
            api_provider.responses["ollama"] = httpx.Response(
                status, json={"error": "sensitive-canary"}
            )
        elif case == "bad_envelope":
            api_provider.responses["ollama"] = httpx.Response(
                200, json={"sensitive-canary": "invalid"}
            )
        else:
            content = (
                "sensitive-canary not JSON"
                if case == "malformed_json"
                else '{"verdict":"MAYBE","reason":"sensitive-canary"}'
            )
            api_provider.responses["ollama"] = reply("ollama", content)
        with TestClient(
            create_app(_api_judging_settings(api_settings)), base_url="http://localhost:8765"
        ) as client:
            assert client.post("/api/ingest", json={"traces": [_api_bundle()]}).status_code == 200
            response = client.post(f"/api/traces/{1:032x}/judge", json={"rubric": "Check facts"})
            assert response.status_code == 503 and "sensitive-canary" not in response.text
            failure = m.JudgeErrorResponse.model_validate_json(response.content)
            assert failure.error.code == failure.run.error_code == code
            assert failure.run.verdict is None and api_provider.order == ["ollama"]
            detail = m.TraceDetail.model_validate_json(client.get(f"/api/traces/{1:032x}").content)
            assert detail.judge_runs == [failure.run]

    @pytest.mark.parametrize(
        "body",
        [
            {},
            {"rubric": ""},
            {"rubric": "  \r\n"},
            {"rubric": "x" * 8001},
            {"rubric": "Check facts", "target": "sensitive-canary:fn"},
        ],
    )
    def test_invalid_judge_inputs_do_not_call_provider_or_persist(
        self, api_client: TestClient, api_provider: Harness, body: object
    ) -> None:
        assert api_client.post("/api/ingest", json={"traces": [_api_bundle()]}).status_code == 200
        _api_error(api_client.post(f"/api/traces/{1:032x}/judge", json=body), 422)
        assert not m.TraceDetail.model_validate_json(
            api_client.get(f"/api/traces/{1:032x}").content
        ).judge_runs
        assert not api_provider.requests

    def test_missing_judge_trace_does_not_call_provider(
        self, api_client: TestClient, api_provider: Harness
    ) -> None:
        _api_error(
            api_client.post(f"/api/traces/{1:032x}/judge", json={"rubric": "Check facts"}), 404
        )
        assert not api_provider.requests

    def test_unexpected_provider_bug_is_a_private_500_without_fabricated_run(
        self, api_settings: Settings, api_provider: Harness
    ) -> None:
        api_provider.responses["ollama"] = RuntimeError("sensitive-canary")
        with TestClient(
            create_app(_api_judging_settings(api_settings)),
            base_url="http://localhost:8765",
            raise_server_exceptions=False,
        ) as client:
            assert client.post("/api/ingest", json={"traces": [_api_bundle()]}).status_code == 200
            _api_error(
                client.post(f"/api/traces/{1:032x}/judge", json={"rubric": "Check facts"}),
                500,
                "internal_error",
            )
            assert not m.TraceDetail.model_validate_json(
                client.get(f"/api/traces/{1:032x}").content
            ).judge_runs
            assert api_provider.order == ["ollama"]

    def test_judge_rubric_reason_and_persisted_history_are_private(
        self, api_settings: Settings, api_provider: Harness
    ) -> None:
        api_provider.responses["ollama"] = reply(
            "ollama",
            json.dumps(
                {
                    "verdict": "PASS",
                    "reason": "sensitive-canary@example.com /Users/private/judge.txt",
                }
            ),
        )
        with TestClient(
            create_app(_api_judging_settings(api_settings)), base_url="http://localhost:8765"
        ) as client:
            assert (
                client.post(
                    "/api/ingest",
                    json={"traces": [_api_bundle(output="sensitive-canary@example.com")]},
                ).status_code
                == 200
            )
            response = client.post(
                f"/api/traces/{1:032x}/judge",
                json={"rubric": "Check sensitive-canary@example.com /Users/private/rubric.txt"},
            )
            run = m.JudgeRun.model_validate_json(response.content)
            assert response.status_code == 200
            assert "sensitive-canary" not in response.text and "/Users/private" not in response.text
            detail_response = client.get(f"/api/traces/{1:032x}")
            assert "sensitive-canary" not in detail_response.text
            assert m.TraceDetail.model_validate_json(detail_response.content).judge_runs == [run]
            assert run.rubric_hash == hashlib.sha256(run.rubric_text.encode()).hexdigest()

    def test_concurrent_judgments_each_persist_one_distinct_run(
        self, api_settings: Settings, api_provider: Harness, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        ready = asyncio.Event()

        async def handle(request: httpx.Request) -> httpx.Response:
            api_provider.requests.append(request)
            if len(api_provider.requests) == 4:
                ready.set()
            await asyncio.wait_for(ready.wait(), 5)
            return reply("ollama")

        monkeypatch.setattr(api_provider, "handle", handle)
        with TestClient(
            create_app(_api_judging_settings(api_settings)), base_url="http://localhost:8765"
        ) as client:
            assert client.post("/api/ingest", json={"traces": [_api_bundle()]}).status_code == 200

            def request_judge(index: int) -> m.JudgeRun:
                response = client.post(
                    f"/api/traces/{1:032x}/judge", json={"rubric": "Check facts"}
                )
                assert response.status_code == 200
                return m.JudgeRun.model_validate_json(response.content)

            with ThreadPoolExecutor(max_workers=4) as executor:
                runs = list(executor.map(request_judge, range(4)))
            assert len({run.id for run in runs}) == len(api_provider.requests) == 4
            stored = m.TraceDetail.model_validate_json(client.get(f"/api/traces/{1:032x}").content)
            assert {run.id for run in stored.judge_runs} == {run.id for run in runs}
            assert len(stored.judge_runs) == 4

    def test_cancelled_judge_closes_provider_and_does_not_fabricate_terminal_run(
        self, api_settings: Settings, api_provider: Harness
    ) -> None:
        api_provider.wait = True
        app = create_app(_api_judging_settings(api_settings))
        with TestClient(app, base_url="http://localhost:8765") as client:
            assert client.post("/api/ingest", json={"traces": [_api_bundle()]}).status_code == 200

            async def cancel() -> None:
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://localhost:8765"
                ) as caller:
                    task = asyncio.create_task(
                        caller.post(f"/api/traces/{1:032x}/judge", json={"rubric": "Check facts"})
                    )
                    await asyncio.wait_for(api_provider.entered.wait(), 5)
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task

            asyncio.run(cancel())
            assert api_provider.order == ["ollama"]
            assert all(connection.is_closed for connection in api_provider.clients)
            assert not m.TraceDetail.model_validate_json(
                client.get(f"/api/traces/{1:032x}").content
            ).judge_runs

    def test_calibration_golden_case_is_stored_only_and_returns_cohort(
        self, api_settings: Settings, api_provider: Harness
    ) -> None:
        store = Storage(api_settings.db_path)
        store.initialize()
        try:
            for index in range(1, 21):
                store.insert_bundle(m.TraceBundle.model_validate(_api_bundle(index)))
                label = "BAD" if index <= 10 else "GOOD"
                verdict = m.JudgeVerdict.FAIL if index <= 8 or index == 20 else m.JudgeVerdict.PASS
                store.save_review(f"{index:032x}", m.ReviewInput(label=label))
                run = calibration_run(_stored_detail(store, index), index=index, verdict=verdict)
                store.save_judge_run(run)
            with TestClient(
                create_app(_api_judging_settings(api_settings), store),
                base_url="http://localhost:8765",
            ) as client:
                response = client.get("/api/calibration", params=_cohort_query(run))
                assert response.status_code == 200
                report = m.CalibrationReport.model_validate_json(response.content)
                assert (report.n, report.tp, report.fn, report.tn, report.fp) == (20, 8, 2, 9, 1)
                for name, expected in {
                    "recall": 0.8,
                    "specificity": 0.9,
                    "precision": 8 / 9,
                    "accuracy": 0.85,
                    "f1": 16 / 19,
                    "kappa": 0.7,
                }.items():
                    assert getattr(report, name) == pytest.approx(expected)
                assert report.cohort == m.CalibrationCohort.model_validate(_cohort_query(run))
                assert report.excluded_count == 0 and report.warnings == ["sample_size_below_30"]
                assert not api_provider.requests
        finally:
            store.close()

    def test_calibration_uses_latest_fresh_success_and_exact_resolved_cohort(
        self, api_settings: Settings, api_export_store: Storage, api_provider: Harness
    ) -> None:
        store = api_export_store
        detail = _stored_detail(store)
        baseline = calibration_run(detail, index=1, verdict=m.JudgeVerdict.PASS)
        successful = calibration_run(
            detail, index=2, created_at=baseline.created_at + timedelta(seconds=1)
        )
        stale = calibration_run(
            detail,
            index=3,
            verdict=m.JudgeVerdict.PASS,
            created_at=baseline.created_at + timedelta(seconds=2),
        )
        stale = m.JudgeRun.model_validate({**stale.model_dump(), "trace_hash": "0" * 64})
        failed = calibration_run(
            detail,
            index=4,
            status=m.JudgeStatus.ERROR,
            created_at=baseline.created_at + timedelta(seconds=3),
        )
        unresolved = calibration_run(detail, index=5, resolved_model=None)
        other_model = calibration_run(_stored_detail(store, 2), index=6, model="other-model")
        for run in (baseline, successful, stale, failed, unresolved, other_model):
            store.save_judge_run(run)
        store.save_judge_run(calibration_run(_stored_detail(store, 5), index=7))
        with TestClient(
            create_app(_api_judging_settings(api_settings), store), base_url="http://localhost:8765"
        ) as client:
            for run in (successful, unresolved, other_model):
                response = client.get("/api/calibration", params=_cohort_query(run))
                assert response.status_code == 200
                report = m.CalibrationReport.model_validate_json(response.content)
                assert (report.n, report.tp, report.excluded_count) == (1, 1, 3)
                assert (
                    report.cohort is not None and report.cohort.resolved_model == run.resolved_model
                )
                assert "sample_size_below_30" in report.warnings and report.specificity is None
            query = {**_cohort_query(successful), "rubric_hash": "f" * 64}
            empty = m.CalibrationReport.model_validate_json(
                client.get("/api/calibration", params=query).content
            )
            assert empty.n == 0 and empty.excluded_count == 4
            assert all(
                getattr(empty, name) is None
                for name in ("recall", "specificity", "precision", "accuracy", "f1", "kappa")
            )
            assert "no_samples" in empty.warnings and not api_provider.requests

    @pytest.mark.parametrize(
        "query",
        [
            {},
            {"rubric_hash": "sensitive-canary"},
            {"rubric_hash": "a" * 64, "provider": "none", "model": "none"},
            {"rubric_hash": "a" * 64, "provider": "ollama", "model": ""},
            {"rubric_hash": "a" * 64, "provider": "invalid", "model": "model"},
            {"rubric_hash": "a" * 64, "provider": "ollama", "model": "model", "resolved_model": ""},
            {
                "rubric_hash": "a" * 64,
                "provider": "ollama",
                "model": "model",
                "target": "sensitive-canary",
            },
        ],
    )
    def test_calibration_requires_valid_explicit_cohort_without_calls(
        self, api_client: TestClient, api_provider: Harness, query: dict[str, str]
    ) -> None:
        _api_error(api_client.get("/api/calibration", params=query), 422, "validation_error")
        assert not api_provider.requests

    def test_judge_503_openapi_documents_the_extended_error(self, api_client: TestClient) -> None:
        assert isinstance(api_client.app, FastAPI)
        schema = api_client.app.openapi()
        response = schema["paths"]["/api/traces/{trace_id}/judge"]["post"]["responses"]["503"]
        assert response["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/JudgeErrorResponse"
        }


@pytest.mark.usefixtures("api_offline")
class TestExportAPI:
    def test_download_openapi_media_types_and_count_headers(self, api_client: TestClient) -> None:
        assert isinstance(api_client.app, FastAPI)
        paths = api_client.app.openapi()["paths"]
        for kind, media in (("tests", "text/x-python"), ("dataset", "application/x-ndjson")):
            schema = paths[f"/api/export/{kind}"]["post"]["responses"]["200"]
            assert set(schema["content"]) == {media}
            assert set(schema["headers"]) == {
                "Content-Disposition",
                "X-TraceGuard-Written",
                "X-TraceGuard-Skipped",
            }

    @pytest.mark.parametrize("kind", ["tests", "dataset"])
    def test_real_downloads_counts_standalone_execution_and_jsonl(
        self,
        api_settings: Settings,
        api_export_store: Storage,
        export_scratch: Path,
        tmp_path: Path,
        kind: str,
    ) -> None:
        with TestClient(
            create_app(api_settings, api_export_store), base_url="http://localhost:8765"
        ) as client:
            response = client.post(
                f"/api/export/{kind}",
                json={"trace_ids": None},
                headers={"Origin": "http://localhost:5173"},
            )
            assert response.status_code == 200
            assert response.headers["X-TraceGuard-Written"] == "2"
            assert response.headers["X-TraceGuard-Skipped"] == "2"
            assert response.headers["cache-control"] == "no-store"
            exposed = response.headers["access-control-expose-headers"].lower()
            assert all(
                header in exposed
                for header in (
                    "content-disposition",
                    "x-traceguard-written",
                    "x-traceguard-skipped",
                )
            )
            if kind == "tests":
                assert response.headers["content-type"].startswith("text/x-python")
                assert (
                    response.headers["content-disposition"]
                    == 'attachment; filename="test_traceguard_regressions.py"'
                )
                downloaded = tmp_path / "standalone downloaded tests"
                downloaded.mkdir()
                path = downloaded / "test_downloaded.py"
                path.write_bytes(response.content)
                result = run_generated(path)
                assert result.returncode == 0 and "2 passed" in result.stdout, (
                    result.stdout + result.stderr
                )
            else:
                assert response.headers["content-type"] == "application/x-ndjson"
                assert (
                    response.headers["content-disposition"]
                    == 'attachment; filename="traceguard-golden.jsonl"'
                )
                rows = [json.loads(line) for line in response.content.splitlines()]
                assert [row["trace_id"] for row in rows] == [f"{index:032x}" for index in (1, 2)]
                assert all(row["schema_version"] == 1 and row["label"] == "BAD" for row in rows)
            repeated = client.post(f"/api/export/{kind}", json={})
            assert repeated.status_code == 200 and repeated.content == response.content
        assert list(export_scratch.iterdir()) == []

    @pytest.mark.parametrize("kind", ["tests", "dataset"])
    @pytest.mark.parametrize(
        "selection,status",
        [
            ([], 422),
            ([f"{1:032x}"] * 2, 422),
            ([f"{index:032x}" for index in range(101)], 422),
            ([f"{99:032x}"], 404),
            ([f"{1:032x}", f"{99:032x}"], 404),
            ([f"{3:032x}"], 422),
            ([f"{4:032x}"], 422),
            ([f"{5:032x}"], 422),
            (["../../sensitive-canary"], 422),
        ],
    )
    def test_invalid_unknown_and_ineligible_selection_has_safe_envelope_and_no_artifact(
        self,
        api_settings: Settings,
        api_export_store: Storage,
        export_scratch: Path,
        kind: str,
        selection: list[str],
        status: int,
    ) -> None:
        with TestClient(
            create_app(api_settings, api_export_store), base_url="http://localhost:8765"
        ) as client:
            _api_error(client.post(f"/api/export/{kind}", json={"trace_ids": selection}), status)
        assert list(export_scratch.iterdir()) == []

    @pytest.mark.parametrize("field", ["out", "destination", "filename", "path", "target", "force"])
    def test_paths_targets_and_other_unknown_fields_are_never_accepted(
        self, api_client: TestClient, field: str
    ) -> None:
        for kind in ("tests", "dataset"):
            _api_error(
                api_client.post(
                    f"/api/export/{kind}", json={"trace_ids": None, field: "sensitive-canary"}
                ),
                422,
            )

    def test_selected_mixed_records_use_shared_skip_rules(
        self, api_settings: Settings, api_export_store: Storage
    ) -> None:
        with TestClient(
            create_app(api_settings, api_export_store), base_url="http://localhost:8765"
        ) as client:
            response = client.post(
                "/api/export/dataset", json={"trace_ids": [f"{5:032x}", f"{1:032x}", f"{4:032x}"]}
            )
            assert response.status_code == 200
            assert (
                response.headers["X-TraceGuard-Written"] == "1"
                and response.headers["X-TraceGuard-Skipped"] == "2"
            )
            assert json.loads(response.content)["trace_id"] == f"{1:032x}"

    @pytest.mark.parametrize("kind", ["tests", "dataset"])
    def test_empty_database_export_is_explicit_422(self, api_client: TestClient, kind: str) -> None:
        _api_error(
            api_client.post(f"/api/export/{kind}", json={"trace_ids": None}),
            422,
            "export_validation_error",
        )

    def test_raw_legacy_secrets_are_scrubbed_and_code_like_content_stays_inert(
        self, api_settings: Settings, api_export_store: Storage, tmp_path: Path
    ) -> None:
        import sqlite3

        secret = "sk-proj-" + "private_canary_" * 4
        email = "sensitive-canary@example.com"
        correction = 'correct 1 🌱\n__import__("pathlib").Path("injected").touch()'
        with sqlite3.connect(api_export_store.path) as connection:
            connection.execute(
                "UPDATE traces SET output=?, user_input=?, name=? WHERE trace_id=?",
                (
                    json.dumps("wrong " + secret + " " + email),
                    json.dumps({"API_KEY": secret, "email": email, "question": "fictional"}),
                    "../../private\r\nContent-Disposition: bad-filename",
                    f"{1:032x}",
                ),
            )
            connection.execute(
                "UPDATE reviews SET corrected_output=? WHERE trace_id=?", (correction, f"{1:032x}")
            )
        with TestClient(
            create_app(api_settings, api_export_store), base_url="http://localhost:8765"
        ) as client:
            for kind in ("tests", "dataset"):
                response = client.post(f"/api/export/{kind}", json={"trace_ids": [f"{1:032x}"]})
                assert response.status_code == 200
                assert (
                    secret.encode() not in response.content
                    and email.encode() not in response.content
                )
                assert b"[REDACTED]" in response.content
                assert "bad-filename" not in str(response.headers)
                if kind == "tests":
                    path = tmp_path / "test_inert.py"
                    path.write_bytes(response.content)
                    result = run_generated(path)
                    assert result.returncode == 0 and "1 passed" in result.stdout
                    assert not (tmp_path / "injected").exists()
                else:
                    assert json.loads(response.content)["corrected_output"] == correction

    @pytest.mark.parametrize("kind", ["tests", "dataset"])
    def test_response_interruption_cannot_leave_export_files(
        self, api_settings: Settings, api_export_store: Storage, export_scratch: Path, kind: str
    ) -> None:
        app = create_app(api_settings, api_export_store)
        with TestClient(app, base_url="http://localhost:8765"):
            with pytest.raises(asyncio.CancelledError):
                asyncio.run(
                    _raw_api_request(
                        app,
                        [b'{"trace_ids":null}'],
                        path=f"/api/export/{kind}",
                        interrupt_send=True,
                    )
                )
        assert list(export_scratch.iterdir()) == []

    @pytest.mark.parametrize("kind", ["tests", "dataset"])
    def test_real_temporary_directory_failure_is_a_private_503(
        self,
        api_settings: Settings,
        api_export_store: Storage,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        kind: str,
    ) -> None:
        bad_root = tmp_path / "sensitive-canary-not-a-directory"
        bad_root.write_text("preserve")
        monkeypatch.setattr(tempfile, "tempdir", str(bad_root))
        with TestClient(
            create_app(api_settings, api_export_store), base_url="http://localhost:8765"
        ) as client:
            _api_error(
                client.post(f"/api/export/{kind}", json={"trace_ids": None}),
                503,
                "export_unavailable",
            )
        assert bad_root.read_text() == "preserve"

    def test_concurrent_exports_are_isolated_and_cleaned(
        self, api_settings: Settings, api_export_store: Storage, export_scratch: Path
    ) -> None:
        with TestClient(
            create_app(api_settings, api_export_store), base_url="http://localhost:8765"
        ) as client:

            def download(index: int) -> bytes:
                response = client.post("/api/export/dataset", json={"trace_ids": [f"{index:032x}"]})
                assert (
                    response.status_code == 200
                    and json.loads(response.content)["trace_id"] == f"{index:032x}"
                )
                return response.content

            with ThreadPoolExecutor(max_workers=4) as executor:
                contents = list(executor.map(download, [1, 2, 1, 2]))
            assert contents[0] == contents[2] and contents[1] == contents[3]
            assert contents[0] != contents[1]
        assert list(export_scratch.iterdir()) == []


@pytest.fixture
def cli_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "CLI work tree with spaces"
    root.mkdir()
    monkeypatch.chdir(root)
    return root


def _cli_db(root: Path) -> Path:
    return root / "DB folder" / "traces.db"


def _cli_run(
    root: Path,
    args: Sequence[str],
    *,
    input: str | bytes | None = None,
    env: dict[str, str | None] | None = None,
) -> Result:
    return CliRunner().invoke(cli.app, ["--db", str(_cli_db(root)), *args], input=input, env=env)


@contextmanager
def _cli_records(root: Path) -> Iterator[Storage]:
    store = Storage(_cli_db(root))
    store.initialize()
    try:
        yield store
    finally:
        store.close()


def _cli_jsonl(format: str = "otlp", *, identity: int = 1, name: str = "synthetic") -> str:
    if format == "otlp":
        events: list[dict[str, object]] = [
            {
                "resourceSpans": [
                    {
                        "scopeSpans": [
                            {
                                "spans": [
                                    {
                                        "traceId": f"{identity:032x}",
                                        "spanId": f"{identity:016x}",
                                        "name": name,
                                        "startTimeUnixNano": "1735689600000000000",
                                        "endTimeUnixNano": "1735689601000000000",
                                        "attributes": [],
                                    }
                                ]
                            }
                        ]
                    }
                ]
            }
        ]
    elif format == "gemini":
        events = [
            {"type": "init", "session_id": "cli-session", "timestamp": "2026-12-06T00:00:00Z"},
            {"type": "message", "role": "user", "content": "fictional question"},
            {"type": "message", "role": "assistant", "content": "fictional answer"},
            {
                "type": "result",
                "status": "success",
                "stats": {"input_tokens": 2, "output_tokens": 3},
                "timestamp": "2026-12-06T00:00:01Z",
            },
        ]
    else:
        events = [
            {"type": "thread.started", "thread_id": "cli-thread"},
            {"type": "turn.started", "turn_id": "cli-turn", "timestamp": "2026-12-06T00:00:00Z"},
            {
                "type": "item.completed",
                "item": {"id": "user", "type": "user_message", "text": "fictional question"},
            },
            {
                "type": "item.completed",
                "item": {"id": "reply", "type": "agent_message", "text": "fictional answer"},
            },
            {
                "type": "turn.completed",
                "usage": {"input_tokens": 2, "output_tokens": 3},
                "timestamp": "2026-12-06T00:00:01Z",
            },
        ]
    return "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events)


@pytest.mark.usefixtures("api_offline")
class TestCLI:
    @pytest.mark.parametrize(
        "command",
        [None, "ingest", "ui", "calibrate", "export-tests", "export-dataset", "seed", "doctor"],
    )
    def test_all_help_paths_work_with_invalid_environment_and_without_io(
        self, cli_root: Path, monkeypatch: pytest.MonkeyPatch, command: str | None
    ) -> None:
        def forbidden(*args: object, **kwargs: object) -> NoReturn:
            raise AssertionError("Help must not initialize storage or providers")

        monkeypatch.setattr(cli, "get_storage", forbidden)
        (cli_root / ".env").write_text("malformed dotenv content sensitive-canary\n")
        arguments = [command, "--help"] if command is not None else ["--help"]
        result = _cli_run(cli_root, arguments, env={"TRACEGUARD_PORT": "sensitive-canary"})
        assert result.exit_code == 0, result.output
        assert "sensitive-canary" not in result.output and not _cli_db(cli_root).exists()

    def test_console_entry_and_repeated_imports_are_safe(self, cli_root: Path) -> None:
        code = """
import importlib
import socket
import sqlite3
import sys
from typing import NoReturn
from typer.testing import CliRunner

def forbidden(*args: object, **kwargs: object) -> NoReturn:
    raise AssertionError("Unexpected DB or provider activity")

sqlite3.connect = forbidden
socket.socket.connect = forbidden
socket.getaddrinfo = forbidden
from traceguard import cli
for _ in range(2):
    importlib.reload(cli)
    assert CliRunner().invoke(cli.app, ["--help"]).exit_code == 0
assert "traceguard.evals.judge" not in sys.modules
sys.stdout.write("safe repeated imports and help\\n")
"""
        environment = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("TRACEGUARD_") and key not in {"GEMINI_API_KEY", "GROQ_API_KEY"}
        }
        environment["TRACEGUARD_DB_PATH"] = str(_cli_db(cli_root))
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=cli_root,
            env=environment,
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
        assert result.returncode == 0 and "safe repeated imports" in result.stdout, result.stderr
        assert not _cli_db(cli_root).exists()
        from importlib.metadata import distribution

        entries = distribution("traceguard").entry_points
        assert any(
            entry.group == "console_scripts"
            and entry.name == "traceguard"
            and entry.value == "traceguard.cli:app"
            for entry in entries
        )

    def test_seed_twice_and_preserve_review(self, cli_root: Path) -> None:
        first = _cli_run(cli_root, ["seed"])
        assert first.exit_code == 0, first.output
        assert m.IngestResult.model_validate_json(first.stdout).inserted == 15
        with _cli_records(cli_root) as store:
            trace_id = store.list_traces(limit=1).items[0].trace_id
            saved = store.save_review(trace_id, m.ReviewInput(label="GOOD", notes="human edit"))
        second = _cli_run(cli_root, ["seed"])
        assert second.exit_code == 0
        report = m.IngestResult.model_validate_json(second.stdout)
        assert (report.inserted, report.duplicates) == (0, 15)
        with _cli_records(cli_root) as store:
            detail = store.get_trace(trace_id)
            assert detail is not None and detail.review == saved
            assert store.list_traces().total == 15

    def test_explicit_dotenv_environment_and_root_db_precedence(self, cli_root: Path) -> None:
        (cli_root / ".env").write_text(
            'TRACEGUARD_DB_PATH="dotenv.db"\nTRACEGUARD_PORT=not-a-port\n'
        )
        override = cli_root / "environment.db"
        result = _cli_run(
            cli_root, ["seed"], env={"TRACEGUARD_DB_PATH": str(override), "TRACEGUARD_PORT": "9000"}
        )
        assert result.exit_code == 0, result.output
        assert (
            _cli_db(cli_root).exists()
            and not override.exists()
            and not (cli_root / "dotenv.db").exists()
        )
        (cli_root / ".env").write_text('TRACEGUARD_DB_PATH="dotenv.db"\n')
        result = CliRunner().invoke(cli.app, ["seed"])
        assert result.exit_code == 0 and (cli_root / "dotenv.db").exists()

    @pytest.mark.parametrize("format", ["otlp", "gemini", "codex"])
    @pytest.mark.parametrize("stdin", [False, True])
    def test_file_and_stdin_bom_ingestion_is_idempotent(
        self, cli_root: Path, format: str, stdin: bool
    ) -> None:
        content = "\ufeff" + _cli_jsonl(format)
        path = cli_root / "input file with spaces.jsonl"
        path.write_text(content, encoding="utf-8")
        args = ["ingest", "-" if stdin else str(path), "--format", format]
        first = _cli_run(cli_root, args, input=content if stdin else None)
        assert first.exit_code == 0, first.output
        assert m.IngestResult.model_validate_json(first.stdout).inserted == 1
        with _cli_records(cli_root) as store:
            trace_id = store.list_traces().items[0].trace_id
            saved = store.save_review(trace_id, m.ReviewInput(label="BAD", notes="keep"))
        duplicate = _cli_run(cli_root, args, input=content if stdin else None)
        assert duplicate.exit_code == 0, duplicate.output
        assert m.IngestResult.model_validate_json(duplicate.stdout).duplicates == 1
        with _cli_records(cli_root) as store:
            detail = store.get_trace(trace_id)
            assert detail is not None and detail.review == saved

    def test_malformed_partial_and_oversized_lines_are_bounded_and_private(
        self, cli_root: Path
    ) -> None:
        content = (
            "sensitive-canary invalid JSON\n"
            + "x" * (config.MAX_JSONL_LINE_BYTES + 10)
            + "\n"
            + _cli_jsonl()
        )
        result = _cli_run(cli_root, ["ingest", "-", "--format", "otlp"], input=content)
        assert result.exit_code == 0, result.output
        report = m.IngestResult.model_validate_json(result.stdout)
        assert report.inserted == 1 and len(report.warnings) == 2
        assert "line 1:" in result.stderr and "line 2:" in result.stderr
        assert "sensitive-canary" not in result.output

    @pytest.mark.parametrize(
        "content",
        ["", "\n", "sensitive-canary invalid\n", "[]\n", '{"unknown":"sensitive-canary"}\n'],
    )
    def test_no_usable_input_is_exit_two(self, cli_root: Path, content: str) -> None:
        result = _cli_run(cli_root, ["ingest", "-", "--format", "otlp"], input=content)
        assert result.exit_code == 2 and "sensitive-canary" not in result.output
        assert m.IngestResult.model_validate_json(result.stdout).inserted == 0

    def test_warning_count_and_stream_reads_are_bounded(self, cli_root: Path) -> None:
        result = _cli_run(
            cli_root, ["ingest", "-", "--format", "otlp"], input="invalid sensitive-canary\n" * 2005
        )
        assert result.exit_code == 2
        report = m.IngestResult.model_validate_json(result.stdout)
        assert len(report.warnings) == config.MAX_CONTAINER_ITEMS
        assert len(result.stderr.splitlines()) == config.MAX_CONTAINER_ITEMS + 1
        assert "sensitive-canary" not in result.output

        class BoundedStream(io.StringIO):
            def read(self, size: int = -1) -> str:
                raise AssertionError("The whole input must not be read")

            def readline(self, size: int = -1) -> str:
                assert 0 < size <= config.MAX_JSONL_LINE_BYTES + 1
                return super().readline(size)

        stream = BoundedStream("x" * (config.MAX_JSONL_LINE_BYTES + 10) + "\nvalid\n")
        lines = list(cli._lines(stream))
        assert len(lines) == 2 and lines[1] == "valid\n" and not stream.closed

    def test_ingest_conflict_reports_partial_progress(self, cli_root: Path) -> None:
        initial = _cli_run(
            cli_root, ["ingest", "-", "--format", "otlp"], input=_cli_jsonl(identity=1)
        )
        assert initial.exit_code == 0
        content = (
            _cli_jsonl(identity=2)
            + _cli_jsonl(identity=1, name="changed sensitive-canary")
            + _cli_jsonl(identity=3)
        )
        result = _cli_run(cli_root, ["ingest", "-", "--format", "otlp"], input=content)
        assert result.exit_code == 1 and "earlier records remain committed" in result.stderr
        report = m.IngestResult.model_validate_json(result.stdout)
        assert (report.inserted, report.duplicates) == (
            1,
            0,
        ) and "sensitive-canary" not in result.output
        with _cli_records(cli_root) as store:
            assert store.list_traces().total == 2

    def test_missing_input_and_invalid_utf8_are_input_errors(self, cli_root: Path) -> None:
        missing = _cli_run(
            cli_root, ["ingest", "missing-sensitive-canary.jsonl", "--format", "otlp"]
        )
        assert missing.exit_code == 2 and "sensitive-canary" not in missing.output
        assert not _cli_db(cli_root).exists()
        path = cli_root / "invalid.jsonl"
        path.write_bytes(b"\xff\n")
        invalid = _cli_run(cli_root, ["ingest", str(path), "--format", "otlp"])
        assert invalid.exit_code == 2 and "valid UTF-8" in invalid.stderr

    @pytest.mark.parametrize("command", ["export-tests", "export-dataset"])
    def test_export_default_force_and_real_artifacts(self, cli_root: Path, command: str) -> None:
        assert _cli_run(cli_root, ["seed"]).exit_code == 0
        first = _cli_run(cli_root, [command])
        assert first.exit_code == 0, first.output
        assert m.ExportReport.model_validate_json(first.stdout).written == 3
        path = cli_root / (
            "tests/generated/test_traceguard_regressions.py"
            if command == "export-tests"
            else "traceguard-golden.jsonl"
        )
        content = path.read_bytes()
        refused = _cli_run(cli_root, [command])
        assert (
            refused.exit_code == 2 and "--force" in refused.stderr and path.read_bytes() == content
        )
        forced = _cli_run(cli_root, [command, "--force"])
        assert forced.exit_code == 0 and path.read_bytes() == content
        if command == "export-tests":
            standalone = run_generated(path)
            assert standalone.returncode == 0 and "3 passed" in standalone.stdout
        else:
            rows = [json.loads(line) for line in content.splitlines()]
            assert len(rows) == 3 and all(row["schema_version"] == 1 for row in rows)
            assert [row["trace_id"] for row in rows] == sorted(row["trace_id"] for row in rows)

    @pytest.mark.parametrize("command", ["export-tests", "export-dataset"])
    def test_no_eligible_exports_and_unwritable_destinations(
        self, cli_root: Path, command: str
    ) -> None:
        output = cli_root / "preserved.py"
        output.write_bytes(b"preserve")
        empty = _cli_run(cli_root, [command, "--out", str(output), "--force"])
        assert empty.exit_code == 2 and output.read_bytes() == b"preserve"
        assert _cli_run(cli_root, ["seed"]).exit_code == 0
        parent = cli_root / "not a directory"
        parent.write_text("preserve")
        bad = _cli_run(cli_root, [command, "--out", str(parent / "output")])
        assert bad.exit_code == 1 and parent.read_text() == "preserve"
        assert list(cli_root.rglob("*.tmp")) == []

    @pytest.mark.parametrize(
        "args",
        [
            ["ingest"],
            ["ingest", "-", "--format", "unknown"],
            ["calibrate"],
            ["ui", "--host", "0.0.0.0"],
            ["ui", "--host", "example.com"],
            ["ui", "--port", "0"],
            ["ui", "--port", "65536"],
        ],
    )
    def test_invalid_arguments_exit_two_without_database(
        self, cli_root: Path, args: list[str]
    ) -> None:
        result = _cli_run(cli_root, args)
        assert result.exit_code == 2 and not _cli_db(cli_root).exists()

    def test_unavailable_database_is_an_operational_failure(self, cli_root: Path) -> None:
        parent = _cli_db(cli_root).parent
        parent.write_text("preserve")
        result = _cli_run(cli_root, ["seed"])
        assert result.exit_code == 1 and parent.read_text() == "preserve"

    @pytest.mark.parametrize("model", ["missing", "empty", "too_long"])
    def test_missing_or_invalid_rubric_is_exit_two(self, cli_root: Path, model: str) -> None:
        rubric = cli_root / "rubric.txt"
        if model != "missing":
            rubric.write_text("" if model == "empty" else "x" * 8001)
        result = _cli_run(cli_root, ["calibrate", "--rubric-file", str(rubric)])
        assert result.exit_code == 2 and not _cli_db(cli_root).exists()

    def test_offline_calibration_separates_cohorts_and_matches_scrubbed_rubric(
        self, cli_root: Path, api_provider: Harness
    ) -> None:
        rubric = cli_root / "rubric.txt"
        rubric.write_bytes(b"  Check facts\r\nUse /Users/private/context.txt  ")
        normalized = "Check facts\nUse [LOCAL_PATH]"
        with _cli_records(cli_root) as store:
            store.insert_bundle(m.TraceBundle.model_validate(_api_bundle()))
            store.save_review(f"{1:032x}", m.ReviewInput(label="BAD"))
            detail = _stored_detail(store)
            store.save_judge_run(calibration_run(detail, index=1, rubric=normalized))
            store.save_judge_run(
                calibration_run(detail, index=2, rubric=normalized, resolved_model=None)
            )
            store.save_judge_run(calibration_run(detail, index=3, rubric="other rubric"))
        result = _cli_run(
            cli_root,
            ["calibrate", "--rubric-file", str(rubric)],
            env={"TRACEGUARD_OLLAMA_MODEL": "fictional-local:installed"},
        )
        assert result.exit_code == 0, result.output
        reports = [m.CalibrationReport.model_validate(value) for value in json.loads(result.stdout)]
        assert len(reports) == 2 and all(report.n == 1 and report.tp == 1 for report in reports)
        assert {
            report.cohort.resolved_model for report in reports if report.cohort is not None
        } == {None, "fictional-local:installed"}
        assert not api_provider.requests
        with _cli_records(cli_root) as store:
            assert len(_stored_detail(store).judge_runs) == 3

    def test_run_judge_is_explicit_and_persists_one_result_per_reviewed_trace(
        self, cli_root: Path, api_provider: Harness
    ) -> None:
        assert _cli_run(cli_root, ["seed"]).exit_code == 0
        with _cli_records(cli_root) as store:
            reviewed = len(store.list_reviewed_traces())
        rubric = cli_root / "rubric.txt"
        rubric.write_text("Check facts")
        offline = _cli_run(cli_root, ["calibrate", "--rubric-file", str(rubric)])
        assert (
            offline.exit_code == 0
            and json.loads(offline.stdout) == []
            and not api_provider.requests
        )
        result = _cli_run(
            cli_root,
            ["calibrate", "--rubric-file", str(rubric), "--run-judge"],
            env={"TRACEGUARD_OLLAMA_MODEL": "fictional-local:installed"},
        )
        assert result.exit_code == 0, result.output
        reports = [m.CalibrationReport.model_validate(value) for value in json.loads(result.stdout)]
        assert len(reports) == 1 and reports[0].n == reviewed
        assert api_provider.order == ["ollama"] * reviewed
        with _cli_records(cli_root) as store:
            assert all(len(detail.judge_runs) == 1 for detail in store.list_reviewed_traces())

    def test_run_judge_does_not_enable_remote_access(
        self, cli_root: Path, api_provider: Harness
    ) -> None:
        assert _cli_run(cli_root, ["seed"]).exit_code == 0
        rubric = cli_root / "rubric.txt"
        rubric.write_text("Check facts")
        result = _cli_run(
            cli_root,
            ["calibrate", "--rubric-file", str(rubric), "--run-judge"],
            env={
                "GEMINI_API_KEY": "sensitive-canary-key",
                "TRACEGUARD_GEMINI_MODEL": configured("gemini").gemini_model,
            },
        )
        assert result.exit_code == 1 and json.loads(result.stdout) == []
        assert (
            "remote_judging_disabled" in result.stderr and "sensitive-canary" not in result.output
        )
        assert not api_provider.requests
        with _cli_records(cli_root) as store:
            assert all(
                len(detail.judge_runs) == 1 and detail.judge_runs[0].verdict is None
                for detail in store.list_reviewed_traces()
            )

    def test_doctor_offline_is_key_safe_and_preserves_records_and_schema(
        self, cli_root: Path, api_settings: Settings, api_provider: Harness
    ) -> None:
        import sqlite3

        assert _cli_run(cli_root, ["seed"]).exit_code == 0
        with sqlite3.connect(_cli_db(cli_root)) as connection:
            before = list(connection.iterdump())
        result = _cli_run(
            cli_root,
            ["doctor"],
            env={
                "TRACEGUARD_UI_DIST": str(api_settings.ui_dist),
                "GEMINI_API_KEY": "sensitive-canary-key",
                "GROQ_API_KEY": "sensitive-canary-key",
                "TRACEGUARD_ALLOW_REMOTE_JUDGE": "true",
                "TRACEGUARD_OLLAMA_MODEL": "fictional-local:installed",
            },
        )
        assert result.exit_code == 0, result.output
        report = json.loads(result.stdout)
        assert all(report["required_checks"].values())
        assert report["pragmas"] == {
            "journal_mode": "wal",
            "synchronous": 1,
            "foreign_keys": 1,
            "busy_timeout": 5000,
            "user_version": 2,
        }
        assert all(item["probe_status"] == "unchecked" for item in report["providers"])
        assert all(item["key_present"] for item in report["providers"][:2])
        assert "sensitive-canary" not in result.output and not api_provider.requests
        with sqlite3.connect(_cli_db(cli_root)) as connection:
            assert list(connection.iterdump()) == before
            assert not connection.execute(
                "SELECT name FROM sqlite_master WHERE name LIKE 'doctor_probe_%'"
            ).fetchall()

    def test_doctor_missing_optional_keys_are_warnings_but_missing_ui_fails(
        self, cli_root: Path, api_settings: Settings, api_provider: Harness
    ) -> None:
        result = _cli_run(
            cli_root, ["doctor"], env={"TRACEGUARD_UI_DIST": str(api_settings.ui_dist)}
        )
        assert result.exit_code == 0 and "optional API key missing" in result.stderr
        missing = _cli_run(
            cli_root, ["doctor"], env={"TRACEGUARD_UI_DIST": str(cli_root / "no build")}
        )
        assert (
            missing.exit_code == 1 and not json.loads(missing.stdout)["required_checks"]["ui_build"]
        )
        assert "pnpm --dir ui build" in missing.stderr and not api_provider.requests

    def test_doctor_database_failure_is_reported_without_paths(self, cli_root: Path) -> None:
        _cli_db(cli_root).parent.write_text("preserve")
        result = _cli_run(cli_root, ["doctor"])
        assert (
            result.exit_code == 1 and not json.loads(result.stdout)["required_checks"]["database"]
        )
        assert str(_cli_db(cli_root)) not in result.output

    def test_doctor_ping_calls_each_explicit_provider_once_with_synthetic_evidence(
        self, cli_root: Path, api_settings: Settings, api_provider: Harness
    ) -> None:
        with _cli_records(cli_root) as store:
            store.insert_bundle(
                m.TraceBundle.model_validate(_api_bundle(output="PRIVATE-TRACE-CANARY"))
            )
        result = _cli_run(
            cli_root,
            ["doctor", "--ping"],
            env={
                "TRACEGUARD_UI_DIST": str(api_settings.ui_dist),
                "TRACEGUARD_ALLOW_REMOTE_JUDGE": "true",
                "GEMINI_API_KEY": "fixture-key",
                "GROQ_API_KEY": "fixture-key",
                "TRACEGUARD_GEMINI_MODEL": configured("gemini").gemini_model,
                "TRACEGUARD_GROQ_MODEL": configured("groq").groq_model,
                "TRACEGUARD_OLLAMA_MODEL": "fictional-local:installed",
            },
        )
        assert result.exit_code == 0, result.output
        assert api_provider.order == ["gemini", "groq", "ollama"]
        assert all(
            check["probe_status"] == "passed" for check in json.loads(result.stdout)["providers"]
        )
        for request in api_provider.requests:
            assert (
                b"PRIVATE-TRACE-CANARY" not in request.content
                and b"Synthetic question" in request.content
            )
        with _cli_records(cli_root) as store:
            assert _stored_detail(store).judge_runs == [] and store.list_traces().total == 1

    @pytest.mark.parametrize("enabled", [False, True])
    def test_doctor_ping_never_substitutes_defaults_or_enables_egress(
        self, cli_root: Path, api_settings: Settings, api_provider: Harness, enabled: bool
    ) -> None:
        result = _cli_run(
            cli_root,
            ["doctor", "--ping"],
            env={
                "TRACEGUARD_UI_DIST": str(api_settings.ui_dist),
                "GEMINI_API_KEY": "sensitive-canary-key",
                "GROQ_API_KEY": "sensitive-canary-key",
                "TRACEGUARD_ALLOW_REMOTE_JUDGE": str(enabled).lower(),
            },
        )
        assert result.exit_code == 0 and not api_provider.requests
        assert "sensitive-canary" not in result.output
        assert all(
            item["probe_status"] == "unavailable" for item in json.loads(result.stdout)["providers"]
        )

    def test_doctor_ping_deadline_closes_transport(
        self,
        cli_root: Path,
        api_settings: Settings,
        api_provider: Harness,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        api_provider.wait = True
        monkeypatch.setattr(cli, "JUDGE_TIMEOUT_SECONDS", 0.02)
        result = _cli_run(
            cli_root,
            ["doctor", "--ping"],
            env={
                "TRACEGUARD_UI_DIST": str(api_settings.ui_dist),
                "TRACEGUARD_OLLAMA_MODEL": "fictional-local:installed",
            },
        )
        assert result.exit_code == 0, result.output
        assert api_provider.order == ["ollama"] and all(
            client.is_closed for client in api_provider.clients
        )
        check = json.loads(result.stdout)["providers"][2]
        assert (
            check["probe_status"] == "unavailable" and check["error_code"] == "deadline_exhausted"
        )

    def test_unexpected_provider_failure_is_sanitized_and_closes_resources(
        self, cli_root: Path, api_provider: Harness
    ) -> None:
        assert _cli_run(cli_root, ["seed"]).exit_code == 0
        rubric = cli_root / "rubric.txt"
        rubric.write_text("Check facts")
        api_provider.responses["ollama"] = RuntimeError("sensitive-canary")
        result = _cli_run(
            cli_root,
            ["calibrate", "--rubric-file", str(rubric), "--run-judge"],
            env={"TRACEGUARD_OLLAMA_MODEL": "fictional-local:installed"},
        )
        assert result.exit_code == 1 and "sensitive-canary" not in result.output
        assert all(client.is_closed for client in api_provider.clients)
        with _cli_records(cli_root) as store:
            assert all(detail.judge_runs == [] for detail in store.list_reviewed_traces())

    @pytest.mark.parametrize(
        "host,port,no_open",
        [("127.0.0.1", 9000, False), ("::1", 9001, False), ("localhost", 9002, True)],
    )
    def test_ui_only_binds_loopback_and_opens_after_startup(
        self,
        cli_root: Path,
        api_settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
        host: str,
        port: int,
        no_open: bool,
    ) -> None:
        import uvicorn

        events: list[str] = []
        applications: list[FastAPI] = []

        async def startup(
            server: uvicorn.Server, sockets: list[socket.socket] | None = None
        ) -> None:
            events.append("started")
            server.started = True

        def run(server: uvicorn.Server) -> None:
            assert server.config.host == host and server.config.port == port
            assert server.config.proxy_headers is False and server.config.access_log is False
            application = server.config.app
            assert isinstance(application, FastAPI)
            applications.append(application)

            async def serve() -> None:
                async with application.router.lifespan_context(application):
                    await server.startup()

            asyncio.run(serve())

        def open_browser(url: str) -> bool:
            assert events == ["started"]
            events.append(url)
            return True

        monkeypatch.setattr(uvicorn.Server, "startup", startup)
        monkeypatch.setattr(uvicorn.Server, "run", run)
        monkeypatch.setattr(cli.webbrowser, "open", open_browser)
        args = ["ui", "--host", host, "--port", str(port), *(["--no-open"] if no_open else [])]
        result = _cli_run(cli_root, args, env={"TRACEGUARD_UI_DIST": str(api_settings.ui_dist)})
        assert result.exit_code == 0, result.output
        url_host = "[::1]" if host == "::1" else host
        assert events == (["started"] if no_open else ["started", f"http://{url_host}:{port}"])
        with TestClient(applications[0], base_url=f"http://localhost:{port}") as client:
            assert (
                client.get(
                    "/api/health", headers={"Origin": f"http://localhost:{port}"}
                ).status_code
                == 200
            )

    @pytest.mark.parametrize("failure", ["port", "interrupt", "system_exit"])
    def test_ui_startup_failures_have_exit_one_without_browser(
        self, cli_root: Path, monkeypatch: pytest.MonkeyPatch, failure: str
    ) -> None:
        import uvicorn

        def run(server: uvicorn.Server) -> NoReturn:
            if failure == "interrupt":
                raise KeyboardInterrupt
            if failure == "system_exit":
                raise SystemExit(1)
            raise OSError("sensitive-canary port already in use")

        def forbidden(url: str) -> NoReturn:
            raise AssertionError("Browser must not open before startup")

        monkeypatch.setattr(uvicorn.Server, "run", run)
        monkeypatch.setattr(cli.webbrowser, "open", forbidden)
        result = _cli_run(cli_root, ["ui"])
        assert result.exit_code == 1 and "sensitive-canary" not in result.output

    def test_missing_ui_does_not_prevent_api_startup(
        self, cli_root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import uvicorn

        started: list[bool] = []

        def run(server: uvicorn.Server) -> None:
            assert isinstance(server.config.app, FastAPI)
            with TestClient(server.config.app, base_url="http://localhost:8765") as client:
                health = m.HealthResponse.model_validate_json(client.get("/api/health").content)
                assert not health.ui_available
                assert client.get("/api/traces").status_code == 200
                started.append(True)

        monkeypatch.setattr(uvicorn.Server, "run", run)
        result = _cli_run(
            cli_root, ["ui", "--no-open"], env={"TRACEGUARD_UI_DIST": str(cli_root / "missing")}
        )
        assert result.exit_code == 0 and started == [True]
        assert "pnpm --dir ui build" in result.stderr and "API remains available" in result.stderr

    def test_windows_relative_paths_on_available_platform(self, cli_root: Path) -> None:
        folder = cli_root / "input folder"
        folder.mkdir()
        (folder / "capture.jsonl").write_text(_cli_jsonl())
        result = _cli_run(cli_root, ["ingest", r"input folder\capture.jsonl", "--format", "otlp"])
        assert result.exit_code == 0, result.output
        if os.name != "nt":
            foreign = _cli_run(
                cli_root, ["export-dataset", "--out", r"C:\private\sensitive-canary.jsonl"]
            )
            assert foreign.exit_code == 2 and "sensitive-canary" not in foreign.output

    @pytest.mark.parametrize("case", ["rate_limit", "unknown_model"])
    def test_doctor_unavailable_probe_is_specific_private_and_optional(
        self, cli_root: Path, api_settings: Settings, api_provider: Harness, case: str
    ) -> None:
        environment = {"TRACEGUARD_UI_DIST": str(api_settings.ui_dist)}
        if case == "rate_limit":
            environment["TRACEGUARD_OLLAMA_MODEL"] = "fictional-local:installed"
            api_provider.responses["ollama"] = httpx.Response(
                429, json={"error": "sensitive-canary"}
            )
        else:
            environment.update(
                {
                    "TRACEGUARD_ALLOW_REMOTE_JUDGE": "true",
                    "GEMINI_API_KEY": "sensitive-canary",
                    "TRACEGUARD_GEMINI_MODEL": "unverified-model",
                }
            )
        result = _cli_run(cli_root, ["doctor", "--ping"], env=environment)
        assert result.exit_code == 0 and "sensitive-canary" not in result.output
        checks = json.loads(result.stdout)["providers"]
        check = checks[2] if case == "rate_limit" else checks[0]
        assert check["probe_status"] == "unavailable"
        assert check["error_code"] == (
            "provider_rate_limited" if case == "rate_limit" else "model_not_preflighted"
        )
        assert api_provider.order == (["ollama"] if case == "rate_limit" else [])

    @pytest.mark.parametrize(
        "args,code",
        [
            (["seed"], 0),
            (["export-tests"], 2),
            (["ingest", "-", "--format", "otlp"], 2),
            (["doctor"], 0),
        ],
    )
    def test_owned_store_is_closed_on_success_and_failure(
        self,
        cli_root: Path,
        api_settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
        args: list[str],
        code: int,
    ) -> None:
        original = Storage.close
        closed: list[Path] = []

        def close(storage: Storage) -> None:
            original(storage)
            closed.append(storage.path)

        monkeypatch.setattr(Storage, "close", close)
        result = _cli_run(
            cli_root,
            args,
            input="invalid\n",
            env={
                "TRACEGUARD_UI_DIST": str(api_settings.ui_dist),
            },
        )
        assert result.exit_code == code, result.output
        assert closed == [_cli_db(cli_root)]


@pytest.mark.usefixtures("api_offline")
class TestPhase4Audit:
    @pytest.mark.parametrize(
        "method,path,allowed",
        [
            ("GET", "/api/export/tests", "POST"),
            ("GET", "/api/export/dataset", "POST"),
            ("GET", f"/api/traces/{1:032x}/judge", "POST"),
            ("GET", f"/api/traces/{1:032x}/review", "PUT"),
            ("POST", "/api/health", "GET"),
            ("PUT", "/api/ingest", "POST"),
            ("HEAD", "/api/health", "GET"),
        ],
    )
    def test_wrong_api_methods_are_405_with_allow_header(
        self, api_client: TestClient, method: str, path: str, allowed: str
    ) -> None:
        response = api_client.request(method, path, json={})
        assert response.status_code == 405 and response.headers["allow"] == allowed
        if method != "HEAD":
            _api_error(response, 405, "method_not_allowed")

    @pytest.mark.parametrize("method", ["GET", "POST", "PUT", "DELETE", "OPTIONS", "HEAD"])
    @pytest.mark.parametrize("path", ["/api", "/api/unknown"])
    def test_unknown_api_paths_are_404_for_every_method(
        self, api_client: TestClient, method: str, path: str
    ) -> None:
        response = api_client.request(method, path, json={})
        assert response.status_code == 404
        if method != "HEAD":
            _api_error(response, 404, "not_found")

    def test_default_cli_calibration_never_calls_judge_engine(
        self, cli_root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        rubric = cli_root / "rubric.txt"
        rubric.write_text("  Check facts\r\n")
        with _cli_records(cli_root) as store:
            store.insert_bundle(m.TraceBundle.model_validate(_api_bundle()))
            store.save_review(f"{1:032x}", m.ReviewInput(label="BAD"))
            store.save_judge_run(calibration_run(_stored_detail(store)))

        async def forbidden(*args: object, **kwargs: object) -> NoReturn:
            raise AssertionError("Default calibration must not invoke the judge engine")

        monkeypatch.setattr(judge_module, "judge_trace", forbidden)
        result = _cli_run(cli_root, ["calibrate", "--rubric-file", str(rubric)])
        assert result.exit_code == 0, result.output
        reports = [m.CalibrationReport.model_validate(value) for value in json.loads(result.stdout)]
        assert len(reports) == 1 and reports[0].n == reports[0].tp == 1

    def test_started_response_failures_do_not_expose_original_exception(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        from traceguard import server

        async def failed(scope: Scope, receive: Receive, send: Send) -> None:
            await send({"type": "http.response.start", "status": 200, "headers": []})
            raise RuntimeError("sensitive-canary original exception")

        guarded = server._LocalSecurity(failed, origins=())
        with pytest.raises(RuntimeError, match="HTTP response interrupted") as caught:
            asyncio.run(_raw_api_request(guarded, [b"{} "]))
        assert "sensitive-canary" not in "".join(traceback.format_exception(caught.value))
        assert "sensitive-canary" not in caplog.text

    def test_schema_errors_do_not_log_sensitive_validation_payloads(
        self, api_client: TestClient, caplog: pytest.LogCaptureFixture
    ) -> None:
        response = api_client.post(
            "/api/ingest",
            json={
                "traces": [_api_bundle(output="sensitive-canary")],
                "unknown": "sensitive-canary@example.com",
            },
        )
        _api_error(response, 422, "validation_error")
        assert "sensitive-canary" not in caplog.text


@pytest.mark.usefixtures("api_offline", "sqlite_lifecycle")
def test_phase6_concurrent_sdk_roots_and_http_reviews_share_one_pool(
    api_settings: Settings,
    caplog: pytest.LogCaptureFixture,
    sqlite_lifecycle: list[sqlite3.Connection],
) -> None:
    store = Storage(api_settings.db_path)
    store.initialize()
    barrier = Barrier(8)

    @trace_span("shared pool child", kind="tool")
    def child(value: int) -> int:
        record_usage(3, 4)
        return value + 1

    @trace_span("shared pool root", kind="agent")
    def root(value: int) -> int:
        barrier.wait(timeout=10)
        record_usage(1, 2)
        return child(value)

    configure_tracing(store)
    try:
        with TestClient(
            create_app(api_settings, store), base_url="http://localhost:8765"
        ) as client:

            def capture_and_review(value: int) -> str:
                assert root(value) == value + 1
                candidates = [
                    store.get_trace(item.trace_id)
                    for item in store.list_traces(q="shared pool root").items
                ]
                captured = next(
                    detail
                    for detail in candidates
                    if detail is not None and detail.trace.user_input == {"value": value}
                )
                assert captured is not None
                response = client.put(
                    f"/api/traces/{captured.trace.trace_id}/review",
                    json={"label": "GOOD", "notes": f"worker {value}"},
                )
                assert response.status_code == 200
                return captured.trace.trace_id

            with ThreadPoolExecutor(max_workers=8) as executor:
                identities = list(executor.map(capture_and_review, range(8)))
            assert len(set(identities)) == 8
            assert 1 <= len(sqlite_lifecycle) <= 4
            page = m.TracePage.model_validate_json(client.get("/api/traces").content)
            assert page.total == 8 and all(item.review_label == "GOOD" for item in page.items)
            for value, identity in enumerate(identities):
                detail = m.TraceDetail.model_validate_json(
                    client.get(f"/api/traces/{identity}").content
                )
                assert detail.trace.user_input == {"value": value}
                assert detail.trace.output == value + 1 and len(detail.spans) == 2
                assert (
                    detail.trace.input_tokens,
                    detail.trace.output_tokens,
                    detail.trace.total_tokens,
                ) == (4, 6, 10)
                parent = next(span for span in detail.spans if span.parent_span_id is None)
                nested = next(span for span in detail.spans if span.parent_span_id is not None)
                assert nested.parent_span_id == parent.span_id
                assert (parent.input_tokens, parent.output_tokens) == (1, 2)
                assert (nested.input_tokens, nested.output_tokens) == (3, 4)
                assert detail.review is not None and detail.review.notes == f"worker {value}"
            assert "TraceGuard telemetry" not in caplog.text
    finally:
        configure_tracing(None)
        store.close()
    with pytest.raises(StorageError):
        store.get_trace(identities[0])
    with closing(sqlite3.connect(api_settings.db_path)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert connection.execute("SELECT COUNT(*) FROM spans").fetchone() == (16,)
        assert connection.execute("SELECT COUNT(*) FROM reviews").fetchone() == (8,)


@pytest.mark.usefixtures("api_offline", "sqlite_lifecycle")
@pytest.mark.parametrize("partial", [False, True])
def test_phase6_disconnected_ingestion_does_not_write_or_log_input(
    api_settings: Settings,
    partial: bool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = create_app(api_settings)
    emitted: list[Message] = []
    events: list[Message] = (
        [
            {
                "type": "http.request",
                "more_body": True,
                "body": b'{"sensitive-canary@example.com":"unfinished',
            }
        ]
        if partial
        else []
    ) + [{"type": "http.disconnect"}]
    scope: Scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/ingest",
        "raw_path": b"/api/ingest",
        "root_path": "",
        "query_string": b"",
        "server": ("127.0.0.1", 8765),
        "client": ("127.0.0.1", 12345),
        "headers": [(b"host", b"localhost:8765"), (b"content-type", b"application/json")],
    }

    async def receive() -> Message:
        return events.pop(0)

    async def send(message: Message) -> None:
        emitted.append(message)

    with TestClient(app, base_url="http://localhost:8765") as client:
        asyncio.run(app(scope, receive, send))
        assert not events and not emitted
        assert client.get("/api/traces").json()["total"] == 0
        assert client.post("/api/ingest", json={"traces": [_api_bundle()]}).status_code == 200
        assert client.get("/api/traces").json()["total"] == 1
    assert "sensitive-canary" not in caplog.text


def test_readme_private_setup_preserves_settings_and_disables_providers(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    blocks = dict(re.findall(
        r"```(sh|powershell)\n(# traceguard-private-environment\n.*?)\n```",
        (root / "README.md").read_text(encoding="utf-8"), re.DOTALL,
    ))
    assert set(blocks) == {"sh", "powershell"}
    candidates = ("pwsh", "powershell") if os.name == "nt" else ("bash", "zsh")
    shells = [path for name in candidates if (path := shutil.which(name)) is not None]
    assert shells, "A documented platform shell must be available"
    canary = "synthetic-doc-environment-canary"
    private_names = ("TRACEGUARD_TARGET", "GEMINI_API_KEY", "GROQ_API_KEY", "GOOGLE_API_KEY")
    for index, executable in enumerate(shells):
        work = tmp_path / f"README work 界面 with spaces {index}"
        work.mkdir()
        example = (root / ".env.example").read_bytes()
        (work / ".env.example").write_bytes(example)
        (work / "probe.py").write_text(
            "import json, os\n"
            "from pathlib import Path\n"
            "from traceguard.config import load_settings\n"
            "settings = load_settings(Path('.env'))\n"
            "print(json.dumps({'db': str(settings.db_path), "
            "'remote_disabled': not settings.allow_remote_judge, "
            "'local_model_disabled': settings.ollama_model == '', "
            "'target_absent': not os.getenv('TRACEGUARD_TARGET'), "
            "'provider_env_absent': all(name not in os.environ for name in "
            "('GEMINI_API_KEY', 'GROQ_API_KEY', 'GOOGLE_API_KEY'))}))\n",
            encoding="utf-8",
        )
        if os.name == "nt":
            command = [executable, "-NoProfile", "-NonInteractive", "-Command",
                       blocks["powershell"] + '\n& $env:TRACEGUARD_DOC_PYTHON probe.py']
        else:
            command = [executable, "-f", "-c",
                       blocks["sh"] + '\n"$TRACEGUARD_DOC_PYTHON" probe.py']
        for existing in (False, True):
            expected = example
            if existing:
                expected = (
                    "TRACEGUARD_ALLOW_REMOTE_JUDGE=true\n"
                    "TRACEGUARD_OLLAMA_MODEL=fictional-local:installed\n"
                    f"GEMINI_API_KEY={canary}\n"
                ).encode()
                (work / ".env").write_bytes(expected)
            result = subprocess.run(
                command, cwd=work, capture_output=True, text=True, timeout=20,
                env={**os.environ, **dict.fromkeys(private_names, canary),
                     "TRACEGUARD_ALLOW_REMOTE_JUDGE": "true",
                     "TRACEGUARD_OLLAMA_MODEL": "fictional-local:installed",
                     "TRACEGUARD_DOC_PYTHON": sys.executable, "PYTHONUTF8": "1"},
                check=False,
            )
            assert result.returncode == 0, "README shell setup failed"
            assert canary not in result.stdout + result.stderr
            assert json.loads(result.stdout) == {
                "db": str((work / ".traceguard-demo/traceguard.db").resolve()),
                "remote_disabled": True, "local_model_disabled": True,
                "target_absent": True, "provider_env_absent": True,
            }
            assert (work / ".env").read_bytes() == expected
            assert (work / ".traceguard-demo").is_dir()
            assert not (work / ".traceguard-demo/traceguard.db").exists()
    (tmp_path / "readme-shell-proof.json").write_text(json.dumps({
        "shells": [Path(executable).name for executable in shells],
        "cases_per_shell": 2, "existing_settings_preserved": True,
        "providers_disabled": True, "inherited_hooks_and_keys_cleared": True,
    }), encoding="utf-8")


def test_phase6_workflow_has_portable_offline_contract() -> None:
    root = Path(__file__).resolve().parents[1]
    text = (root / ".github/workflows/traceguard-evals.yml").read_text(encoding="utf-8")

    def mapping(value: object) -> dict[str, object]:
        assert isinstance(value, dict) and all(isinstance(key, str) for key in value)
        return {key: item for key, item in value.items() if isinstance(key, str)}

    workflow = mapping(yaml.safe_load(text))
    assert workflow["on"] == {"push": None, "pull_request": None}
    assert workflow["permissions"] == {"contents": "read"}
    concurrency = mapping(workflow["concurrency"])
    assert concurrency["cancel-in-progress"] is True
    assert isinstance(concurrency["group"], str) and "${{ github.ref }}" in concurrency["group"]
    jobs = mapping(workflow["jobs"])
    assert set(jobs) == {"evals", "container-smoke"}
    job = mapping(jobs["evals"])
    assert type(job["timeout-minutes"]) is int and 1 <= job["timeout-minutes"] <= 20
    assert job["runs-on"] == "${{ matrix.os }}"
    strategy = mapping(job["strategy"])
    assert strategy["fail-fast"] is False
    matrix = mapping(strategy["matrix"])
    includes = matrix["include"]
    assert isinstance(includes, list) and len(includes) == 4
    rows = [mapping(row) for row in includes]
    assert {(row["os"], row["python"]) for row in rows} == {
        ("ubuntu-latest", "3.11"),
        ("ubuntu-latest", "3.14"),
        ("macos-latest", "3.14"),
        ("windows-latest", "3.14"),
    }
    environment = mapping(job["env"])
    assert all(isinstance(value, str) for value in environment.values())
    assert environment["PYTHONUTF8"] == "1"
    assert environment["TRACEGUARD_ALLOW_REMOTE_JUDGE"] == "false"
    for key in (
        "TRACEGUARD_OLLAMA_MODEL",
        "TRACEGUARD_TARGET",
        "GEMINI_API_KEY",
        "GROQ_API_KEY",
        "GOOGLE_API_KEY",
    ):
        assert environment[key] == ""
    steps = job["steps"]
    assert isinstance(steps, list)
    parsed = [mapping(step) for step in steps]
    actions = {step["uses"]: step for step in parsed if "uses" in step}
    expected_actions = {
        "actions/checkout",
        "actions/setup-python",
        "actions/setup-node",
        "astral-sh/setup-uv",
        "pnpm/action-setup",
    }
    assert len(actions) == len(expected_actions)
    for use in actions:
        assert isinstance(use, str)
        repository, revision = use.split("@")
        assert repository in expected_actions and re.fullmatch("[0-9a-f]{40}", revision)
    node = next(step for use, step in actions.items() if str(use).startswith("actions/setup-node@"))
    pnpm = next(step for use, step in actions.items() if str(use).startswith("pnpm/action-setup@"))
    assert mapping(node["with"])["node-version-file"] == "ui/package.json"
    assert mapping(pnpm["with"])["package_json_file"] == "ui/package.json"
    commands = [step["run"] for step in parsed if "run" in step]
    assert all(isinstance(command, str) for command in commands)
    required = [
        'uv pip install -e ".[dev]"',
        "uv sync --frozen --extra dev",
        "pnpm --dir ui install --frozen-lockfile",
        "pnpm --dir ui build",
        "uv run --no-sync ruff check src tests",
        "uv run --no-sync pytest -v tests/",
    ]
    indexes = [commands.index(command) for command in required]
    assert indexes == sorted(indexes)
    assert any(
        isinstance(command, str) and command.startswith("uv venv --python ")
        for command in commands[: indexes[0]]
    )
    chromium = [
        step
        for step in parsed
        if isinstance(step.get("run"), str) and "playwright install" in str(step["run"])
    ]
    assert len(chromium) == 2
    assert {(step["if"], step["run"]) for step in chromium} == {
        (
            "runner.os == 'Linux'",
            "uv run --no-sync python -m playwright install --with-deps chromium",
        ),
        ("runner.os != 'Linux'", "uv run --no-sync python -m playwright install chromium"),
    }
    assert "secrets." not in text and "--run-judge" not in text and "--ping" not in text
    assert not re.search(r"\b(?:npm|npx|yarn|docker)\b", "\n".join(str(c) for c in commands))

    container_job = mapping(jobs["container-smoke"])
    timeout = container_job["timeout-minutes"]
    assert type(timeout) is int and 1 <= timeout <= 20
    assert container_job["runs-on"] == "ubuntu-latest"
    c_env = mapping(container_job["env"])
    assert c_env["TRACEGUARD_PUBLIC_DEMO"] == "false"
    assert c_env["TRACEGUARD_ALLOW_LIVE_JUDGE"] == "false"
    assert c_env["TRACEGUARD_ALLOW_REMOTE_JUDGE"] == "false"
    for key in (
        "TRACEGUARD_OLLAMA_MODEL",
        "TRACEGUARD_TARGET",
        "GEMINI_API_KEY",
        "GROQ_API_KEY",
        "GOOGLE_API_KEY",
    ):
        assert c_env[key] == ""
    c_steps = [mapping(step) for step in container_job["steps"]]
    c_commands = [str(step["run"]) for step in c_steps if "run" in step]
    assert "docker build --tag traceguard:r2-local ." in c_commands
    assert "uv run --no-sync pytest -v tests/test_deployment.py" in c_commands
    assert not re.search(r"\bdocker\s+(?:push|login)\b", "\n".join(c_commands))


def test_phase6_editable_source_install_spaces_unicode_and_alternate_cwd(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    checkout = tmp_path / "source checkout 轨迹"
    checkout.mkdir()
    for name in ("pyproject.toml", "README.md"):
        shutil.copy2(root / name, checkout / name)
    shutil.copytree(
        root / "src/traceguard",
        checkout / "src/traceguard",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    shutil.copytree(root / "ui/dist", checkout / "ui/dist")
    elsewhere = tmp_path / "unrelated working directory"
    elsewhere.mkdir()
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("TRACEGUARD_")
        and key
        not in {
            "GEMINI_API_KEY",
            "GROQ_API_KEY",
            "GOOGLE_API_KEY",
            "PYTHONPATH",
            "PYTHONHOME",
        }
    }
    environment["PYTHONUTF8"] = "1"
    # Reuse the checked environment's dependencies without installing or calling services.
    paths = sysconfig.get_paths()
    environment["PYTHONPATH"] = os.pathsep.join(dict.fromkeys([paths["purelib"], paths["platlib"]]))
    environment["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    environment.pop("PYTEST_ADDOPTS", None)
    environment.pop("PYTEST_PLUGINS", None)
    uv = shutil.which("uv")
    assert uv is not None
    venv = tmp_path / "isolated environment"
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    executable = venv / ("Scripts/traceguard.exe" if os.name == "nt" else "bin/traceguard")

    def run(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            args,
            cwd=elsewhere,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return result

    run([uv, "venv", "--python", sys.executable, str(venv)])
    run(
        [
            uv,
            "pip",
            "install",
            "--offline",
            "--no-deps",
            "--python",
            str(python),
            "-e",
            str(checkout),
        ]
    )
    run(
        [
            str(python),
            "-c",
            "import sys,pathlib,traceguard; "
            "source=pathlib.Path(traceguard.__file__).resolve(); "
            "assert source.is_relative_to(pathlib.Path(sys.argv[1]))",
            str(checkout / "src"),
        ]
    )
    database = tmp_path / "private data" / "demo.db"
    command = [str(executable), "--db", str(database)]
    run([*command, "--help"])
    for name in ("seed", "doctor", "ui", "ingest", "calibrate", "export-tests", "export-dataset"):
        run([*command, name, "--help"])
    first = json.loads(run([*command, "seed"]).stdout)
    second = json.loads(run([*command, "seed"]).stdout)
    assert first["inserted"] == 15 and second["duplicates"] == 15 and second["inserted"] == 0
    doctor = json.loads(run([*command, "doctor"]).stdout)
    assert all(doctor["required_checks"].values()) and doctor["remote_judge_enabled"] is False
    output = tmp_path / "private exports"
    output.mkdir()
    tests = output / "test_portable.py"
    dataset = output / "golden.jsonl"
    assert json.loads(run([*command, "export-tests", "--out", str(tests)]).stdout)["written"] == 3
    result = run([str(python), "-m", "pytest", "-q", str(tests)])
    assert "3 passed" in result.stdout
    assert (
        json.loads(run([*command, "export-dataset", "--out", str(dataset)]).stdout)["written"] == 3
    )
    assert len(dataset.read_text(encoding="utf-8").splitlines()) == 3
    (tmp_path / "source-install-proof.json").write_text(
        json.dumps(
            {
                "python": sys.version.split()[0],
                "platform": sys.platform,
                "source_install": "editable, spaces and Unicode",
                "dependencies": "reuse checked environment; offline editable build",
                "alternate_cwd": True,
                "seed_inserted": 15,
                "seed_duplicates": 15,
                "exported_pytest": "3 passed",
                "dataset_rows": 3,
                "required_checks": doctor["required_checks"],
            },
            indent=2,
        ),
        encoding="utf-8",
    )


def test_guard_models_and_reserved_source_ingest_rejection(api_client: TestClient) -> None:
    req = m.GuardEvaluationRequest(
        agent_id="agent-1",
        agent_group="support-agents",
        tool_name="query_customer_db",
        arguments={"order_id": "123"},
    )
    assert req.session_id is None
    with pytest.raises(ValidationError):
        m.GuardEvaluationRequest(
            agent_id="agent-1",
            agent_group="support-agents",
            tool_name="query_customer_db",
            arguments={"blob": "x" * 16500},
        )
    with pytest.raises(ValidationError):
        m.GuardKillSwitchUpdate(scope="global", target="support-agents", enabled=True, reason="x")
    with pytest.raises(ValidationError):
        m.GuardTraceBadge(decision="ALLOW", http_status=403)

    gate_tid = f"mcp_policy_gate:{'c' * 64}"
    payload = {
        "traces": [
            {
                "trace": {
                    "trace_id": gate_tid,
                    "source": "mcp_policy_gate",
                    "name": "forged",
                    "started_at": "2026-12-06T00:00:00Z",
                    "ended_at": "2026-12-06T00:00:01Z",
                    "status": "ok",
                    "user_input": {},
                    "output": {},
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "total_tokens": 0,
                    "latency_ms": 1.0,
                    "attributes": {},
                    "created_at": "2026-12-06T00:00:00Z",
                },
                "spans": [],
            }
        ]
    }
    response = api_client.post("/api/ingest", json=payload)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
