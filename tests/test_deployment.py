from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from traceguard.config import load_settings
from traceguard.server import create_app

ROOT = Path(__file__).resolve().parents[1]


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_dockerfile_meets_c15_non_root_and_node24_contract() -> None:
    content = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM node:24-alpine AS ui-builder" in content
    assert "node:22" not in content
    assert "corepack enable" in content
    assert "corepack prepare pnpm@11.24.0 --activate" in content
    assert "pnpm install --frozen-lockfile" in content
    assert "pnpm build" in content
    assert not re.search(r"(?<!p)npm\s+install", content)
    assert "yarn " not in content

    assert "FROM python:3.12-slim AS runtime" in content
    assert "COPY --from=ghcr.io/astral-sh/uv:0.12.4 /uv /usr/local/bin/uv" in content
    assert "uv sync --frozen --no-dev --no-editable" in content
    assert "COPY pyproject.toml uv.lock README.md ./" in content
    assert "COPY --from=ui-builder /build/ui/dist /app/ui/dist" in content
    assert "USER appuser" in content

    for expected_env in (
        "TRACEGUARD_PUBLIC_DEMO=true",
        "TRACEGUARD_ALLOW_LIVE_JUDGE=false",
        "TRACEGUARD_ALLOW_REMOTE_JUDGE=false",
        "TRACEGUARD_DB_PATH=/tmp/traceguard.db",
        "TRACEGUARD_UI_DIST=/app/ui/dist",
        "TRACEGUARD_HOST=0.0.0.0",
        "WEB_CONCURRENCY=1",
        "PORT=8420",
    ):
        assert expected_env in content

    expected_cmd = (
        'CMD ["sh", "-c", "exec /app/.venv/bin/uvicorn traceguard.server:create_app '
        '--factory --host 0.0.0.0 --port \\"${PORT:-8420}\\" --workers 1 '
        '--no-proxy-headers --no-access-log"]'
    )
    assert expected_cmd in content


def test_dockerignore_excludes_secrets_dbs_and_dev_artifacts() -> None:
    lines = {
        line.strip()
        for line in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    for required_ignore in (
        ".git",
        ".env",
        ".env.*",
        ".venv",
        "node_modules",
        "**/node_modules",
        "ui/dist",
        "*.db",
        "*.db-*",
        "tests",
        "playwright-report",
        "test-results",
        "browser-artifacts",
    ):
        assert required_ignore in lines

    for must_not_ignore in (
        "pyproject.toml",
        "uv.lock",
        "README.md",
        "src",
        "ui/package.json",
        "ui/pnpm-lock.yaml",
        "ui/pnpm-workspace.yaml",
    ):
        assert must_not_ignore not in lines


def test_render_blueprint_is_valid_free_docker_service() -> None:
    raw = (ROOT / "render.yaml").read_text(encoding="utf-8")
    assert "${" not in raw
    data: Any = yaml.safe_load(raw)
    assert isinstance(data, dict)
    assert "databases" not in data

    services = data.get("services")
    assert isinstance(services, list) and len(services) == 1
    svc = services[0]
    assert svc["type"] == "web"
    assert svc["runtime"] == "docker"
    assert svc["plan"] == "free"
    assert svc["dockerfilePath"] == "./Dockerfile"
    assert svc["dockerContext"] == "."
    assert svc["healthCheckPath"] == "/healthz"
    assert svc["autoDeployTrigger"] == "off"
    assert "disk" not in svc and "disks" not in svc

    env_map = {item["key"]: item for item in svc["envVars"]}
    assert env_map["TRACEGUARD_PUBLIC_DEMO"]["value"] == "true"
    assert env_map["TRACEGUARD_ALLOW_LIVE_JUDGE"]["value"] == "false"
    assert env_map["TRACEGUARD_ALLOW_REMOTE_JUDGE"]["value"] == "false"
    assert env_map["TRACEGUARD_DB_PATH"]["value"] == "/tmp/traceguard.db"
    assert env_map["TRACEGUARD_UI_DIST"]["value"] == "/app/ui/dist"
    assert env_map["TRACEGUARD_HOST"]["value"] == "0.0.0.0"
    assert env_map["WEB_CONCURRENCY"]["value"] == "1"
    assert env_map["TRACEGUARD_ALLOWED_ORIGINS"]["sync"] is False
    assert "value" not in env_map["TRACEGUARD_ALLOWED_ORIGINS"]

    for secret_key in ("GEMINI_API_KEY", "GROQ_API_KEY", "GOOGLE_API_KEY"):
        assert secret_key not in env_map


def test_readme_and_env_example_match_deployment_contracts() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "https://render.com/deploy?repo=https://github.com/rishav-raj-genx/TraceGuard" in readme
    assert "cloudflared tunnel --url http://127.0.0.1:8420" in readme
    assert "traceguard ui --port 8420 --no-open" in readme
    assert "127.0.0.1:8765" in readme
    assert "18 traces and 3 audit entries" in readme
    assert "public_demo_judge_disabled" in readme
    assert "**not** a guaranteed zero-cost" in readme
    assert 'TRACEGUARD_ALLOWED_ORIGINS="*' not in readme
    assert "https://*.trycloudflare.com" not in readme

    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
    for expected in (
        "TRACEGUARD_HOST=127.0.0.1",
        "TRACEGUARD_PORT=8765",
        "TRACEGUARD_PUBLIC_DEMO=false",
        "TRACEGUARD_ALLOW_LIVE_JUDGE=false",
        "TRACEGUARD_ALLOW_REMOTE_JUDGE=false",
        "TRACEGUARD_ALLOWED_ORIGINS=",
        "TRACEGUARD_TRUSTED_PROXY_IPS=",
        "RENDER_EXTERNAL_URL=",
        "GEMINI_API_KEY=",
        "GROQ_API_KEY=",
    ):
        assert expected in env_example


def test_factory_ui_dist_missing_and_port_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "demo.db"
    missing_dist = tmp_path / "missing-ui-dist"
    monkeypatch.setenv("TRACEGUARD_PUBLIC_DEMO", "true")
    monkeypatch.setenv("TRACEGUARD_DB_PATH", str(db_path))
    monkeypatch.setenv("TRACEGUARD_UI_DIST", str(missing_dist))
    monkeypatch.setenv("TRACEGUARD_HOST", "0.0.0.0")
    monkeypatch.setenv("PORT", "8420")
    monkeypatch.setenv("TRACEGUARD_PORT", "9999")

    settings = load_settings()
    assert settings.port == 8420
    assert settings.ui_dist == missing_dist.resolve()
    assert settings.public_demo is True

    app = create_app(settings=settings)
    with TestClient(app, base_url="http://127.0.0.1:8420") as client:
        health = client.get("/healthz")
        assert health.status_code == 503
        assert health.json() == {
            "status": "degraded",
            "mode": "public_demo",
            "db_wal": True,
            "ui_bundled": False,
            "audit_entries": 3,
        }
        assert health.headers["x-content-type-options"] == "nosniff"
        assert health.headers["x-frame-options"] == "DENY"
        assert health.headers["referrer-policy"] == "strict-origin-when-cross-origin"

        root_html = client.get("/", headers={"Accept": "text/html"})
        assert root_html.status_code == 503
        assert root_html.json()["error"]["code"] == "ui_unavailable"


def test_container_smoke_e2e() -> None:
    if shutil.which("docker") is None:
        pytest.skip("Docker CLI unavailable: container verification blocked")

    image_tag = "traceguard:r2-local"
    container_name = f"traceguard-smoke-{int(time.time())}"
    fresh_name = f"{container_name}-fresh"
    host_port = _free_loopback_port()
    fresh_port = _free_loopback_port()

    subprocess.run(
        ["docker", "build", "--tag", image_tag, "."],
        cwd=ROOT,
        check=True,
    )

    def _wait_health(base_url: str) -> dict[str, Any]:
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            try:
                resp = httpx.get(f"{base_url}/healthz", timeout=2.0)
                if resp.status_code == 200:
                    return dict(resp.json())
            except httpx.HTTPError:
                pass
            time.sleep(0.25)
        raise AssertionError(f"Container at {base_url} did not become healthy")

    try:
        uid_out = subprocess.check_output(
            ["docker", "run", "--rm", image_tag, "id", "-u"],
            text=True,
        ).strip()
        assert int(uid_out) > 0

        layer_check = subprocess.check_output(
            [
                "docker",
                "run",
                "--rm",
                image_tag,
                "sh",
                "-c",
                (
                    "test ! -e /app/tests && test ! -e /app/.env "
                    "&& test ! -e /app/ui/node_modules && echo CLEAN"
                ),
            ],
            text=True,
        ).strip()
        assert layer_check == "CLEAN"

        subprocess.run(
            [
                "docker",
                "run",
                "-d",
                "--name",
                container_name,
                "--read-only",
                "--tmpfs",
                "/tmp:rw,noexec,nosuid",
                "-e",
                "PORT=9123",
                "-p",
                f"127.0.0.1:{host_port}:9123",
                image_tag,
            ],
            check=True,
        )

        base_url = f"http://127.0.0.1:{host_port}"
        origin = f"http://127.0.0.1:{host_port}"
        health = _wait_health(base_url)
        assert health == {
            "status": "ok",
            "mode": "public_demo",
            "db_wal": True,
            "ui_bundled": True,
            "audit_entries": 3,
        }

        index_resp = httpx.get(f"{base_url}/", headers={"Accept": "text/html"}, timeout=5.0)
        assert index_resp.status_code == 200
        assert "TraceGuard" in index_resp.text
        assert index_resp.headers["x-content-type-options"] == "nosniff"
        assert index_resp.headers["x-frame-options"] == "DENY"

        traces_resp = httpx.get(f"{base_url}/api/traces", timeout=5.0)
        assert traces_resp.status_code == 200
        assert traces_resp.json()["total"] == 18

        first_trace_id = traces_resp.json()["items"][0]["trace_id"]
        for judge_path in (
            f"/api/traces/{first_trace_id}/judge",
            f"/api/v1/traces/{first_trace_id}/judge",
        ):
            judge_resp = httpx.post(
                f"{base_url}{judge_path}",
                headers={"Origin": origin},
                json={"rubric": "accuracy"},
                timeout=5.0,
            )
            assert judge_resp.status_code == 403
            assert json.loads(judge_resp.text)["error"]["code"] == "public_demo_judge_disabled"

        ingest_resp = httpx.post(
            f"{base_url}/api/ingest",
            headers={"Origin": origin},
            json={"traces": []},
            timeout=5.0,
        )
        assert ingest_resp.status_code == 403
        assert json.loads(ingest_resp.text)["error"]["code"] == "public_demo_ingest_disabled"

        foreign_resp = httpx.post(
            f"{base_url}/api/v1/guard/evaluate",
            headers={"Origin": "https://evil.example"},
            json={
                "agent_id": "support-1",
                "agent_group": "support-agents",
                "tool_name": "query_customer_db",
                "arguments": {"order_id": "ORD-1"},
            },
            timeout=5.0,
        )
        assert foreign_resp.status_code == 403

        allow_resp = httpx.post(
            f"{base_url}/api/v1/guard/evaluate",
            headers={"Origin": origin},
            json={
                "agent_id": "support-1",
                "agent_group": "support-agents",
                "tool_name": "query_customer_db",
                "arguments": {"order_id": "ORD-1"},
            },
            timeout=5.0,
        )
        assert allow_resp.status_code == 200
        assert allow_resp.json()["decision"] == "ALLOW"

        halt_toggle = httpx.post(
            f"{base_url}/api/v1/guard/kill-switch",
            headers={"Origin": origin},
            json={"scope": "global", "target": None, "enabled": True, "reason": "smoke halt"},
            timeout=5.0,
        )
        assert halt_toggle.status_code == 200
        assert halt_toggle.json()["global_enabled"] is True

        halt_resp = httpx.post(
            f"{base_url}/api/v1/guard/evaluate",
            headers={"Origin": origin},
            json={
                "agent_id": "support-1",
                "agent_group": "support-agents",
                "tool_name": "query_customer_db",
                "arguments": {"order_id": "ORD-1"},
            },
            timeout=5.0,
        )
        assert halt_resp.status_code == 409
        assert halt_resp.json()["decision"] == "HALT_KILL_SWITCH"

        verify_resp = httpx.get(f"{base_url}/api/v1/guard/audit/verify", timeout=5.0)
        assert verify_resp.status_code == 200
        assert verify_resp.json() == {
            "valid": True,
            "total_entries": 5,
            "latest_hash": verify_resp.json()["latest_hash"],
            "broken_at_seq": None,
        }

        # R2-10: clean SIGTERM stop + restart preserves state; fresh replacement seeds 18/3.
        subprocess.run(["docker", "stop", "-t", "5", container_name], check=True)
        subprocess.run(["docker", "start", container_name], check=True)
        restarted_health = _wait_health(base_url)
        assert restarted_health["audit_entries"] == 5
        restarted_state = httpx.get(f"{base_url}/api/v1/guard/state", timeout=5.0)
        assert restarted_state.status_code == 200
        assert restarted_state.json()["global_enabled"] is True

        subprocess.run(
            [
                "docker",
                "run",
                "-d",
                "--name",
                fresh_name,
                "--read-only",
                "--tmpfs",
                "/tmp:rw,noexec,nosuid",
                "-p",
                f"127.0.0.1:{fresh_port}:8420",
                image_tag,
            ],
            check=True,
        )
        fresh_health = _wait_health(f"http://127.0.0.1:{fresh_port}")
        assert fresh_health["audit_entries"] == 3
    finally:
        subprocess.run(["docker", "rm", "-f", container_name], check=False)
        subprocess.run(["docker", "rm", "-f", fresh_name], check=False)
