from __future__ import annotations

import json
import os
import shutil
import socket
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from threading import Thread
from time import monotonic

import httpx
import pytest
import uvicorn
from playwright.sync_api import Browser, Page, Route, expect, sync_playwright
from test_e2e import client_modules as client_modules

from traceguard.config import Settings
from traceguard.seed import seed_demo
from traceguard.server import create_app
from traceguard.storage import Storage

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class GuardServer:
    url: str
    db_path: Path
    public_demo: bool


@pytest.fixture(scope="module")
def guard_browser() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        instance = playwright.chromium.launch()
        try:
            yield instance
        finally:
            instance.close()


def _start_guard_server(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    client_modules: Path,
    *,
    public_demo: bool,
) -> Iterator[GuardServer]:
    for key in tuple(os.environ):
        if key.startswith("TRACEGUARD_") or key in {
            "GEMINI_API_KEY",
            "GROQ_API_KEY",
            "GOOGLE_API_KEY",
        }:
            monkeypatch.delenv(key)
    build = tmp_path / "production-ui"
    assert (ROOT / "ui/dist/index.html").is_file(), "Run pnpm --dir ui build before browser tests"
    shutil.copytree(ROOT / "ui/dist", build)
    shutil.copytree(client_modules, build / "assets/client")

    db_path = tmp_path / ("demo.db" if public_demo else "local.db")
    if not public_demo:
        storage = Storage(db_path)
        try:
            storage.initialize()
            result = seed_demo(storage)
            assert result.inserted == 15
        finally:
            storage.close()

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    port = listener.getsockname()[1]
    settings = Settings(
        db_path=db_path,
        ui_dist=build,
        port=port,
        public_demo=public_demo,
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
                    if health.status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
        yield GuardServer(url=url, db_path=db_path, public_demo=public_demo)
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()


@pytest.fixture
def local_guard_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, client_modules: Path
) -> Iterator[GuardServer]:
    yield from _start_guard_server(tmp_path, monkeypatch, client_modules, public_demo=False)


@pytest.fixture
def public_guard_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, client_modules: Path
) -> Iterator[GuardServer]:
    yield from _start_guard_server(tmp_path, monkeypatch, client_modules, public_demo=True)


def _open_page(browser: Browser, url: str) -> tuple[Page, list[str], list[str], list[str]]:
    context = browser.new_context(viewport={"width": 1440, "height": 960})
    page = context.new_page()
    console_errors: list[str] = []
    page_errors: list[str] = []
    external_requests: list[str] = []
    page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
    page.on("pageerror", lambda err: page_errors.append(str(err)))

    def route_guard(route: Route) -> None:
        if route.request.url.startswith(url):
            route.continue_()
        else:
            external_requests.append(route.request.url)
            route.abort()

    page.route("**/*", route_guard)
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_selector('[data-reviewer-ready="true"]')
    return page, console_errors, page_errors, external_requests


def test_guard_transport_accepts_200_403_409_and_rejects_malformed_envelopes(
    guard_browser: Browser, local_guard_server: GuardServer
) -> None:
    page, console_errors, page_errors, external_requests = _open_page(
        guard_browser, local_guard_server.url
    )
    try:
        result = page.evaluate(
            """async () => {
              const api = await import('/assets/client/api.js');
              const scenarios = await api.getGuardScenarios();
              const allow = await api.evaluateGuard(scenarios.items[0].request);
              const block = await api.evaluateGuard(scenarios.items[2].request);
              await api.setKillSwitch({
                scope: 'group',
                target: 'support-agents',
                enabled: true,
                reason: 'e2e halt check',
              });
              const halt = await api.evaluateGuard(scenarios.items[0].request);
              await api.setKillSwitch({
                scope: 'group',
                target: 'support-agents',
                enabled: false,
                reason: 'e2e clear',
              });
              const pol = await api.setGuardPolicy('block_pii_bulk_export', { enabled: false });
              const state = await api.getGuardState();
              const audit = await api.listGuardAudit({ limit: 10 });
              const verify = await api.verifyGuardAudit();
              return { allow, block, halt, pol, state, audit, verify };
            }"""
        )
        assert result["allow"]["decision"] == "ALLOW"
        assert result["allow"]["http_status"] == 200
        assert result["allow"]["simulated_result"] is not None
        assert result["block"]["decision"] == "BLOCK_POLICY"
        assert result["block"]["http_status"] == 403
        assert result["block"]["simulated_result"] is None
        assert result["halt"]["decision"] == "HALT_KILL_SWITCH"
        assert result["halt"]["http_status"] == 409
        assert result["halt"]["rule_id"] == "group_kill_switch"
        assert result["audit"]["items"][0]["seq"] == 3
        assert result["verify"]["valid"] is True
        assert result["verify"]["total_entries"] == 3

        # Deliberately malformed transport fixtures (labelled as such):
        # 1) HTTP 200 carrying http_status: 403 -> invalid_response
        # 2) HTTP 403 carrying ErrorResponse -> ApiError with server_code
        # 3) HTTP 429 carrying Retry-After -> ApiError with retry_after
        def handle_malformed(route: Route) -> None:
            url = route.request.url
            if url.endswith("/api/v1/guard/evaluate"):
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps(
                        {
                            **result["block"],
                            "http_status": 403,
                        }
                    ),
                )
            elif url.endswith("/api/v1/guard/state"):
                route.fulfill(
                    status=429,
                    content_type="application/json",
                    headers={"Retry-After": "12"},
                    body=json.dumps(
                        {"error": {"code": "rate_limit_exceeded", "message": "Rate limit exceeded"}}
                    ),
                )
            elif url.endswith("/api/v1/guard/audit/verify"):
                route.fulfill(
                    status=403,
                    content_type="application/json",
                    body=json.dumps(
                        {"error": {"code": "origin_forbidden", "message": "Origin is not allowed"}}
                    ),
                )
            else:
                route.continue_()

        page.route("**/api/v1/guard/**", handle_malformed)
        errors = page.evaluate(
            """async (req) => {
              const api = await import('/assets/client/api.js');
              const capture = async (fn) => {
                try { await fn(); return null; }
                catch (err) {
                  return {
                    name: err.name,
                    code: err.code,
                    status: err.status,
                    server_code: err.server_code,
                    retry_after: err.retry_after,
                  };
                }
              };
              return {
                mismatch: await capture(() => api.evaluateGuard(req)),
                rateLimit: await capture(() => api.getGuardState()),
                forbidden: await capture(() => api.verifyGuardAudit()),
              };
            }""",
            result["allow"] and {
                "agent_id": "support-1",
                "agent_group": "support-agents",
                "tool_name": "query_customer_db",
                "arguments": {"order_id": "ORD-1"},
            },
        )
        assert errors["mismatch"]["code"] == "invalid_response"
        assert errors["rateLimit"]["code"] == "rate_limit_exceeded"
        assert errors["rateLimit"]["status"] == 429
        assert errors["rateLimit"]["retry_after"] == 12
        assert errors["forbidden"]["code"] == "origin_forbidden"
        assert errors["forbidden"]["status"] == 403
        unexpected_console = [
            msg
            for msg in console_errors
            if not msg.startswith("Failed to load resource: the server responded with a status of ")
        ]
        assert unexpected_console == []
        assert page_errors == []
        assert external_requests == []
    finally:
        page.context.close()


def test_workspace_tabs_public_banner_draft_retention_and_shortcut_isolation(
    guard_browser: Browser, public_guard_server: GuardServer
) -> None:
    page, console_errors, page_errors, external_requests = _open_page(
        guard_browser, public_guard_server.url
    )
    try:
        # Public demo banner is visible from real /api/health
        banner = page.get_by_label("Public demo sandbox notice")
        expect(banner).to_be_visible()
        expect(banner).to_contain_text("Public Demo Sandbox")

        # Accessible workspace tabs: Reviewer is default
        reviewer_tab = page.get_by_role("tab", name="Trace Reviewer")
        guard_tab = page.get_by_role("tab", name="Kill-Switch & MCP Gate")
        reviewer_panel = page.locator("#workspace-panel-reviewer")
        guard_panel = page.locator("#workspace-panel-guard")

        expect(reviewer_tab).to_have_attribute("aria-selected", "true")
        expect(guard_tab).to_have_attribute("aria-selected", "false")
        expect(reviewer_panel).to_be_visible()
        expect(guard_panel).to_be_hidden()

        # Filter, select second trace, and make an unsaved draft
        search = page.get_by_label("Search trace names")
        search.fill("Harbor")
        expect(
            page.locator("#panel-traces [data-trace-id], #panel-traces button")
        ).not_to_have_count(0)
        search.fill("")
        page.wait_for_timeout(150)

        first_trace = page.locator(
            "#workspace-panel-reviewer article[data-trace-id]"
        ).get_attribute("data-trace-id")
        notes = page.get_by_label("Notes")
        notes.fill("unsaved draft note")

        put_calls: list[str] = []
        page.on("request", lambda req: put_calls.append(req.url) if req.method == "PUT" else None)

        # Switch to Gate via keyboard ArrowRight on workspace tablist
        reviewer_tab.focus()
        page.keyboard.press("ArrowRight")
        expect(guard_tab).to_have_attribute("aria-selected", "true")
        expect(reviewer_tab).to_have_attribute("aria-selected", "false")
        expect(guard_panel).to_be_visible()
        expect(reviewer_panel).to_be_hidden()

        # Real seeded 18/3 guard state loads in three-pane frame
        expect(page.get_by_text("GLOBAL KILL SWITCH")).to_be_visible()
        expect(
            page.get_by_role("group", name="Scenario presets").locator("button")
        ).to_have_count(6)
        expect(page.get_by_text("3 committed audit entries loaded.")).to_be_visible()

        # Press ALL reviewer shortcuts while Gate is active -> NO mutation
        for key in ("j", "k", "g", "b", "e"):
            page.keyboard.press(key)
        page.keyboard.press("Control+Enter")
        page.keyboard.press("Meta+Enter")
        assert put_calls == []

        # Switch back to Trace Reviewer -> selection and unsaved draft remain intact
        guard_tab.click()
        reviewer_tab.click()
        expect(reviewer_panel).to_be_visible()
        expect(page.locator("#workspace-panel-reviewer article[data-trace-id]")).to_have_attribute(
            "data-trace-id", str(first_trace)
        )
        expect(page.get_by_label("Notes")).to_have_value("unsaved draft note")

        # Pending save: hold PUT /review in flight, switch to Gate and back, then release
        held_routes: list[Route] = []

        def hold_save(route: Route) -> None:
            if route.request.method == "PUT":
                held_routes.append(route)
            else:
                route.continue_()

        page.route("**/api/traces/*/review", hold_save)
        page.get_by_role("button", name="GOOD", exact=True).click()
        page.get_by_role("button", name="Save review").click()
        expect(page.get_by_role("button", name="Saving review…")).to_be_disabled()
        guard_tab.click()
        expect(guard_panel).to_be_visible()
        reviewer_tab.click()
        expect(reviewer_panel).to_be_visible()
        expect(page.locator("#workspace-panel-reviewer article[data-trace-id]")).to_have_attribute(
            "data-trace-id", str(first_trace)
        )
        expect(page.get_by_label("Notes")).to_have_value("unsaved draft note")
        assert len(held_routes) == 1
        held_routes[0].continue_()
        expect(page.get_by_role("button", name="Save review")).to_be_disabled()
        expect(page.get_by_text("Saved review. Server-normalized values loaded.")).to_be_visible()
        assert console_errors == []
        assert page_errors == []
        assert external_requests == []
    finally:
        page.context.close()


def test_local_mode_hides_sandbox_banner_and_guard_error_retries(
    guard_browser: Browser, local_guard_server: GuardServer
) -> None:
    page, console_errors, page_errors, external_requests = _open_page(
        guard_browser, local_guard_server.url
    )
    try:
        expect(page.get_by_label("Public demo sandbox notice")).to_have_count(0)
        expect(page.get_by_text("Local reviewer", exact=True)).to_be_visible()

        fail_once = [True]

        def fail_first_guard_state(route: Route) -> None:
            if fail_once[0]:
                fail_once[0] = False
                route.fulfill(
                    status=503,
                    content_type="application/json",
                    body=json.dumps(
                        {
                            "error": {
                                "code": "guard_unavailable",
                                "message": "Guard service is unavailable",
                            }
                        }
                    ),
                )
            else:
                route.continue_()

        page.route("**/api/v1/guard/state", fail_first_guard_state)
        page.get_by_role("tab", name="Kill-Switch & MCP Gate").click()
        alert = page.locator("#guard-panel-controls [role='alert']")
        expect(alert).to_be_visible()
        expect(alert).to_contain_text("Guard service is unavailable")

        page.get_by_role("button", name="Retry guard state").click()
        expect(page.get_by_text("GLOBAL KILL SWITCH")).to_be_visible()
        expect(page.get_by_text("No audit entries recorded yet.")).to_be_visible()
        expected_503 = (
            "Failed to load resource: the server responded with a status of 503 "
            "(Service Unavailable)"
        )
        unexpected_console = [msg for msg in console_errors if msg != expected_503]
        assert unexpected_console == []
        assert page_errors == []
        assert external_requests == []
    finally:
        page.context.close()


def test_guard_controls_and_six_presets_persist_across_reload(
    guard_browser: Browser, local_guard_server: GuardServer
) -> None:
    page, console_errors, page_errors, external_requests = _open_page(
        guard_browser, local_guard_server.url
    )
    try:
        page.get_by_role("tab", name="Kill-Switch & MCP Gate").click()
        expect(page.get_by_text("GLOBAL KILL SWITCH")).to_be_visible()

        presets_group = page.get_by_role("group", name="Scenario presets")
        preset_buttons = presets_group.locator("button")
        expect(preset_buttons).to_have_count(6)

        # Execute all 6 presets against the real engine (never executes on chip click)
        expected_outcomes = [
            ("200 OK", "ALLOW (allow)"),
            ("200 OK", "ALLOW (allow)"),
            ("403 FORBIDDEN", "BLOCK_POLICY (block_pii_bulk_export)"),
            ("403 FORBIDDEN", "BLOCK_POLICY (enforce_plc_safety_bounds)"),
            ("403 FORBIDDEN", "BLOCK_POLICY (block_sql_and_prompt_injection)"),
            ("403 FORBIDDEN", "BLOCK_POLICY (block_unauthorized_destructive_ops)"),
        ]
        execute_btn = page.get_by_role("button", name="Execute MCP Tool Call")
        result_card = page.get_by_label("Gate decision result")

        for idx, (status_text, decision_text) in enumerate(expected_outcomes):
            preset_buttons.nth(idx).click()
            execute_btn.click()
            expect(result_card).to_contain_text(status_text)
            expect(result_card).to_contain_text(decision_text)
            expect(result_card).to_contain_text(f"seq #{idx + 1}")

        # Invalid JSON and oversize JSON fail inline without sending network request
        args_box = page.get_by_label("Tool arguments (JSON object)")
        args_box.fill("{not-valid-json")
        execute_btn.click()
        expect(page.locator("#guard-panel-simulator [role='alert']")).to_contain_text(
            "Arguments must be valid JSON."
        )

        oversize = json.dumps({"pad": "x" * 17000})
        args_box.fill(oversize)
        execute_btn.click()
        expect(page.locator("#guard-panel-simulator [role='alert']")).to_contain_text(
            "16 KiB size limit"
        )

        # Duplicate object keys fail inline without sending network request
        args_box.fill('{"setpoint_c": 60, "setpoint_c": 180}')
        execute_btn.click()
        expect(page.locator("#guard-panel-simulator [role='alert']")).to_contain_text(
            "duplicate object keys"
        )

        # Edit JSON to boundary setpoint_c=120 -> 200 OK
        preset_buttons.nth(1).click()
        args_box.fill('{"setpoint_c": 120, "override_interlock": false}')
        execute_btn.click()
        expect(result_card).to_contain_text("200 OK")
        expect(result_card).to_contain_text("seq #7")

        # Group halt on ot-scada-agents -> OT halts 409, support remains 200 OK
        page.get_by_placeholder("Reason for ot-scada-agents").fill("maintenance window")
        ot_switch = page.get_by_role("switch", name="Kill switch for ot-scada-agents")
        ot_switch.click()
        expect(ot_switch).to_have_attribute("aria-checked", "true")
        preset_buttons.nth(1).click()
        execute_btn.click()
        expect(result_card).to_contain_text("409 HALTED")
        expect(result_card).to_contain_text("HALT_KILL_SWITCH (group_kill_switch)")

        preset_buttons.nth(0).click()
        execute_btn.click()
        expect(result_card).to_contain_text("200 OK")

        # Global halt overrides safe preset -> 409 HALTED
        page.get_by_label("Global switch reason").fill("emergency stop")
        global_switch = page.get_by_role("switch", name="Global kill switch")
        global_switch.click()
        expect(global_switch).to_have_attribute("aria-checked", "true")
        preset_buttons.nth(0).click()
        execute_btn.click()
        expect(result_card).to_contain_text("409 HALTED")
        expect(result_card).to_contain_text("HALT_KILL_SWITCH (global_kill_switch)")

        # Clear global & ot-scada halts, then toggle all 4 policies
        global_switch.click()
        expect(global_switch).to_have_attribute("aria-checked", "false")
        page.get_by_role("switch", name="Kill switch for ot-scada-agents").click()
        expect(
            page.get_by_role("switch", name="Kill switch for ot-scada-agents")
        ).to_have_attribute("aria-checked", "false")

        rule_ids = [
            "block_pii_bulk_export",
            "enforce_plc_safety_bounds",
            "block_sql_and_prompt_injection",
            "block_unauthorized_destructive_ops",
        ]
        for rule_id in rule_ids:
            sw = page.get_by_role("switch", name=f"Policy {rule_id}")
            sw.click()
            expect(sw).to_have_attribute("aria-checked", "false")

        # With PII policy disabled, pii_bulk_export is allowed
        preset_buttons.nth(2).click()
        execute_btn.click()
        expect(result_card).to_contain_text("200 OK")

        # Re-enable 3 policies, leave block_pii_bulk_export disabled, re-enable global halt
        for rule_id in rule_ids[1:]:
            sw = page.get_by_role("switch", name=f"Policy {rule_id}")
            sw.click()
            expect(sw).to_have_attribute("aria-checked", "true")
        global_switch.click()
        expect(global_switch).to_have_attribute("aria-checked", "true")

        # Reload page and verify persisted controls and audit count
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector('[data-reviewer-ready="true"]')
        page.get_by_role("tab", name="Kill-Switch & MCP Gate").click()
        expect(page.get_by_role("switch", name="Global kill switch")).to_have_attribute(
            "aria-checked", "true"
        )
        expect(
            page.get_by_role("switch", name="Policy block_pii_bulk_export")
        ).to_have_attribute("aria-checked", "false")
        expect(
            page.get_by_role("switch", name="Policy enforce_plc_safety_bounds")
        ).to_have_attribute("aria-checked", "true")
        expect(page.get_by_text("11 committed audit entries loaded.")).to_be_visible()
        expected_guard_msgs = {
            "Failed to load resource: the server responded with a status of 403 (Forbidden)",
            "Failed to load resource: the server responded with a status of 409 (Conflict)",
        }
        unexpected = [msg for msg in console_errors if msg not in expected_guard_msgs]
        assert unexpected == []
        assert page_errors == []
        assert external_requests == []
    finally:
        page.context.close()


def test_guard_simulator_429_503_and_toggle_error_preserve_state(
    guard_browser: Browser, local_guard_server: GuardServer
) -> None:
    page, console_errors, page_errors, external_requests = _open_page(
        guard_browser, local_guard_server.url
    )
    try:
        page.get_by_role("tab", name="Kill-Switch & MCP Gate").click()
        expect(page.get_by_text("GLOBAL KILL SWITCH")).to_be_visible()

        def mock_failures(route: Route) -> None:
            if route.request.url.endswith("/api/v1/guard/kill-switch"):
                route.fulfill(
                    status=503,
                    content_type="application/json",
                    body=json.dumps(
                        {
                            "error": {
                                "code": "guard_unavailable",
                                "message": "Guard service is unavailable",
                            }
                        }
                    ),
                )
            elif route.request.url.endswith("/api/v1/guard/evaluate"):
                route.fulfill(
                    status=429,
                    content_type="application/json",
                    headers={"Retry-After": "9"},
                    body=json.dumps(
                        {
                            "error": {
                                "code": "rate_limit_exceeded",
                                "message": "Rate limit exceeded",
                            }
                        }
                    ),
                )
            else:
                route.continue_()

        page.route("**/api/v1/guard/**", mock_failures)
        global_switch = page.get_by_role("switch", name="Global kill switch")
        global_switch.click()
        expect(page.locator("#guard-panel-controls [role='alert']")).to_contain_text(
            "Guard service is unavailable"
        )
        expect(global_switch).to_have_attribute("aria-checked", "false")

        page.get_by_role("button", name="Execute MCP Tool Call").click()
        expect(page.locator("#guard-panel-simulator [role='alert']")).to_contain_text(
            "Retry after 9s."
        )

        # Public quota capacity error (503 demo_capacity_reached)
        page.unroute("**/api/v1/guard/**")

        def mock_capacity(route: Route) -> None:
            if route.request.url.endswith("/api/v1/guard/evaluate"):
                route.fulfill(
                    status=503,
                    content_type="application/json",
                    body=json.dumps(
                        {
                            "error": {
                                "code": "demo_capacity_reached",
                                "message": (
                                    "Public demo audit capacity (2000 entries) reached; "
                                    "restart with a fresh ephemeral DB"
                                ),
                            }
                        }
                    ),
                )
            else:
                route.continue_()

        page.route("**/api/v1/guard/**", mock_capacity)
        page.get_by_role("button", name="Execute MCP Tool Call").click()
        expect(page.locator("#guard-panel-simulator [role='alert']")).to_contain_text(
            "Public demo audit capacity (2000 entries) reached"
        )
        expected_status_msgs = {
            "Failed to load resource: the server responded with a status of 503 "
            "(Service Unavailable)",
            "Failed to load resource: the server responded with a status of 429 "
            "(Too Many Requests)",
        }
        unexpected = [msg for msg in console_errors if msg not in expected_status_msgs]
        assert unexpected == []
        assert page_errors == []
        assert external_requests == []
    finally:
        page.context.close()


def test_audit_ledger_verification_corruption_and_trace_jump_with_dirty_guard(
    guard_browser: Browser, public_guard_server: GuardServer, tmp_path: Path
) -> None:
    import sqlite3

    page, console_errors, page_errors, external_requests = _open_page(
        guard_browser, public_guard_server.url
    )
    try:
        # Set incompatible source filter + dirty review draft in Trace Reviewer
        page.get_by_label("Source").select_option("seed")
        expect(page.locator("#workspace-panel-reviewer article[data-trace-id]")).to_contain_text(
            "Seed demo"
        )
        page.get_by_label("Notes").fill("dirty reviewer draft")

        # Switch to Gate and inspect seeded HALTED 409 trace -> triggers Unsaved review dialog
        page.get_by_role("tab", name="Kill-Switch & MCP Gate").click()
        ledger_list = page.get_by_label("Audit ledger entries")
        expect(ledger_list.locator("li")).to_have_count(3)
        expect(ledger_list).to_contain_text("#3")
        expect(ledger_list).to_contain_text("HALTED 409")
        expect(ledger_list).to_contain_text("BLOCKED 403")
        expect(ledger_list).to_contain_text("ALLOW 200")

        # Verify hash chain (valid=true, total=3)
        page.get_by_role("button", name="Verify Hash Chain").click()
        expect(page.get_by_text("Hash chain valid")).to_be_visible()
        expect(page.get_by_text("Total entries: 3")).to_be_visible()

        # Click Inspect trace while reviewer has dirty draft -> Cancel keeps workspace & draft
        ledger_list.locator("li").nth(1).get_by_role("button", name="Inspect trace").click()
        dialog = page.locator("dialog.unsaved-dialog")
        expect(dialog).to_be_visible()
        dialog.get_by_role("button", name="Cancel navigation").click()
        expect(dialog).to_be_hidden()
        expect(page.locator("#workspace-panel-guard")).to_be_visible()

        # Inspect again -> Discard edits jumps to reviewer, clears filter, selects policy_gate
        ledger_list.locator("li").nth(1).get_by_role("button", name="Inspect trace").click()
        expect(dialog).to_be_visible()
        dialog.get_by_role("button", name="Discard edits").click()
        expect(page.locator("#workspace-panel-reviewer")).to_be_visible()
        expect(page.get_by_label("Source")).to_have_value("")
        expect(page.locator("#workspace-panel-reviewer article[data-trace-id]")).to_contain_text(
            "BLOCKED 403"
        )
        expect(
            page.locator('button[data-span-id] .span-name:has-text("policy_gate")').locator("..")
        ).to_have_attribute("aria-pressed", "true")
        expect(page.locator('button[data-span-id]:has-text("execute_tool")')).to_have_count(0)

        # Filter by mcp_policy_gate and inspect the ALLOW trace
        page.get_by_label("Source").select_option("mcp_policy_gate")
        trace_items = page.locator("#panel-traces ul[aria-label='Trace results']")
        expect(trace_items.locator("li")).to_have_count(3)
        trace_items.locator("button:has-text('ALLOW 200')").click()
        expect(page.locator('button[data-span-id]:has-text("policy_gate")')).to_have_count(1)
        expect(page.locator('button[data-span-id]:has-text("execute_tool")')).to_have_count(1)

        # Layout bounds at 1440x960 and 320x640 (zero horizontal/vertical body overflow)
        for width, height in ((1440, 960), (320, 640)):
            page.set_viewport_size({"width": width, "height": height})
            overflow = page.evaluate(
                "() => ({ x: document.documentElement.scrollWidth > window.innerWidth, "
                "y: document.documentElement.scrollHeight > window.innerHeight })"
            )
            assert overflow == {"x": False, "y": False}
            page.screenshot(path=str(tmp_path / f"guard-{width}.png"))

        # Restore desktop viewport and verify third dirty-navigation choice ("Save and continue")
        page.set_viewport_size({"width": 1440, "height": 960})
        page.get_by_role("tab", name="Trace Reviewer").click()
        page.get_by_label("Source").select_option("seed")
        expect(page.locator("#workspace-panel-reviewer article[data-trace-id]")).to_contain_text(
            "Seed demo"
        )
        saved_trace_id = page.locator(
            "#workspace-panel-reviewer article[data-trace-id]"
        ).get_attribute("data-trace-id")
        page.get_by_role("button", name="GOOD", exact=True).click()
        page.get_by_label("Notes").fill("saved via gate jump")

        # Also prove reviewer editor shortcut & editable focus guard remain intact after Gate visit
        page.get_by_role("button", name="Save review").focus()
        page.keyboard.press("e")
        expect(page.locator("#corrected-output")).to_be_focused()
        page.keyboard.press("g")  # letter shortcut ignored inside textarea

        page.get_by_role("tab", name="Kill-Switch & MCP Gate").click()
        ledger_list.locator("li").nth(2).get_by_role("button", name="Inspect trace").click()
        expect(dialog).to_be_visible()
        dialog.get_by_role("button", name="Save and continue").click()
        expect(page.locator("#workspace-panel-reviewer")).to_be_visible()
        expect(page.locator("#workspace-panel-reviewer article[data-trace-id]")).to_contain_text(
            "ALLOW 200"
        )
        with sqlite3.connect(public_guard_server.db_path) as conn:
            row = conn.execute(
                "SELECT notes FROM reviews WHERE trace_id = ?", (saved_trace_id,)
            ).fetchone()
            assert row is not None and row[0] == "saved via gate jump"

        assert console_errors == []

        # Corrupt DB directly and verify UI surfaces broken_at_seq = 1
        page.set_viewport_size({"width": 1440, "height": 960})
        page.get_by_role("tab", name="Kill-Switch & MCP Gate").click()
        with sqlite3.connect(public_guard_server.db_path) as conn:
            conn.execute("UPDATE guard_audit_log SET agent_id = 'tampered' WHERE seq = 1")
            conn.commit()
        page.get_by_role("button", name="Verify Hash Chain").click()
        expect(page.get_by_text("Hash chain verification failed")).to_be_visible()
        expect(page.get_by_text("Broken at seq #1")).to_be_visible()

        expected_503 = (
            "Failed to load resource: the server responded with a status of 503 "
            "(Service Unavailable)"
        )
        assert [msg for msg in console_errors if msg != expected_503] == []
        assert page_errors == []
        assert external_requests == []
    finally:
        page.context.close()
