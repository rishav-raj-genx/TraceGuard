from __future__ import annotations

import asyncio
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from importlib.metadata import version
from pathlib import Path
from threading import Thread
from time import monotonic
from urllib.parse import parse_qs, quote, unquote, urlsplit
from uuid import uuid4

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from playwright.sync_api import Browser, CDPSession, Page, Request, Route, expect, sync_playwright
from playwright.sync_api import Error as PlaywrightError
from pydantic import BaseModel, ConfigDict
from test_evals import Harness, reply, run_generated
from test_evals import sqlite_lifecycle as sqlite_lifecycle
from test_server_cli import _api_bundle, _cli_jsonl

from traceguard import models as m
from traceguard.adapters import Format, get_adapter
from traceguard.collector import configure_tracing, record_usage, trace_span
from traceguard.config import Settings
from traceguard.evals import judge as judge_module
from traceguard.evals.exporter import validate_rules
from traceguard.evals.judge import build_judge_payload
from traceguard.models import TraceBundle, TraceDetail, TracePage
from traceguard.seed import seed_demo
from traceguard.server import create_app
from traceguard.storage import Storage

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class LiveServer:
    url: str
    db_path: Path
    client: httpx.Client


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        instance = playwright.chromium.launch()
        try:
            yield instance
        finally:
            instance.close()


@pytest.fixture(scope="session")
def client_modules(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Compile the same client separately to exercise routes not yet exposed by the UI."""
    pnpm = shutil.which("pnpm")
    assert pnpm is not None, "pnpm must be installed before browser tests"
    output = tmp_path_factory.mktemp("client-modules")
    modules = output / "modules"
    config = output / "tsconfig.json"
    config.write_text(
        json.dumps(
            {
                "extends": str(ROOT / "ui/tsconfig.json"),
                "compilerOptions": {
                    "noEmit": False,
                    "outDir": str(modules),
                    "rootDir": str(ROOT / "ui/src"),
                    "types": [],
                },
                "include": [str(ROOT / "ui/src/api.ts"), str(ROOT / "ui/src/types.ts")],
            }
        )
    )
    result = subprocess.run(
        [
            pnpm,
            "--dir",
            str(ROOT / "ui"),
            "exec",
            "tsc",
            "--project",
            str(config),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    api = modules / "api.js"
    api.write_text(api.read_text().replace('"./types"', '"./types.js"'))
    harness = output / "waterfall-harness.js"
    harness.write_text(
        "import {createElement, useState} from "
        f"{json.dumps((ROOT / 'ui/node_modules/react/index.js').as_posix())};\n"
        "import {createRoot} from "
        f"{json.dumps((ROOT / 'ui/node_modules/react-dom/client.js').as_posix())};\n"
        "import SpanWaterfall, {buildWaterfallRows, relativeMs} from "
        f"{json.dumps((ROOT / 'ui/src/components/SpanWaterfall.tsx').as_posix())};\n"
        "export {buildWaterfallRows, relativeMs};\n"
        "export function mount(element, props) {\n"
        "  function Harness() {\n"
        "    const [selectedSpanId, onSelect] = useState(props.selectedSpanId);\n"
        "    return createElement(SpanWaterfall, {...props, selectedSpanId, onSelect});\n"
        "  }\n"
        "  const root = createRoot(element); root.render(createElement(Harness));\n"
        "  return () => root.unmount();\n"
        "}\n"
    )
    vite_config = output / "vite.config.mjs"
    vite_config.write_text(
        f"import base from {json.dumps((ROOT / 'ui/vite.config.ts').as_uri())};\n"
        "export default {...base, "
        + json.dumps(
            {
                "root": str(ROOT / "ui"),
                "define": {"process.env.NODE_ENV": '"production"'},
                "build": {
                    "outDir": str(modules),
                    "emptyOutDir": False,
                    "lib": {"entry": harness.as_posix(), "formats": ["es"]},
                    "rollupOptions": {"output": {"entryFileNames": "waterfall-harness.js"}},
                },
            }
        )[1:]
        + ";\n"
    )
    bundled = subprocess.run(
        [pnpm, "--dir", str(ROOT / "ui"), "exec", "vite", "build", "--config", str(vite_config)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert bundled.returncode == 0, bundled.stdout + bundled.stderr
    return modules


@pytest.fixture
def sdk_provider(monkeypatch: pytest.MonkeyPatch) -> Iterator[Harness]:
    harness = Harness()
    monkeypatch.setattr(judge_module, "_http_client", harness.client)
    yield harness
    assert all(client.is_closed for client in harness.clients)


@pytest.fixture
def runtime_settings(request: pytest.FixtureRequest) -> Settings:
    options: object = getattr(request, "param", {})
    return Settings.model_validate(options)


@pytest.fixture
def live_server(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    client_modules: Path,
    runtime_settings: Settings,
    sdk_provider: Harness,
) -> Iterator[LiveServer]:
    for key in tuple(os.environ):
        if key.startswith("TRACEGUARD_") or key in {
            "GEMINI_API_KEY",
            "GROQ_API_KEY",
            "GOOGLE_API_KEY",
        }:
            monkeypatch.delenv(key)
    build = tmp_path / "production UI"
    assert (ROOT / "ui/dist/index.html").is_file(), "Run pnpm --dir ui build before browser tests"
    shutil.copytree(ROOT / "ui/dist", build)
    shutil.copytree(client_modules, build / "assets/client")
    db_path = tmp_path / "seeded.db"
    storage = Storage(db_path)
    try:
        storage.initialize()
        result = seed_demo(storage)
        assert result.inserted == 15 and result.duplicates == 0
    finally:
        storage.close()
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    port = listener.getsockname()[1]
    settings = Settings.model_validate(
        {
            **runtime_settings.model_dump(exclude={"cors_origins"}),
            "db_path": db_path,
            "ui_dist": build,
            "port": port,
        }
    )
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings),
            host="127.0.0.1",
            port=port,
            access_log=False,
            proxy_headers=False,
            log_level="warning",
        )
    )
    thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    url = f"http://127.0.0.1:{port}"
    try:
        thread.start()
        with httpx.Client(base_url=url, timeout=0.5, trust_env=False) as client:
            deadline = monotonic() + 10
            while True:
                assert thread.is_alive(), "Server exited before health became ready"
                assert monotonic() < deadline, "Server health deadline exceeded"
                try:
                    health = client.get("/api/health", headers={"Origin": url})
                    assert health.status_code != 403, "Ephemeral app origin must be allowed"
                    if health.status_code == 200 and health.json() == {
                        "status": "ok",
                        "schema_version": 2,
                        "ui_available": True,
                        "remote_judge_enabled": settings.allow_remote_judge,
                        "public_demo": settings.public_demo,
                    }:
                        break
                except httpx.TransportError:
                    continue
            yield LiveServer(url, db_path, client)
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        if thread.is_alive():
            server.force_exit = True
            thread.join(timeout=5)
        listener.close()
        assert not thread.is_alive(), "Server did not shut down"


@dataclass
class BrowserObservations:
    allowed_requests: int = 0
    external: list[str] = field(default_factory=list)
    console_errors: list[str] = field(default_factory=list)
    page_errors: list[str] = field(default_factory=list)
    http_errors: list[str] = field(default_factory=list)
    network_errors: list[str] = field(default_factory=list)


@pytest.fixture
def browser_observations() -> BrowserObservations:
    return BrowserObservations()


@pytest.fixture
def page(
    browser: Browser,
    live_server: LiveServer,
    browser_observations: BrowserObservations,
    tmp_path: Path,
) -> Iterator[Page]:
    context = browser.new_context(viewport={"width": 1440, "height": 1000}, service_workers="block")
    tab = context.new_page()
    observations = browser_observations
    def observe_request(request: Request) -> None:
        if (urlsplit(request.url).scheme, urlsplit(request.url).netloc) == (
            "http", urlsplit(live_server.url).netloc
        ):
            observations.allowed_requests += 1
        else:
            observations.external.append(request.url)

    context.on("request", observe_request)
    tab.on("pageerror", lambda error: observations.page_errors.append(str(error)))
    tab.on(
        "console",
        lambda message: (
            observations.console_errors.append(message.text) if message.type == "error" else None
        ),
    )
    context.on(
        "response",
        lambda response: (
            observations.http_errors.append(f"{response.status} {urlsplit(response.url).path}")
            if response.status >= 400
            else None
        ),
    )
    context.on(
        "requestfailed",
        lambda request: observations.network_errors.append(
            f"{request.failure} {urlsplit(request.url).path}"
        ),
    )

    def local_only(route: Route) -> None:
        url = route.request.url
        if (urlsplit(url).scheme, urlsplit(url).netloc) == (
            "http",
            urlsplit(live_server.url).netloc,
        ):
            route.continue_()
        else:
            route.abort()

    context.route("**/*", local_only)
    try:
        yield tab
        (tmp_path / "browser-observations.json").write_text(
            json.dumps(observations.__dict__, indent=2)
        )
        assert not observations.page_errors, observations.page_errors
        assert not observations.external, observations.external
    finally:
        context.close()


def summaries(server: LiveServer, **query: str | int) -> TracePage:
    response = server.client.get("/api/traces", params=query)
    assert response.status_code == 200
    return TracePage.model_validate_json(response.content)


def selected(page: Page, trace_id: str) -> None:
    expect(
        page.get_by_role("article", name="Selected trace", include_hidden=True)
    ).to_have_attribute("data-trace-id", trace_id)
    expect(page.locator(f'button[data-trace-id="{trace_id}"]')).to_have_attribute(
        "aria-pressed", "true"
    )


def delete_traces(server: LiveServer, identities: list[str]) -> None:
    with sqlite3.connect(server.db_path) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.executemany(
            "DELETE FROM traces WHERE trace_id=?", [(identity,) for identity in identities]
        )


def add_trace(server: LiveServer, name: str, output: str = "output") -> str:
    identity = uuid4().hex
    bundle = TraceBundle.model_validate(
        {
            "trace": {
                "trace_id": identity,
                "source": "sdk",
                "name": name,
                "started_at": "2026-12-06T00:00:00Z",
                "ended_at": None,
                "status": "incomplete",
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "latency_ms": 0,
                "created_at": "2026-12-06T00:00:00Z",
                "user_input": {"question": "local fixture"},
                "output": output,
            },
            "spans": [],
        }
    )
    response = server.client.post("/api/ingest", json={"traces": [bundle.model_dump(mode="json")]})
    assert response.status_code == 200 and response.json()["inserted"] == 1
    return identity


def test_production_navigation_and_stable_refresh(
    page: Page, live_server: LiveServer, tmp_path: Path
) -> None:
    records = summaries(live_server)
    page.goto(live_server.url)
    expect(page.get_by_role("list", name="Trace results").get_by_role("button")).to_have_count(15)
    selected(page, records.items[0].trace_id)
    target = records.items[2]
    page.locator(f'button[data-trace-id="{target.trace_id}"]').click()
    selected(page, target.trace_id)
    page.get_by_role("button", name="Refresh traces").click()
    expect(page.get_by_label("Trace range", exact=True)).to_have_text("1–15 of 15")
    selected(page, target.trace_id)
    page.screenshot(path=tmp_path / "navigation.png", full_page=True)


def test_actual_label_source_search_and_empty_states(page: Page, live_server: LiveServer) -> None:
    page.goto(live_server.url)
    for label, count in [("GOOD", 5), ("BAD", 7), ("UNREVIEWED", 3)]:
        page.get_by_label("Review label", exact=True).select_option(label)
        expect(page.get_by_role("list", name="Trace results").get_by_role("button")).to_have_count(
            count
        )
        for item in summaries(live_server, label=label).items:
            expect(page.locator(f'button[data-trace-id="{item.trace_id}"]')).to_be_visible()
    page.get_by_label("Source", exact=True).select_option("sdk")
    expect(page.get_by_text("No traces found", exact=True)).to_be_visible()
    expect(page.get_by_role("article", name="Selected trace")).to_have_count(0)
    page.get_by_label("Source", exact=True).select_option("seed")
    expect(page.get_by_role("list", name="Trace results").get_by_role("button")).to_have_count(3)
    page.get_by_label("Review label", exact=True).select_option("")
    first = summaries(live_server).items[0]
    page.get_by_role("searchbox").fill(first.name)
    expected = summaries(live_server, q=first.name)
    expect(page.get_by_role("list", name="Trace results").get_by_role("button")).to_have_count(
        expected.total
    )
    selected(page, first.trace_id)
    page.get_by_role("searchbox").fill("no-match-literal-%_雪")
    expect(page.get_by_text("No traces found", exact=True)).to_be_visible()
    expect(page.get_by_label("Trace range", exact=True)).to_have_text("0 of 0")
    expect(page.get_by_role("button", name="Next", exact=True)).to_be_disabled()


def test_pagination_boundaries_and_filter_reset(page: Page, live_server: LiveServer) -> None:
    page.goto(live_server.url)
    expect(page.get_by_role("button", name="Previous", exact=True)).to_be_disabled()
    page.get_by_label("Per page", exact=True).select_option("5")
    expect(page.get_by_label("Trace range", exact=True)).to_have_text("1–5 of 15")
    page.get_by_role("button", name="Next", exact=True).click()
    expect(page.get_by_label("Trace range", exact=True)).to_have_text("6–10 of 15")
    selected(page, summaries(live_server, limit=5, offset=5).items[0].trace_id)
    page.get_by_role("button", name="Next", exact=True).click()
    expect(page.get_by_label("Trace range", exact=True)).to_have_text("11–15 of 15")
    expect(page.get_by_role("button", name="Next", exact=True)).to_be_disabled()
    page.get_by_role("button", name="Previous", exact=True).click()
    expect(page.get_by_label("Trace range", exact=True)).to_have_text("6–10 of 15")
    page.get_by_label("Review label", exact=True).select_option("BAD")
    expect(page.get_by_label("Trace range", exact=True)).to_have_text("1–5 of 7")
    expect(page.get_by_role("button", name="Previous", exact=True)).to_be_disabled()


def test_real_empty_database(page: Page, live_server: LiveServer) -> None:
    delete_traces(live_server, [item.trace_id for item in summaries(live_server).items])
    page.goto(live_server.url)
    expect(page.get_by_text("No traces found", exact=True)).to_be_visible()
    expect(page.get_by_role("article", name="Selected trace")).to_have_count(0)
    expect(page.get_by_role("button", name="Next", exact=True)).to_be_disabled()
    expect(page.get_by_role("button", name="Previous", exact=True)).to_be_disabled()


def test_long_hostile_text_zero_tokens_and_incomplete_latency(
    page: Page, live_server: LiveServer
) -> None:
    hostile = '<img src=x onerror="globalThis.traceguardInjected=true">'
    identity = add_trace(live_server, hostile + "長" * 2000, hostile)
    page.set_viewport_size({"width": 375, "height": 812})
    page.goto(live_server.url)
    page.get_by_label("Source", exact=True).select_option("sdk")
    selected(page, identity)
    row = page.locator(f'button[data-trace-id="{identity}"]')
    expect(row).to_contain_text("0 tokens")
    expect(row).to_contain_text("Latency incomplete")
    page.get_by_role("tab", name="Waterfall", exact=True).click()
    page.get_by_text("Trace input and output", exact=True).click()
    expect(page.get_by_role("article", name="Selected trace")).to_contain_text(hostile)
    expect(page.locator("img")).to_have_count(0)
    assert page.evaluate("typeof globalThis.traceguardInjected") == "undefined"
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_network_failure_and_retry(page: Page, live_server: LiveServer) -> None:
    pattern = "**/api/traces?*"
    page.route(pattern, lambda route: route.abort("connectionrefused"))
    page.goto(live_server.url)
    page.get_by_role("button", name="Refresh traces", exact=True).click()
    expect(page.get_by_role("alert")).to_contain_text("Cannot reach the local TraceGuard server")
    page.unroute(pattern)
    page.get_by_role("button", name="Retry traces", exact=True).click()
    expect(page.get_by_role("list", name="Trace results").get_by_role("button")).to_have_count(15)
    expect(page.get_by_role("alert")).to_have_count(0)


@pytest.mark.parametrize("fault", ["missing", "invalid_json", "unknown", "selection", "shape"])
def test_invalid_initial_snapshot_falls_back_to_real_api(
    page: Page, live_server: LiveServer, fault: str
) -> None:
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))

    def corrupt(route: Route) -> None:
        response = route.fetch()
        html = response.text()
        pattern = r'(<script type="application/json" id="traceguard-bootstrap">)(.*?)(</script>)'
        match = re.search(pattern, html)
        assert match is not None
        value = json.loads(match[2])
        if fault == "unknown":
            value["unexpected"] = True
        elif fault == "selection":
            value["page"]["items"].reverse()
        elif fault == "shape":
            value["detail"]["trace"]["total_tokens"] = "invalid"
        replacement = "" if fault == "missing" else (
            match[1] + ("{" if fault == "invalid_json" else json.dumps(value)) + match[3]
        )
        route.fulfill(
            response=response, body=html[:match.start()] + replacement + html[match.end():]
        )

    page.route(live_server.url + "/", corrupt)
    page.goto(live_server.url)
    selected(page, summaries(live_server).items[0].trace_id)
    expect(page.get_by_label("Corrected output", exact=True)).to_be_enabled()
    api_paths = {unquote(urlsplit(url).path) for url in requests if "/api/" in url}
    first_id = summaries(live_server).items[0].trace_id
    assert api_paths == {"/api/health", "/api/traces", f"/api/traces/{first_id}"}
    expect(page.locator("#traceguard-bootstrap")).to_have_count(0)


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "unknown",
        "type",
        "negative",
        "token_sum",
        "duplicate",
        "invalid_json",
        "html",
        "calendar",
        "micro_order",
        "zero_year",
    ],
)
def test_malformed_list_is_rejected(page: Page, live_server: LiveServer, fault: str) -> None:
    payload = summaries(live_server).model_dump(mode="json")

    def corrupt(route: Route) -> None:
        value = json.loads(json.dumps(payload))
        if fault == "missing":
            del value["items"][0]["status"]
        elif fault == "unknown":
            value["items"][0]["unexpected"] = "field"
        elif fault == "type":
            value["items"][0]["latency_ms"] = "0"
        elif fault == "negative":
            value["total"] = -1
        elif fault == "token_sum":
            value["items"][0]["total_tokens"] += 1
        elif fault == "duplicate":
            value["items"][1] = value["items"][0]
        elif fault == "calendar":
            value["items"][0]["started_at"] = "2026-02-30T00:00:00Z"
            value["items"][0]["ended_at"] = "2026-03-02T00:00:00Z"
        elif fault == "micro_order":
            value["items"][0]["started_at"] = "2026-12-06T00:00:00.000002Z"
            value["items"][0]["ended_at"] = "2026-12-06T00:00:00.000001Z"
        elif fault == "zero_year":
            value["items"][0]["started_at"] = "0000-01-01T00:00:00Z"
            value["items"][0]["ended_at"] = None
        body = "{" if fault == "invalid_json" else json.dumps(value)
        route.fulfill(
            status=200,
            content_type="text/html" if fault == "html" else "application/json",
            body=body,
        )

    page.route("**/api/traces?*", corrupt)
    page.goto(live_server.url)
    page.get_by_role("button", name="Refresh traces", exact=True).click()
    expect(page.get_by_role("alert")).to_contain_text("server")
    expect(page.get_by_role("list", name="Trace results").get_by_role("button")).to_have_count(0)
    expect(page.get_by_role("article", name="Selected trace")).to_have_count(1)


def test_hostile_server_error_is_text(page: Page, live_server: LiveServer) -> None:
    message = '<img src=x onerror="globalThis.traceguardInjected=true">'
    page.route(
        "**/api/traces?*",
        lambda route: route.fulfill(
            status=503,
            content_type="application/json",
            body=json.dumps({"error": {"code": "storage_unavailable", "message": message}}),
        ),
    )
    page.goto(live_server.url)
    page.get_by_role("button", name="Refresh traces", exact=True).click()
    expect(page.get_by_role("alert")).to_contain_text(message)
    expect(page.locator("img")).to_have_count(0)
    assert page.evaluate("typeof globalThis.traceguardInjected") == "undefined"


def test_deleted_trace_and_refresh_recovery(page: Page, live_server: LiveServer) -> None:
    records = summaries(live_server)
    page.goto(live_server.url)
    selected(page, records.items[0].trace_id)
    deleted = records.items[1].trace_id
    delete_traces(live_server, [deleted])
    page.locator(f'button[data-trace-id="{deleted}"]').click()
    expect(page.get_by_role("alert")).to_have_text("Trace not foundRetry details")
    expect(page.get_by_role("article", name="Selected trace")).to_have_count(0)
    page.get_by_role("button", name="Refresh traces").click()
    expect(page.get_by_label("Trace range", exact=True)).to_have_text("1–14 of 14")
    selected(page, records.items[0].trace_id)


def test_shrinking_last_page_returns_to_valid_offset(page: Page, live_server: LiveServer) -> None:
    page.goto(live_server.url)
    page.get_by_label("Per page", exact=True).select_option("10")
    expect(page.get_by_label("Trace range", exact=True)).to_have_text("1–10 of 15")
    page.get_by_role("button", name="Next", exact=True).click()
    expect(page.get_by_label("Trace range", exact=True)).to_have_text("11–15 of 15")
    delete_traces(live_server, [item.trace_id for item in summaries(live_server, offset=10).items])
    page.get_by_role("button", name="Refresh traces").click()
    expect(page.get_by_label("Trace range", exact=True)).to_have_text("1–10 of 10")
    expect(page.get_by_role("button", name="Previous", exact=True)).to_be_disabled()
    delete_traces(live_server, [item.trace_id for item in summaries(live_server).items])
    page.get_by_role("button", name="Refresh traces").click()
    expect(page.get_by_label("Trace range", exact=True)).to_have_text("0 of 0")
    expect(page.get_by_role("button", name="Previous", exact=True)).to_be_disabled()


def test_rapid_selection_aborts_and_ignores_old_detail(page: Page, live_server: LiveServer) -> None:
    records = summaries(live_server)
    slow, latest = records.items[1:3]
    old_body = live_server.client.get(f"/api/traces/{slow.trace_id}").text
    held: list[Route] = []
    failed: list[str] = []
    page.on("requestfailed", lambda request: failed.append(request.url))
    page.goto(live_server.url)
    selected(page, records.items[0].trace_id)
    page.route(f"**/api/traces/{quote(slow.trace_id, safe='')}", lambda route: held.append(route))
    page.locator(f'button[data-trace-id="{slow.trace_id}"]').click()
    expect(page.get_by_text("Loading trace details…", exact=True)).to_be_visible()
    page.locator(f'button[data-trace-id="{latest.trace_id}"]').click()
    selected(page, latest.trace_id)
    assert held and any(unquote(url).endswith(slow.trace_id) for url in failed)
    held[0].fulfill(status=200, content_type="application/json", body=old_body)
    selected(page, latest.trace_id)


def test_rapid_filters_abort_and_ignore_old_page(page: Page, live_server: LiveServer) -> None:
    first = summaries(live_server).items[0]
    held: list[Route] = []
    failed: list[str] = []
    page.on("requestfailed", lambda request: failed.append(request.url))

    def hold_old(route: Route) -> None:
        if parse_qs(urlsplit(route.request.url).query).get("q") == [first.name]:
            held.append(route)
        else:
            route.fallback()

    page.goto(live_server.url)
    selected(page, first.trace_id)
    page.route("**/api/traces?*", hold_old)
    page.get_by_role("searchbox").fill(first.name)
    expect(page.get_by_text("Loading traces…", exact=True)).to_be_visible()
    page.get_by_role("searchbox").fill("latest-no-results")
    expect(page.get_by_text("No traces found", exact=True)).to_be_visible()
    assert held and any(parse_qs(urlsplit(url).query).get("q") == [first.name] for url in failed)
    held[0].fulfill(
        status=200,
        content_type="application/json",
        body=summaries(live_server, q=first.name).model_dump_json(),
    )
    expect(page.get_by_text("No traces found", exact=True)).to_be_visible()
    expect(page.get_by_role("article", name="Selected trace")).to_have_count(0)


def test_malformed_detail_and_retry(page: Page, live_server: LiveServer) -> None:
    first = summaries(live_server).items[0]
    body = live_server.client.get(f"/api/traces/{first.trace_id}").json()
    body["spans"][0]["trace_id"] = "f" * 32
    pattern = f"**/api/traces/{quote(first.trace_id, safe='')}"
    page.route(
        pattern,
        lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(body)
        ),
    )
    page.goto(live_server.url)
    page.get_by_role("button", name="Refresh traces", exact=True).click()
    expect(page.get_by_role("alert")).to_contain_text("does not match the TraceGuard contract")
    page.unroute(pattern)
    page.get_by_role("button", name="Retry details", exact=True).click()
    selected(page, first.trace_id)


def test_client_all_routes_and_real_downloads(page: Page, live_server: LiveServer) -> None:
    page.goto(live_server.url)
    selected(page, summaries(live_server).items[0].trace_id)
    identity = add_trace(live_server, "Client route contract", "wrong")
    result = page.evaluate(
        """async (identity) => {
        const api = await import('/assets/client/api.js');
        const types = await import('/assets/client/types.js');
        const health = await api.getHealth();
        const query = {label: null, source: 'sdk', q: '', limit: 50, offset: 0};
        const page = await api.listTraces(query);
        const detail = await api.getTrace(identity);
        const ingest = await api.ingestTraces({traces: [
            {trace: detail.trace, spans: detail.spans}
        ]});
        const review = await api.saveReview(identity, {
            label: 'BAD', corrected_output: 'correct', must_contain: ['correct']
        });
        let judge;
        try { await api.judgeTrace(identity, {rubric: 'Check facts'}); }
        catch (error) {
            if (!(error instanceof api.ApiError)) throw error;
            judge = {code: error.code, status: error.status, run: error.run};
        }
        const calibration = await api.getCalibration({
            rubric_hash: 'c'.repeat(64), provider: 'ollama',
            model: 'explicit-local', resolved_model: null
        });
        const tests = await api.exportTests({trace_ids: [identity]});
        const dataset = await api.exportDataset({trace_ids: [identity]});
        let abort;
        const controller = new AbortController(); controller.abort();
        try { await api.getHealth(controller.signal); }
        catch (error) { if (!(error instanceof api.ApiError)) throw error; abort = error.code; }
        return {health, count: page.total, ingest, review, judge, calibration, abort,
            tests: {filename: tests.filename, written: tests.written,
                skipped: tests.skipped, body: await tests.blob.text()},
            dataset: {filename: dataset.filename, written: dataset.written,
                body: await dataset.blob.text()},
            guards: [types.isJsonValue({x: [null, true, 0, '雪']}), !types.isJsonValue(NaN),
                !types.isTracePage({...page, total: false}),
                !types.isHealthResponse({...health, schema_version: true})]};
    }""",
        identity,
    )
    assert result["health"]["ui_available"] and result["count"] == 1
    assert result["ingest"] == {"inserted": 0, "duplicates": 1, "warnings": []}
    assert result["review"]["trace_id"] == identity
    assert result["judge"]["status"] == 503 and result["judge"]["run"]["status"] == "unavailable"
    assert result["judge"]["code"] == "remote_judging_disabled"
    assert result["calibration"]["n"] == 0 and result["calibration"]["recall"] is None
    assert result["abort"] == "aborted" and all(result["guards"])
    assert result["tests"]["filename"] == "test_traceguard_regressions.py"
    assert result["tests"]["written"] == 1 and result["tests"]["skipped"] == 0
    compile(result["tests"]["body"], "download.py", "exec")
    rows = [json.loads(line) for line in result["dataset"]["body"].splitlines()]
    assert len(rows) == 1 and rows[0]["trace_id"] == identity and rows[0]["schema_version"] == 1
    with page.expect_download() as pending:
        page.evaluate(
            """async (identity) => {
            const api = await import('/assets/client/api.js');
            api.saveDownload(await api.exportDataset({trace_ids: [identity]}));
        }""",
            identity,
        )
    download = pending.value
    assert download.suggested_filename == "traceguard-golden.jsonl"
    path = download.path()
    assert path is not None and json.loads(path.read_text())["trace_id"] == identity


@pytest.mark.parametrize("fault", ["media", "filename", "missing_count", "count", "empty"])
def test_client_rejects_invalid_downloads(page: Page, live_server: LiveServer, fault: str) -> None:
    response = live_server.client.post("/api/export/dataset", json={"trace_ids": None})
    assert response.status_code == 200
    headers = {
        "Content-Type": "application/x-ndjson",
        "Content-Disposition": 'attachment; filename="traceguard-golden.jsonl"',
        "X-TraceGuard-Written": response.headers["X-TraceGuard-Written"],
        "X-TraceGuard-Skipped": response.headers["X-TraceGuard-Skipped"],
    }
    if fault == "media":
        headers["Content-Type"] = "text/html"
    elif fault == "filename":
        headers["Content-Disposition"] = 'attachment; filename="../../unsafe.html"'
    elif fault == "missing_count":
        del headers["X-TraceGuard-Written"]
    elif fault == "count":
        headers["X-TraceGuard-Skipped"] = "-1"
    page.route(
        "**/api/export/dataset",
        lambda route: route.fulfill(
            status=200,
            headers=headers,
            body=b"" if fault == "empty" else response.content,
        ),
    )
    page.goto(live_server.url)
    result = page.evaluate("""async () => {
        const api = await import('/assets/client/api.js');
        try { await api.exportDataset({trace_ids: null}); return 'unexpected_success'; }
        catch (error) {
            if (!(error instanceof api.ApiError)) throw error;
            return error.code;
        }
    }""")
    assert result == "invalid_response"


@dataclass(frozen=True)
class WaterfallFixture:
    trace_id: str
    span_ids: dict[str, str]


def ingest_waterfall(server: LiveServer, many: int = 0) -> WaterfallFixture:
    identity = uuid4().hex
    origin = datetime(2026, 12, 6, tzinfo=timezone.utc)

    def stamp(milliseconds: float) -> str:
        return (origin + timedelta(milliseconds=milliseconds)).isoformat().replace("+00:00", "Z")

    def span(
        name: str,
        index: int,
        parent: int | None,
        start: float,
        duration: float,
        tokens: tuple[int, int] = (0, 0),
        unfinished: bool = False,
    ) -> dict[str, object]:
        return {
            "trace_id": identity,
            "span_id": f"{index:032x}",
            "parent_span_id": None if parent is None else f"{parent:032x}",
            "name": name,
            "kind": "agent" if parent is None else "tool",
            "started_at": stamp(start),
            "ended_at": None if unfinished else stamp(start + duration),
            "status": "incomplete" if unfinished else "error" if index == 3 else "ok",
            "input_payload": {"text": f"Input for {name}", "contact": "span-canary@example.com"},
            "output_payload": f"Output for {name}",
            "attributes": {"fixture": name, "markup": "<img src=x onerror=alert(1)>"},
            "input_tokens": tokens[0],
            "output_tokens": tokens[1],
            "latency_ms": duration,
        }

    if many:
        spans = [
            span(
                f"Chain span {index}", index + 100, None if index == 0 else index + 99, index * 2, 1
            )
            for index in range(many)
        ]
        spans[-1]["output_payload"] = "長" * 18_000
        input_tokens, output_tokens = 0, 0
    else:
        spans = [
            span("Child beyond trace", 3, 1, 250, 400, (5, 7)),
            span("Zero B", 4, 1, 100, 0),
            span("Parent", 1, None, 0, 100, (2, 3)),
            span("Unfinished child", 6, 1, 300, 25, unfinished=True),
            span("Earlier forest root", 5, None, -50, 50),
            span("Fractional child", 7, 1, 125.125, 1.5),
            span("Zero A", 2, 1, 100, 0),
        ]
        input_tokens, output_tokens = 7, 10
    bundle = TraceBundle.model_validate(
        {
            "trace": {
                "trace_id": identity,
                "source": "sdk",
                "name": "Waterfall layout fixture",
                "started_at": stamp(0),
                "ended_at": stamp(500),
                "status": "ok",
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "total_tokens": input_tokens + output_tokens,
                "latency_ms": 500,
                "created_at": stamp(500),
                "user_input": "Trace-level input",
                "output": "Trace-level output",
            },
            "spans": spans,
        }
    )
    response = server.client.post("/api/ingest", json={"traces": [bundle.model_dump(mode="json")]})
    assert response.status_code == 200
    return WaterfallFixture(identity, {item.name: item.span_id for item in bundle.spans})


def open_waterfall(page: Page, server: LiveServer, fixture: WaterfallFixture) -> None:
    page.goto(server.url)
    page.get_by_label("Source", exact=True).select_option("sdk")
    selected(page, fixture.trace_id)


def test_waterfall_hierarchy_timing_and_scrubbed_payloads(
    page: Page, live_server: LiveServer, tmp_path: Path
) -> None:
    fixture = ingest_waterfall(live_server)
    open_waterfall(page, live_server, fixture)
    rows = page.get_by_role("list", name="Span rows").get_by_role("button")
    expect(rows).to_have_count(7)
    assert rows.evaluate_all("nodes => nodes.map(node => node.dataset.spanId)") == [
        fixture.span_ids[name]
        for name in [
            "Earlier forest root",
            "Parent",
            "Zero A",
            "Zero B",
            "Fractional child",
            "Child beyond trace",
            "Unfinished child",
        ]
    ]
    detail = TraceDetail.model_validate_json(
        live_server.client.get(f"/api/traces/{fixture.trace_id}").content
    )
    reversed_order = page.evaluate(
        """async (spans) => {
        const harness = await import('/assets/client/waterfall-harness.js');
        return harness.buildWaterfallRows(spans.reverse()).rows.map(row => row.span.span_id);
    }""",
        [span.model_dump(mode="json") for span in detail.spans],
    )
    assert reversed_order == rows.evaluate_all("nodes => nodes.map(node => node.dataset.spanId)")
    parent = page.locator(f'button[data-span-id="{fixture.span_ids["Parent"]}"]')
    child = page.locator(f'button[data-span-id="{fixture.span_ids["Child beyond trace"]}"]')
    expect(parent).to_have_attribute("data-depth", "0")
    expect(parent).to_contain_text("Own tokens: 2 input · 3 output")
    expect(child).to_have_attribute("data-depth", "1")
    expect(child).to_contain_text("Start +250 ms · Duration 400 ms")
    expect(child).to_contain_text("Own tokens: 5 input · 7 output")
    expect(child).to_contain_text("error")
    assert (
        child.locator(".span-name").evaluate("node => getComputedStyle(node).paddingInlineStart")
        == "12px"
    )
    expect(page.get_by_text("-50 ms – 650 ms relative to trace start", exact=True)).to_be_visible()
    bar = child.locator(".span-bar")
    assert bar.get_attribute("data-start-ms") == "250"
    assert bar.get_attribute("data-duration-ms") == "400"
    ratio = bar.evaluate(
        "node => node.getBoundingClientRect().width / "
        "node.parentElement.getBoundingClientRect().width"
    )
    assert ratio == pytest.approx(400 / 700, abs=0.005)
    zero = page.locator(f'button[data-span-id="{fixture.span_ids["Zero A"]}"]')
    expect(zero).to_contain_text("Duration 0 ms")
    assert zero.locator(".span-bar").evaluate("node => node.getBoundingClientRect().width") >= 3
    fractional = page.locator(f'button[data-span-id="{fixture.span_ids["Fractional child"]}"]')
    expect(fractional).to_contain_text("Start +125.125 ms · Duration 1.5 ms")
    unfinished = page.locator(f'button[data-span-id="{fixture.span_ids["Unfinished child"]}"]')
    expect(unfinished).to_contain_text("Unfinished · recorded 25 ms")
    expect(unfinished.locator(".span-bar")).to_have_class(
        "span-bar span-bar-incomplete span-bar-unfinished"
    )
    expect(
        page.get_by_text("Select a span to inspect its input, output, and attributes.")
    ).to_be_visible()
    child.click()
    expect(child).to_have_attribute("aria-pressed", "true")
    inspector = page.get_by_role("region", name="Selected span", exact=True)
    expect(inspector).to_contain_text("Input for Child beyond trace")
    expect(inspector).to_contain_text("Output for Child beyond trace")
    expect(inspector).to_contain_text("[REDACTED]")
    expect(inspector).to_contain_text("<img src=x onerror=alert(1)>")
    expect(inspector).not_to_contain_text("span-canary@example.com")
    expect(inspector.locator("img")).to_have_count(0)
    child.focus()
    page.screenshot(path=tmp_path / "waterfall-desktop.png", full_page=True)


def test_desktop_independent_scrolling_and_many_deep_spans(
    page: Page, live_server: LiveServer, tmp_path: Path
) -> None:
    fixture = ingest_waterfall(live_server, many=240)
    open_waterfall(page, live_server, fixture)
    last = page.locator(f'button[data-span-id="{fixture.span_ids["Chain span 239"]}"]')
    last.click()
    expect(last).to_have_attribute("data-depth", "239")
    expect(last).to_contain_text("Level 240")
    expect(page.get_by_role("region", name="Selected span", exact=True)).to_contain_text("長" * 100)
    page.get_by_label("Source", exact=True).select_option("")
    expect(page.get_by_role("list", name="Trace results").get_by_role("button")).to_have_count(16)
    metrics = page.evaluate("""() => {
        const list = document.querySelector('#panel-traces .reviewer-pane > div');
        const center = document.querySelector('[aria-label="Waterfall content"]');
        const review = document.querySelector('[aria-label="Review content"]');
        const timeline = document.querySelector('[aria-label="Span timeline"]');
        list.scrollTop = 0; center.scrollTop = 0; timeline.scrollTop = 0;
        list.scrollTop = 90;
        const independentList = list.scrollTop > 0 && center.scrollTop === 0;
        center.scrollTop = 110;
        const independentCenter = center.scrollTop > 0 && list.scrollTop === 90;
        timeline.scrollTop = 500;
        const panes = [list, center, review].map(node => ({
            overflow: getComputedStyle(node).overflowY,
            width: node.clientWidth, height: node.clientHeight,
            scrollWidth: node.scrollWidth, scrollHeight: node.scrollHeight,
            top: node.getBoundingClientRect().top, bottom: node.getBoundingClientRect().bottom
        }));
        return {width: innerWidth, height: innerHeight,
            bodyWidth: document.documentElement.scrollWidth,
            bodyHeight: document.documentElement.scrollHeight,
            independentList, independentCenter, timelineScrolled: timeline.scrollTop > 0, panes};
    }""")
    assert metrics["width"] == 1440
    assert metrics["bodyWidth"] <= metrics["width"]
    assert metrics["bodyHeight"] <= metrics["height"]
    assert (
        metrics["independentList"] and metrics["independentCenter"] and metrics["timelineScrolled"]
    )
    assert all(pane["overflow"] == "auto" and pane["height"] > 0 for pane in metrics["panes"])
    assert all(pane["scrollWidth"] <= pane["width"] for pane in metrics["panes"])
    assert all(0 <= pane["top"] < pane["bottom"] <= metrics["height"] for pane in metrics["panes"])
    (tmp_path / "layout-metrics.json").write_text(json.dumps(metrics, indent=2))
    page.screenshot(path=tmp_path / "many-spans-desktop.png", full_page=True)


@pytest.mark.parametrize("width,height", [(320, 640), (375, 812), (1440, 500)])
def test_responsive_panes_keyboard_focus_and_reduced_motion(
    page: Page, live_server: LiveServer, tmp_path: Path, width: int, height: int
) -> None:
    fixture = ingest_waterfall(live_server)
    page.set_viewport_size({"width": width, "height": height})
    page.emulate_media(reduced_motion="reduce")
    open_waterfall(page, live_server, fixture)
    if width < 960:
        traces = page.get_by_role("tab", name="Traces", exact=True)
        traces.focus()
        traces.press("ArrowRight")
        waterfall = page.get_by_role("tab", name="Waterfall", exact=True)
        expect(waterfall).to_be_focused()
        expect(waterfall).to_have_attribute("aria-selected", "true")
        expect(page.get_by_role("tabpanel", name="Waterfall", exact=True)).to_be_visible()
        expect(page.get_by_role("tabpanel", name="Traces", exact=True)).to_be_hidden()
        waterfall.press("End")
        review = page.get_by_role("tab", name="Review", exact=True)
        expect(review).to_be_focused()
        expect(page.get_by_role("tabpanel", name="Review", exact=True)).to_be_visible()
        expect(
            page.get_by_role("tabpanel", name="Review", exact=True).get_by_role(
                "button", name="Save review", exact=True
            )
        ).to_be_disabled()
        review.press("Home")
        page.locator(f'button[data-trace-id="{fixture.trace_id}"]').click()
        expect(page.get_by_role("tabpanel", name="Waterfall", exact=True)).to_be_focused()
    first = page.get_by_role("list", name="Span rows").get_by_role("button").first
    first.focus()
    first.press("Enter")
    expect(first).to_have_attribute("aria-pressed", "true")
    assert first.evaluate("node => getComputedStyle(node).outlineStyle") == "solid"
    assert first.evaluate("node => getComputedStyle(node).outlineWidth") == "2px"
    assert first.evaluate("node => getComputedStyle(node).transitionDuration") == "0s"
    assert first.evaluate("""node => {
        const row = node.getBoundingClientRect();
        const timeline = node.closest('[aria-label="Span timeline"]').getBoundingClientRect();
        const pane = node.closest('[aria-label="Waterfall content"]').getBoundingClientRect();
        return row.top >= Math.max(timeline.top, pane.top) + 3
            && row.bottom <= Math.min(timeline.bottom, pane.bottom) - 3;
    }""")
    assert page.evaluate("matchMedia('(prefers-reduced-motion: reduce)').matches")
    assert page.evaluate(
        "document.documentElement.scrollWidth <= innerWidth && "
        "document.documentElement.scrollHeight <= innerHeight"
    )
    page.screenshot(path=tmp_path / f"focus-{width}-{height}.png", full_page=True)


def test_resizing_preserves_selection_and_clears_span_for_new_trace(
    page: Page, live_server: LiveServer
) -> None:
    fixture = ingest_waterfall(live_server)
    open_waterfall(page, live_server, fixture)
    row = page.locator(f'button[data-span-id="{fixture.span_ids["Parent"]}"]')
    row.click()
    expect(row).to_have_attribute("aria-pressed", "true")
    page.set_viewport_size({"width": 320, "height": 640})
    page.get_by_role("tab", name="Waterfall", exact=True).click()
    expect(row).to_have_attribute("aria-pressed", "true")
    page.set_viewport_size({"width": 1440, "height": 1000})
    expect(page.get_by_role("tablist", name="Reviewer panes")).to_have_count(0)
    expect(page.get_by_role("region", name="Traces", exact=True)).to_be_visible()
    page.get_by_label("Source", exact=True).select_option("seed")
    expect(page.get_by_role("region", name="Selected span", exact=True)).to_contain_text(
        "Select a span"
    )
    expect(page.locator('button[data-span-id][aria-pressed="true"]')).to_have_count(0)


def test_empty_trace_has_explicit_span_state(page: Page, live_server: LiveServer) -> None:
    identity = add_trace(live_server, "No spans")
    page.goto(live_server.url)
    page.get_by_label("Source", exact=True).select_option("sdk")
    selected(page, identity)
    expect(page.get_by_text("No spans were captured for this trace.", exact=True)).to_be_visible()
    expect(page.get_by_role("region", name="Selected span", exact=True)).to_contain_text(
        "Select a span"
    )
    expect(page.locator("button[data-span-id]")).to_have_count(0)


def test_narrow_many_spans_and_long_payload_stay_inside_the_pane(
    page: Page, live_server: LiveServer, tmp_path: Path
) -> None:
    fixture = ingest_waterfall(live_server, many=120)
    page.set_viewport_size({"width": 320, "height": 640})
    open_waterfall(page, live_server, fixture)
    page.locator(f'button[data-trace-id="{fixture.trace_id}"]').click()
    last = page.locator(f'button[data-span-id="{fixture.span_ids["Chain span 119"]}"]')
    last.click()
    expect(last).to_have_attribute("aria-pressed", "true")
    inspector = page.get_by_role("region", name="Selected span", exact=True)
    expect(inspector).to_contain_text("長" * 100)
    metrics = page.evaluate("""() => {
        const pane = document.querySelector('[aria-label="Waterfall content"]');
        pane.scrollTop = pane.scrollHeight;
        return {scrolled: pane.scrollTop > 0, width: pane.clientWidth,
            contentWidth: pane.scrollWidth, bodyWidth: document.documentElement.scrollWidth,
            bodyHeight: document.documentElement.scrollHeight, viewportHeight: innerHeight};
    }""")
    assert metrics["scrolled"] and metrics["width"] == metrics["contentWidth"]
    assert metrics["bodyWidth"] <= 320 and metrics["bodyHeight"] <= metrics["viewportHeight"]
    (tmp_path / "phone-payload-metrics.json").write_text(json.dumps(metrics, indent=2))
    page.screenshot(path=tmp_path / "phone-payload.png", full_page=True)


def test_component_defends_corrupted_cycles_and_zero_range(
    page: Page, live_server: LiveServer
) -> None:
    fixture = ingest_waterfall(live_server)
    response = live_server.client.get(f"/api/traces/{fixture.trace_id}")
    detail = TraceDetail.model_validate_json(response.content)
    spans = [span.model_dump(mode="json") for span in detail.spans[:2]]
    spans[0]["parent_span_id"] = spans[1]["span_id"]
    spans[1]["parent_span_id"] = spans[0]["span_id"]
    page.goto(live_server.url)
    selected(page, summaries(live_server).items[0].trace_id)
    result = page.evaluate(
        """async (props) => {
        const harness = await import('/assets/client/waterfall-harness.js');
        const host = document.createElement('div'); host.id = 'component-harness';
        Object.assign(host.style, {position: 'fixed', inset: '24px', overflow: 'auto',
            background: 'white', padding: '16px', zIndex: '10'});
        document.body.append(host); harness.mount(host, props);
        const duplicate = harness.buildWaterfallRows([...props.spans, props.spans[0]]);
        return {count: duplicate.rows.length, warnings: duplicate.warnings,
            fractional: harness.relativeMs('2026-12-06T00:00:00.125125Z', props.traceStartedAt)};
    }""",
        {
            "spans": spans,
            "traceStartedAt": "2026-12-06T00:00:00Z",
            "traceEndedAt": "2026-12-06T00:00:00Z",
            "traceLatencyMs": 0,
            "selectedSpanId": None,
        },
    )
    assert result["count"] == 2 and len(result["warnings"]) == 2
    assert result["fractional"] == pytest.approx(125.125)
    host = page.locator("#component-harness")
    expect(
        host.get_by_text("Missing or cyclic parent links are shown without nesting.", exact=True)
    ).to_be_visible()
    expect(host.locator("button[data-span-id]")).to_have_count(2)
    assert host.locator("button[data-span-id]").evaluate_all(
        "rows => rows.every(row => row.dataset.depth === '0')"
    )
    host.locator("button[data-span-id]").last.click()
    expect(host.get_by_role("region", name="Selected span", exact=True)).to_contain_text(
        "[REDACTED]"
    )
    page.evaluate(
        """async (span) => {
        const harness = await import('/assets/client/waterfall-harness.js');
        const element = document.createElement('div'); element.id = 'zero-harness';
        document.querySelector('#component-harness').replaceChildren(element);
        harness.mount(element, {spans: [{...span, parent_span_id: null,
            started_at: '2026-12-06T00:00:00Z', ended_at: '2026-12-06T00:00:00Z',
            status: 'ok', latency_ms: 0}], traceStartedAt: '2026-12-06T00:00:00Z',
            traceEndedAt: '2026-12-06T00:00:00Z', traceLatencyMs: 0, selectedSpanId: null});
    }""",
        spans[0],
    )
    expect(host.get_by_text("0 ms – 0 ms relative to trace start", exact=True)).to_be_visible()
    expect(host.locator("button[data-span-id]")).to_contain_text("Duration 0 ms")
    assert host.locator(".span-bar").evaluate("node => node.getBoundingClientRect().width") >= 3


def open_review(page: Page, server: LiveServer) -> str:
    identity = add_trace(server, "Reviewer fixture", "wrong")
    page.goto(server.url)
    page.get_by_label("Source", exact=True).select_option("sdk")
    selected(page, identity)
    expect(page.get_by_label("Notes", exact=True)).to_be_visible()
    return identity


def eligible_draft(page: Page, correction: str = "correct") -> None:
    page.get_by_role("button", name="BAD", exact=True).click()
    page.get_by_label("Corrected output", exact=True).fill(correction)
    page.get_by_role("button", name="Add required literal", exact=True).click()
    page.get_by_label("Required literal 1", exact=True).fill(correction)


def saved_review(server: LiveServer, identity: str) -> TraceDetail:
    response = server.client.get(f"/api/traces/{identity}")
    assert response.status_code == 200
    return TraceDetail.model_validate_json(response.content)


@pytest.fixture
def alternate_judge_client(live_server: LiveServer) -> Iterator[TestClient]:
    store = Storage(live_server.db_path)
    try:
        store.initialize()
        settings = Settings(db_path=live_server.db_path, ollama_model="second-local-version")
        with TestClient(create_app(settings, store), base_url="http://127.0.0.1:8765") as client:
            yield client
    finally:
        store.close()


def test_durable_review_scrubbed_state_rules_and_real_downloads(
    page: Page, live_server: LiveServer, tmp_path: Path, sdk_provider: Harness
) -> None:
    identity = open_review(page, live_server)
    eligible_draft(page, "correction-canary@example.com")
    page.get_by_label("Notes", exact=True).fill("notes-canary@example.com")
    page.get_by_role("button", name="Add required literal", exact=True).click()
    page.get_by_label("Required literal 2", exact=True).fill("correction-canary@example.com")
    expect(
        page.get_by_role("button", name="Download regression tests", exact=True)
    ).to_be_disabled()
    page.get_by_role("button", name="Save review", exact=True).click()
    expect(
        page.get_by_text("Saved review. Server-normalized values loaded.", exact=True)
    ).to_be_visible()
    expect(page.get_by_label("Notes", exact=True)).to_have_value("[REDACTED]")
    expect(page.get_by_label("Corrected output", exact=True)).to_have_value("[REDACTED]")
    expect(page.get_by_label("Required literal 1", exact=True)).to_have_value("[REDACTED]")
    expect(page.get_by_label("Required literal 2", exact=True)).to_have_count(0)
    detail = saved_review(live_server, identity)
    assert detail.review is not None and detail.review.must_contain == ["[REDACTED]"]
    with sqlite3.connect(live_server.db_path) as connection:
        assert connection.execute(
            "SELECT label, notes, corrected_output FROM reviews WHERE trace_id=?", (identity,)
        ).fetchone() == ("BAD", "[REDACTED]", "[REDACTED]")
    page.reload()
    page.get_by_label("Source", exact=True).select_option("sdk")
    selected(page, identity)
    expect(page.get_by_label("Corrected output", exact=True)).to_have_value("[REDACTED]")
    expect(page.get_by_role("button", name="Save review", exact=True)).to_be_disabled()
    with page.expect_download() as pending:
        page.get_by_role("button", name="Download regression tests", exact=True).click()
    download = pending.value
    destination = tmp_path / "test_downloaded_review.py"
    download.save_as(destination)
    assert download.suggested_filename == "test_traceguard_regressions.py"
    assert (
        "[REDACTED]" in destination.read_text()
        and "correction-canary" not in destination.read_text()
    )
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", str(destination)],
        cwd=tmp_path,
        env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0 and "1 passed" in result.stdout, result.stdout + result.stderr
    with page.expect_download() as pending_dataset:
        page.get_by_role("button", name="Download golden dataset", exact=True).click()
    dataset = pending_dataset.value.path()
    assert dataset is not None
    row = json.loads(dataset.read_text())
    assert row["trace_id"] == identity and row["corrected_output"] == "[REDACTED]"
    assert row["must_contain"] == ["[REDACTED]"] and row["original_output"] == "wrong"
    expect(page.get_by_text("Downloaded 1; skipped 0.", exact=True)).to_be_visible()
    assert not sdk_provider.requests
    page.screenshot(path=tmp_path / "saved-review.png", full_page=True)


def test_rules_validation_label_changes_and_server_redaction_rejection(
    page: Page, live_server: LiveServer
) -> None:
    identity = open_review(page, live_server)
    page.get_by_role("button", name="BAD", exact=True).click()
    page.get_by_role("button", name="Save review", exact=True).click()
    expect(
        page.get_by_text("Saved review. Server-normalized values loaded.", exact=True)
    ).to_be_visible()
    expect(
        page.get_by_role("button", name="Download regression tests", exact=True)
    ).to_be_disabled()
    page.get_by_role("button", name="Add required literal", exact=True).click()
    expect(page.get_by_role("button", name="Save review", exact=True)).to_be_disabled()
    page.get_by_label("Required literal 1", exact=True).fill("correct")
    page.get_by_label("Corrected output", exact=True).fill("incorrect")
    page.get_by_role("button", name="Add forbidden literal", exact=True).click()
    page.get_by_label("Forbidden literal 1", exact=True).fill("incorrect")
    expect(page.get_by_label("Rule preview", exact=True)).to_contain_text(
        "Contains forbidden literal: incorrect"
    )
    page.get_by_label("Forbidden literal 1", exact=True).fill("correct")
    expect(page.get_by_label("Review validation", exact=True)).to_contain_text(
        "both required and forbidden"
    )
    page.get_by_label("Required literal 1", exact=True).fill("first-rule@example.com")
    page.get_by_label("Forbidden literal 1", exact=True).fill("second-rule@example.com")
    page.get_by_label("Corrected output", exact=True).fill("first-rule@example.com")
    page.get_by_role("button", name="Save review", exact=True).click()
    expect(page.get_by_role("alert")).to_contain_text("Input validation failed")
    expect(page.get_by_label("Required literal 1", exact=True)).to_have_value(
        "first-rule@example.com"
    )
    page.get_by_role("button", name="Remove forbidden literal 1", exact=True).click()
    page.get_by_label("Maximum latency (ms, optional)", exact=True).fill("0")
    expect(page.get_by_role("button", name="Save review", exact=True)).to_be_disabled()
    page.get_by_label("Maximum latency (ms, optional)", exact=True).fill("")
    page.get_by_role("button", name="Save review", exact=True).click()
    expect(page.get_by_label("Required literal 1", exact=True)).to_have_value("[REDACTED]")
    page.get_by_role("button", name="GOOD", exact=True).click()
    expect(page.get_by_label("Rule preview", exact=True)).to_contain_text(
        "Only BAD reviews can be exported"
    )
    page.get_by_role("button", name="Save review", exact=True).click()
    expect(page.get_by_text("Saved label: GOOD", exact=False)).to_be_visible()
    assert saved_review(live_server, identity).review is not None


@pytest.mark.parametrize("decision", ["cancel", "discard", "save"])
def test_unsaved_navigation_decisions(page: Page, live_server: LiveServer, decision: str) -> None:
    page.goto(live_server.url)
    records = summaries(live_server)
    selected(page, records.items[0].trace_id)
    page.get_by_label("Per page", exact=True).select_option("5")
    expect(page.get_by_label("Trace range", exact=True)).to_have_text("1–5 of 15")
    original = saved_review(live_server, records.items[0].trace_id).review
    page.get_by_label("Notes", exact=True).fill("unsaved navigation note")
    page.locator(f'button[data-trace-id="{records.items[1].trace_id}"]').click()
    dialog = page.get_by_role("dialog", name="Unsaved review")
    expect(dialog).to_be_visible()
    if decision == "cancel":
        dialog.get_by_role("button", name="Cancel navigation", exact=True).click()
        selected(page, records.items[0].trace_id)
        expect(page.get_by_label("Notes", exact=True)).to_have_value("unsaved navigation note")
        page.get_by_label("Source", exact=True).select_option("sdk")
        expect(dialog).to_be_visible()
        dialog.get_by_role("button", name="Cancel navigation", exact=True).click()
        expect(page.get_by_label("Source", exact=True)).to_have_value("")
        page.get_by_role("button", name="Refresh traces", exact=True).click()
        expect(dialog).to_be_visible()
        dialog.get_by_role("button", name="Cancel navigation", exact=True).click()
    else:
        dialog.get_by_role(
            "button",
            name="Discard edits" if decision == "discard" else "Save and continue",
            exact=True,
        ).click()
        selected(page, records.items[1].trace_id)
        stored = saved_review(live_server, records.items[0].trace_id).review
        if decision == "discard":
            assert stored == original
        else:
            assert stored is not None and stored.notes == "unsaved navigation note"


def test_failed_save_and_modal_keep_draft_until_real_retry(
    page: Page, live_server: LiveServer
) -> None:
    page.goto(live_server.url)
    records = summaries(live_server)
    identity = records.items[0].trace_id
    selected(page, identity)
    original = saved_review(live_server, identity)
    page.get_by_label("Notes", exact=True).fill("retain after missing trace")
    delete_traces(live_server, [identity])
    page.locator(f'button[data-trace-id="{records.items[1].trace_id}"]').click()
    dialog = page.get_by_role("dialog", name="Unsaved review")
    dialog.get_by_role("button", name="Save and continue", exact=True).click()
    expect(dialog.get_by_role("alert")).to_contain_text("Trace not found")
    dialog.get_by_role("button", name="Cancel navigation", exact=True).click()
    selected(page, identity)
    expect(page.get_by_label("Notes", exact=True)).to_have_value("retain after missing trace")
    result = live_server.client.post(
        "/api/ingest",
        json={
            "traces": [
                {
                    "trace": original.trace.model_dump(mode="json"),
                    "spans": [span.model_dump(mode="json") for span in original.spans],
                }
            ]
        },
    )
    assert result.status_code == 200
    page.get_by_role("button", name="Save review", exact=True).click()
    expect(
        page.get_by_text("Saved review. Server-normalized values loaded.", exact=True)
    ).to_be_visible()
    review = saved_review(live_server, identity).review
    assert review is not None and review.notes == "retain after missing trace"


def test_edits_during_save_and_repeated_shortcut_send_one_put(
    page: Page, live_server: LiveServer
) -> None:
    identity = open_review(page, live_server)
    eligible_draft(page, "snapshot-canary@example.com")
    page.get_by_label("Notes", exact=True).fill("submitted snapshot")
    held: list[tuple[Route, bytes, int, dict[str, str]]] = []
    puts: list[str] = []

    def delay_actual_save(route: Route) -> None:
        puts.append(route.request.url)
        response = route.fetch()
        if len(puts) == 1:
            held.append((route, response.body(), response.status, response.headers))
        else:
            route.fulfill(response=response)

    page.route(f"**/api/traces/{identity}/review", delay_actual_save)
    notes = page.get_by_label("Notes", exact=True)
    notes.press("Control+Enter")
    expect(page.get_by_role("button", name="Saving review…", exact=True)).to_be_disabled()
    notes.press("Control+Enter")
    notes.press("Meta+Enter")
    notes.fill("new edit while saving")
    assert len(puts) == 1 and held
    route, body, status, headers = held[0]
    route.fulfill(status=status, headers=headers, body=body)
    expect(
        page.get_by_text("Saved submitted review. New edits remain unsaved.", exact=True)
    ).to_be_visible()
    expect(notes).to_have_value("new edit while saving")
    expect(page.get_by_label("Corrected output", exact=True)).to_have_value("[REDACTED]")
    review = saved_review(live_server, identity).review
    assert review is not None and review.notes == "submitted snapshot"
    notes.press("Control+Enter")
    expect(
        page.get_by_text("Saved review. Server-normalized values loaded.", exact=True)
    ).to_be_visible()
    assert len(puts) == 2
    updated = saved_review(live_server, identity).review
    assert updated is not None and updated.notes == "new edit while saving"


@pytest.mark.parametrize(
    "focus_kind", ["input", "textarea", "select", "editable", "nested_editable"]
)
def test_letter_shortcuts_ignore_every_editable_focus(
    page: Page, live_server: LiveServer, focus_kind: str
) -> None:
    page.goto(live_server.url)
    identity = summaries(live_server).items[0].trace_id
    selected(page, identity)
    expect(page.get_by_label("Notes", exact=True)).to_be_visible()
    label = (
        page.get_by_role("group", name="Human label").locator('[aria-pressed="true"]').inner_text()
    )
    if focus_kind == "input":
        page.get_by_role("button", name="Add required literal", exact=True).click()
        target = page.get_by_label("Required literal 1", exact=True)
    elif focus_kind == "textarea":
        target = page.get_by_label("Notes", exact=True)
    elif focus_kind == "select":
        target = page.get_by_label("Per page", exact=True)
    else:
        page.evaluate(
            """nested => {
            const host = document.createElement('div'); host.contentEditable = 'true';
            const target = nested ? document.createElement('span') : host;
            target.id = 'shortcut-editable'; target.tabIndex = 0; target.textContent = 'editable';
            if (nested) host.append(target);
            document.querySelector('[aria-label="Review content"]').prepend(host);
        }""",
            focus_kind == "nested_editable",
        )
        target = page.locator("#shortcut-editable")
    target.focus()
    for key in ["j", "k", "g", "b", "e", "J", "K", "G", "B", "E"]:
        target.press(key)
        selected(page, identity)
        expect(page.get_by_role("button", name=label, exact=True)).to_have_attribute(
            "aria-pressed", "true"
        )
    expect(page.get_by_role("dialog")).not_to_be_visible()


@pytest.mark.parametrize(
    "focus_kind", ["input", "textarea", "select", "editable", "nested_editable"]
)
def test_control_enter_saves_from_each_focus_type(
    page: Page, live_server: LiveServer, focus_kind: str
) -> None:
    page.goto(live_server.url)
    identity = summaries(live_server).items[0].trace_id
    selected(page, identity)
    page.get_by_label("Notes", exact=True).fill(f"save from {focus_kind}")
    if focus_kind == "input":
        target = page.get_by_label("Maximum latency (ms, optional)", exact=True)
    elif focus_kind == "textarea":
        target = page.get_by_label("Notes", exact=True)
    elif focus_kind == "select":
        target = page.get_by_label("Per page", exact=True)
    else:
        page.evaluate(
            """nested => {
            const host = document.createElement('div'); host.contentEditable = 'true';
            const target = nested ? document.createElement('span') : host;
            target.id = 'save-editable'; target.tabIndex = 0; target.textContent = 'editable';
            if (nested) host.append(target);
            document.querySelector('[aria-label="Review content"]').prepend(host);
        }""",
            focus_kind == "nested_editable",
        )
        target = page.locator("#save-editable")
    target.press("Control+Enter")
    expect(
        page.get_by_text("Saved review. Server-normalized values loaded.", exact=True)
    ).to_be_visible()
    review = saved_review(live_server, identity).review
    assert review is not None and review.notes == f"save from {focus_kind}"


def test_global_uppercase_modifiers_composition_and_paged_navigation(
    page: Page, live_server: LiveServer
) -> None:
    page.goto(live_server.url)
    records = summaries(live_server)
    identity = records.items[0].trace_id
    selected(page, identity)
    page.get_by_label("Per page", exact=True).select_option("5")
    expect(page.get_by_label("Trace range", exact=True)).to_have_text("1–5 of 15")
    page.evaluate("document.activeElement.blur()")
    page.keyboard.press("G")
    expect(page.get_by_role("button", name="GOOD", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    page.keyboard.press("B")
    expect(page.get_by_role("button", name="BAD", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    ignored = page.evaluate("""() => {
        window.dispatchEvent(new CompositionEvent('compositionstart', {bubbles: true}));
        const events = [new KeyboardEvent('keydown', {key:'g',bubbles:true,cancelable:true}),
            new KeyboardEvent('keydown', {key:'Enter',ctrlKey:true,bubbles:true,cancelable:true})];
        for (const event of events) document.body.dispatchEvent(event);
        window.dispatchEvent(new CompositionEvent('compositionend', {bubbles:true}));
        const modifiersList = [{ctrlKey:true}, {metaKey:true}, {altKey:true}, {isComposing:true}];
        for (const modifiers of modifiersList) {
            const event = new KeyboardEvent('keydown', {
                key:'g',bubbles:true,cancelable:true,...modifiers});
            document.body.dispatchEvent(event); events.push(event);
        }
        return events.every(event => !event.defaultPrevented);
    }""")
    assert ignored
    expect(page.get_by_role("button", name="BAD", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    page.keyboard.press("E")
    expect(page.get_by_label("Corrected output", exact=True)).to_be_focused()
    page.get_by_label("Notes", exact=True).fill("meta enter persists")
    page.get_by_label("Notes", exact=True).press("Meta+Enter")
    expect(
        page.get_by_text("Saved review. Server-normalized values loaded.", exact=True)
    ).to_be_visible()
    page.evaluate("document.activeElement.blur()")
    page.keyboard.press("J")
    selected(page, records.items[1].trace_id)
    page.keyboard.press("K")
    selected(page, identity)
    page.locator(f'button[data-trace-id="{records.items[4].trace_id}"]').click()
    page.evaluate("document.activeElement.blur()")
    page.keyboard.press("j")
    expect(page.get_by_label("Trace range", exact=True)).to_have_text("6–10 of 15")
    selected(page, records.items[5].trace_id)
    page.keyboard.press("k")
    expect(page.get_by_label("Trace range", exact=True)).to_have_text("1–5 of 15")
    selected(page, records.items[4].trace_id)


def test_explicit_unavailable_judge_and_export_422(
    page: Page, live_server: LiveServer, sdk_provider: Harness
) -> None:
    identity = open_review(page, live_server)
    eligible_draft(page)
    page.get_by_role("button", name="Save review", exact=True).click()
    expect(
        page.get_by_text("Saved review. Server-normalized values loaded.", exact=True)
    ).to_be_visible()
    expect(page.get_by_text("No stored judge runs.", exact=True)).to_be_visible()
    page.get_by_label("Judge rubric", exact=True).fill("Check facts")
    page.get_by_role("button", name="Run judge", exact=True).click()
    expect(page.locator(".judge-result")).to_contain_text("unavailable")
    detail = saved_review(live_server, identity)
    assert len(detail.judge_runs) == 1 and detail.judge_runs[0].verdict is None
    assert not sdk_provider.requests
    response = live_server.client.put(f"/api/traces/{identity}/review", json={"label": "BAD"})
    assert response.status_code == 200
    page.get_by_role("button", name="Download regression tests", exact=True).click()
    expect(page.get_by_role("alert").filter(has_text="No eligible BAD reviews")).to_be_visible()
    page.get_by_role("button", name="Refresh traces", exact=True).click()
    expect(
        page.get_by_role("button", name="Download regression tests", exact=True)
    ).to_be_disabled()


@pytest.mark.parametrize(
    "runtime_settings",
    [{"ollama_model": "fictional-local:installed", "allow_remote_judge": True}],
    indirect=True,
)
def test_sdk_boundary_judge_success_calibration_and_provider_failure(
    page: Page,
    live_server: LiveServer,
    sdk_provider: Harness,
    tmp_path: Path,
    alternate_judge_client: TestClient,
) -> None:
    identity = open_review(page, live_server)
    eligible_draft(page)
    page.get_by_role("button", name="Save review", exact=True).click()
    expect(
        page.get_by_text("Saved review. Server-normalized values loaded.", exact=True)
    ).to_be_visible()
    expect(page.get_by_text("Remote judging is enabled.", exact=False)).to_be_visible()
    assert not sdk_provider.requests
    sdk_provider.responses["ollama"] = reply(
        "ollama", json.dumps({"verdict": "FAIL", "reason": "SDK boundary failure verdict"})
    )
    page.get_by_label("Judge rubric", exact=True).fill("Check facts")
    page.get_by_role("button", name="Run judge", exact=True).click()
    expect(page.locator(".judge-result")).to_contain_text("FAIL")
    expect(page.locator(".calibration-report")).to_contain_text("N=1")
    expect(page.get_by_label("Calibration warnings", exact=True)).to_contain_text(
        "sample_size_below_30"
    )
    expect(page.locator(".calibration-report")).to_contain_text("N/A")
    assert sdk_provider.order == ["ollama"]
    first = saved_review(live_server, identity).judge_runs[-1]
    body = reply("ollama", json.dumps({"verdict": "PASS", "reason": "Second SDK version"})).json()
    body["model"] = "second-local-version"
    sdk_provider.responses["ollama"] = httpx.Response(200, json=body)
    second_result = alternate_judge_client.post(
        f"/api/traces/{identity}/judge", json={"rubric": "Check facts"}
    )
    assert second_result.status_code == 200, second_result.text
    page.get_by_role("button", name="Refresh traces", exact=True).click()
    expect(page.locator(".judge-result")).to_contain_text("PASS")
    second = saved_review(live_server, identity).judge_runs[-1]
    assert second.resolved_model != first.resolved_model
    chooser = page.get_by_label("Calibration cohort", exact=True)
    expect(chooser.locator("option")).to_have_count(2)
    first_key = json.dumps(
        [first.rubric_hash, first.provider.value, first.model, first.resolved_model],
        separators=(",", ":"),
    )
    second_key = json.dumps(
        [second.rubric_hash, second.provider.value, second.model, second.resolved_model],
        separators=(",", ":"),
    )
    chooser.select_option(first_key)
    expect(
        page.locator(".calibration-report")
        .locator("dl > div")
        .filter(has=page.get_by_text("recall", exact=True))
    ).to_contain_text("1")
    chooser.select_option(second_key)
    expect(
        page.locator(".calibration-report")
        .locator("dl > div")
        .filter(has=page.get_by_text("recall", exact=True))
    ).to_contain_text("0")
    held_calibration: list[tuple[Route, bytes, int, dict[str, str]]] = []

    def hold_first_cohort(route: Route) -> None:
        params = parse_qs(urlsplit(route.request.url).query)
        if params.get("resolved_model", [None])[0] == first.resolved_model:
            response = route.fetch()
            held_calibration.append((route, response.body(), response.status, response.headers))
        else:
            route.fallback()

    page.route("**/api/calibration?*", hold_first_cohort)
    chooser.select_option(first_key)
    expect(page.get_by_text("Loading stored agreement…", exact=True)).to_be_visible()
    chooser.select_option(second_key)
    recall = (
        page.locator(".calibration-report")
        .locator("dl > div")
        .filter(has=page.get_by_text("recall", exact=True))
    )
    expect(recall).to_contain_text("0")
    assert held_calibration
    route, content, status, headers = held_calibration[0]
    route.fulfill(status=status, body=content, headers=headers)
    expect(recall).to_contain_text("0")
    assert chooser.input_value() == second_key and sdk_provider.order == ["ollama", "ollama"]
    sdk_provider.responses["ollama"] = httpx.Response(
        429, json={"error": "private-provider-canary"}
    )
    page.get_by_role("button", name="Run judge", exact=True).click()
    expect(page.locator(".judge-result")).to_contain_text("provider_rate_limited")
    expect(page.locator(".judge-result")).not_to_contain_text("private-provider-canary")
    assert sdk_provider.order == ["ollama", "ollama", "ollama"]
    page.screenshot(path=tmp_path / "calibration-review.png", full_page=True)


def test_phone_editor_shortcut_and_durable_save(
    page: Page, live_server: LiveServer, tmp_path: Path
) -> None:
    identity = open_review(page, live_server)
    page.set_viewport_size({"width": 320, "height": 640})
    page.evaluate("document.activeElement.blur()")
    page.keyboard.press("E")
    expect(page.get_by_role("tab", name="Review", exact=True)).to_have_attribute(
        "aria-selected", "true"
    )
    expect(page.get_by_label("Corrected output", exact=True)).to_be_focused()
    eligible_draft(page)
    page.get_by_label("Corrected output", exact=True).press("Control+Enter")
    expect(
        page.get_by_text("Saved review. Server-normalized values loaded.", exact=True)
    ).to_be_visible()
    review = saved_review(live_server, identity).review
    assert (
        review is not None and review.label.value == "BAD" and review.corrected_output == "correct"
    )
    assert page.evaluate(
        "document.documentElement.scrollWidth <= innerWidth && "
        "document.documentElement.scrollHeight <= innerHeight"
    )
    page.screenshot(path=tmp_path / "phone-review.png", full_page=True)


def test_phase5_offline_seed_review_round_trip(
    page: Page,
    live_server: LiveServer,
    browser_observations: BrowserObservations,
    sdk_provider: Harness,
    tmp_path: Path,
) -> None:
    records = summaries(live_server)
    assert records.total == 15
    eligible: list[TraceDetail] = []
    for item in records.items:
        detail = saved_review(live_server, item.trace_id)
        if (
            detail.review is not None
            and detail.review.label.value == "BAD"
            and detail.review.corrected_output
            and isinstance(detail.trace.output, str)
            and (detail.review.must_contain or detail.review.must_not_contain)
        ):
            eligible.append(detail)
    assert len(eligible) == 3
    chosen = eligible[0]
    page.goto(live_server.url)
    page.wait_for_function(
        "() => document.querySelector('main[data-reviewer-ready=\"true\"]') !== null"
    )
    expect(page.get_by_role("list", name="Trace results").get_by_role("button")).to_have_count(15)
    page.locator(f'button[data-trace-id="{chosen.trace.trace_id}"]').click()
    selected(page, chosen.trace.trace_id)
    page.get_by_label("Notes", exact=True).fill("Offline audit durable note")
    page.get_by_label("Notes", exact=True).press("Control+Enter")
    expect(
        page.get_by_text("Saved review. Server-normalized values loaded.", exact=True)
    ).to_be_visible()
    other = next(item for item in records.items if item.trace_id != chosen.trace.trace_id)
    page.locator(f'button[data-trace-id="{other.trace_id}"]').click()
    selected(page, other.trace_id)
    page.locator(f'button[data-trace-id="{chosen.trace.trace_id}"]').click()
    selected(page, chosen.trace.trace_id)
    expect(page.get_by_label("Notes", exact=True)).to_have_value("Offline audit durable note")
    with page.expect_download() as pending:
        page.get_by_role("button", name="Download golden dataset", exact=True).click()
    path = pending.value.path()
    assert path is not None
    row = json.loads(path.read_text())
    assert row["trace_id"] == chosen.trace.trace_id
    assert chosen.review is not None and row["corrected_output"] == chosen.review.corrected_output
    with sqlite3.connect(live_server.db_path) as connection:
        assert connection.execute(
            "SELECT notes FROM reviews WHERE trace_id=?", (chosen.trace.trace_id,)
        ).fetchone() == ("Offline audit durable note",)
    page.screenshot(path=tmp_path / "offline-desktop.png", full_page=True)
    page.set_viewport_size({"width": 320, "height": 640})
    page.get_by_role("tab", name="Review", exact=True).click()
    expect(page.get_by_label("Notes", exact=True)).to_have_value("Offline audit durable note")
    page.screenshot(path=tmp_path / "offline-phone.png", full_page=True)
    assert page.evaluate(
        "document.documentElement.scrollWidth <= innerWidth && "
        "document.documentElement.scrollHeight <= innerHeight"
    )
    assert not browser_observations.external and not browser_observations.console_errors
    assert not browser_observations.http_errors and not browser_observations.network_errors
    assert not sdk_provider.requests


class AssetTiming(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    name: str
    duration_ms: float
    response_end_ms: float
    ttfb_ms: float
    transfer_bytes: int
    encoded_bytes: int
    decoded_bytes: int


def test_judge_configuration_network_error_retry_preserves_draft(
    page: Page, live_server: LiveServer, sdk_provider: Harness
) -> None:
    page.route("**/api/health", lambda route: route.abort("connectionrefused"))
    page.goto(live_server.url)
    page.get_by_role("button", name="Refresh traces", exact=True).click()
    selected(page, summaries(live_server).items[0].trace_id)
    page.get_by_label("Notes", exact=True).fill("retain draft through configuration retry")
    page.get_by_label("Judge rubric", exact=True).fill("Check facts")
    expect(page.get_by_role("button", name="Run judge", exact=True)).to_be_disabled()
    expect(page.get_by_role("alert")).to_contain_text("Cannot reach the local TraceGuard server")
    assert not sdk_provider.requests
    page.unroute("**/api/health")
    page.get_by_role("button", name="Retry judge configuration", exact=True).click()
    expect(page.get_by_role("button", name="Run judge", exact=True)).to_be_enabled()
    expect(page.get_by_label("Notes", exact=True)).to_have_value(
        "retain draft through configuration retry"
    )
    expect(page.get_by_role("alert")).to_have_count(0)
    assert not sdk_provider.requests


class NavigationTiming(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    ready_ms: float
    module_ready_ms: float
    reviewer_commit_ms: float
    fcp_ms: float
    native_fcp_ms: float
    presented_ready_ms: float
    html_response_end_ms: float
    html_ttfb_ms: float
    html_download_ms: float
    assets: list[AssetTiming]
    api: list[AssetTiming]


def percentiles(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)
    assert len(ordered) == 30
    return {"p50": (ordered[14] + ordered[15]) / 2, "p95": ordered[28]}


def timing_summary(samples: list[NavigationTiming]) -> dict[str, object]:
    return {
        "samples": len(samples),
        "reviewer_ready_ms": percentiles([item.ready_ms for item in samples]),
        "presented_reviewer_ready_ms": percentiles([item.presented_ready_ms for item in samples]),
        "native_fcp_ms": percentiles([item.native_fcp_ms for item in samples]),
        "fcp_ms": percentiles([item.fcp_ms for item in samples]),
        "html_response_end_ms": percentiles([item.html_response_end_ms for item in samples]),
        "html_ttfb_ms": percentiles([item.html_ttfb_ms for item in samples]),
        "html_download_ms": percentiles([item.html_download_ms for item in samples]),
        "script_duration_ms": percentiles(
            [
                max(asset.duration_ms for asset in item.assets if asset.name.endswith(".js"))
                for item in samples
            ]
        ),
        "css_duration_ms": percentiles(
            [
                max(asset.duration_ms for asset in item.assets if asset.name.endswith(".css"))
                for item in samples
            ]
        ),
        "cached_assets": sum(
            asset.transfer_bytes == 0 for item in samples for asset in item.assets
        ),
        "asset_requests": sum(len(item.assets) for item in samples),
    }


def sysctl_value(name: str) -> str | None:
    executable = shutil.which("sysctl")
    if executable is None:
        return None
    result = subprocess.run([executable, "-n", name], text=True, capture_output=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else None


def offline_browser_session(
    tab: Page, origin: str, external: list[str], paused_documents: list[str]
) -> CDPSession:
    session = tab.context.new_cdp_session(tab)
    session.send("Network.enable")
    session.send("Network.setBlockedURLs", {"urlPatterns": [
        {"urlPattern": origin + "/*", "block": False},
        {"urlPattern": "*://*:*/*", "block": True},
    ]})

    def document(event: dict[str, object]) -> None:
        request_id, request = event.get("requestId"), event.get("request")
        assert isinstance(request_id, str) and isinstance(request, dict)
        url = request.get("url")
        assert isinstance(url, str)
        paused_documents.append(url)
        if (urlsplit(url).scheme, urlsplit(url).netloc) == (
            urlsplit(origin).scheme, urlsplit(origin).netloc
        ):
            session.send("Fetch.continueRequest", {"requestId": request_id})
        else:
            external.append(url)
            session.send("Fetch.failRequest", {
                "requestId": request_id, "errorReason": "BlockedByClient",
            })

    # Native blocking covers subresources; document navigations need a separate gate.
    session.on("Fetch.requestPaused", document)
    session.send("Fetch.enable", {"patterns": [{"resourceType": "Document"}]})
    session.send("Network.setCacheDisabled", {"cacheDisabled": False})
    return session


def test_offline_browser_policy_blocks_other_origins_before_network(
    browser: Browser, live_server: LiveServer,
) -> None:
    external: list[str] = []
    paused: list[str] = []
    failures: list[dict[str, object]] = []
    context = browser.new_context(service_workers="block")
    try:
        tab = context.new_page()
        session = offline_browser_session(tab, live_server.url, external, paused)
        session.on("Network.loadingFailed", lambda event: failures.append(event))
        forbidden = [
            live_server.url.replace("127.0.0.1", "localhost") + "/",
            f"http://127.0.0.1:{1 if urlsplit(live_server.url).port != 1 else 2}/",
            live_server.url.replace("http:", "https:") + "/",
            live_server.url.replace("127.0.0.1", "127.0.0.1.probe.invalid") + "/",
            "http://traceguard-probe.invalid/",
        ]
        for url in forbidden:
            assert tab.evaluate(
                "url => fetch(url).then(() => false).catch(() => true)", url
            )
            assert failures[-1].get("blockedReason") == "inspector"
        response = tab.goto(live_server.url)
        assert response is not None and response.status == 200
        tab.wait_for_function("() => document.querySelector('main[data-reviewer-ready=true]')")
        assert tab.evaluate("() => fetch('/api/health').then(response => response.status)") == 200
        assert not external and len(paused) == 1
        for url in forbidden:
            with pytest.raises(PlaywrightError, match="ERR_BLOCKED_BY_CLIENT"):
                tab.goto(url)
        assert external == forbidden and len(paused) == len(forbidden) + 1
    finally:
        context.close()


def test_phase5_navigation_benchmark(
    browser: Browser, live_server: LiveServer, sdk_provider: Harness, tmp_path: Path
) -> None:
    """Collect C0 evidence; target_met in the report is the separate performance verdict."""
    assert summaries(live_server).total == 15
    html = live_server.client.get("/", headers={"Accept": "text/html"}).text
    expected_assets = set(re.findall(r'(?:src|href)="(/assets/[^"]+)"', html))
    assert expected_assets and any(path.endswith(".css") for path in expected_assets)
    external: list[str] = []
    console_errors: list[str] = []
    page_errors: list[str] = []
    http_errors: list[str] = []
    paused_documents: list[str] = []
    observed_requests: list[str] = []
    sessions: dict[Page, CDPSession] = {}
    presentations: dict[Page, float] = {}

    def instrument(tab: Page) -> None:
        session = offline_browser_session(tab, live_server.url, external, paused_documents)
        sessions[tab] = session
        session.send("Page.enable")
        session.send("Page.setLifecycleEventsEnabled", {"enabled": True})
        session.send("Performance.enable")

        def presented(event: dict[str, object]) -> None:
            if event.get("name") == "firstContentfulPaint":
                timestamp = event.get("timestamp")
                assert type(timestamp) in (float, int)
                presentations[tab] = float(timestamp)

        session.on("Page.lifecycleEvent", presented)

        def observe(event: dict[str, object]) -> None:
            request = event.get("request")
            assert isinstance(request, dict)
            url = request.get("url")
            assert isinstance(url, str)
            observed_requests.append(url)
            if (urlsplit(url).scheme, urlsplit(url).netloc) != (
                "http",
                urlsplit(live_server.url).netloc,
            ):
                external.append(url)

        session.on("Network.requestWillBeSent", observe)
        tab.on(
            "console",
            lambda message: (
                console_errors.append(message.text) if message.type == "error" else None
            ),
        )
        tab.on("pageerror", lambda error: page_errors.append(str(error)))
        tab.on(
            "response",
            lambda response: (
                http_errors.append(f"{response.status} {response.url}")
                if response.status >= 400
                else None
            ),
        )

    def navigate(tab: Page, name: str) -> NavigationTiming:
        presentations.pop(tab, None)
        tab.goto(f"{live_server.url}/?benchmark={name}", wait_until="load")
        tab.wait_for_function("""() => {
            const article = document.querySelector('article[aria-label="Selected trace"]');
            const selected = document.querySelector('button[data-trace-id][aria-pressed="true"]');
            const editor = document.querySelector('#corrected-output');
            return performance.getEntriesByName('traceguard:reviewer-ready').length === 1
                && document.querySelector('main[data-reviewer-ready="true"]')
                && document.querySelectorAll('button[data-trace-id]').length === 15
                && article && selected && article.dataset.traceId === selected.dataset.traceId
                && editor && !editor.disabled && !editor.readOnly
                && editor.getBoundingClientRect().width > 0
                && performance.getEntriesByType('paint').some(
                    entry => entry.name === 'first-contentful-paint');
        }""")
        raw: object = tab.evaluate("""() => {
            const navigation = performance.getEntriesByType('navigation')[0];
            const resources = performance.getEntriesByType('resource');
            function resource(entry) { return {name: new URL(entry.name).pathname,
                duration_ms: entry.duration, response_end_ms: entry.responseEnd,
                ttfb_ms: entry.responseStart - entry.requestStart,
                transfer_bytes: entry.transferSize, encoded_bytes: entry.encodedBodySize,
                decoded_bytes: entry.decodedBodySize}; }
            const ready = performance.getEntriesByName('traceguard:reviewer-ready')[0];
            const fcp = performance.getEntriesByType('paint').find(
                entry => entry.name === 'first-contentful-paint');
            return {ready_ms: ready.startTime, fcp_ms: fcp.startTime,
                module_ready_ms: performance.getEntriesByName(
                    'traceguard:module-ready')[0].startTime,
                reviewer_commit_ms: performance.getEntriesByName(
                    'traceguard:reviewer-commit')[0].startTime,
                html_response_end_ms: navigation.responseEnd,
                html_ttfb_ms: navigation.responseStart - navigation.requestStart,
                html_download_ms: navigation.responseEnd - navigation.responseStart,
                assets: resources.filter(entry =>
                    new URL(entry.name).pathname.startsWith('/assets/')).map(resource),
                api: resources.filter(entry =>
                    new URL(entry.name).pathname.startsWith('/api/')).map(resource)};
        }""")
        metrics: object = sessions[tab].send("Performance.getMetrics")
        assert isinstance(metrics, dict) and isinstance(metrics.get("metrics"), list)
        navigation_start: float | None = None
        for metric in metrics["metrics"]:
            assert isinstance(metric, dict)
            if metric.get("name") == "NavigationStart":
                value = metric.get("value")
                assert type(value) in (float, int)
                navigation_start = float(value)
        assert navigation_start is not None and tab in presentations and len(tab.frames) == 1
        native_fcp = (presentations[tab] - navigation_start) * 1000
        assert isinstance(raw, dict)
        raw["native_fcp_ms"] = native_fcp
        commit = raw.get("reviewer_commit_ms")
        assert type(commit) in (float, int)
        raw["presented_ready_ms"] = max(native_fcp, commit)
        sample = NavigationTiming.model_validate(raw)
        assert {asset.name for asset in sample.assets} == expected_assets and not sample.api
        assert sample.ready_ms >= max(sample.reviewer_commit_ms, sample.fcp_ms)
        assert sample.native_fcp_ms >= sample.reviewer_commit_ms
        assert -0.2 <= sample.fcp_ms - sample.native_fcp_ms <= 4.2
        tab.evaluate("""startTime => performance.mark('traceguard:presented-reviewer-ready',
            {startTime})""", sample.presented_ready_ms)
        tab.keyboard.press("e")
        expect(tab.get_by_label("Corrected output", exact=True)).to_be_focused()
        return sample

    cold: list[NavigationTiming] = []
    for index in range(30):
        context = browser.new_context(
            viewport={"width": 1440, "height": 1000}, service_workers="block"
        )
        try:
            tab = context.new_page()
            instrument(tab)
            cold.append(navigate(tab, f"cold-{index}"))
        finally:
            context.close()
    warm: list[NavigationTiming] = []
    context = browser.new_context(viewport={"width": 1440, "height": 1000}, service_workers="block")
    try:
        tab = context.new_page()
        instrument(tab)
        navigate(tab, "warm-prime")
        for index in range(30):
            warm.append(navigate(tab, f"warm-{index}"))
        tab.screenshot(path=tmp_path / "benchmark-desktop.png", full_page=True)
    finally:
        context.close()
    report = {
        "runtime": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cpu": sysctl_value("machdep.cpu.brand_string"),
            "cpu_count": os.cpu_count(),
            "memory_bytes": sysctl_value("hw.memsize"),
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "chromium": browser.version,
            "playwright": version("playwright"),
            "load_average": os.getloadavg() if hasattr(os, "getloadavg") else None,
        },
        "conditions": {
            "viewport": [1440, 1000],
            "headless": True,
            "throttling": "none",
            "cold": "30 fresh browser contexts with empty HTTP cache; "
            "same browser/server and OS file cache",
            "warm": "30 fresh-document navigations in one context after one unmeasured prime",
            "network_policy": "native exact-origin subresource blocking plus a Document-only "
            "Fetch gate; HTTP cache enabled; no debugger round-trip on CSS/JS/API requests",
            "ready": "first contentful paint after full list/detail/review/health and keyboard "
            "listener commit; fallback API loading uses a post-animation-frame task",
            "presentation_clock": "native CDP main-frame firstContentfulPaint minus native "
            "NavigationStart; coarsened Performance API FCP/ready marks retained for comparison",
            "p95_method": "nearest rank: sorted sample 29 of 30",
        },
        "cold": timing_summary(cold),
        "warm": timing_summary(warm),
        "cold_samples": [sample.model_dump() for sample in cold],
        "warm_samples": [sample.model_dump() for sample in warm],
        "observed_requests": len(observed_requests),
        "paused_documents": len(paused_documents),
        "external_requests": external,
        "console_errors": console_errors,
        "page_errors": page_errors,
        "http_errors": http_errors,
        "target_met": percentiles([sample.presented_ready_ms for sample in cold])["p95"] < 50
        and percentiles([sample.presented_ready_ms for sample in warm])["p95"] < 50,
    }
    (tmp_path / "performance.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    )
    assert all(asset.transfer_bytes > 0 for sample in cold for asset in sample.assets)
    assert all(asset.transfer_bytes == 0 for sample in warm for asset in sample.assets), (
        "Warm cache must be demonstrated by asset transfer sizes"
    )
    assert not external and not console_errors and not page_errors and not http_errors
    assert not sdk_provider.requests


_P6_PATTERNS = (
    "sk-proj-" + "phase6_private_canary_" * 3,
    "AIza" + "Q" * 35,
    "gsk_" + "Z" * 40,
    "ghp_" + "A" * 36,
    "phase6-canary@example.com",
    "+91 98765 43210",
)
_P6_KEY_ONLY = "phase6-opaque-sensitive-value"
_P6_XSS = (
    '</script><img src="/assets/phase6-payload.png" onerror="globalThis.__phase6Xss=1">'
    "<script>globalThis.__phase6Xss=2</script>"
)


def phase6_private(*contents: bytes) -> None:
    assert all(
        canary.encode() not in content
        for canary in (*_P6_PATTERNS, _P6_KEY_ONLY)
        for content in contents
    ), "A synthetic privacy canary escaped its boundary"


@contextmanager
def phase6_server(
    db_path: Path,
    *,
    ui_dist: Path = ROOT / "ui/dist",
    ollama_model: str = "",
    expected_health: int = 200,
) -> Iterator[LiveServer]:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    port = listener.getsockname()[1]
    settings = Settings(db_path=db_path, ui_dist=ui_dist, port=port, ollama_model=ollama_model)
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings),
            host="127.0.0.1",
            port=port,
            access_log=False,
            proxy_headers=False,
            log_level="warning",
        )
    )
    thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    url = f"http://127.0.0.1:{port}"
    try:
        thread.start()
        with httpx.Client(base_url=url, timeout=10, trust_env=False) as client:
            deadline = monotonic() + 10
            while True:
                assert thread.is_alive() and monotonic() < deadline, "Server health failed"
                try:
                    if client.get("/api/health").status_code == expected_health:
                        break
                except httpx.TransportError:
                    continue
            yield LiveServer(url, db_path, client)
        assert client.is_closed
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        if thread.is_alive():
            server.force_exit = True
            thread.join(timeout=5)
        listener.close()
        assert not thread.is_alive() and listener.fileno() == -1


@contextmanager
def phase6_page(browser: Browser, server: LiveServer) -> Iterator[tuple[Page, BrowserObservations]]:
    context = browser.new_context(service_workers="block", viewport={"width": 1440, "height": 1000})
    observations = BrowserObservations()
    tab = context.new_page()

    def local_only(route: Route) -> None:
        parsed = urlsplit(route.request.url)
        if (parsed.scheme, parsed.netloc) == ("http", urlsplit(server.url).netloc):
            observations.allowed_requests += 1
            route.continue_()
        else:
            observations.external.append(route.request.url)
            route.abort()

    context.route("**/*", local_only)
    tab.on("pageerror", lambda error: observations.page_errors.append(str(error)))
    tab.on(
        "console",
        lambda message: (
            observations.console_errors.append(message.text) if message.type == "error" else None
        ),
    )
    tab.on(
        "requestfailed",
        lambda request: observations.network_errors.append(
            f"{request.failure} {urlsplit(request.url).path}"
        ),
    )
    tab.on(
        "response",
        lambda response: (
            observations.http_errors.append(str(response.status))
            if response.status >= 400
            else None
        ),
    )
    try:
        yield tab, observations
        assert not any(
            (
                observations.external,
                observations.console_errors,
                observations.page_errors,
                observations.http_errors,
            )
        ), observations
        assert all(
            error == "net::ERR_ABORTED /api/calibration" for error in observations.network_errors
        ), observations.network_errors
    finally:
        context.close()


def phase6_collect(db_path: Path) -> list[TraceDetail]:
    store = Storage(db_path)
    store.initialize()
    raw = " ".join(_P6_PATTERNS)
    attributes = {"API_KEY": _P6_KEY_ONLY, "evidence": raw, _P6_PATTERNS[4]: raw}

    @trace_span("sync tool " + raw, kind="tool", attributes=attributes)
    def tool(value: str) -> str:
        record_usage(3, 4)
        return value

    @trace_span("async retrieval", kind="retrieval", attributes=attributes)
    async def retrieval(value: str) -> str:
        record_usage(5, 6)
        await asyncio.sleep(0)
        return tool(value)

    @trace_span("sync root " + _P6_XSS + raw, kind="agent", attributes=attributes)
    def sync_root(question: str, numbers: list[int], nullable: None) -> str:
        record_usage(1, 2)
        return "wrong " + tool(raw) + _P6_XSS

    @trace_span("async root " + _P6_XSS + raw, kind="agent", attributes=attributes)
    async def async_root(question: str, numbers: list[int], nullable: None) -> str:
        record_usage(1, 2)
        return "wrong " + await retrieval(raw) + _P6_XSS

    async def collect_async() -> list[str]:
        return await asyncio.gather(*(async_root("fictional", [1, 2], None) for _ in range(10)))

    configure_tracing(store)
    try:
        with ThreadPoolExecutor(max_workers=8) as executor:
            outputs = list(executor.map(lambda _: sync_root("fictional", [1, 2], None), range(10)))
        outputs += asyncio.run(collect_async())
        assert len(outputs) == 20 and all(raw in output for output in outputs)
        page = store.list_traces()
        assert page.total == 20
        details: list[TraceDetail] = []
        for item in page.items:
            detail = store.get_trace(item.trace_id)
            assert detail is not None
            root = next(span for span in detail.spans if span.parent_span_id is None)
            assert (root.input_tokens, root.output_tokens) == (1, 2)
            expected = (3, 9, 12) if detail.trace.name.startswith("async") else (2, 4, 6)
            assert (
                len(detail.spans),
                detail.trace.input_tokens,
                detail.trace.output_tokens,
            ) == expected
            assert detail.trace.total_tokens == expected[1] + expected[2]
            assert all(
                span.parent_span_id in {item.span_id for item in detail.spans}
                for span in detail.spans
                if span is not root
            )
            assert detail.trace.attributes["API_KEY"] == "[REDACTED]"
            phase6_private(detail.model_dump_json().encode())
            details.append(detail)
        return details
    finally:
        configure_tracing(None)
        store.close()


@pytest.mark.usefixtures("sqlite_lifecycle")
def test_phase6_complete_pipeline_restart_privacy_and_live_hooks(
    browser: Browser,
    sdk_provider: Harness,
    tmp_path: Path,
    capfd: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    db_path = tmp_path / "pipeline.db"
    with ThreadPoolExecutor(max_workers=1) as executor:
        details = executor.submit(phase6_collect, db_path).result(timeout=20)
    raw = " ".join(_P6_PATTERNS)
    rubric = "Check original facts " + raw
    bad_ids = [detail.trace.trace_id for detail in details[:10]]
    observations: list[dict[str, object]] = []
    formats: tuple[Format, ...] = ("otlp", "gemini", "codex")
    exports: dict[str, bytes] = {}
    with phase6_server(db_path, ollama_model="fictional-local:installed") as server:
        for format in formats:
            source = _cli_jsonl(format, identity=901, name=raw)
            source = source.replace("fictional question", raw).replace("fictional answer", raw)
            if format == "otlp":
                source = source.replace(
                    '"attributes": []',
                    json.dumps(
                        {
                            "attributes": [
                                {"key": "API_KEY", "value": {"stringValue": _P6_KEY_ONLY}},
                                {"key": "gen_ai.prompt", "value": {"stringValue": raw}},
                                {
                                    "key": "gen_ai.completion",
                                    "value": {"stringValue": "wrong " + raw},
                                },
                                {"key": _P6_PATTERNS[4], "value": {"stringValue": raw}},
                            ]
                        }
                    )[1:-1],
                )
            records = source.splitlines()
            tool_input = {"API_KEY": _P6_KEY_ONLY, "payload": raw, _P6_PATTERNS[4]: raw}
            if format == "gemini":
                records[-1:-1] = [
                    json.dumps(event)
                    for event in [
                        {
                            "type": "tool_use",
                            "tool_id": "privacy-tool",
                            "tool_name": raw,
                            "parameters": tool_input,
                            "timestamp": "2026-12-06T00:00:00Z",
                        },
                        {
                            "type": "tool_result",
                            "tool_id": "privacy-tool",
                            "output": raw,
                            "status": "success",
                            "timestamp": "2026-12-06T00:00:01Z",
                        },
                    ]
                ]
            elif format == "codex":
                records.insert(
                    -1,
                    json.dumps(
                        {
                            "type": "item.completed",
                            "timestamp": "2026-12-06T00:00:01Z",
                            "item": {
                                "id": "privacy-tool",
                                "type": "mcp_tool_call",
                                "tool": raw,
                                "arguments": tool_input,
                                "result": raw,
                                "status": "completed",
                            },
                        }
                    ),
                )
            lines = ["malformed " + raw, "[]", *records]
            warnings: list[str] = []
            bundles = list(get_adapter(format).parse_lines(lines, warn=warnings.append))
            assert len(bundles) == 1 and len(warnings) >= 2
            assert len(bundles[0].spans) == (1 if format == "otlp" else 2)
            phase6_private("\n".join(warnings).encode(), bundles[0].model_dump_json().encode())
            request = {"traces": [bundle.model_dump(mode="json") for bundle in bundles]}
            first = server.client.post("/api/ingest", json=request)
            assert first.status_code == 200 and first.json()["inserted"] == 1
            identity = bundles[0].trace.trace_id
            review = server.client.put(
                f"/api/traces/{identity}/review", json={"label": "GOOD", "notes": raw}
            )
            assert review.status_code == 200
            repeated_warnings: list[str] = []
            repeated = list(get_adapter(format).parse_lines(lines, warn=repeated_warnings.append))
            assert repeated == bundles and repeated_warnings == warnings
            second = server.client.post(
                "/api/ingest",
                json={
                    "traces": [bundle.model_dump(mode="json") for bundle in repeated],
                },
            )
            assert second.status_code == 200 and second.json()["duplicates"] == 1
            assert second.json()["inserted"] == 0
            assert server.client.get(f"/api/traces/{identity}").json()["review"] == review.json()
            phase6_private(first.content, second.content, review.content)
        api_bundle = m.TraceBundle.model_validate(
            _api_bundle(
                902,
                user_input={"API_KEY": _P6_KEY_ONLY, "payload": raw},
                output="wrong " + _P6_XSS + raw,
            )
        )
        api_bundle = api_bundle.model_copy(
            update={
                "trace": api_bundle.trace.model_copy(update={"name": _P6_XSS + raw}),
            }
        )
        response = server.client.post(
            "/api/ingest",
            json={
                "traces": [api_bundle.model_dump(mode="json")],
            },
        )
        assert response.status_code == 200
        api_id = f"{902:032x}"
        response = server.client.put(
            f"/api/traces/{api_id}/review",
            json={
                "label": "GOOD",
                "notes": raw,
                "corrected_output": _P6_XSS,
                "must_contain": [_P6_XSS],
            },
        )
        assert response.status_code == 200
        phase6_private(response.content)
        with phase6_page(browser, server) as (tab, observed):
            tab.goto(server.url)
            selected(tab, summaries(server).items[0].trace_id)
            tab.locator(f'button[data-trace-id="{bad_ids[0]}"]').click()
            selected(tab, bad_ids[0])
            eligible_draft(tab, "correct 🌱")
            tab.get_by_role("button", name="Add required literal", exact=True).click()
            tab.get_by_label("Required literal 2", exact=True).fill("🌱")
            tab.get_by_label("Notes", exact=True).fill(raw)
            tab.get_by_label("Notes", exact=True).press("Control+Enter")
            expect(
                tab.get_by_text("Saved review. Server-normalized values loaded.", exact=True)
            ).to_be_visible()
            for index, detail in enumerate(details):
                identity = detail.trace.trace_id
                if index:
                    review_input = m.ReviewInput(
                        label="BAD" if index < 10 else "GOOD",
                        notes=raw,
                        corrected_output="correct 🌱" if index < 10 else None,
                        must_contain=["correct", "🌱"] if index < 10 else [],
                        must_not_contain=["wrong"] if index < 10 else [],
                    )
                    response = server.client.put(
                        f"/api/traces/{identity}/review", json=review_input.model_dump(mode="json")
                    )
                    assert response.status_code == 200
                    phase6_private(response.content)
                verdict = "FAIL" if index < 8 or index == 19 else "PASS"
                sdk_provider.responses["ollama"] = reply(
                    "ollama",
                    json.dumps(
                        {
                            "verdict": verdict,
                            "reason": "Original evidence " + raw,
                        }
                    ),
                )
                if index == 0:
                    tab.get_by_label("Judge rubric", exact=True).fill(rubric)
                    tab.get_by_role("button", name="Run judge", exact=True).click()
                    expect(tab.locator(".judge-result")).to_contain_text("FAIL")
                else:
                    response = server.client.post(
                        f"/api/traces/{identity}/judge", json={"rubric": rubric}
                    )
                    assert response.status_code == 200
                    phase6_private(response.content)
                stored = saved_review(server, identity)
                assert len(stored.judge_runs) == 1
                run = stored.judge_runs[0]
                assert (
                    run.verdict == verdict
                    and run.trace_hash
                    == hashlib.sha256(build_judge_payload(detail).encode()).hexdigest()
                )
                phase6_private(stored.model_dump_json().encode(), sdk_provider.requests[-1].content)
                assert b"wrong" in sdk_provider.requests[-1].content
                assert "correct 🌱" not in sdk_provider.requests[-1].content.decode()
                if index < 10:
                    assert stored.review is not None and isinstance(stored.trace.output, str)
                    assert validate_rules(stored.trace.output, stored.review)
                    assert validate_rules(stored.review.corrected_output or "", stored.review) == []
            assert sdk_provider.order == ["ollama"] * 20
            cohort = {
                "rubric_hash": run.rubric_hash,
                "provider": run.provider.value,
                "model": run.model,
                "resolved_model": run.resolved_model,
            }
            response = server.client.get("/api/calibration", params=cohort)
            report = m.CalibrationReport.model_validate_json(response.content)
            assert response.status_code == 200
            assert (report.n, report.tp, report.fn, report.tn, report.fp) == (20, 8, 2, 9, 1)
            expected_metrics = {
                "recall": 0.8,
                "specificity": 0.9,
                "precision": 8 / 9,
                "accuracy": 0.85,
                "f1": 16 / 19,
                "kappa": 0.7,
            }
            assert {name: getattr(report, name) for name in expected_metrics} == pytest.approx(
                expected_metrics
            )
            assert report.excluded_count == 4 and report.warnings == ["sample_size_below_30"]
            assert report.cohort == m.CalibrationCohort.model_validate(cohort)
            assert len(sdk_provider.requests) == 20
            tab.get_by_role("button", name="Refresh traces", exact=True).click()
            expect(tab.locator(".calibration-report")).to_contain_text("N=20")
            expect(tab.locator(".calibration-report")).to_contain_text("TP=8 · FN=2 · TN=9 · FP=1")
            for kind in ("tests", "dataset"):
                response = server.client.post(f"/api/export/{kind}", json={"trace_ids": None})
                assert response.status_code == 200
                assert response.headers["X-TraceGuard-Written"] == "10"
                assert response.headers["X-TraceGuard-Skipped"] == "14"
                exports[kind] = response.content
                phase6_private(response.content)
                with tab.expect_download() as pending:
                    tab.get_by_role(
                        "button",
                        name="Download regression tests"
                        if kind == "tests"
                        else "Download golden dataset",
                        exact=True,
                    ).click()
                download = tmp_path / (
                    "test_browser_download.py" if kind == "tests" else "one.jsonl"
                )
                pending.value.save_as(download)
                phase6_private(download.read_bytes())
            downloaded_row = json.loads((tmp_path / "one.jsonl").read_text())
            assert downloaded_row["trace_id"] == bad_ids[0]
            assert downloaded_row["corrected_output"] == "correct 🌱"
            tab.locator(f'button[data-trace-id="{api_id}"]').click()
            selected(tab, api_id)
            expect(tab.get_by_label("Required literal 1", exact=True)).to_have_value(_P6_XSS)
            expect(tab.get_by_label("Corrected output", exact=True)).to_have_value(_P6_XSS)
            tab.get_by_text("Trace input and output", exact=True).click()
            expect(tab.get_by_role("article", name="Selected trace")).to_contain_text(_P6_XSS)
            assert tab.evaluate("typeof globalThis.__phase6Xss") == "undefined"
            expect(tab.locator('img[src="/assets/phase6-payload.png"]')).to_have_count(0)
            expect(tab.locator('[aria-label="Review content"] script')).to_have_count(0)
            html = server.client.get("/", headers={"Accept": "text/html"})
            csp = html.headers["Content-Security-Policy"]
            assert "script-src 'self'" in csp and "'unsafe-inline'" not in csp
            phase6_private(html.content)
            tab.screenshot(path=tmp_path / "phase6-inert-xss.png", full_page=True)
            observations.append(dict(observed.__dict__))
        with closing(sqlite3.connect(db_path)) as connection:
            assert connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)
            counts = {
                table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("traces", "spans", "reviews", "judge_runs")
            }
            assert counts == {"traces": 24, "spans": 56, "reviews": 24, "judge_runs": 20}
        wal = db_path.with_name(db_path.name + "-wal")
        assert wal.is_file() and wal.stat().st_size > 0
        phase6_private(db_path.read_bytes(), wal.read_bytes())
        snapshots = {identity: saved_review(server, identity) for identity in [*bad_ids, api_id]}
    generated = tmp_path / "exported" / "test_pipeline.py"
    generated.parent.mkdir()
    generated.write_bytes(exports["tests"])
    results: dict[str, str] = {}
    for target in (
        None,
        "safe_targets:passing",
        "safe_targets:async_passing",
        "safe_targets:failing",
        "safe_targets:async_failing",
    ):
        result = run_generated(generated, target)
        passing = target is None or "failing" not in target
        assert result.returncode == (0 if passing else 1), result.stdout + result.stderr
        assert ("10 passed" if passing else "10 failed") in result.stdout
        if not passing:
            assert "Live target output violates content rules" in result.stdout
        if target is not None:
            assert (generated.parent / "target-calls.txt").read_text().splitlines() == ["call"] * 10
        phase6_private((result.stdout + result.stderr).encode())
        results[target or "fixture"] = "10 passed" if passing else "10 failed as required"
    dataset = [json.loads(line) for line in exports["dataset"].splitlines()]
    assert [row["trace_id"] for row in dataset] == sorted(bad_ids)
    with phase6_server(db_path, ollama_model="fictional-local:installed") as restarted:
        assert summaries(restarted).total == 24
        for identity, snapshot in snapshots.items():
            assert saved_review(restarted, identity) == snapshot
        repeated = restarted.client.get("/api/calibration", params=cohort)
        assert m.CalibrationReport.model_validate_json(repeated.content) == report
        for kind, content in exports.items():
            assert (
                restarted.client.post(f"/api/export/{kind}", json={"trace_ids": None}).content
                == content
            )
        with phase6_page(browser, restarted) as (tab, observed):
            tab.goto(restarted.url)
            tab.locator(f'button[data-trace-id="{bad_ids[0]}"]').click()
            selected(tab, bad_ids[0])
            expect(tab.get_by_label("Corrected output", exact=True)).to_have_value("correct 🌱")
            expect(tab.locator(".calibration-report")).to_contain_text("N=20")
            observations.append(dict(observed.__dict__))
    assert len(sdk_provider.requests) == 20
    assert all(client.is_closed for client in sdk_provider.clients)
    captured = capfd.readouterr()
    phase6_private(db_path.read_bytes(), (captured.out + captured.err + caplog.text).encode())
    (tmp_path / "phase6-proof.json").write_text(
        json.dumps(
            {
                "rows": counts,
                "calibration": report.model_dump(mode="json"),
                "expected_metrics": expected_metrics,
                "exports": results,
                "browser": observations,
                "provider_transport_requests": len(sdk_provider.requests),
                "restart_durable": True,
                "raw_db_wal_response_export_log_canaries": "absent",
            },
            indent=2,
        )
    )


@pytest.mark.usefixtures("sqlite_lifecycle")
def test_phase6_real_http_security_and_chunked_body(
    tmp_path: Path,
    sdk_provider: Harness,
    caplog: pytest.LogCaptureFixture,
) -> None:
    build = tmp_path / "production UI"
    shutil.copytree(ROOT / "ui/dist", build)
    outside = tmp_path / "private.txt"
    outside.write_text(_P6_PATTERNS[0])
    (build / "outside.txt").symlink_to(outside)
    (build / "api").mkdir()
    (build / "api/health").write_text(_P6_PATTERNS[0])
    payload = {"traces": [_api_bundle(903)]}
    evidence: dict[str, int] = {}
    with phase6_server(tmp_path / "security.db", ui_dist=build) as server:
        hostile_headers = (
            {"Host": "attacker.example"},
            {"Host": "localhost.attacker.example"},
            {"Origin": "https://attacker.example"},
            {"Origin": "null"},
            {"Origin": "http://localhost:1"},
        )
        for headers in hostile_headers:
            expected = 400 if "Host" in headers else 403
            for method, path in (("POST", "/api/ingest"), ("GET", "/api/health")):
                response = server.client.request(
                    method, path, headers=headers, json=payload if method == "POST" else None
                )
                assert response.status_code == expected
                assert "access-control-allow-origin" not in response.headers
                phase6_private(response.content)
        simple = server.client.post(
            "/api/ingest",
            content=json.dumps(payload),
            headers={
                "Content-Type": "text/plain",
                "Origin": "https://attacker.example",
            },
        )
        assert simple.status_code == 403
        for origin, expected in (("https://attacker.example", 403), (server.url, 200)):
            response = server.client.options(
                "/api/ingest",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "Content-Type",
                },
            )
            assert response.status_code == expected
            if expected == 200:
                assert response.headers["Access-Control-Allow-Origin"] == server.url
                assert "access-control-allow-credentials" not in response.headers
        response = server.client.post(
            "/api/ingest",
            content=b"x" * (2 * 1024 * 1024 + 1),
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 413 and response.json()["error"]["code"] == "body_too_large"
        chunks = iter([b" " * (1024 * 1024), b" " * (1024 * 1024), b"x"])
        response = server.client.post(
            "/api/ingest", content=chunks, headers={"Content-Type": "application/json"}
        )
        assert response.request.headers["transfer-encoding"] == "chunked"
        assert response.status_code == 413 and response.json()["error"]["code"] == "body_too_large"
        assert summaries(server).total == 0
        for path in (
            "/%2e%2e/private.txt",
            "/assets/%2e%2e/%2e%2e/private.txt",
            "/outside.txt",
            "/assets/missing.js",
            "/api/unknown",
            "/api/health/child",
        ):
            response = server.client.get(path, headers={"Accept": "text/html"})
            assert response.status_code == 404, path
            assert response.headers["Content-Type"] == "application/json"
            phase6_private(response.content)
            evidence[path] = response.status_code
        health = server.client.get("/api/health")
        assert m.HealthResponse.model_validate_json(health.content).ui_available
        allowed = server.client.post("/api/ingest", json=payload, headers={"Origin": server.url})
        assert allowed.status_code == 200
        assert allowed.headers["Access-Control-Allow-Origin"] == server.url
        identity = f"{903:032x}"
        unavailable = server.client.post(
            f"/api/traces/{identity}/judge", json={"rubric": "Check original facts"}
        )
        assert unavailable.status_code == 503
        error = m.JudgeErrorResponse.model_validate_json(unavailable.content)
        assert error.run.status == "unavailable" and error.run.verdict is None
        assert saved_review(server, identity).judge_runs == [error.run]
        assert summaries(server).total == 1
        assert not sdk_provider.requests
    phase6_private(caplog.text.encode())
    (tmp_path / "security-proof.json").write_text(
        json.dumps(
            {
                "host_origin_mutation_rejections": 11,
                "preflight": [403, 200],
                "fixed_and_chunked_oversize": [413, 413],
                "static_rejections": evidence,
                "accepted_rows": 1,
                "unavailable_judge_runs": 1,
                "provider_calls": 0,
            },
            indent=2,
        )
    )


@pytest.mark.usefixtures("sqlite_lifecycle")
@pytest.mark.parametrize("failure", ["missing_ui", "unavailable_db"])
def test_phase6_real_server_dependency_failure_is_private(
    tmp_path: Path,
    failure: str,
    sdk_provider: Harness,
    capfd: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    if failure == "missing_ui":
        db_path = tmp_path / "missing-ui.db"
        build = tmp_path / "missing build"
    else:
        blocker = tmp_path / _P6_PATTERNS[4]
        blocker.write_text(_P6_PATTERNS[0])
        db_path = blocker / "unavailable.db"
        build = ROOT / "ui/dist"
    expected = 200 if failure == "missing_ui" else 503
    with phase6_server(db_path, ui_dist=build, expected_health=expected) as server:
        response = server.client.get("/", headers={"Accept": "text/html"})
        assert response.status_code == (503 if failure == "missing_ui" else 200)
        phase6_private(response.content)
        for path in ("/api/health", "/api/traces"):
            response = server.client.get(path)
            assert response.status_code == expected
            phase6_private(response.content)
            if failure == "unavailable_db":
                assert response.json()["error"]["code"] == "storage_unavailable"
        if failure == "missing_ui":
            assert server.client.get("/api/health").json()["ui_available"] is False
            response = server.client.post("/api/ingest", json={"traces": [_api_bundle()]})
            assert response.status_code == 200
            assert summaries(server).total == 1
        else:
            response = server.client.post("/api/ingest", json={"traces": [_api_bundle()]})
            assert response.status_code == 503
            phase6_private(response.content)
        assert not sdk_provider.requests
    captured = capfd.readouterr()
    phase6_private((captured.out + captured.err + caplog.text).encode())
