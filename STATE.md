# TraceGuard state

## Progress
- 2026-12-06: Phase 5 complete; P5-A through P5-F PASS on the named reference machine.
- GO for next prompt 6.1 in a fresh Phase 6 chat; no Phase 6 implementation performed.
- User authorized committing and pushing the Phase 0-5 implementation to origin/main; no new dependencies or model downloads.

## Completed files and repairs
- UI: ui/{index.html,vite.config.ts}; ui/src/{main.tsx,types.ts,api.ts,App.tsx,styles.css,components/TraceList.tsx,components/SpanWaterfall.tsx,components/ReviewPane.tsx}.
- Browser fixtures, real-server journeys, fault injection, SDK-boundary provider cases and benchmark: tests/test_e2e.py.
- Exact calendar/microsecond guards, same-origin interception, complete cohort labels, truthful health/errors and dead CSS removal verified.
- Startup: canonical HealthResponse/TracePage/TraceDetail snapshot in escaped inert JSON; private no-store HTML; guards and 5 real-API fallback cases.
- Performance: synchronous initial React commit, preloaded React vendor chunk, eager compilation of the entry only, high-priority entry/preload, deterministic startup number formatting.
- Local system font stack and pane containment reduce layout work; no empty-cohort calibration state update or provider requests on startup.
- server.py prerequisite: bounded <=512 KiB hashed-asset response in the existing worker; immutable cache, MIME/ETag/Last-Modified/HEAD/range and rebuild races verified.
- Earlier prerequisite: storage.py ReviewValidationError + server.py private 422 mapping; test_storage.py/test_server_cli.py prove atomic preservation after scrubbed-rule collisions.
- C3/C7 API fields/routes unchanged; CSP remains self-only; no inline executable bundle, isolation headers, compression or HTTP-preload experiments retained.

## Verification
- Environment removed TRACEGUARD_TARGET/GEMINI_API_KEY/GROQ_API_KEY/GOOGLE_API_KEY; UV_CACHE_DIR=/tmp/traceguard-uv-cache.
- uv run --no-sync ruff check src tests -> exit 0.
- pnpm --dir ui typecheck; pnpm --dir ui build -> exit 0; browser tests serve that production build.
- uv run --no-sync pytest -v tests/test_e2e.py tests/test_server_cli.py --basetemp=/tmp/traceguard-p55-verified-targeted -> 628 passed; later rebuild-race check -> 1 passed.
- uv run --no-sync pytest -v tests/ --basetemp=/tmp/traceguard-p55-closed -> 1487 passed in 55.81s; zero failures/skips.
- Counts: 67 browser/client, 562 server/CLI, 246 eval, 279 scrubber, 149 storage, 102 adapter, 79 collector, 3 generated.
- One existing multiprocessing fork/thread DeprecationWarning; no warnings suppressed. Log: /tmp/traceguard-p55-closed.log.
- git diff --check; git status --short; scoped untracked-file whitespace passed; prior untracked implementation preserved.
- uv.lock SHA-256 unchanged: e50e6fedcdfc9dc036a2e87e8c4f374923f468cad243cc89047f6543c61881b8.

## Browser and interaction evidence
- Temp seeded file-backed SQLite, built dist, ephemeral loopback uvicorn, condition readiness, guaranteed teardown and exact-origin interception.
- 66 routed contexts: 483 app requests; zero external requests or uncaught page errors. Intentional fault cases recorded separately.
- 15-seed navigation -> durable review -> revisit -> golden download: 9 requests, zero console/HTTP/network errors or provider calls.
- Desktop 1440x1000 and phones 320x640/375x812: independent scrolling, no body overflow, 240-level hierarchy, 18000-character payloads and reduced motion.
- Desktop/mobile/focus screenshots inspected under /tmp/traceguard-p55-closed/; native readiness additionally verifies the E shortcut on all 61 benchmark navigations.
- J/K navigate across page boundaries; G/B label; E focuses correction; uppercase supported. Letters ignore editable ancestors, modifiers and IME.
- Cmd/Ctrl+Enter saves inside all 5 editable focus types except composition; 50 letter-key assertions, single-save lock, listener cleanup and Save/Discard/Cancel proven.
- Edits during save survive; unchanged fields consume server-normalized values; SQLite durability, private 422 failures, real download bytes and exported pytest pass.
- Explicit judge only; unavailable/success/failure and actual stored cohort selection/N/A/sample warnings tested with SDK-boundary provider mocks.

## Performance: final C0 gate, milliseconds (p50/p95)
- Apple M2, 8 cores, 16 GiB; macOS 26.6.2 arm64; Chromium 159.0.8154.6 / Playwright 1.65.3 headless, 1440x1000, default flags, no throttling.
- Python 3.12.13 / SQLite 3.53.1; Node 24.19.0 / pnpm 11.24.0; final load average recorded in raw JSON.
- Ready conditions unchanged: 15 list rows, selected detail/review/health loaded, usable editor, keyboard listener committed and actual first contentful presentation.
- Precision correction: native CDP firstContentfulPaint minus native NavigationStart; max with reviewer commit; no guessed/subtracted offset. Both browser marks retained.
- All 60 native presentations follow reviewer commit and match browser FCP within its 4 ms rounding interval; DOM/keyboard readiness independently asserted.
- Cold: 30 fresh empty HTTP-cache contexts; shared browser/server/OS file cache. Native ready/FCP 46.34/48.15 -> PASS <50 ms.
- Warm: 30 fresh-document navigations in one primed context, one unmeasured prime. Native ready/FCP 19.95/23.42 -> PASS <50 ms.
- Coarsened browser ready/FCP retained for comparison: cold 48/52; warm 22/24. This is the same presentation event, not an earlier asset/DOM-only substitute.
- HTML responseEnd cold 3.50/5.60, warm 3.70/6.20; TTFB cold 1.70/1.90, warm 1.70/2.00; download both 0.20/0.30.
- Max JS asset duration cold 6.40/7.70, warm 0/0; CSS cold 6.10/7.50, warm 0/0. Cold cache hits 0/90; warm 90/90.
- CDP Fetch denies every other origin with cache enabled: 154 network requests; zero external/console/page/HTTP errors. p95: nearest rank, sample 29/30.
- Raw 60 samples, both clocks, resources/cache/runtime metadata: /tmp/traceguard-p55-closed/test_phase5_navigation_benchma0/performance.json.

## Caveats and next step
- Measurements are reference-specific; cold p95 margin is 1.85 ms. Windows/Linux/other browsers and hardware remain unrun; no universal timing/branch-coverage claim.
- No live credentialed generation, provider account/free-tier/availability validation or model substitution; defaults remain disabled per C0.
- Next: Prompt 6.1, independently audit P5-A through P5-F using the documented native presentation clock and retained coarsened comparison values.
