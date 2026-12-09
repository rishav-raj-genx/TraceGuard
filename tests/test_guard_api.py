from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from starlette.types import Message

from traceguard.config import MAX_GUARD_BODY_BYTES, Settings, SettingsError, load_settings
from traceguard.models import (
    ReviewInput,
    ReviewLabel,
    Source,
    Span,
    SpanKind,
    Trace,
    TraceBundle,
    TraceStatus,
)
from traceguard.server import _SlidingWindowLimiter, create_app
from traceguard.storage import get_storage


@pytest.fixture(autouse=True)
def clean_guard_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith("TRACEGUARD_") or name in {
            "GEMINI_API_KEY",
            "GROQ_API_KEY",
            "HOST",
            "PORT",
            "RENDER_EXTERNAL_URL",
        }:
            monkeypatch.delenv(name)


def _seed_trace(db_path: Path) -> str:
    store = get_storage(db_path)
    store.initialize()
    tid = f"seed:{uuid4().hex}{uuid4().hex}"
    sid = f"seed:{uuid4().hex}{uuid4().hex}"
    from datetime import datetime, timezone

    now = datetime(2026, 12, 6, 0, 0, 0, tzinfo=timezone.utc)
    bundle = TraceBundle(
        trace=Trace(
            trace_id=tid,
            source=Source.SEED,
            name="demo",
            started_at=now,
            ended_at=now,
            status=TraceStatus.OK,
            user_input="hello",
            output="world",
            input_tokens=1,
            output_tokens=1,
            total_tokens=2,
            latency_ms=1.0,
            attributes={},
            created_at=now,
        ),
        spans=[
            Span(
                trace_id=tid,
                span_id=sid,
                parent_span_id=None,
                name="root",
                kind=SpanKind.AGENT,
                started_at=now,
                ended_at=now,
                status=TraceStatus.OK,
                input_payload="hello",
                output_payload="world",
                attributes={},
                input_tokens=1,
                output_tokens=1,
                latency_ms=1.0,
            )
        ],
    )
    store.insert_bundle(bundle)
    store.save_review(
        tid,
        ReviewInput(
            label=ReviewLabel.BAD,
            corrected_output="safe answer",
            must_contain=["safe"],
        ),
    )
    store.close()
    return tid


def test_config_precedence_and_mode_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    demo_db = tmp_path / "demo.db"
    env_file = tmp_path / "demo.env"
    env_file.write_text(
        f"TRACEGUARD_PUBLIC_DEMO=true\n"
        f"TRACEGUARD_DB_PATH={demo_db}\n"
        f"HOST=0.0.0.0\n"
        f"TRACEGUARD_PORT=8765\n"
        f"PORT=8420\n"
        f"TRACEGUARD_CORS_ORIGINS=https://legacy.example.com\n"
        f"TRACEGUARD_ALLOWED_ORIGINS=https://demo.example.com\n"
        f"TRACEGUARD_TRUSTED_PROXY_IPS=10.0.0.0/8, 2001:db8::/32\n",
        encoding="utf-8",
    )
    settings = load_settings(env_file)
    assert settings.public_demo is True
    assert settings.allow_live_judge is False
    assert settings.host == "0.0.0.0"
    assert settings.port == 8420
    assert settings.cors_origins == ("https://demo.example.com",)
    assert settings.trusted_proxy_ips == ("10.0.0.0/8", "2001:db8::/32")

    # TRACEGUARD_HOST wins over HOST; env overrides dotenv
    monkeypatch.setenv("TRACEGUARD_HOST", "::")
    settings2 = load_settings(env_file)
    assert settings2.host == "::"

    # Public mode rejects default private DB path
    monkeypatch.setenv("TRACEGUARD_PUBLIC_DEMO", "true")
    monkeypatch.setenv("TRACEGUARD_DB_PATH", "")
    with pytest.raises(SettingsError, match="Invalid settings"):
        load_settings()


def test_config_rejects_invalid_booleans_hosts_origins_and_proxies(tmp_path: Path) -> None:
    demo_db = tmp_path / "demo.db"
    # Local mode rejects 0.0.0.0 and https origins
    with pytest.raises(ValueError):
        Settings(host="0.0.0.0")
    with pytest.raises(ValueError):
        Settings(allowed_origins=("https://demo.example.com",))
    # Invalid booleans
    for bad in ("1", "0", "yes", 1):
        with pytest.raises(ValueError):
            Settings(public_demo=bad, db_path=demo_db)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            Settings(allow_live_judge=bad)  # type: ignore[arg-type]
    # Invalid origins in public mode
    for bad_origin in (
        "*",
        "null",
        "https://*.example.com",
        "https://user:pass@example.com",
        "https://example.com/path",
        "https://example.com?q=1",
        "https://example.com#frag",
        "https://example.com:99999",
        "http://example.com",
    ):
        with pytest.raises(ValueError):
            Settings(public_demo=True, db_path=demo_db, allowed_origins=(bad_origin,))
    # Invalid trusted proxies
    for bad_proxy in ("*", "0.0.0.0/0", "::/0", "not-an-ip", "0.0.0.0"):
        with pytest.raises(ValueError):
            Settings(public_demo=True, db_path=demo_db, trusted_proxy_ips=(bad_proxy,))


def test_render_external_url_and_tunnel_without_external_origin(tmp_path: Path) -> None:
    demo_db = tmp_path / "demo.db"
    # Render URL used when no explicit origins set
    s_render = Settings(
        public_demo=True,
        db_path=demo_db,
        host="0.0.0.0",
        port=8420,
        render_external_url="https://traceguard-demo.onrender.com",
    )
    assert "https://traceguard-demo.onrender.com" in s_render.cors_origins
    assert "http://127.0.0.1:8420" in s_render.cors_origins

    # Tunnel setup without external origin serves loopback diagnostics, rejects foreign Host/Origin
    s_tunnel = Settings(public_demo=True, db_path=demo_db, host="0.0.0.0", port=8420)
    app = create_app(s_tunnel)
    with TestClient(app, base_url="http://127.0.0.1:8420") as client:
        ok = client.get("/api/health")
        assert ok.status_code == 200
        assert ok.json()["public_demo"] is True
        assert ok.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert ok.headers["cache-control"] == "no-store"

        bad_host = client.get("/api/health", headers={"Host": "0.0.0.0:8420"})
        assert bad_host.status_code == 400
        assert bad_host.headers["x-content-type-options"] == "nosniff"
        assert bad_host.headers["referrer-policy"] == "strict-origin-when-cross-origin"

        bad_origin = client.get(
            "/api/health", headers={"Host": "127.0.0.1:8420", "Origin": "https://evil.example"}
        )
        assert bad_origin.status_code == 403


def test_public_host_derivation_default_port_and_origin_enforcement(tmp_path: Path) -> None:
    demo_db = tmp_path / "demo.db"
    settings = Settings(
        public_demo=True,
        db_path=demo_db,
        host="0.0.0.0",
        port=8420,
        allowed_origins=("https://demo.example.com", "https://alt.example.com:8443"),
    )
    app = create_app(settings)
    with TestClient(app) as client:
        r1 = client.get(
            "/api/health",
            headers={"Host": "demo.example.com", "Origin": "https://demo.example.com"},
        )
        assert r1.status_code == 200
        r2 = client.get(
            "/api/health",
            headers={"Host": "demo.example.com:443", "Origin": "https://demo.example.com"},
        )
        assert r2.status_code == 200
        # Explicit port 8443 required for alt.example.com
        r3 = client.get("/api/health", headers={"Host": "alt.example.com:8443"})
        assert r3.status_code == 200
        r4 = client.get("/api/health", headers={"Host": "alt.example.com"})
        assert r4.status_code == 400
        # Null or duplicate origin rejected
        r5 = client.get("/api/health", headers={"Host": "demo.example.com", "Origin": "null"})
        assert r5.status_code == 403
        # Missing origin remains CLI-compatible
        r6 = client.get("/api/health", headers={"Host": "demo.example.com"})
        assert r6.status_code == 200


def test_body_caps_chunked_streaming_compression_and_duplicate_keys(tmp_path: Path) -> None:
    local_db = tmp_path / "local.db"
    local_app = create_app(Settings(db_path=local_db))

    # Local legacy route allows >256 KiB (up to 2 MiB)
    large_local_payload = json.dumps({"traces": [], "pad": "a" * (300 * 1024)}).encode("utf-8")
    with TestClient(local_app, base_url="http://127.0.0.1:8765") as client:
        r_local = client.post(
            "/api/ingest",
            content=large_local_payload,
            headers={"Content-Type": "application/json"},
        )
        # Pydantic extra="forbid" returns 422, proving it passed the 256 KiB middleware cap
        assert r_local.status_code == 422

        # Guard route in local mode enforces 256 KiB cap
        oversize_guard = json.dumps({"pad": "a" * (MAX_GUARD_BODY_BYTES + 100)}).encode("utf-8")
        r_guard_cap = client.post(
            "/api/v1/guard/evaluate",
            content=oversize_guard,
            headers={"Content-Type": "application/json"},
        )
        assert r_guard_cap.status_code == 413

        # Duplicate JSON object keys rejected 422
        r_dup = client.post(
            "/api/ingest",
            content=b'{"traces":[],"traces":[]}',
            headers={"Content-Type": "application/json"},
        )
        assert r_dup.status_code == 422

        # Compressed body rejected 415
        r_gzip = client.post(
            "/api/ingest",
            content=b"{}",
            headers={"Content-Type": "application/json", "Content-Encoding": "gzip"},
        )
        assert r_gzip.status_code == 415

    # Public mode enforces 256 KiB even on non-guard routes and streamed without Content-Length
    demo_db = tmp_path / "demo.db"
    public_app = create_app(Settings(public_demo=True, db_path=demo_db))
    oversize = b'{"pad":"' + b"x" * (MAX_GUARD_BODY_BYTES + 10) + b'"}'

    async def test_streamed_oversize() -> tuple[int, dict[str, str]]:
        messages: list[Message] = [
            {"type": "http.request", "body": oversize[:100_000], "more_body": True},
            {"type": "http.request", "body": oversize[100_000:], "more_body": False},
        ]
        sent: list[Message] = []

        async def receive() -> Message:
            return messages.pop(0) if messages else {"type": "http.disconnect"}

        async def send(msg: Message) -> None:
            sent.append(msg)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "path": "/api/export/tests",
            "raw_path": b"/api/export/tests",
            "query_string": b"",
            "headers": [
                (b"host", b"127.0.0.1:8765"),
                (b"content-type", b"application/json"),
            ],
            "client": ("127.0.0.1", 50000),
            "server": ("127.0.0.1", 8765),
            "scheme": "http",
        }
        await public_app(scope, receive, send)
        start = sent[0]
        hdrs = {k.decode(): v.decode() for k, v in start.get("headers", [])}
        return int(start["status"]), hdrs

    import asyncio

    status, hdrs = asyncio.run(test_streamed_oversize())
    assert status == 413
    assert hdrs["x-content-type-options"] == "nosniff"
    assert hdrs["referrer-policy"] == "strict-origin-when-cross-origin"


def test_rate_limiter_sliding_window_expiry_overflow_and_concurrency() -> None:
    now = [1000.0]
    limiter = _SlidingWindowLimiter(
        limit=60, window_seconds=60.0, max_buckets=4, clock=lambda: now[0]
    )
    # 60th allowed, 61st rejected
    for _ in range(60):
        ok, retry = limiter.allow("198.51.100.1")
        assert ok is True and retry == 0
    ok61, retry61 = limiter.allow("198.51.100.1")
    assert ok61 is False and retry61 == 60

    # Exact rolling expiration at +60.0s
    now[0] = 1060.0
    ok_exp, _ = limiter.allow("198.51.100.1")
    assert ok_exp is True

    # Bucket saturation (max_buckets=4) rejects new IPs without evicting active buckets
    for idx in range(2, 5):
        assert limiter.allow(f"198.51.100.{idx}")[0] is True
    assert limiter.allow("198.51.100.99") == (False, 60)
    # Active bucket 198.51.100.2 still has its state intact
    assert limiter.allow("198.51.100.2")[0] is True

    # Thread-safe barrier test
    conc_limiter = _SlidingWindowLimiter(
        limit=60, window_seconds=60.0, max_buckets=4096, clock=lambda: 2000.0
    )
    barrier = threading.Barrier(8, timeout=5)
    results: list[bool] = []
    lock = threading.Lock()

    def worker() -> None:
        barrier.wait()
        local = [conc_limiter.allow("203.0.113.5")[0] for _ in range(10)]
        with lock:
            results.extend(local)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(results) == 80
    assert results.count(True) == 60
    assert results.count(False) == 20


def test_trusted_proxy_ip_resolution_and_spoof_prevention(tmp_path: Path) -> None:
    demo_db = tmp_path / "demo.db"
    now = [500.0]
    app = create_app(
        Settings(
            public_demo=True,
            db_path=demo_db,
            trusted_proxy_ips=("10.0.0.0/8",),
        ),
        clock=lambda: now[0],
    )

    async def call_with_peer(
        peer: str, extra_headers: list[tuple[bytes, bytes]]
    ) -> int:
        sent: list[Message] = []
        body = b'{"trace_ids":null}'
        messages: list[Message] = [{"type": "http.request", "body": body, "more_body": False}]

        async def receive() -> Message:
            return messages.pop(0) if messages else {"type": "http.disconnect"}

        async def send(msg: Message) -> None:
            sent.append(msg)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "path": "/api/export/tests",
            "raw_path": b"/api/export/tests",
            "query_string": b"",
            "headers": [
                (b"host", b"127.0.0.1:8765"),
                (b"content-type", b"application/json"),
                *extra_headers,
            ],
            "client": (peer, 50000),
            "server": ("127.0.0.1", 8765),
            "scheme": "http",
        }
        await app(scope, receive, send)
        return int(sent[0]["status"])

    import asyncio

    async def run_checks() -> None:
        # Untrusted peer 198.51.100.10 cannot manufacture independent buckets with fake XFF
        for i in range(60):
            st = await call_with_peer(
                "198.51.100.10",
                [
                    (b"x-forwarded-for", f"203.0.113.{i}".encode()),
                    (b"cf-connecting-ip", f"203.0.113.{i}".encode()),
                ],
            )
            assert st == 422  # No BAD reviews, reaches export validation
        # 61st request from same untrusted peer is rate-limited despite spoofed XFF
        assert (
            await call_with_peer("198.51.100.10", [(b"x-forwarded-for", b"203.0.113.250")])
            == 429
        )

        # Trusted proxy 10.1.2.3 parses right-to-left skipping trusted hops
        for _ in range(60):
            assert (
                await call_with_peer(
                    "10.1.2.3", [(b"x-forwarded-for", b"198.51.100.1, 2001:db8::5, 10.9.9.9")]
                )
                == 422
            )
        # 61st for 2001:db8::5 is rate-limited
        assert (
            await call_with_peer("10.1.2.3", [(b"x-forwarded-for", b"2001:db8::5, 10.9.9.9")])
            == 429
        )
        # Malformed or duplicate XFF from trusted proxy rejected 400
        assert await call_with_peer("10.1.2.3", [(b"x-forwarded-for", b"bad-ip")]) == 400
        assert (
            await call_with_peer(
                "10.1.2.3",
                [(b"x-forwarded-for", b"198.51.100.2"), (b"x-forwarded-for", b"198.51.100.3")],
            )
            == 400
        )

    asyncio.run(run_checks())


def test_public_judge_ingest_and_export_containment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    demo_db = tmp_path / "demo.db"
    tid = _seed_trace(demo_db)

    def fail_if_called(*args: object, **kwargs: object) -> object:
        raise AssertionError("judge_trace must not be invoked when live judge is disabled")

    monkeypatch.setattr("traceguard.server.judge_trace", fail_if_called)

    app = create_app(Settings(public_demo=True, db_path=demo_db))
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        # Public judge denied 403 before provider/DB
        j = client.post(f"/api/traces/{tid}/judge", json={"rubric": "check"})
        assert j.status_code == 403
        assert j.json()["error"]["code"] == "public_demo_judge_disabled"

        # Public ingest denied 403
        ing = client.post(
            "/api/ingest",
            json={
                "traces": [
                    {
                        "trace": {
                            "trace_id": "a" * 32,
                            "source": "sdk",
                            "name": "t",
                            "started_at": "2026-12-06T00:00:00Z",
                            "ended_at": "2026-12-06T00:00:00Z",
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
                        "spans": [
                            {
                                "trace_id": "a" * 32,
                                "span_id": "b" * 32,
                                "parent_span_id": None,
                                "name": "s",
                                "kind": "agent",
                                "started_at": "2026-12-06T00:00:00Z",
                                "ended_at": "2026-12-06T00:00:00Z",
                                "status": "ok",
                                "input_payload": {},
                                "output_payload": {},
                                "attributes": {},
                                "input_tokens": 0,
                                "output_tokens": 0,
                                "latency_ms": 1.0,
                            }
                        ],
                    }
                ]
            },
        )
        assert ing.status_code == 403
        assert ing.json()["error"]["code"] == "public_demo_ingest_disabled"

        # Public export remains path-free download-only
        exp = client.post("/api/export/tests", json={"trace_ids": [tid]})
        assert exp.status_code == 200
        assert "attachment; filename=" in exp.headers["content-disposition"]
        assert exp.headers["x-traceguard-written"] == "1"

        # Unknown API route remains JSON 404 with security headers
        unk = client.get("/api/v1/guard/not-a-route")
        assert unk.status_code == 404
        assert unk.json()["error"]["code"] == "not_found"
        assert unk.headers["cache-control"] == "no-store"


def test_guard_routes_scenarios_precedence_and_linked_persistence(tmp_path: Path) -> None:
    db_path = tmp_path / "guard.db"
    ui_dir = tmp_path / "ui"
    ui_dir.mkdir()
    (ui_dir / "index.html").write_text("<html><body>ok</body></html>", encoding="utf-8")

    app = create_app(Settings(db_path=db_path, ui_dist=ui_dir))
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        # Empty state has null p95
        st0 = client.get("/api/v1/guard/state")
        assert st0.status_code == 200
        m0 = st0.json()["metrics"]
        assert m0["total_calls"] == 0
        assert m0["p95_latency_ms"] is None
        assert m0["p95_total_latency_ms"] is None
        assert m0["total_latency_samples"] == 0

        # /healthz 200 when DB, engine, and UI are ready
        hz = client.get("/healthz")
        assert hz.status_code == 200
        assert hz.json() == {
            "status": "ok",
            "mode": "local",
            "db_wal": True,
            "ui_bundled": True,
            "audit_entries": 0,
        }

        # Scenarios endpoint returns 6 C12 presets; run all 6 and verify status/body/DB linkage
        sc_resp = client.get("/api/v1/guard/scenarios")
        assert sc_resp.status_code == 200
        scenarios = sc_resp.json()["items"]
        assert len(scenarios) == 6
        seen_seqs: list[int] = []
        seen_traces: list[str] = []
        for sc in scenarios:
            ev = client.post("/api/v1/guard/evaluate", json=sc["request"])
            body = ev.json()
            assert body["decision"] == sc["expected_decision"]
            assert body["rule_id"] == sc["expected_rule_id"]
            assert ev.status_code == body["http_status"]
            assert ev.status_code in (200, 403)
            seen_seqs.append(body["audit_seq"])
            seen_traces.append(body["trace_id"])
            detail = client.get(f"/api/traces/{body['trace_id']}")
            assert detail.status_code == 200
            span_names = {s["name"] for s in detail.json()["spans"]}
            if body["decision"] == "ALLOW":
                assert span_names == {"policy_gate", "execute_tool"}
                assert body["simulated_result"] is not None
            else:
                assert span_names == {"policy_gate"}
                assert body["simulated_result"] is None

        assert seen_seqs == [1, 2, 3, 4, 5, 6]
        assert len(set(seen_traces)) == 6

        # Repeated valid calls each yield new audit IDs
        rep1 = client.post("/api/v1/guard/evaluate", json=scenarios[0]["request"])
        rep2 = client.post("/api/v1/guard/evaluate", json=scenarios[0]["request"])
        assert rep1.status_code == 200 and rep2.status_code == 200
        assert rep1.json()["audit_seq"] == 7 and rep2.json()["audit_seq"] == 8
        assert rep1.json()["trace_id"] != rep2.json()["trace_id"]

        # Group halt -> 409; global halt -> 409
        grp = client.post(
            "/api/v1/guard/kill-switch",
            json={
                "scope": "group",
                "target": "support-agents",
                "enabled": True,
                "reason": "incident",
            },
        )
        assert grp.status_code == 200
        halted_grp = client.post("/api/v1/guard/evaluate", json=scenarios[0]["request"])
        assert halted_grp.status_code == 409
        assert halted_grp.json()["rule_id"] == "group_kill_switch"

        glb = client.post(
            "/api/v1/guard/kill-switch",
            json={"scope": "global", "target": None, "enabled": True, "reason": "global halt"},
        )
        assert glb.status_code == 200
        halted_glb = client.post("/api/v1/guard/evaluate", json=scenarios[1]["request"])
        assert halted_glb.status_code == 409
        assert halted_glb.json()["rule_id"] == "global_kill_switch"

        # Policy toggle & 404 unknown rule & 422 invalid body
        assert (
            client.post("/api/v1/guard/policies/unknown_rule", json={"enabled": False}).status_code
            == 404
        )
        assert (
            client.post(
                "/api/v1/guard/policies/block_pii_bulk_export", json={"enabled": "no"}
            ).status_code
            == 422
        )
        pol = client.post(
            "/api/v1/guard/policies/block_pii_bulk_export", json={"enabled": False}
        )
        assert pol.status_code == 200
        assert any(
            p["rule_id"] == "block_pii_bulk_export" and p["enabled"] is False
            for p in pol.json()["policies"]
        )

        # Audit pagination & cursor validation
        page1 = client.get("/api/v1/guard/audit?limit=4")
        assert page1.status_code == 200
        p1 = page1.json()
        assert len(p1["items"]) == 4
        assert "payload_json" not in p1["items"][0]
        assert p1["next_before_seq"] == p1["items"][-1]["seq"]
        page2 = client.get(f"/api/v1/guard/audit?limit=4&before_seq={p1['next_before_seq']}")
        assert page2.status_code == 200
        assert page2.json()["items"][0]["seq"] < p1["items"][-1]["seq"]
        assert client.get("/api/v1/guard/audit?limit=0").status_code == 422
        assert client.get("/api/v1/guard/audit?before_seq=0").status_code == 422

        # Verify chain 200 valid=True
        ver = client.get("/api/v1/guard/audit/verify")
        assert ver.status_code == 200
        assert ver.json()["valid"] is True
        assert ver.json()["total_entries"] == 10

        # Validation error (missing setpoint_c) -> 422 ErrorResponse without receipt
        bad_eval = client.post(
            "/api/v1/guard/evaluate",
            json={
                "agent_id": "scada-1",
                "agent_group": "ot-scada-agents",
                "tool_name": "modify_plc_setpoint",
                "arguments": {},
            },
        )
        assert bad_eval.status_code == 422
        assert bad_eval.json()["error"]["code"] == "validation_error"


def test_healthz_degraded_and_public_verify_rate_limit_and_tamper(tmp_path: Path) -> None:
    db_path = tmp_path / "degraded.db"
    missing_ui = tmp_path / "no-ui"
    app_no_ui = create_app(Settings(db_path=db_path, ui_dist=missing_ui))
    with TestClient(app_no_ui, base_url="http://127.0.0.1:8765") as client:
        hz = client.get("/healthz")
        assert hz.status_code == 503
        assert hz.json()["status"] == "degraded"
        assert hz.json()["ui_bundled"] is False

    # Public verify rate limit 6/min -> 7th returns 429; tampered chain returns 200 valid=False
    ui_dir = tmp_path / "ui"
    ui_dir.mkdir()
    (ui_dir / "index.html").write_text("<html></html>", encoding="utf-8")
    demo_db = tmp_path / "demo.db"
    now = [100.0]
    pub_app = create_app(
        Settings(public_demo=True, db_path=demo_db, ui_dist=ui_dir),
        clock=lambda: now[0],
    )
    with TestClient(pub_app, base_url="http://127.0.0.1:8765") as client:
        ev = client.post(
            "/api/v1/guard/evaluate",
            json={
                "agent_id": "support-1",
                "agent_group": "support-agents",
                "tool_name": "query_customer_db",
                "arguments": {"order_id": "ORD-1"},
            },
        )
        assert ev.status_code == 200
        # 6 verify calls allowed in window, 7th rate-limited 429
        for _ in range(6):
            v_ok = client.get("/api/v1/guard/audit/verify")
            assert v_ok.status_code == 200
            assert v_ok.json()["valid"] is True
        v7 = client.get("/api/v1/guard/audit/verify")
        assert v7.status_code == 429
        assert "retry-after" in v7.headers

        # Advance window, tamper with DB directly, verify returns 200 valid=False and latches 503
        now[0] += 60.0
        import sqlite3

        with sqlite3.connect(demo_db) as conn:
            conn.execute("UPDATE guard_audit_log SET agent_id = 'tampered' WHERE seq = 1")
            conn.commit()
        v_tamper = client.get("/api/v1/guard/audit/verify")
        assert v_tamper.status_code == 200
        assert v_tamper.json()["valid"] is False
        assert v_tamper.json()["broken_at_seq"] == 1
        assert client.get("/api/v1/guard/audit/verify").status_code == 503


def test_versioned_aliases_and_no_provider_transport(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    demo_db = tmp_path / "alias.db"
    tid = _seed_trace(demo_db)

    def fail_transport(*args: object, **kwargs: object) -> object:
        raise AssertionError("Provider transport must not be invoked")

    monkeypatch.setattr("traceguard.server.judge_trace", fail_transport)

    pub_app = create_app(Settings(public_demo=True, db_path=demo_db))
    with TestClient(pub_app, base_url="http://127.0.0.1:8765") as client:
        j = client.post(f"/api/v1/traces/{tid}/judge", json={"rubric": "check"})
        assert j.status_code == 403
        assert j.json()["error"]["code"] == "public_demo_judge_disabled"

        exp = client.post("/api/v1/export-tests", json={"trace_ids": [tid]})
        assert exp.status_code == 200
        assert "def test_traceguard_" in exp.text
        assert exp.headers["x-traceguard-written"] == "1"


def test_public_bootstrap_restart_ephemeral_and_local_non_seeding(tmp_path: Path) -> None:
    ui_dir = tmp_path / "ui"
    ui_dir.mkdir()
    (ui_dir / "index.html").write_text("<html></html>", encoding="utf-8")

    # Local mode never auto-seeds
    local_db = tmp_path / "local.db"
    with TestClient(
        create_app(Settings(db_path=local_db, ui_dist=ui_dir)), base_url="http://127.0.0.1:8765"
    ) as client:
        assert client.get("/api/traces").json()["total"] == 0
        assert client.get("/api/v1/guard/state").json()["metrics"]["total_calls"] == 0

    # Public mode pristine startup -> 18 traces, 3 audit entries (ALLOW/BLOCK/HALT)
    demo_db = tmp_path / "demo.db"
    with TestClient(
        create_app(Settings(public_demo=True, db_path=demo_db, ui_dist=ui_dir)),
        base_url="http://127.0.0.1:8765",
    ) as client:
        assert client.get("/api/traces").json()["total"] == 18
        audit_first = client.get("/api/v1/guard/audit").json()["items"]
        assert len(audit_first) == 3
        assert {item["decision"] for item in audit_first} == {
            "ALLOW",
            "BLOCK_POLICY",
            "HALT_KILL_SWITCH",
        }
        verify_first = client.get("/api/v1/guard/audit/verify").json()
        assert verify_first["valid"] is True and verify_first["total_entries"] == 3
        state_first = client.get("/api/v1/guard/state").json()
        assert state_first["global_enabled"] is False
        assert all(g["enabled"] is False for g in state_first["groups"])
        assert all(p["enabled"] is True for p in state_first["policies"])

        # Visitor edits a toggle
        assert (
            client.post(
                "/api/v1/guard/kill-switch",
                json={"scope": "global", "target": None, "enabled": True, "reason": "visitor halt"},
            ).status_code
            == 200
        )

    # Restart on same DB preserves visitor toggle, trace count, and audit hashes
    with TestClient(
        create_app(Settings(public_demo=True, db_path=demo_db, ui_dist=ui_dir)),
        base_url="http://127.0.0.1:8765",
    ) as client:
        assert client.get("/api/traces").json()["total"] == 18
        audit_second = client.get("/api/v1/guard/audit").json()["items"]
        assert audit_second == audit_first
        state_second = client.get("/api/v1/guard/state").json()
        assert state_second["global_enabled"] is True
        assert state_second["reason"] == "visitor halt"

    # Fresh ephemeral DB recreates 18/3 cleanly
    fresh_db = tmp_path / "fresh.db"
    with TestClient(
        create_app(Settings(public_demo=True, db_path=fresh_db, ui_dist=ui_dir)),
        base_url="http://127.0.0.1:8765",
    ) as client:
        assert client.get("/api/traces").json()["total"] == 18
        assert client.get("/api/v1/guard/state").json()["metrics"]["total_calls"] == 3


def test_bootstrap_preserves_empty_halt_rejects_private_db_and_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from traceguard.kill_switch import GuardEngine
    from traceguard.models import GuardControlScope, GuardKillSwitchUpdate
    from traceguard.seed import seed_public_demo

    # 1. Empty v2 DB with acknowledged halt is preserved without inserting demos
    halted_db = tmp_path / "halted.db"
    store = get_storage(halted_db)
    engine = GuardEngine(store)
    engine.initialize()
    try:
        engine.set_kill_switch(
            GuardKillSwitchUpdate(
                scope=GuardControlScope.GLOBAL,
                target=None,
                enabled=True,
                reason="operator pre-halt",
            )
        )
        assert seed_public_demo(store, engine) is False
        assert store.list_traces().total == 0
        assert engine.get_state().global_enabled is True
    finally:
        engine.close()
        store.close()

    # 2. Existing private-source DB is rejected by public_demo startup
    priv_db = tmp_path / "private.db"
    pstore = get_storage(priv_db)
    pstore.initialize()
    from datetime import datetime, timezone

    now = datetime(2026, 12, 6, 0, 0, 0, tzinfo=timezone.utc)
    tid, sid = uuid4().hex, uuid4().hex
    pstore.insert_bundle(
        TraceBundle(
            trace=Trace(
                trace_id=tid,
                source=Source.SDK,
                name="priv",
                started_at=now,
                ended_at=now,
                status=TraceStatus.OK,
                user_input="hi",
                output="ok",
                input_tokens=0,
                output_tokens=0,
                total_tokens=0,
                latency_ms=1.0,
                attributes={},
                created_at=now,
            ),
            spans=[
                Span(
                    trace_id=tid,
                    span_id=sid,
                    parent_span_id=None,
                    name="root",
                    kind=SpanKind.AGENT,
                    started_at=now,
                    ended_at=now,
                    status=TraceStatus.OK,
                    input_payload="hi",
                    output_payload="ok",
                    attributes={},
                    input_tokens=0,
                    output_tokens=0,
                    latency_ms=1.0,
                )
            ],
        )
    )
    pstore.close()
    with TestClient(
        create_app(Settings(public_demo=True, db_path=priv_db)),
        base_url="http://127.0.0.1:8765",
    ) as client:
        assert client.get("/healthz").status_code == 503
        assert client.get("/api/traces").status_code == 503

    # 3. Midway failure rolls back all 15 demos and guard entries
    rb_db = tmp_path / "rollback.db"
    rstore = get_storage(rb_db)
    rengine = GuardEngine(rstore)
    rengine.initialize()
    orig_append = rstore._append_guard_evaluation_on_connection
    calls = [0]

    def fail_second(*args: object, **kwargs: object) -> tuple[int, str, str]:
        calls[0] += 1
        if calls[0] == 2:
            raise RuntimeError("injected midway failure")
        return orig_append(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(rstore, "_append_guard_evaluation_on_connection", fail_second)
    try:
        with pytest.raises(RuntimeError, match="injected midway failure"):
            seed_public_demo(rstore, rengine)
        assert rstore.list_traces().total == 0
        assert rengine.list_audit().items == []
        assert rengine.get_state().global_enabled is False
    finally:
        rengine.close()
        rstore.close()


def test_public_demo_2000_entry_capacity_rejection_preserves_chain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import traceguard.server as srv

    monkeypatch.setattr(srv, "PUBLIC_AUDIT_CAPACITY", 5)
    demo_db = tmp_path / "cap.db"
    with TestClient(
        create_app(Settings(public_demo=True, db_path=demo_db)),
        base_url="http://127.0.0.1:8765",
    ) as client:
        # 3 seeded + 2 more = 5 (at capacity)
        req = {
            "agent_id": "support-1",
            "agent_group": "support-agents",
            "tool_name": "query_customer_db",
            "arguments": {"order_id": "ORD-1"},
        }
        assert client.post("/api/v1/guard/evaluate", json=req).status_code == 200
        assert client.post("/api/v1/guard/evaluate", json=req).status_code == 200
        # 6th exceeds capacity -> 503 demo_capacity_reached without pruning
        over = client.post("/api/v1/guard/evaluate", json=req)
        assert over.status_code == 503
        assert over.json()["error"]["code"] == "demo_capacity_reached"
        ver = client.get("/api/v1/guard/audit/verify").json()
        assert ver["valid"] is True and ver["total_entries"] == 5


def test_audit_cors_on_security_errors_and_healthz_method_not_allowed(tmp_path: Path) -> None:
    demo_db = tmp_path / "cors_err.db"
    origin = "https://demo.example.com"
    app = create_app(
        Settings(
            public_demo=True,
            db_path=demo_db,
            allowed_origins=(origin,),
        )
    )
    with TestClient(app) as client:
        # Allowed-origin 422 duplicate key still includes CORS + security headers
        dup = client.post(
            "/api/v1/guard/evaluate",
            content=b'{"agent_id":"a","agent_id":"b"}',
            headers={
                "Host": "demo.example.com",
                "Origin": origin,
                "Content-Type": "application/json",
            },
        )
        assert dup.status_code == 422
        assert dup.headers["access-control-allow-origin"] == origin
        assert dup.headers["referrer-policy"] == "strict-origin-when-cross-origin"

        # POST /healthz -> 405 with Allow header and no-store
        mna = client.post(
            "/healthz",
            content=b"{}",
            headers={"Host": "demo.example.com", "Content-Type": "application/json"},
        )
        assert mna.status_code == 405
        assert "GET" in mna.headers["allow"]
        assert mna.headers["cache-control"] == "no-store"


def test_r2_07_disconnect_after_commit_preserves_audit_and_retry_creates_new(
    tmp_path: Path,
) -> None:
    import asyncio

    db_path = tmp_path / "r2_07.db"
    app = create_app(Settings(db_path=db_path))
    payload = json.dumps(
        {
            "agent_id": "support-1",
            "agent_group": "support-agents",
            "tool_name": "query_customer_db",
            "arguments": {"order_id": "ORD-77"},
        }
    ).encode("utf-8")

    async def run_disconnected_eval() -> None:
        async with app.router.lifespan_context(app):
            messages: list[Message] = [
                {"type": "http.request", "body": payload, "more_body": False},
            ]

            async def receive() -> Message:
                return messages.pop(0) if messages else {"type": "http.disconnect"}

            async def send(msg: Message) -> None:
                if msg["type"] == "http.response.body":
                    raise ConnectionResetError("client disconnected before receiving receipt")

            scope = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "POST",
                "path": "/api/v1/guard/evaluate",
                "raw_path": b"/api/v1/guard/evaluate",
                "query_string": b"",
                "headers": [
                    (b"host", b"127.0.0.1:8765"),
                    (b"origin", b"http://127.0.0.1:8765"),
                    (b"content-type", b"application/json"),
                ],
                "client": ("127.0.0.1", 51000),
                "server": ("127.0.0.1", 8765),
                "scheme": "http",
            }
            with pytest.raises(RuntimeError, match="HTTP response interrupted"):
                await app(scope, receive, send)

    asyncio.run(run_disconnected_eval())

    app2 = create_app(Settings(db_path=db_path))
    with TestClient(app2, base_url="http://127.0.0.1:8765") as client:
        audit_before = client.get("/api/v1/guard/audit").json()
        assert len(audit_before["items"]) == 1
        first_entry = audit_before["items"][0]
        assert first_entry["seq"] == 1
        assert client.get(f"/api/traces/{first_entry['trace_id']}").status_code == 200

        retry = client.post(
            "/api/v1/guard/evaluate",
            content=payload,
            headers={"Content-Type": "application/json"},
        )
        assert retry.status_code == 200
        assert retry.json()["audit_seq"] == 2
        assert retry.json()["trace_id"] != first_entry["trace_id"]
        assert client.get("/api/v1/guard/audit/verify").json()["total_entries"] == 2
