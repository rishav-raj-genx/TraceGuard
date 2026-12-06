# TraceGuard state

## Delivery status
- 2026-12-07 recovery in progress: hosted CI exposed Python 3.14 symlink-loop fallback, Windows socketpair guards and POSIX-only test assumptions; delivery remains NO-GO.
- Latest timing run passes, but the unchanged bundle previously failed; no performance exception was accepted and no reliable fix was retained.
- User authorized committing and pushing this audit. No deployment, new dependency, schema change or model substitution; hosted CI results are not yet verified.

## Recovery plan
- [x] Reject symlink loops on Python 3.12/3.14 while preserving safe missing-route SPA fallback.
- [x] Make offline socket guards Windows-compatible; correct native path assertions and verify exports without permitting external traffic.
- [ ] Run local gates and all four hosted jobs; diagnose performance separately and leave a clean, evidence-backed handoff.

## Completed scope
- Tests: tests/{test_e2e.py,test_server_cli.py,test_evals.py,test_scrubber.py}; complete persisted pipeline, security, resource cleanup, portable install and CI validation.
- Docs/config: README.md, .env.example comments, .gitignore private demo output, .github/workflows/traceguard-evals.yml, STATE.md.
- Runtime repair: server.py strictly resolves existing paths to reject symlink loops on Python 3.14; missing safe SPA routes still work. UI/dependency locks unchanged; unsuccessful prior startup experiments reverted.
- Locked SQLite schema 1, C3 snake_case models, C7 routes/error envelopes and C8 commands/keyboard semantics remain unchanged.

## Verified commands and counts
- Test processes removed TRACEGUARD_TARGET/GEMINI_API_KEY/GROQ_API_KEY/GOOGLE_API_KEY; UV_CACHE_DIR=/tmp/traceguard-uv-cache.
- uv sync --frozen --extra dev; pnpm --dir ui install --frozen-lockfile -> exit 0.
- uv run --no-sync ruff check src tests; pnpm --dir ui typecheck; pnpm --dir ui build -> exit 0.
- uv run --no-sync pytest -v tests/ --basetemp=/tmp/traceguard-recovery-py312 -> 1499 passed, 0 failed, 0 skipped in 61.98s; exit 0.
- Counts: generated 3; adapters 102; collector 79; browser/client 71; evals 247; scrubber 281; server/CLI 567; storage 149.
- One existing multiprocessing fork/thread DeprecationWarning, unsuppressed. Full log: /tmp/traceguard-recovery-py312.log.
- PyYAML safe_load and workflow structural/action/matrix/env/command-order checks passed; git diff --check passed.
- Recovery macOS Python 3.14.8: full suite 1499 passed, 0 failed/skipped, 1 existing fork warning in 68.25s; /tmp/traceguard-recovery-py314.log. Focused regressions: 22 passed.

## Integration, security and interaction proof
- One file-backed WAL DB: 20 nested sync/async SDK roots + all three adapters parsed/ingested twice + direct API -> 24 traces, 56 spans, 24 reviews, 20 transport-mocked judgments.
- Server restart preserves complete saved reviews/judgments, calibration and byte-identical exports; all tracked SQLite connections close; owned server threads/sockets terminate.
- Fixed cohort expected/actual TP=8/FN=2/TN=9/FP=1, N=20; recall .8, specificity .9, precision 8/9, accuracy .85, F1 16/19, kappa .7; excluded=4, small-sample warning.
- Export subprocesses: fixture 10 pass; sync/async passing targets 10 pass each; sync/async failing targets 10 fail each as required, with network/import guards and no fallback.
- Synthetic canaries absent from DB/WAL/responses/judge wire/export/logs; production CSP keeps XSS in names/output/corrections/rules inert.
- Real HTTP proves Host/Origin/simple/CORS rejection, fixed/chunked 2 MiB limits, traversal/symlink/API collisions, unavailable DB/provider and missing UI behavior.
- Eight concurrent SDK roots and HTTP reviews share at most four connections; disconnected partial/no-body ingest writes nothing; prior cancellation/provider-deadline tests remain green.
- Original 66 browser contexts: 483 app requests, zero external requests/page exceptions; 13 console resource errors belong to deliberate fault cases. Clean offline journey and benchmark have zero console/HTTP/page errors.
- New pipeline: 20 browser requests across two contexts, no external/console/page/HTTP errors; one expected aborted obsolete calibration request retained explicitly.
- Desktop 1440x1000 and phones 320x640/375x812 screenshots inspected; independent scrolling, focus/IME/editable guards, shortcuts, durable save, rules, unsaved-work guard and truthful cohort/errors/downloads pass.
- Proof: /tmp/traceguard-p65-final/test_phase6_complete_pipeline_0/phase6-proof.json; security-proof.json is in test_phase6_real_http_security0/.

## CI, README and platform evidence
- Four standard hosted jobs configured: Linux Python 3.11/3.14, macOS/Windows 3.14; Node/pnpm from UI metadata, five verified full action SHAs (Node 24), read-only permissions and 20-minute timeout/concurrency.
- CI orders uv venv -> editable dev install -> frozen sync -> frozen UI install/build -> OS-specific Chromium install -> Ruff/full pytest; no secrets or enabled user target/provider.
- Source-install regression passes on macOS 3.12/3.14 with spaces/Unicode/alternate cwd; it reuses checked dependencies locally and performs an offline editable build.
- README walkthrough: real CLI seed/doctor/UI -> browser save/reload -> export -> 3 fixture pytest passes -> 3 JSONL rows; exact Bash/zsh environment blocks and sync/async SDK example (2 traces, 10 tokens each) executed.
- CLI UI SIGINT exits 1 with safe Interrupted diagnostic; owned process is reaped. Walkthrough: /tmp/traceguard-p65-walkthrough-complete/proof.json.
- Local audit did not execute Linux/Windows, the full Python 3.14 browser suite or PowerShell; hosted matrix results remain unverified. No three-OS or live credentialed provider/account free-tier claim.

## Performance and remaining action
- Reference: Apple M2 8 cores/16 GiB, macOS 26.6.2 arm64, Python 3.12.13/SQLite 3.53.1, Node 24.19.0/pnpm 11.24.0, Chromium 159.0.8154.6/Playwright 1.65.3, headless 1440x1000, default flags/no throttling.
- 30 fresh empty HTTP-cache contexts plus 30 fresh-document warm navigations after one prime; shared browser/server/OS file cache. Nearest-rank p95 is sample 29/30.
- Final native presented-ready/FCP p50/p95 ms: cold 46.73/48.42; warm 21.28/24.44. Coarsened browser ready/FCP: cold 48/52; warm 24/28. Same readiness event, no timing offset/substitution.
- HTML responseEnd cold 3.30/4.50, warm 4.25/6.30; max JS cold 6.70/8.30, warm 0/0; CSS cold 6.25/7.40, warm 0/0. Cache hits cold 0/90, warm 90/90; zero external/console/page/HTTP benchmark errors.
- Native CDP FCP minus NavigationStart follows reviewer/list/detail/review/health/keyboard commit; actual E shortcut verified on all benchmark navigations. Load averages and all 60 raw samples retained in /tmp/traceguard-p65-final/test_phase5_navigation_benchma0/performance.json.
- Prior unchanged-bundle cold p95 52.16/53.83 ms failed C0; evidence remains in /tmp/traceguard-p62-{verified,final}/. The latest passing run does not resolve this variance or count as user acceptance.
- Provider defaults stay disabled: gemini-2.5-flash auto-routing/deprecation and llama-3.3-70b-versatile free/developer retirement rechecked in official docs 2026-12-07; README links sources. No generation calls or automatic replacement.
- Next action: fix the unresolved cold reviewer-ready performance or obtain explicit acceptance of the measured limitation; then reassess local delivery. External OS/browser/provider verification remains separately pending.
