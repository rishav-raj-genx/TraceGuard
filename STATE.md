# TraceGuard state

## Delivery status
- 2026-12-07: P6-A through P6-F PASS; GO for verified private local delivery. No performance exception, threshold change, omitted controls, new dependency or live provider calls.
- Three post-fix 30-cold/30-warm reference runs pass <50 ms p95 in both groups; actual Linux/macOS/Windows jobs pass for code revision 0e78f4c. Core implementation complete.
- User requested completion, a professional plain-language README with flowcharts, and free private deployment on their computer; prior commit/push authorization persists. No public deployment.

## Completed scope and contracts
- Current changes: src/traceguard/server.py; ui/src/styles.css; tests/{test_e2e.py,test_server_cli.py}; README.md, prompts.md instrumentation clarification, STATE.md.
- Server resolves each asset once and reuses stat metadata; existing strict symlink/root isolation remains. New regression covers safe internal symlink GET/HEAD/range; all hostile/static/rebuild-race cases pass.
- Tailwind excludes unused filter/transform matches from code/text: 21 -> 3 registered properties, CSS 17233 -> 15545 bytes; no used classes, inline transforms, controls, fonts or layout removed.
- Timing uses native exact-origin subresource blocking plus a Document-only Fetch gate. Negative host/scheme/port fetch/navigation probes pass; app navigation/API remain usable. Main-frame blocking is not assumed from the native subresource policy.
- C0 readiness/clock/15 seeds/30 cold+30 warm/cache rules/<50 target unchanged. prompts.md explicitly documents measurement overhead correction; ordinary functional/fault tests retain interception.
- Earlier Phase 6 files remain .github/workflows/traceguard-evals.yml, .env.example comments, .gitignore private output and tests/{test_evals.py,test_scrubber.py,test_storage.py}; no new modules/services/dependencies.
- Locked SQLite schema 1, C3 snake_case models, C7 routes/errors, C8 commands/keyboard behavior and provider model defaults unchanged.

## Verified local commands and counts
- Test commands removed TRACEGUARD_TARGET/GEMINI_API_KEY/GROQ_API_KEY/GOOGLE_API_KEY; UV_CACHE_DIR=/tmp/traceguard-uv-cache.
- uv sync --frozen --extra dev; pnpm --dir ui install --frozen-lockfile -> exit 0.
- pnpm --dir ui typecheck; pnpm --dir ui build; uv run --no-sync ruff check src tests; git diff --check -> exit 0.
- uv run --no-sync pytest -v tests/ --basetemp=/tmp/traceguard-completion-full -> 1502 passed, 0 failed/skipped in 61.44s; one existing fork/thread DeprecationWarning, unsuppressed.
- Counts: generated 3; adapters 102; collector 79; E2E/client 72; evals 247; scrubber 281; server/CLI 569; storage 149.
- Static/workflow focused regressions: 47 passed; README private setup + safe symlink + workflow focused check: 3 passed. New README test executes Bash/zsh locally and available PowerShell variants on Windows CI without exposing synthetic key values.
- uv run --no-sync python -c "import pathlib,yaml; yaml.safe_load(pathlib.Path('.github/workflows/traceguard-evals.yml').read_text())" -> exit 0; matrix/env/action/command-order contract test passes.

## Complete pipeline, privacy and browser proof
- Real WAL DB: nested sync/async SDK + all three adapters ingested twice + API -> 24 traces, 56 spans, 24 reviews, 20 transport-mocked judgments. Restart retains saved rows, calibration and byte-identical exports.
- Golden TP=8/FN=2/TN=9/FP=1, N=20; recall .8, specificity .9, precision 8/9, accuracy .85, F1 16/19, kappa .7; excluded 4 and small-sample warning.
- Export subprocesses: fixture 10 pass; passing sync/async trusted hooks 10 pass each; failing sync/async hooks 10 fail each as required. Original BAD evidence fails the guardrails; no fixture fallback.
- Canary bytes absent from DB/WAL/responses/judge transports/exports/logs. Production CSP keeps XSS inert; real HTTP covers Host/Origin/CORS, 2 MiB fixed/chunked limits, paths/symlinks/API collisions, unavailable DB/provider/UI, concurrency and cancellation.
- All tracked SQLite handles close; owned server threads/sockets/processes terminate. Durable review, downloads, unsaved-work protection, exact editable/IME shortcuts and desktop/phone panes pass.
- Pipeline browser: 20 app requests across restart, zero external/console/page/HTTP errors; one expected obsolete calibration abort. Deliberate fault tests check their expected errors separately.
- Current pipeline/security reports and full log: /tmp/traceguard-completion-full/test_phase6_complete_pipeline_0/phase6-proof.json; test_phase6_real_http_security0/security-proof.json; /tmp/traceguard-completion-full.log.

## README and private manual deployment
- README covers nontechnical glossary, five accessible Mermaid flowcharts, complete numbered pipeline, locked uv/pnpm setup, both shell conventions, all seven commands, SDK/adapters, both test modes, L1-L3 metrics, privacy, backup/update/troubleshooting and developer API.
- Actual isolated walkthrough: seed -> doctor -> owned CLI UI -> browser save/reload -> export -> 3 passing fixture tests -> 3 JSONL rows; SDK example -> 2 traces/10 tokens each. No normal DB/export overwritten; CLI process ownership checked and reaped.
- Walkthrough artifact: /tmp/traceguard-completion-walkthrough-final/proof.json; browser zero external/console/page/HTTP errors, owned CLI listener closed and process reaped. Bash/zsh blocks preserve .env and disable providers/hooks. PowerShell recipe verified by the actual Windows CI test, including existing .env preservation and disabled providers/hooks.
- Five diagrams parsed/rendered with isolated Mermaid 11.12.0 tooling; no project dependency added. Render evidence /tmp/traceguard-completion-diagrams/proof.json. Installer URLs/scripts inspected, not executed on a fresh machine.

## Performance evidence
- Reference: Apple M2 8 cores/16 GiB, macOS 26.6.2 arm64, Python 3.12.13/SQLite 3.53.1, Node 24.19.0/pnpm 11.24.0, Chromium 159.0.8154.6/Playwright 1.65.3; headless 1440x1000, no throttling.
- 30 fresh empty-HTTP-cache contexts + 30 warm navigations after one prime; shared browser/server/OS file cache; nearest-rank p95 sample 29/30. Native FCP follows committed list/detail/review/health/keyboard controls; no timing offset.
- Identical-bundle/policy pre-fix baseline: cold p50/p95 46.49/53.87 ms, warm 18.90/22.60. Post-fix p95 cold/warm: 46.83/22.45, full-suite 45.64/22.01, separate confirmation 44.53/31.56 ms; all six gates PASS.
- Full-suite p50/p95 cold 41.53/45.64, warm 18.04/22.01; HTML responseEnd 3.25/3.50 and 3.20/3.40; JS 5.45/6.40 and 0/0; CSS 5.20/5.70 and 0/0. Cold cache hits 0/90, warm 90/90; 244 observed requests, 61 document pauses, zero external/console/page/HTTP errors.
- Raw data: /tmp/traceguard-completion-{static-fast,full,confirm}/test_phase5_navigation_benchma0/performance.json. Explicit JSON assertions verified each target_met and empty browser-error lists.
- Earlier pauses-on-every-request failures retained in /tmp/traceguard-p62-{verified,final}/ and completion-baseline; corrected-policy pre-fix miss retained in completion-css. Precompression, font and render-blocking experiments missed and were reverted; no blind retry or accepted waiver.
- Results describe this machine/workload, not universal latency. CI evaluates functionality/security across other hosts; the <50 ms acceptance belongs to this named reference machine.

## Hosted verification and limits
- Verified source 0e78f4cc67811ca07db8460968088d34c9f7d430: all four hosted jobs passed, https://github.com/rishav-raj-genx/TraceGuard/actions/runs/47836524051. Logs: /tmp/traceguard-completion-ci-{linux311,linux314,macos,windows}.log.
- Linux Python 3.11: 1502 passed in 86.40s; Linux 3.14: 1502 passed in 118.30s; macOS 3.14: 1502 passed/one fork warning in 166.47s; Windows 3.14: 1497 passed/5 skipped in 130.55s. Zero failures.
- Windows skips: 3 foreign-drive cases for POSIX, POSIX permission and fork; native paths, all browser tests, source install and actual PowerShell setup test passed. No three-OS claim from configuration alone.
- Workflow unchanged: Linux Python 3.11/3.14, macOS/Windows 3.14; read-only contents, bounded timeout/concurrency, verified action SHAs, editable dev install plus frozen sync, frozen UI build, supported Chromium provisioning, Ruff/full pytest; no keys/paid runners.
- Optional live providers unverified: disabled gemini-2.5-flash is deprecated/auto-routed and llama-3.3-70b-versatile retired for free/developer usage; official sources rechecked 2026-12-07. No free-tier/account guarantee, automatic model replacement/download, public hosting or wheel-contained UI claim.
- Next action: implementation complete. Hand off the README free private deployment steps. Remaining limits: optional live providers, machine-specific latency and unexecuted fresh-machine installers. No Phase 7.
