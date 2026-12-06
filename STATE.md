# TraceGuard state

## Delivery status and plan
- 2026-12-07: functional/security/portable CI recovery verified; delivery remains NO-GO on the strict C0 performance gate. No accepted exception; user explicitly kept the gate strict today.
- [x] Reject symlink loops on Python 3.14 without breaking safe missing-route SPA navigation.
- [x] Repair Windows asyncio socketpair guards, tool discovery, module paths, CRLF fixtures and native path assertions without permitting external traffic.
- [x] Verify exact SQLite busy-timeout configuration, real lock failure, failed-handle closure and recovery; distinguish hosted scheduling from the configured timeout.
- [x] Pass local gates and actual four-job hosted CI; update README and retain failed evidence. User authorized repair commits/pushes; no deployment.
- [ ] Demonstrate a cold-start performance fix, then rerun the unchanged 30-cold/30-warm protocol and full gates. No implementation-complete claim or next phase.

## Completed scope and locked interfaces
- Phase 6: tests/{test_e2e.py,test_server_cli.py,test_evals.py}; workflow .github/workflows/traceguard-evals.yml; README.md, .env.example comments, .gitignore private output, STATE.md.
- Prerequisite repair scope: src/traceguard/server.py strict static-path resolution; tests/test_scrubber.py native/POSIX/Windows path cases; tests/test_storage.py exact busy-timeout/cleanup assertions. No other runtime repair.
- Recovery offline guards allow only socketpair's synchronous internal loopback construction; direct loopback/external connects and DNS still fail. Generated-test subprocess guards enforce the same restriction.
- SQLite schema 1, C3 snake_case models, C7 routes/error envelopes and C8 commands/keyboard semantics unchanged. No new dependencies, model substitutions or retained UI experiments.

## Exact verification commands and counts
- Test processes removed TRACEGUARD_TARGET/GEMINI_API_KEY/GROQ_API_KEY/GOOGLE_API_KEY; UV_CACHE_DIR=/tmp/traceguard-uv-cache.
- uv sync --frozen --extra dev; pnpm --dir ui install --frozen-lockfile -> exit 0.
- uv run --no-sync ruff check src tests; pnpm --dir ui typecheck; pnpm --dir ui build; git diff --check -> exit 0.
- uv run --no-sync pytest -v tests/ --basetemp=/tmp/traceguard-recovery-busy-full -> 1499 passed, 0 failed/skipped in 61.06s; one existing fork/thread DeprecationWarning, unsuppressed.
- Counts: generated 3; adapters 102; collector 79; browser/client 71; evals 247; scrubber 281; server/CLI 567; storage 149.
- Prior full macOS Python 3.14.8 recovery run: 1499 passed, 0 failed/skipped, one fork warning; final Python 3.14 changes also verified in hosted CI below.
- uv run --no-sync python -c "import pathlib,yaml; yaml.safe_load(pathlib.Path('.github/workflows/traceguard-evals.yml').read_text())" -> exit 0; workflow structural/matrix/env/action/command-order assertions pass in full suite.

## Actual hosted execution
- Verified code commit 7cda85928a5bc472b72b175e6f2498758ac3cdd9; all four jobs succeeded: https://github.com/rishav-raj-genx/TraceGuard/actions/runs/47701260747.
- Linux Python 3.11.18: 1499 passed in 105.55s; Linux 3.14.10: 1499 passed in 84.78s; both 0 failed/skipped.
- macOS arm64 Python 3.14.10: 1499 passed, 0 failed/skipped, one fork warning in 97.60s. Windows Python 3.14.10: 1494 passed, 5 skipped, 0 failed in 150.21s.
- Windows skips are three foreign-drive rejection cases for POSIX, one POSIX permission case and one unavailable fork case. Native Windows paths and all production browser tests ran.
- CI uses verified full action SHAs, read-only contents, bounded concurrency/20-minute jobs; uv venv -> editable dev install -> frozen sync -> frozen UI build -> supported OS Chromium install -> Ruff/full tests. No keys, enabled user target or paid runners.
- Earlier failed runs retained: 47694087345 (symlink/Windows guards), 47699636797 (pnpm shim/CRLF), 47700588851 (macOS wall-time assertion 8.14s); diagnosed repairs, no blind retry.

## Functional, security and UX evidence
- Real file-backed WAL pipeline: nested sync/async SDK capture + three adapters parsed/ingested twice + API -> 24 traces, 56 spans, 24 reviews, 20 transport-mocked judgments; restart preserves reviews, calibration and byte-identical exports.
- Golden expected/actual TP=8/FN=2/TN=9/FP=1, N=20; recall .8, specificity .9, precision 8/9, accuracy .85, F1 16/19, kappa .7; excluded 4, small-sample warning.
- Export subprocesses: fixture 10 pass; passing sync/async targets 10 pass each; failing sync/async targets 10 fail each as required. Original BAD outputs fail saved guardrails; no fixture fallback or provider calls.
- Synthetic canaries absent from DB/WAL/responses/judge wire/exports/logs; production CSP keeps injected names/output/rules inert. Real HTTP covers Host/Origin/CORS, 2 MiB fixed/chunked limits, traversal/symlink/API collisions, unavailable DB/provider/missing UI and canceled ingestion.
- Concurrent roots/reviews share at most four SQLite connections; all tracked handles close and owned server threads/sockets/subprocesses terminate. Desktop/phone panes, scrolling, keyboard/IME/editable guards, durable save and truthful export/calibration errors pass.
- Offline pipeline: 20 app requests across restart, zero external/console/page/HTTP errors; one explicitly expected aborted obsolete calibration request. Deliberate fault tests assert their own expected errors.
- Current proofs: /tmp/traceguard-recovery-busy-full/test_phase6_complete_pipeline_0/phase6-proof.json and test_phase6_real_http_security0/security-proof.json; full log /tmp/traceguard-recovery-busy-full.log.
- README walkthrough uses isolated DB/output: real seed/doctor/UI review-save-reload/export -> 3 fixture pytest passes and 3 JSONL rows; sync/async SDK 2 traces, 10 tokens each. Bash/zsh blocks executed; PowerShell README block not independently executed.
- Spaces/Unicode/alternate-cwd editable source install and console entry pass locally and in all hosted jobs; the regression reuses checked dependencies locally. UI SIGINT returns safe Interrupted/exit 1 and is reaped.

## Performance evidence and remaining work
- Reference: Apple M2 8 cores/16 GiB, macOS 26.6.2 arm64, Python 3.12.13/SQLite 3.53.1, Node 24.19.0/pnpm 11.24.0, Chromium 159.0.8154.6/Playwright 1.65.3; headless 1440x1000, no throttling.
- Unchanged protocol: 30 fresh empty-HTTP-cache contexts and 30 warm fresh-document navigations after one prime; same browser/server/OS file cache; exact-origin CDP Fetch interception/cache enabled; nearest-rank p95 sample 29/30.
- Latest native presented-ready/FCP p50/p95 ms: cold 41.92/43.04; warm 18.09/21.60. Coarsened ready/FCP: cold 44/44, warm 20/24; actual keyboard action verified on every navigation.
- HTML responseEnd p50/p95 cold 3.05/3.20, warm 3.10/3.40; max JS cold 5.85/6.50 and CSS 5.60/6.90, both warm 0/0; cache hits cold 0/90, warm 90/90; zero external/console/page/HTTP errors.
- Raw 60 samples/runtime/load evidence: /tmp/traceguard-recovery-busy-full/test_phase5_navigation_benchma0/performance.json. These machine/load-specific results are not universal guarantees or proof of a performance repair.
- Earlier unchanged-bundle cold p95 52.16/53.83 ms failures remain in /tmp/traceguard-p62-{verified,final}/. Recovery single-bundle cold p95 57.54 and asynchronous mount 61.11 also missed; both reverted. Removing the compile hint increased profiled evaluation; containment showed no material benefit and was reverted.
- Profile observed about 12ms module evaluation and 7ms style/layout; further work must reduce measured cold-start cost without hiding controls, changing readiness/cache semantics or relaxing <50ms. Keep all misses alongside any candidate's controlled comparison and rerun full gates.
- Optional provider capability remains unverified live: disabled defaults gemini-2.5-flash has auto-routing/deprecation caveats and llama-3.3-70b-versatile free/developer retirement; README links official sources. No credentialed inference/free-tier claims, public hosting or packaged-wheel UI claim.
- Next action: continue the strict cold-start performance repair. P6-A through P6-E supported; P6-F remains FAIL, local delivery NO-GO. No Phase 7.
