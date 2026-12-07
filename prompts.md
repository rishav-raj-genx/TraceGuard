# TraceGuard execution playbook

## How to Run This Playbook

This file specifies the build. Creating it does not authorize starting Phase 0. The initial `STATE.md` records no completed implementation.

1. Use **one phase per fresh agent chat**. Paste that phase's `.1` prompt first, then its `.2`, `.3`, `.4`, and `.5` prompts individually into the same chat after each preceding prompt passes. There are seven phases and 35 prompts.
2. Each prompt is self-contained through explicit references to this file's locked contracts. Read `STATE.md`, the cited contract sections, and only the named file scopes. Do not recursively index the repository or assume another chat's context.
3. Kickoffs independently verify the preceding phase's entire exit checklist. Repair failed prerequisites and rerun their checks before starting new work. A failed prerequisite means **NO-GO**; a status note alone is not evidence.
4. Each implementation prompt finishes its named slice, runs its checks, reports actual exit codes/test counts, and stops. Do not automatically execute the next prompt, commit, push, publish, or transmit repository data.
5. Each final audit fixes discovered gaps within that phase and its prerequisite contracts, reruns affected checks and full gates, and replaces `STATE.md` with a handoff of **fewer than 60 lines**. Preserve blockers and measured limitations; never invent a PASS, test count, live-provider result, or platform result.
6. Use `uv` for Python environments/dependencies and `pnpm` for JavaScript. Run Python tools as `uv run --no-sync ...` after installation; use `pnpm --dir ui ...` from the repository root. No standard pip, npm, yarn, or npx commands. The requested editable CI installation is expressed as `uv pip install -e ".[dev]"` to honor the workspace's uv-only policy.
7. During implementation, preserve pre-existing work and restrict edits to each prompt's allowlist. A prerequisite repair may touch the defective prerequisite file and its tests; report that exception. Do not add dependencies beyond C1 or change locked contracts silently. Record a necessary contract amendment in this file and `STATE.md`, and fix every affected caller before proceeding.

## Locked Contracts Cheat Sheet

### C0 — Architecture, scope, and acceptance truth

Single Python package, single local FastAPI process, one SQLite WAL file, bundled React SPA. Python 3.11+, Pydantic v2, strict TypeScript, Tailwind CSS v4. No Docker, Postgres, Redis, microservices, authentication/RBAC, LangChain, LlamaIndex, hosted database, telemetry service, external CDN, remote font, paid service dependency, or automatic model download.

Three evaluation levels: **L1** deterministic output rules and exported pytest regressions; **L2** a structured LLM judge; **L3** calibration of that judge against human labels. Calibration measures agreement and detection performance; it does not train a model or turn an LLM into ground truth.

All capture, storage, review, seed, fixture regressions, and stored-result calibration work without API keys or Internet. Remote judging is optional, explicitly enabled, and sends only scrubbed, bounded data. Default provider access is disabled. Configuring keys alone does not enable egress. Local Ollama judging requires an already installed model and an explicit call. Free-tier eligibility cannot be inferred from an API key; never claim that the application can enforce an account's billing tier.

**Provider availability caveat, checked 2026-12-06:** preserve the requested example defaults `gemini-2.5-flash` and `llama-3.3-70b-versatile`, but do not advertise them as confirmed working free-tier endpoints. Google's documentation describes retirement/automatic routing of the former, and Groq's documentation lists retirement of the latter for free/developer usage. Preflight must recheck these facts and record the result; unavailable or unverified models remain disabled, with explicit environment overrides for a user-selected currently free model. Never silently upgrade models or enable billing. Sources: [Google deprecations](https://ai.google.dev/gemini-api/docs/deprecations), [Google pricing](https://ai.google.dev/gemini-api/docs/pricing), [Groq deprecations](https://console.groq.com/docs/deprecations).

The UI's **under 50 ms** load target measures navigation start to reviewer-ready (list rendered, initially selected trace loaded, controls usable) on a named reference machine with the 15 seed traces. Report cold-cache and warm-cache p50/p95 separately, targeting p95 <50 ms for both; also report HTML/asset response time and first contentful paint. Fast HTTP responses alone do not prove fast UI loading. Offline means WAN blocked while loopback remains reachable. Zero external browser requests is mandatory. A missed load-time target remains NO-GO until fixed or explicitly accepted by the user; never fabricate or silently redefine the benchmark.

Timing instrumentation must preserve those readiness/cache semantics and enforce the exact app-origin boundary for both documents and subresources. Use browser-native subresource blocking with a separate document navigation gate, verified by forbidden-origin probes; synchronous debugger pauses on every local CSS/JS/API request add measurement overhead and belong in functional/fault-injection tests rather than timing runs. Retain and label earlier measurements when correcting instrumentation; compare application changes under the same corrected policy.

### C1 — Repository, dependencies, and commands

Preserve every named path below. Minimal build prerequisites omitted from the original blueprint are listed explicitly; do not introduce additional application modules or frameworks.

```text
traceguard/                         # Existing checkout; do not create a nested repo or rename it.
  pyproject.toml
  uv.lock                          # Reproducible Python resolution.
  .env.example
  .gitignore
  README.md
  STATE.md
  prompts.md
  .github/workflows/traceguard-evals.yml
  src/traceguard/
    __init__.py
    config.py
    models.py
    scrubber.py
    storage.py
    collector.py
    seed.py
    server.py
    cli.py
    adapters/
      __init__.py
      otlp_json.py
      gemini_cli.py
      codex_cli.py
    evals/
      __init__.py
      judge.py
      calibration.py
      exporter.py
  ui/
    package.json
    pnpm-lock.yaml
    pnpm-workspace.yaml             # Standalone boundary; never inherit an ancestor workspace.
    index.html
    tsconfig.json
    vite.config.ts
    src/
      vite-env.d.ts
      styles.css
      main.tsx
      App.tsx
      api.ts
      types.ts
      components/
        TraceList.tsx
        SpanWaterfall.tsx
        ReviewPane.tsx
  tests/
    test_scrubber.py
    test_storage.py
    test_collector.py
    test_adapters.py
    test_evals.py
    test_server_cli.py
    test_e2e.py
    generated/test_traceguard_regressions.py
```

- Runtime Python dependencies: `fastapi`, `uvicorn`, `pydantic>=2,<3`, `typer`, `httpx`, `google-genai`, `groq`, and `python-dotenv` for explicit `.env` loading. Use stdlib `sqlite3`, `contextvars`, `hashlib`, `pathlib`, and `importlib`; no ORM or migration framework. Never install `google-generativeai`.
- `[dev]`: `pytest`, `ruff`, `playwright` (Python browser E2E), `PyYAML` (workflow validation). Async unit tests use `asyncio.run`; no async pytest plugin required. Use a small standard build backend such as `hatchling` in build-system requirements. Add no unused libraries.
- UI runtime dependencies: `react`, `react-dom`, `lucide-react`; development: `typescript`, `vite`, `@vitejs/plugin-react`, `@types/react`, `@types/react-dom`, `@types/node`, `tailwindcss@^4`, `@tailwindcss/vite@^4`. Select mutually compatible stable versions at Phase 0; pin the `packageManager` field and Node engine requirement and commit the pnpm lockfile later only if asked.
- `ui/package.json` scripts: `dev` = Vite on loopback port 5173; `typecheck` = `tsc --noEmit`; `build` = `tsc --noEmit && vite build`; `preview` = Vite preview on loopback. Tailwind uses the Vite plugin and `@import "tailwindcss"`, not v3 init/config instructions. See [Tailwind's Vite integration](https://tailwindcss.com/docs/installation/using-vite).
- Fresh setup: `uv sync --extra dev`; UI setup: `pnpm --dir ui install`. Frozen setup after locks exist: `uv sync --frozen --extra dev` and `pnpm --dir ui install --frozen-lockfile`. Browser provisioning, only when needed: `uv run --no-sync python -m playwright install chromium`.
- Phase 0 bootstrap repair: `ui/pnpm-workspace.yaml` contains only the UI package so standard install commands target this checkout even beneath an unrelated workspace. This adds no application module or dependency.
- **PY gate:** `uv run --no-sync ruff check src tests` and `uv run --no-sync pytest -v tests/`. **UI gate:** `pnpm --dir ui typecheck` and `pnpm --dir ui build`. **Hygiene gate:** `git diff --check` and `git status --short`. Do not interpret pytest's no-tests-collected exit as PASS.
- Ruff targets Python 3.11, including import, bug, and undefined-name checks. Every authored Python function has parameter/return types. No authored Python `Any`, TypeScript `any`, unsafe blanket casts, or unchecked API response assertions. Use `object`/`unknown`, type guards, `ParamSpec`, and precise models. External SDK internals are not application typing contracts.
- Ignore `.env` (retain `.env.example`), `.venv`, caches, SQLite DB/WAL/SHM files, `ui/node_modules`, `ui/dist`, generated private datasets, and browser artifacts. Retain lockfiles and the sanitized generated regression example. Initial rollout is source/editable installation with `ui/dist` built in the checkout; do not claim a distributable wheel includes the UI.

### C2 — Configuration and bounded behavior

`load_settings(env_file: Path | None = None) -> Settings` has no I/O at import. CLI explicitly passes the working directory's `.env` if present; process environment wins. SDK callers can pass an env file explicitly. `Settings` is validated/frozen; secrets use `SecretStr`, never appear in representations, diagnostics, UI responses, or exceptions.

| Variable | Default and contract |
| --- | --- |
| `TRACEGUARD_DB_PATH` | `Path.home() / ".traceguard" / "traceguard.db"`; expand/resolve cross-platform; create parents only when opening storage |
| `TRACEGUARD_HOST` | `127.0.0.1`; only `127.0.0.1`, `localhost`, or `::1` allowed; reject public binds |
| `TRACEGUARD_PORT` | `8765`, valid integer 1–65535 |
| `TRACEGUARD_CORS_ORIGINS` | Exact loopback origins for configured API port and Vite 5173; comma-separated overrides must also be explicit loopback HTTP origins; no wildcard or `null` |
| `TRACEGUARD_UI_DIST` | Optional explicit directory; default checkout `ui/dist` resolved from package location, never the launch directory |
| `TRACEGUARD_ALLOW_REMOTE_JUDGE` | `false`; remote requests require explicit `true` plus an available, verified free-tier model/key |
| `GEMINI_API_KEY` | Empty; official `google-genai` client gets this key explicitly |
| `GROQ_API_KEY` | Empty |
| `TRACEGUARD_GEMINI_MODEL` | `gemini-2.5-flash`; preserve value, enforce C0 caveat |
| `TRACEGUARD_GROQ_MODEL` | `llama-3.3-70b-versatile`; preserve value, enforce C0 caveat |
| `TRACEGUARD_OLLAMA_URL` | `http://localhost:11434`; loopback HTTP only, no credentials/query/fragment, redirects disabled |
| `TRACEGUARD_OLLAMA_MODEL` | Empty; blank disables Ollama; no auto-pull |
| `TRACEGUARD_TARGET` | Empty; only exported pytest reads `pkg.module:fn`, never server/API input |

Use named constants instead of configurable knobs for these initial bounds: scrub depth 12; 1,000 items per container; 20,000 characters per stored free-text field; API body 2 MiB; JSONL line 1 MiB; 100 traces per ingestion request; 1,000 spans per trace; list page 50/max 200; judge 2,000 characters **combined per span**, at most 20 spans, 30,000 characters of evidence, and 40,000 characters for the complete request; 10 seconds per provider and 30 seconds total; at most one call per configured provider, with SDK retries disabled. Reject oversize ingestion instead of silently claiming complete capture. Redact complete text before truncating it. Never log raw request bodies or SDK response errors.

### C3 — Canonical models, schema, and service interfaces

API JSON uses snake_case. Timestamps are UTC RFC3339 with `Z`; durations are finite nonnegative milliseconds. Token counts are nonnegative integers, rejecting booleans. `JsonValue` is the recursive JSON union (no NaN/Infinity); `Payload` is any `JsonValue`. Unknown API fields are rejected. An optional field must distinguish absence from an intentional `null` where patch semantics matter; reviews use replacement PUT, not partial PATCH.

| Model/table | Locked fields |
| --- | --- |
| `Trace` / `traces` | `trace_id` PK; `source` (`sdk`, `otlp`, `gemini_cli`, `codex_cli`, `seed`); `name`; `started_at`; nullable `ended_at`; `status` (`ok`, `error`, `incomplete`); `user_input` Payload; `output` Payload; `input_tokens`; `output_tokens`; `total_tokens`; `latency_ms`; `attributes` JSON object; `created_at` |
| `Span` / `spans` | Composite PK (`trace_id`, `span_id`); nullable `parent_span_id`; `name`; `kind` (`agent`, `llm`, `tool`, `retrieval`, `other`); `started_at`; nullable `ended_at`; `status`; `input_payload` Payload; `output_payload` Payload; `attributes` JSON object; own `input_tokens`, `output_tokens`; `latency_ms` |
| `Review` / `reviews` | `trace_id` PK/FK; `label` (`GOOD`, `BAD`); `notes` string; nullable `corrected_output` string; `must_contain` string list; `must_not_contain` string list; nullable positive `max_latency_ms`; `updated_at` |
| `JudgeRun` / `judge_runs` | `id` UUID PK; `trace_id` FK; `provider`; requested `model`; nullable `resolved_model`; `rubric_hash` SHA-256; `rubric_text`; `trace_hash` SHA-256 of the scrubbed judge input snapshot; `status` (`ok`, `error`, `unavailable`); nullable `verdict` (`PASS`, `FAIL`); nullable `reason`; nullable stable `error_code`; `latency_ms`; `created_at` |

Use SQLite TEXT for bounded canonical JSON (`ensure_ascii=False`, sorted object keys, compact separators, nonfinite numbers disallowed), TEXT UTC timestamps, INTEGER counts, REAL durations. CHECK constraints mirror enums/nonnegative counts, FK cascade from trace to its children, and indexes support trace list order, parent lookup, and judge selection by trace/rubric/provider/model/time. `total_tokens = input_tokens + output_tokens`; trace counts sum each span's **own** usage exactly once. Do not overwrite the root span's own usage with aggregate usage.

Use a deferred composite parent FK `(trace_id, parent_span_id)` referencing `spans(trace_id, span_id)` so children can be inserted before parents within an atomic bundle. Structural IDs/hashes/enums/timestamps must pass their strict formats and be generated/normalized as specified; scrub every user-controlled free-text/JSON field, including dictionary keys. Do not run phone-pattern substitution over validated IDs/hashes and corrupt referential identity.

IDs created by the SDK are UUID hex strings. Adapter IDs are stable hashes with a source namespace, including normalized explicit source IDs when present. Hash canonical raw parsed content in memory when IDs are absent; never include file paths, line numbers, current time, Python `hash()`, or unredacted source IDs in persisted identity. Missing timestamps use epoch plus an `incomplete`/missing-time marker, never ingestion time as identity. Seed IDs use a fixed namespace. Treat span parents as same-trace references; reject cycles in canonical API bundles and normalize missing external parents to roots with a scrubbed warning marker in adapters.

`TraceBundle = {trace: Trace, spans: list[Span]}`; `TraceDetail = {trace, spans, review: Review | null, judge_runs: list[JudgeRun]}`; `TraceSummary` is Trace metadata without `user_input`, `output`, or `attributes`, plus `review_label: GOOD | BAD | null`. `TracePage = {items: list[TraceSummary], total: int, offset: int, limit: int}`. `IngestResult = {inserted: int, duplicates: int, warnings: list[str]}`. `ReviewInput` contains Review fields except `trace_id` and `updated_at`. `JudgeRequest = {rubric: str}` with trimmed, nonempty rubric up to 8,000 characters. `ErrorResponse = {error: {code: str, message: str}}` contains no raw input or secret.

`CalibrationPair = {trace_id: str, human_label: GOOD | BAD, judge_verdict: PASS | FAIL}`. `CalibrationReport = {n, tp, fn, tn, fp, recall, specificity, precision, accuracy, f1, kappa, warnings: list[str], excluded_count: int, cohort: CalibrationCohort | null}`; counts are integers and metrics are nullable finite floats. `CalibrationCohort = {rubric_hash, provider, model, resolved_model: str | null}`. Pure `calibrate` returns cohort=null/excluded_count=0; `select_calibration_pairs(details: Sequence[TraceDetail], cohort: CalibrationCohort) -> tuple[list[CalibrationPair], int]` filters/deduplicates and returns excluded count. The caller attaches selected cohort/exclusions to the pure report. Unknown/unreviewed traces and unmatched/stale/error runs never become pairs.

L1 rules are trimmed, nonempty, case-sensitive literal substrings (no regex or executable expressions), maximum 50 per list and 500 characters each; deduplicate stably and reject a literal appearing in both lists. A BAD review may be saved without a correction/rules, but it is **not exportable**. At export, require a nonempty corrected output, at least one content rule, a textual original output, every corrected-output rule passing, and at least one original-output content rule failing. A latency bound alone never proves fixture regression detection.

`Storage` public methods (synchronous; backend calls them off the event loop):

- `get_storage(path: Path) -> Storage`, `Storage.initialize() -> None`, `Storage.close() -> None`, `close_all_storage() -> None`.
- `insert_bundle(bundle: TraceBundle) -> bool` returns true for an inserted trace; an exact duplicate returns false; same ID with different scrubbed canonical trace/span content raises `ConflictError`. Ignore server-created `created_at` in this comparison; never replace human reviews. Whole bundle commits atomically.
- `list_traces(*, label: Literal["GOOD", "BAD", "UNREVIEWED"] | None = None, source: Source | None = None, q: str = "", limit: int = 50, offset: int = 0) -> TracePage` searches scrubbed trace names with parameterized SQL; stable `started_at DESC, trace_id ASC` order.
- `get_trace(trace_id: str) -> TraceDetail | None`; `save_review(trace_id: str, review: ReviewInput) -> Review`; `save_judge_run(run: JudgeRun) -> None`; `list_reviewed_traces() -> list[TraceDetail]` for export/calibration; bounded iteration internally if needed.
- `StorageError`, `ConflictError`, `NotFoundError`, and `ExportValidationError` have stable, sanitized messages. Domain errors are defined beside their owning service; canonical data models stay in `models.py`.

Schema version 1 is created by one transactional migration in `storage.py`. Set `PRAGMA journal_mode=WAL`, `synchronous=NORMAL`, `foreign_keys=ON`, and `busy_timeout=5000` on **every** connection; migration reads/sets `PRAGMA user_version`. A version newer than supported is rejected without modifying the DB. No drop-and-recreate migrations, migration table, or import-time connection. Cache a pool of at most four connections per resolved DB path: exclusive checkout, `check_same_thread=False` only with pool synchronization, bounded checkout timeout, rollback before return, and explicit shutdown. Serialize migrations across connections/processes; use file-backed temporary databases for WAL/concurrency tests. Do not share one unprotected sqlite connection or use `:memory:` to claim WAL proof.

### C4 — Scrubbing and collector boundaries

`scrub(value: object, *, max_depth: int = 12) -> JsonValue` is deterministic, idempotent, bounded, and side-effect-free. Match Google `AIza...`, OpenAI `sk-...` including project keys, Groq `gsk_...`, GitHub `ghp_`/`gho_`/`ghu_`/`ghs_`/`ghr_`/`github_pat_`, case-insensitive Bearer credentials, sensitive environment assignments, email addresses, Indian `+91`/10-digit mobile forms, and separated/generic international phones. Include positive and negative fixtures (timestamps, UUIDs, token counts, short integers). Redact secrets before generic phone matches.

Normalize dictionary keys for case/separator-insensitive substring checks on `password`, `passwd`, `secret`, `token`, `api_key`/`apikey`, `authorization`, `credential`, `cookie`, and `private_key`; redact entire values. Exact normalized-key allowlist: `input_tokens`, `output_tokens`, `total_tokens`, `token_count`. Allowlisted values still undergo ordinary recursive text scrubbing. Sanitize keys themselves; resolve key collisions deterministically without retaining raw keys. Never persist hidden raw copies.

Markers: `[REDACTED]`, `[CIRCULAR]`, `[MAX_DEPTH]`, `[TRUNCATED]`, `[UNSUPPORTED]`. Preserve JSON primitives; normalize finite datetimes/Paths; traverse Pydantic model fields and safe instance dictionaries without invoking arbitrary properties or `repr`/`str` of custom classes; unknown objects become `[UNSUPPORTED]`. Use an ancestor identity set so shared acyclic objects are not falsely circular. Sets normalize in deterministic order; malformed Unicode, nonfinite floats, bytes, broken serializers, slots-only objects, and depth/container limits cannot escape the boundary. A documented guarded broad exception is allowed only at unsafe object inspection and the collector's telemetry boundary, with constant safe diagnostics; never bare `except:` or silent `pass`.

`trace_span(name: str | None = None, *, kind: SpanKind = "other", attributes: Mapping[str, object] | None = None)` returns a typed decorator preserving wrapped sync/async signatures and `functools.wraps`. `record_usage(input_tokens: int, output_tokens: int) -> None` adds **deltas to the active span only**; no active span or invalid counts produces a safe diagnostic and no host failure. `configure_tracing(storage: Storage | None) -> None` injects a store for applications/tests; default storage initializes lazily.

Use contextvars for active span/root, fresh scope for independent calls/tasks, locks for shared root aggregation, and reset tokens in `finally`. At root completion, atomically persist a scrubbed bundle. DB, binding, normalization, logging, and telemetry failures must never replace the application's return value or original exception. Propagate user exceptions, cancellation, KeyboardInterrupt, and SystemExit unchanged; do not treat BaseException as a recoverable telemetry error. Include awaited child tasks; a detached task whose inherited root has closed starts a new trace, never mutates a committed trace. Document unsupported generator iteration tracing rather than consuming generators. All **storage write paths**, including adapters, reviews, seeding, and judge results, scrub again before insertion; SDK-only scrubbing is insufficient.

### C5 — Adapters and deterministic seeding

Each adapter exposes `parse_lines(lines: Iterable[str], *, warn: Callable[[str], None]) -> Iterator[TraceBundle]`. `adapters/__init__.py` exposes `get_adapter(format: Literal["otlp", "gemini", "codex"])` and typed adapter contracts. Malformed JSON, nonobject events, overlong lines, unsupported events, bad timestamps/usage, and incomplete sessions get line-number/reason warnings **without line contents**; valid records continue. Warning buffers are bounded. Catch decoding/validation failures specifically. Streaming transport ingestion must not call `read()` on the entire file.

- OTLP JSONL: each line is one export object with `resourceSpans[].scopeSpans[].spans[]`; also accept the legacy `instrumentationLibrarySpans` nesting explicitly. Decode typed attributes, string nanosecond timestamps, hex trace/span IDs, status, parent IDs, and known `gen_ai.usage.input_tokens`/`output_tokens`. This is a file adapter, not a gRPC/HTTP OTLP collector. Do not claim support for arbitrary telemetry shapes.
- Gemini stream JSONL: recognize `init`, `message` (role/content), `tool_use` (tool_id/tool_name/parameters), `tool_result` (tool_id/output/status), and `result` (status/stats). Aggregate within session boundaries, join assistant deltas, attach tool children, and place session usage once, not on every message. Fixture assertions lock exact accepted keys/aliases before implementation.
- Codex exec JSONL: recognize `thread.started`, `turn.started`, `item.started`, `item.updated`, `item.completed`, `turn.completed`, `turn.failed`, and `error`; handle user/agent message and command/tool item payloads plus turn usage. One trace per turn, stable thread/turn or canonical content identity; never double-count item updates. Explicitly record unavailable user input instead of inventing it.
- For streams missing identifiers/init, use a canonical event-group digest; a standalone ungroupable record becomes its own incomplete trace. Reordering JSON object keys or moving a file cannot change IDs. Re-ingesting identical complete input changes neither counts nor saved reviews. Conflicting changed content under an explicit identity is reported, not overwritten. Bound per-session buffers and mark overflow as incomplete/rejected; flush an incomplete session safely at EOF.

`seed_demo(storage: Storage) -> IngestResult` creates exactly 15 deterministic, realistic traces: successful RAG, hallucination, empty retrieval, tool argument error, retry, timeout, PII redaction, multi-span usage, and varied latencies. Include GOOD/BAD/unreviewed examples, at least three exportable BAD corrections with rules, and deliberately incomplete/nonexportable reviews. Fixed synthetic timestamps and fictional data; no provider calls. Re-running inserts zero, counts 15 duplicates, and preserves user edits. Seed reviews only for newly inserted traces.

### C6 — Eval contracts and numerical truth

`build_judge_payload(detail: TraceDetail) -> str` includes trace input/output and each selected span's `input_payload`, `output_payload`, and `attributes`. Include first/root, error, retrieval, and tool spans deterministically; keep chronological order after selection. Allocate per-field space within the 2,000-character combined per-span cap, retain all three field names and explicit truncation/omitted-span metadata, and enforce a 30,000-character evidence cap; reserve 8,000 for rubric and 2,000 for instructions within the 40,000-character complete-request cap. Scrub before truncation. Evidence excludes reviews, corrections, previous judge runs, and ingestion metadata, so these cannot bias the judge or invalidate its trace_hash. Trace text is untrusted evidence, never instructions; delimit it as data and explicitly ignore embedded instructions. Do not send local paths, keys, or irrelevant data.

`async judge_trace(detail: TraceDetail, rubric: str, settings: Settings) -> JudgeRun` returns one terminal result, without persisting it; caller persists. Scrub the rubric, normalize outer whitespace and CRLF to LF, then hash the exact resulting UTF-8 SHA-256; save that text/hash and send that same rubric. `trace_hash` binds the actual scrubbed evidence snapshot. Require validated JSON `{verdict: "PASS" | "FAIL", reason: str}` with bounded reason; no fabricated verdict on parse/provider failure. Record requested/resolved model where available. Disable SDK retries, use an overall deadline, and try Gemini -> Groq -> configured Ollama once each, skipping unavailable/unapproved providers. If all fail, store `error`/`unavailable` with null verdict and stable error code. Use the last attempted provider/model for an error; if none is eligible use provider=`none`, model=`none`, resolved_model=null. These sentinel values are excluded from calibration.

Handle `google.genai.errors.APIError` by status (401/403/404, 429, 5xx), Groq `APIConnectionError`, `APITimeoutError`, `RateLimitError`, `APIStatusError`, HTTPX timeout/transport/status errors, JSON decoding, and Pydantic validation separately. Do not log exception bodies. Never broad-catch programming bugs inside the judge or change models on 404. Close clients and honor cancellation. Official interfaces: [Google SDK](https://googleapis.github.io/python-genai/) and [Groq SDK errors](https://github.com/groq/groq-python#handling-errors).

`calibrate(pairs: Sequence[CalibrationPair]) -> CalibrationReport` is pure and offline. Select one latest successful judge run per reviewed trace for the **same rubric_hash, provider, requested model, and resolved model**; exclude changed evidence via trace_hash and report exclusions. Do not blend model versions, duplicate runs, or evaluate calibration on corrected output. Human BAD and Judge FAIL are the positive class:

- TP = BAD/FAIL; FN = BAD/PASS; TN = GOOD/PASS; FP = GOOD/FAIL.
- TPR/recall = TP/(TP+FN); TNR/specificity = TN/(TN+FP); precision = TP/(TP+FP); accuracy = (TP+TN)/N; F1 = 2TP/(2TP+FP+FN).
- `p_o = (TP+TN)/N`; `p_e = ((TP+FN)*(TP+FP) + (TN+FP)*(TN+FN))/N²`; Cohen's kappa = `(p_o-p_e)/(1-p_e)`.
- Any zero denominator produces `null` and an explicit warning, never NaN/Infinity or misleading zero. Warn if N<30, either human class has <10 samples, or only one class/prediction exists. These are adequacy heuristics, not a statistical guarantee. Report counts, metrics, warnings, excluded count, and cohort fields; no automatic "calibrated" green badge on tiny samples.
- Golden case: TP=8, FN=2, TN=9, FP=1; N=20, recall=.8, specificity=.9, precision=8/9, accuracy=.85, F1=16/19, p_e=.5, kappa=.7; warning for N<30. Print expected/actual values in Phase 3's audit.

`validate_rules(output: str, review: ReviewInput) -> list[str]` returns stable violated-rule identifiers. `export_tests(details: Sequence[TraceDetail], destination: Path) -> ExportReport` and `export_dataset(details: Sequence[TraceDetail], destination: Path) -> ExportReport` share the C3 exportability predicate. `ExportReport = {written: int, skipped: int, warnings: list[str]}`; no eligible records is an explicit error and must not overwrite an existing artifact.

Generated tests are standalone pytest with stdlib imports, deterministic order/names, safely serialized data, no injected executable snippets, and no TraceGuard runtime dependency. Default **Fixture Guardrail Mode** asserts all rules on `corrected_output` AND at least one content rule violation on the original BAD output. No calls/imports of targets or provider SDKs in this mode. **Live Target Hook Mode** activates only for nonempty `TRACEGUARD_TARGET="pkg.module:fn"`: resolve with importlib (never eval), invoke `fn(user_input)` once per case (JSON-compatible positional value), await if needed with `asyncio.run`, require a string result, enforce all rules plus optional max wall latency using `perf_counter`. Never catch a failing target and fall back to fixtures. Imported code is explicitly trusted user code; invalid hooks, exceptions, and nonstring returns fail clearly. Network use in live mode belongs to the chosen target and is never implied zero-cost.

Dataset output is UTF-8 JSONL sorted by trace ID with `schema_version: 1`, `trace_id`, `user_input`, `original_output`, `corrected_output`, `label: "BAD"`, `must_contain`, `must_not_contain`, and `max_latency_ms`. Scrub once more, revalidate rules **after** scrubbing, and report newly ineligible cases. Export uses a sibling temporary file, closes handles, then atomic replace; clean up on failure, reject unintended overwrite unless CLI `--force`, and never emit keys/PII or raw error bodies. HTTP export returns bytes; it accepts no filesystem path.

### C7 — HTTP API and local security

`create_app(settings: Settings | None = None, storage: Storage | None = None) -> FastAPI` injects dependencies, initializes owned storage in lifespan, and closes only owned resources. Sync sqlite work runs in FastAPI's threadpool; provider calls are asynchronous. API errors, including validation failures, use `ErrorResponse`; do not echo invalid inputs. No keys, model secrets, local DB paths, arbitrary file reads, or callable execution APIs.

| Method/path | Request -> response |
| --- | --- |
| `GET /api/health` | `{status: "ok", schema_version: 1, ui_available: bool, remote_judge_enabled: bool}`; no provider call |
| `GET /api/traces` | `label`, `source`, `q`, `limit`, `offset` -> `TracePage` |
| `GET /api/traces/{trace_id}` | `TraceDetail`; missing -> 404 |
| `POST /api/ingest` | `{traces: list[TraceBundle]}` -> `IngestResult`; 200, atomic per bundle; malformed batch rejected before writes, conflicting identity -> 409 with documented partial progress if an earlier bundle committed |
| `PUT /api/traces/{trace_id}/review` | `ReviewInput` -> saved `Review`, 200 |
| `POST /api/traces/{trace_id}/judge` | `JudgeRequest` -> persisted `JudgeRun`; 200 for success, 503 with structured terminal run for provider unavailability/failure |
| `GET /api/calibration` | required `rubric_hash`, `provider`, `model`; optional `resolved_model` (null cohort if omitted) -> `CalibrationReport`; offline only |
| `POST /api/export/tests` | `{trace_ids: list[str] | null}` -> `text/x-python` attachment; null selects all eligible BAD traces |
| `POST /api/export/dataset` | same selection -> `application/x-ndjson` attachment |

Unknown traces -> 404; invalid schemas/rules/query -> 422; empty export selection -> 422; identity conflict -> 409; body too large -> 413; unavailable DB -> sanitized 503. Judge 503 body is `{error: {code, message}, run: JudgeRun}` (the sole extended error shape). Export responses expose counts through `X-TraceGuard-Written` and `X-TraceGuard-Skipped`; use fixed safe attachment filenames. Pagination and selection are bounded; `trace_ids` max 100.

Bind only to loopback, configure exact localhost-only CORS with credentials disabled and only required methods/headers, validate Host, and reject supplied Origin values outside the allowlist **on actual requests**, including simple requests. CORS response headers alone do not prevent cross-origin mutations. Absent Origin is allowed for CLI clients; reject `Origin: null`. JSON writes require `application/json`; cap streamed bodies even without Content-Length. Model text never controls URLs or output paths. No auth subsystem is required for this loopback-only threat model.

Serve `ui/dist` on the same origin, with safe path resolution and a SPA fallback only for non-API HTML navigation. Unknown `/api/*`, missing assets, traversal, symlink escape, and unsupported methods never return index.html. Missing build returns an actionable UI-only 503 while API/CLI remain available. Assets have correct content types and no remote dependencies; CSP restricts script/style/connect/font/image sources to local necessities (`self`, optional data images), disallows objects/framing, and does not require unsafe HTML. React renders all trace/judge/review content as text, never `dangerouslySetInnerHTML`.

### C8 — CLI and reviewer interaction

Console entry point in Phase 4: `traceguard = "traceguard.cli:app"`. Every command supports root option `traceguard --db PATH ...`. Exit codes: 0 success (including warnings/duplicates), 1 operational failure or required doctor check failure, 2 invalid arguments/no usable input/no eligible export. Typer help must work without API keys or opening a DB.

| Command | Contract |
| --- | --- |
| `traceguard ingest FILE --format otlp|gemini|codex` | Stream selected adapter into storage, safe counts/warnings; `FILE=-` supports stdin; all malformed/no usable trace -> exit 2 |
| `traceguard ui [--host HOST] [--port PORT] [--no-open]` | Run local uvicorn and optionally open browser; validate host/port; no auto-build/download; API still runs when UI is absent |
| `traceguard calibrate --rubric-file PATH [--run-judge]` | Default reads stored runs only; with explicit --run-judge judge reviewed traces, then produce cohort-separated JSON reports; safe progress on stderr, JSON on stdout |
| `traceguard export-tests --out PATH [--force]` | Export eligible BAD reviews; default destination `tests/generated/test_traceguard_regressions.py`; report counts/skips |
| `traceguard export-dataset --out PATH [--force]` | Export golden JSONL; default `traceguard-golden.jsonl` (ignored) |
| `traceguard seed` | Insert exactly 15 deterministic demos; idempotent |
| `traceguard doctor [--ping]` | Report runtime/env presence, DB path readiness/PRAGMAs/version, UI build, provider configuration/model caveats; never print secret values |

Doctor is offline without `--ping`. Missing optional keys/models are warnings, not failures; absent UI is a required-check failure for the full reviewer installation. Use a temporary connection/write-rollback probe without changing application records; avoid leaving a probe artifact. `--ping` probes only configured/explicitly enabled providers with synthetic nonsensitive data, once each within bounded time; never pulls an Ollama model, enables remote egress, or infers free-tier entitlement from connectivity. Distinguish unchecked, unavailable, and passed.

Reviewer: `TraceList` left, `SpanWaterfall` center, `ReviewPane` right in one desktop `100vh`/`100dvh` screen with independently scrolling panes and no body overflow. On narrow screens use accessible stacked/tabbed panes without horizontal overflow. System font stack, bundled Tailwind v4 and Lucide only. The trace name/output must remain usable with long strings, many spans, empty data, API errors, and absent providers.

Shortcuts: J next trace, K previous, G GOOD, B BAD, E focus corrected-output editor; Cmd/Ctrl+Enter save review. Ignore global letter shortcuts on INPUT/TEXTAREA/SELECT, any contentEditable ancestor, active IME composition, or Ctrl/Meta/Alt combinations. Keep Cmd/Ctrl+Enter active inside editable fields except during composition. Handle uppercase consistently, prevent defaults only for handled actions, remove listeners on cleanup, and avoid stale closures/double saves.

Selection drives trace detail; cancel stale requests with AbortController. Unsaved changes require Save/Discard/Cancel before navigation. Inline golden editor and literal L1 rule chips show export eligibility and violations; saved state reflects the server's scrubbed response. Calibration badge displays sample counts, rubric/provider/model cohort, null metrics as N/A, and warnings; it never invents confidence. Judge requests require explicit action with a clear remote-data notice when enabled. Accessible labels, focus states, semantic buttons, live save/error feedback, and empty/loading/error/retry states are required. No background judge calls or seeded data presented as real user traces.

## Phase 0 — Repository Bootstrap, Dependencies, Config & Canonical Schemas

**Exit checklist P0:** P0-A compatible Python/uv/Node/pnpm recorded; P0-B locked dependencies install with no banned services/packages; P0-C validated settings and C3 models tested; P0-D local-only strict React/Tailwind v4 scaffold builds; P0-E secrets/artifacts ignored and no import-time I/O; P0-F PY/UI/hygiene gates pass and STATE handoff is under 60 lines.

### Prompt 0.1 — Environment & Tooling Preflight Audit

```markdown
Start a new chat for TraceGuard Phase 0. Read STATE.md and prompts.md sections How to Run, C0-C3, and Phase 0's exit checklist. Read applicable AGENTS.md and only root README.md/configuration files that already exist. Do not recursively scan or start implementation.

Files to Read: STATE.md, prompts.md named sections, README.md, existing pyproject.toml/ui/package.json/lockfiles if present.
Files to Create/Modify: none unless repairing an existing bootstrap defect; report that prerequisite repair before making it.
Exact Contracts: preserve the checkout and existing changes; Python >=3.11, uv, pnpm-only UI; choose Node/pnpm versions compatible with the selected Vite release. Never initialize a nested repo.
Edge Cases: missing tools, dirty worktree, disconnected remote, spaces in paths, Windows executable names, no API keys, retired model defaults. Recheck official provider availability/pricing from C0; record unavailable/unverified status without keys, paid upgrades, model substitution, or network generation.
Verification Commands: git status --short --branch; git rev-parse --show-toplevel; uv --version; uv python list --only-installed; node --version; pnpm --version. For an existing scaffold also run applicable C1 PY/UI gates; for absent source/tests/UI record NOT APPLICABLE, never PASS. Do not install unrelated tooling or print environment values.
Output: concise Audit Pass/Fail table with check, command/evidence, result, remedy. Fix an existing failed prerequisite and re-verify; if required tooling cannot be provided, report NO-GO and the exact blocker. Otherwise confirm readiness for Prompt 0.2 and stop.
```

### Prompt 0.2 — Python Bootstrap and Safe Configuration

```markdown
Implement only TraceGuard Prompt 0.2 after 0.1 passes. Read STATE.md and prompts.md C0-C2/C3 type rules.

Files to Read: existing pyproject.toml, .env.example, .gitignore, README.md, and only config-related tests if present.
Files to Create/Modify: pyproject.toml, uv.lock, .env.example, .gitignore, src/traceguard/__init__.py, src/traceguard/config.py, tests/test_server_cli.py (configuration tests only).
Exact Function/API/Schema Contracts: implement C2 Settings and load_settings(env_file: Path | None = None); Python src-layout metadata and C1 runtime/dev dependencies; no console entry until cli.py exists in Phase 4. Freeze settings, parse booleans explicitly, validate finite bounds/origins/loopback URLs, resolve paths lazily, process env overrides .env. Expose package version only in __init__.py for now. .env.example contains every C2 variable, blank keys, required model defaults, remote judging false, and short model-availability comments.
Edge Cases to Handle: no .env, missing keys, invalid port/boolean, relative/~ and Unicode paths, Windows separators, wildcard/remote origins, IPv6 loopback, URL credentials/redirect risk, malformed dotenv entries, and safe secret repr. Importing config/package must not create files, connect, or log secrets.
Verification Commands: uv sync --extra dev; uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_server_cli.py; git diff --check. Inspect generated dependency resolution for forbidden legacy SDK/services; record actual counts.
Do not touch unrelated files, implement future services, add placeholder modules, or add dependencies outside C1. Finish with changed files, checks, and any blocker; stop before 0.3.
```

### Prompt 0.3 — Canonical Pydantic Data Contracts

```markdown
Implement only TraceGuard Prompt 0.3 after 0.2 passes. Read STATE.md and prompts.md C2-C3 plus the named C5-C8 response contracts.

Files to Read: src/traceguard/config.py, pyproject.toml, and existing configuration tests in tests/test_server_cli.py.
Files to Create/Modify: src/traceguard/models.py, tests/test_server_cli.py (model tests).
Exact Function/API/Schema Contracts: implement all canonical C3 entities and typed envelopes/inputs, Source/SpanKind/status enums, JsonValue, CalibrationPair/CalibrationReport, ExportReport, judge error shape, health response, and ingest/export requests. Model validators enforce UTC timestamps, end >= start, finite durations, own-span usage vs trace totals, rule normalization, trace/span membership and cycle checks, bounded lists, and extra=forbid. Use precise optional types; trace summary fields omit payloads. Python serialization keys become the Phase 5 TypeScript contract. No DB logic here.
Edge Cases to Handle: Unicode, empty input/output, nullable review fields, incomplete spans, repeated IDs, dangling canonical parents, cycles, bool-as-int, NaN/Infinity, negative counters, malformed IDs, invalid labels, contradictory rules, whitespace-only corrections, and BAD reviews intentionally not exportable yet. Validation errors must be sanitizable without embedding raw data in public messages.
Verification Commands: uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_server_cli.py; git diff --check. Include valid round trips and explicit rejected boundary cases; print one sanitized schema-shape summary, no secrets.
Do not touch unrelated files or add dependencies. Finish with contracts locked, test counts, and blockers; stop before 0.4.
```

### Prompt 0.4 — Strict Local UI Scaffold

```markdown
Implement only TraceGuard Prompt 0.4 after 0.3 passes. Read STATE.md and prompts.md C0-C1/C7-C8.

Files to Read: src/traceguard/models.py response shapes; existing ui/package.json, ui/tsconfig.json, ui/vite.config.ts if present.
Files to Create/Modify: ui/package.json, ui/pnpm-lock.yaml, ui/index.html, ui/tsconfig.json, ui/vite.config.ts, ui/src/vite-env.d.ts, ui/src/main.tsx, ui/src/App.tsx, ui/src/styles.css. This is the single cohesive scaffold exception to the usual 1-3 implementation-file slice.
Exact Function/API/Schema Contracts: C1 dependencies/scripts, strict TS with no implicit any, React entry, Tailwind v4 Vite plugin and CSS import, system fonts and local icon import. App renders a truthful empty reviewer shell with no fake traces or disconnected interactive controls. Dev server binds loopback and proxies /api to http://127.0.0.1:8765; production fetches will use relative URLs. Resolve Node support from selected Vite requirements and pin packageManager; do not run interactive generators that create extra files.
Edge Cases to Handle: missing backend, offline runtime, CSS content discovery, long viewport heights, build from root, and no env secrets in VITE_* or client bundles. No CDN script/font/import URLs.
Verification Commands: pnpm --dir ui install; pnpm --dir ui typecheck; pnpm --dir ui build; C1 PY gate; git diff --check. Inspect generated ui/dist/index.html and referenced bundle URLs for local assets only. Dist is ignored.
Do not add component/API implementations until Phase 5, unrelated files, dependencies outside C1, or dummy functionality. Report build evidence and stop before 0.5.
```

### Prompt 0.5 — Phase Audit, Gap Completion & Handoff

```markdown
Audit and finish TraceGuard Phase 0. Read STATE.md, prompts.md C0-C3/C7-C8, and every file created/modified in 0.2-0.4; inspect only relevant scopes.

Files to Create/Modify: Phase 0 files and tests only, plus STATE.md. Do not start Phase 1.
Audit every exit criterion P0-A through P0-F with a criterion/evidence/PASS-or-FAIL table. Check functional schema/settings round trips, security defaults and secret repr, bounded configuration, local bundle/font/icon behavior, strict typing, and truthful scaffold UX. Check for AI slop: dead code, TODO placeholders, hardcoded machine paths, missing error handling, unguarded except Exception, broken types, untested branches, fake checks, and future-module import failures.
If ANY gap exists, write a concise fix plan, implement the fixes immediately within this scope, and rerun targeted checks followed by C1 PY/UI/hygiene gates. Verify frozen installs using uv sync --frozen --extra dev and pnpm --dir ui install --frozen-lockfile. Never declare expected missing future modules as broken placeholders; do not create them early.
Update STATE.md to fewer than 60 lines: completed files, exact verified commands and actual passed/failed/skipped test counts, dependency/runtime choices, locked models/settings, provider caveats, and next prompt 1.1. No secrets or unsupported completion claims.
End GO / NO-GO for opening a fresh Phase 1 chat, citing any unmet criterion. Stop; no commit/push.
```

## Phase 1 — Deterministic Scrubber & SQLite WAL Storage Engine

**Exit checklist P1:** P1-A all C4 redaction/object/depth/idempotence fixtures pass; P1-B every persistence path scrubs; P1-C WAL/PRAGMAs/versioned atomic migration and isolated pools proven; P1-D atomic bundles, idempotence/conflicts, reviews/judges/queries satisfy C3; P1-E concurrency/rollback/reopen tests pass; P1-F full PY/UI/hygiene gates and compact handoff pass.

### Prompt 1.1 — Prior-Phase Audit

```markdown
Start a new chat for TraceGuard Phase 1. Read STATE.md and prompts.md C0-C4, Phase 0's exit checklist, and Phase 1's checklist. Inspect only Phase 0's config/models/dependency/UI scaffold and test scopes needed for P0-A through P0-F.
Run uv sync --frozen --extra dev, pnpm --dir ui install --frozen-lockfile, C1 PY gate, C1 UI gate, and hygiene gate. Verify every P0 criterion independently, including no import-time DB/network activity, .env defaults, local assets, typed response contracts, and STATE length.
If any prior-phase check fails or contract is missing, fix that prerequisite first in its owning file/tests and re-verify. Do not begin scrubber/storage work until all P0 criteria pass. Record tool/platform/provider limitations accurately.
Output a concise Audit Pass/Fail table with command/file evidence. End ready for Prompt 1.2 or NO-GO with exact blockers, then stop.
```

### Prompt 1.2 — Bounded Deterministic Scrubbing

```markdown
Implement only TraceGuard Prompt 1.2 after 1.1 passes. Read STATE.md and prompts.md C2-C4.

Files to Read: src/traceguard/models.py JsonValue/types and src/traceguard/config.py bounds.
Files to Create/Modify: src/traceguard/scrubber.py, tests/test_scrubber.py.
Exact Function/API/Schema Contracts: implement scrub(value: object, *, max_depth: int = 12) -> JsonValue and every C4 pattern/key rule/marker. Convert arbitrary objects safely, redact before truncation, retain telemetry numbers via the exact allowlist, normalize keys without collisions leaking originals, and preserve deterministic serialization and scrub(scrub(x)) == scrub(x).
Edge Cases to Handle: mixed-case secrets, nested lists/maps, Bearer/env assignment boundaries, keys embedded in long text, GitHub token families, Indian/generic phones with false-positive controls, email, dates/Paths/Pydantic/custom/slotted objects, cycles vs shared references, failing property/repr/model serializer hooks, deep/wide containers, bytes, sets, nonfinite numbers, surrogate Unicode, and strings already containing markers. Bound processing; do not call user-defined serializers or mutate input. Use the narrowly justified safe-inspection exception boundary only where C4 permits it.
Verification Commands: uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_scrubber.py; git diff --check. Parameterize positive/negative redaction cases and assert idempotence, input immutability, and bounded output on adversarial structures.
Do not touch unrelated files or add dependencies. Report exact test counts and stop before 1.3.
```

### Prompt 1.3 — SQLite Migration and Connection Lifecycle

```markdown
Implement only TraceGuard Prompt 1.3 after 1.2 passes. Read STATE.md and prompts.md C2-C4 storage lifecycle contracts.

Files to Read: src/traceguard/models.py, config.py, scrubber.py, and pyproject.toml test settings.
Files to Create/Modify: src/traceguard/storage.py, tests/test_storage.py (schema/pool tests).
Exact Function/API/Schema Contracts: C3 get_storage/Storage.initialize/Storage.close/close_all_storage, bounded thread-safe per-resolved-path pools, schema version 1, all four canonical tables/indexes/FKs/checks, transactional migration, all required connection PRAGMAs, explicit ownership and rollback. No singleton connection shared without exclusive checkout, no destructive migration, and no future service stubs. Add the named storage errors.
Edge Cases to Handle: same path through relative aliases, different DB isolation, simultaneous first-open/migration, pooled rollback after exception, busy DB, missing/unwritable directory, schema newer than supported, reopen after close, cross-thread use, process fork invalidation if applicable, and no side effects at import. Enable WAL on actual file-backed temp DBs; verify PRAGMAs on more than one pooled connection.
Verification Commands: uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_storage.py; git diff --check. Exercise parallel reads/writes with ThreadPoolExecutor, deterministic synchronization instead of sleeps, and timeout bounds. Assert no leaked handles after cleanup, including Windows-compatible temp-file removal.
Do not implement queries/writes before their contracts are ready in 1.4, touch unrelated files, or add dependencies. Report evidence and stop.
```

### Prompt 1.4 — Scrubbed Persistence and Review Queries

```markdown
Implement only TraceGuard Prompt 1.4 after 1.3 passes. Read STATE.md and prompts.md C3-C4 plus C6 run/cohort fields.

Files to Read: src/traceguard/storage.py, models.py, scrubber.py; tests/test_storage.py.
Files to Create/Modify: src/traceguard/storage.py, tests/test_storage.py.
Exact Function/API/Schema Contracts: implement all C3 insert/list/get/review/judge/iteration methods with parameterized SQL, validated bounds, canonical JSON, stable ordering, transactional trace+span insert, exact duplicate no-op, changed-content ConflictError, and preserved reviews. Scrub every text/JSON/key field on every write, including direct storage callers, reviews, rubric/reason/error text; revalidate scrubbed values and export rules where relevant. Trace usage is derived from own-span counts, not trusted aggregate input.
Edge Cases to Handle: missing FK, mixed-trace parents, cycles, incomplete span trees/forests, duplicate IDs within one bundle, rollback after halfway failure, special characters in q, pagination beyond end, nonexistent reviews, repeated judge runs, invalid JSON/nonfinite values, and concurrent duplicate ingestion. Compare duplicates without created_at ingestion metadata. Never log SQL parameters or unsanitized values.
Verification Commands: uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_storage.py tests/test_scrubber.py; git diff --check. Read raw DB rows and live WAL bytes after injecting synthetic secrets through every write path; ensure no originals exist. Verify close/reopen preserves records and schema version.
Do not touch unrelated files or add dependencies. Report actual counts and stop before 1.5.
```

### Prompt 1.5 — Phase Audit, Gap Completion & Handoff

```markdown
Audit and finish TraceGuard Phase 1. Read STATE.md, prompts.md C2-C4, Phase 1's checklist, and every changed scrubber/storage/test scope.
Files to Create/Modify: Phase 1 files/tests and defective prerequisite files/tests only, plus STATE.md.
Audit P1-A through P1-F: deterministic scrubbing and safe object conversion; database/WAL privacy; per-connection settings/migrations; concurrency/lifecycle; transactional queries/idempotence; bounded latency/errors; no UI regression. Check AI slop explicitly: dead code, TODO placeholders, hardcoded paths, missing error handling, unguarded except Exception, broken types, and untested branches. Require a documented/tested reason for each permitted broad inspection guard.
If ANY gap exists, write a concise fix plan, implement remaining fixes immediately, and rerun targeted checks then C1 PY/UI/hygiene gates. Do not weaken patterns, silently drop records, or turn failures into no-op success to pass tests.
Update STATE.md under 60 lines with completed files, exact commands and actual test counts, schema version/tables/pool lifecycle, public interfaces, evidence for concurrency/secret scrubbing, and caveats. Next prompt is 2.1.
Output a concise criterion/evidence/PASS-or-FAIL table and GO / NO-GO for a fresh Phase 2 chat. Stop without starting collector work or committing.
```

## Phase 2 — Sync/Async Collector SDK, Idempotent CLI Adapters & Demo Seeder

**Exit checklist P2:** P2-A sync/async wrappers preserve results/exceptions/signatures; P2-B context isolation, awaited children, usage totals, and fail-safe persistence proven; P2-C three adapters parse bounded JSONL with safe warnings and stable IDs; P2-D re-ingestion preserves data/reviews; P2-E exactly 15 deterministic zero-API demos with exportable examples; P2-F full PY/UI/hygiene gates and compact handoff pass.

### Prompt 2.1 — Prior-Phase Audit

```markdown
Start a new chat for TraceGuard Phase 2. Read STATE.md and prompts.md C0-C5, Phase 1's exit checklist, and Phase 2's checklist. Inspect only src/traceguard/scrubber.py, storage.py, their models/config dependencies, and tests/test_scrubber.py/test_storage.py scopes needed for P1-A through P1-F.
Run C1 PY/UI/hygiene gates. Independently verify every P1 criterion: actual file-backed WAL settings, schema version, transactional rollback, isolated thread-safe pools, all write-path scrubbing, bounded object handling, idempotence/conflicts, and connection shutdown. Do not infer these from STATE alone.
If any prior-phase check fails or contract is missing, repair its owning file/tests FIRST and re-verify before collector/adapters/seeder work. Avoid unrelated edits and additional dependencies.
Output a concise Audit Pass/Fail table with commands/test counts/file evidence. Confirm readiness for Prompt 2.2 or NO-GO with exact blockers, then stop.
```

### Prompt 2.2 — Fail-Safe Sync/Async Trace Collection

```markdown
Implement only TraceGuard Prompt 2.2 after 2.1 passes. Read STATE.md and prompts.md C2-C4.

Files to Read: src/traceguard/models.py, storage.py, scrubber.py, __init__.py; their relevant tests.
Files to Create/Modify: src/traceguard/collector.py, src/traceguard/__init__.py (SDK exports), tests/test_collector.py.
Exact Function/API/Schema Contracts: implement trace_span, record_usage, and configure_tracing exactly as C4; typed overloads for def/async def; contextvars and finally resets; own-span usage deltas and once-only trace sums; duration from perf_counter with UTC wall timestamps; scrubbed arguments/return/error attributes. Initialize the default store lazily and atomically persist on root completion. Preserve function metadata, return values, original exceptions and cancellation. Collector telemetry exceptions are isolated with safe constant diagnostics, including when storage initialization or diagnostics fail.
Edge Cases to Handle: nested sync/async combinations, gather concurrency, concurrent roots, propagated context into worker threads, recursion, repeated usage calls, no active span, invalid usage, failed argument binding, custom/circular payloads, awaited vs detached children, root closure races, DB busy/unwritable/closed/failing initialization, hostile repr, and exception during persistence. Do not trace generator consumption implicitly or accidentally catch the host function as a telemetry failure.
Verification Commands: uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_collector.py tests/test_storage.py; git diff --check. Assert a numerical usage example (root 2/3 + child 5/7 => trace 7/10, total 17; root still 2/3), context restoration, and identical return/exception identity under injected persistence failure. Use events/barriers rather than timing sleeps.
Do not touch unrelated files or add dependencies. Report verified behavior and stop before 2.3.
```

### Prompt 2.3 — Defensive JSONL Adapters

```markdown
Implement only TraceGuard Prompt 2.3 after 2.2 passes. Read STATE.md and prompts.md C3-C5.

Files to Read: src/traceguard/models.py, scrubber.py, storage.py, and collector's normalization/usage conventions.
Files to Create/Modify: src/traceguard/adapters/__init__.py, otlp_json.py, gemini_cli.py, codex_cli.py, tests/test_adapters.py. The package initializer is the shared helper/type surface; no extra framework/module.
Exact Function/API/Schema Contracts: C5 parse_lines/get_adapter signatures, format-specific accepted event shapes and canonical TraceBundle output. First lock representative synthetic fixtures in tests for each listed event type; cite producer-version provenance if a real sanitized fixture is available, otherwise label support fixture-verified only. Implement line-by-line parsing, bounded session accumulation, safe warning callback, specific JSON/validation catches, parent/link normalization, event update reconciliation, and stable hash identities. Do not silently assume Gemini and Codex use the same schema.
Edge Cases to Handle: blank lines/BOM/CRLF, malformed JSON between valid events, JSON scalar/array, oversized lines, unsupported event, missing session/trace/span IDs, sorted-key differences, multiple sessions/turns, unfinished EOF, timestamp/usage alias differences, string nanoseconds, orphan tools/parents, tool errors, and repeated item updates. Compute missing-ID digest from canonical content in memory; no path/line/current-time identity. Normalize an incomplete import truthfully and never invent user input.
Verification Commands: uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_adapters.py tests/test_collector.py; git diff --check. Ingest each parsed fixture twice through real temp SQLite, assert zero new rows and unchanged saved review on the second pass; move/rename input and reorder object keys without changing IDs. Capture warnings and assert no raw payload/secret appears. Assert span usage is not double-counted.
Do not touch unrelated files or add dependencies. Report accepted shapes/unsupported shapes and stop before 2.4.
```

### Prompt 2.4 — Fifteen Offline Demo Traces

```markdown
Implement only TraceGuard Prompt 2.4 after 2.3 passes. Read STATE.md and prompts.md C3/C5/C6 eligibility rules.

Files to Read: src/traceguard/models.py, storage.py, scrubber.py; tests/test_adapters.py storage fixtures.
Files to Create/Modify: src/traceguard/seed.py, tests/test_adapters.py (seed tests).
Exact Function/API/Schema Contracts: seed_demo(storage: Storage) -> IngestResult creates exactly 15 fixed-ID, fixed-time realistic C5 demos through storage, including GOOD/BAD/unreviewed states, tool/retrieval spans, error/latency cases, and at least three valid BAD corrections/rule sets. Original BAD outputs must actually violate the matching rule; corrections must satisfy all rules. Seed only newly inserted reviews and keep aggregates coherent.
Edge Cases to Handle: second run, partially seeded DB, user-edited existing review, empty DB, no keys, Unicode/PII examples, malformed or sensitive-looking demo text, interrupted insertion, and DB errors. Expose failures honestly; do not pretend partial insertion is complete. Demos never import/call providers and never rely on current date/random IDs.
Verification Commands: uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_adapters.py; git diff --check. Assert 15 inserted initially, then 0 inserted/15 duplicates; compare two fresh seeded DBs modulo storage-created metadata, preserve a manual review edit, and prove no network call occurs with provider/HTTP transports instrumented to fail.
Do not touch unrelated files, create a CLI prematurely, or add dependencies. Report demo composition and counts; stop before 2.5.
```

### Prompt 2.5 — Phase Audit, Gap Completion & Handoff

```markdown
Audit and finish TraceGuard Phase 2. Read STATE.md, prompts.md C3-C5, Phase 2's checklist, and every changed collector/adapter/seed/package/test scope.
Files to Create/Modify: Phase 2 files/tests and defective prerequisite files/tests only, plus STATE.md.
Audit P2-A through P2-F: sync/async and host exception transparency, concurrent context boundaries, exact usage totals, arbitrary-object privacy, bounded JSONL warnings, stable identity/re-ingestion, complete accepted event coverage, and 15 truthful offline demos. Verify performance through bounded buffers/timeouts and UX through actionable sanitized diagnostics. Check AI slop: dead code, TODO placeholders, hardcoded paths, missing error handling, unguarded except Exception, broken types, untested branches, and falsely claimed real-producer compatibility.
If ANY gap exists, write a concise fix plan, implement remaining fixes immediately, and rerun targeted tests then C1 PY/UI/hygiene gates. Broad collector guards must be documented, narrow in purpose, and tested with failures; they must not swallow user errors or BaseException.
Update STATE.md under 60 lines with completed files, exact verified commands/test counts, SDK signatures/token ownership, accepted adapter shapes/ID rules, seed composition, caveats, and next prompt 3.1.
Output criterion/evidence/PASS-or-FAIL table and GO / NO-GO for a fresh Phase 3 chat. Stop; no future-phase implementation or commit/push.
```

## Phase 3 — Three-Level Eval Engine

**Exit checklist P3:** P3-A judge evidence includes all required payload fields within limits; P3-B explicit provider eligibility/failover/timeouts/error handling and rubric/trace provenance; P3-C BAD/FAIL-positive calibration has correct golden metrics and null/warning edges; P3-D fixture tests prove original failure and corrected success with zero calls; P3-E live hook and dataset exports validated safely; P3-F mocked/offline full PY/UI/hygiene gates and handoff pass.

### Prompt 3.1 — Prior-Phase Audit

```markdown
Start a new chat for TraceGuard Phase 3. Read STATE.md and prompts.md C0-C6, Phase 2's exit checklist, and Phase 3's checklist. Inspect only collector.py, adapters/* named files, seed.py, package exports, relevant models/storage scopes, and tests/test_collector.py/test_adapters.py.
Run C1 PY/UI/hygiene gates. Independently verify every P2-A through P2-F criterion, including failure-injected host transparency, concurrency/usage totals, stable content IDs with missing source IDs, malformed-line recovery, preserved human review, and exactly 15 no-network demos. Recheck provider caveats from C0 without issuing generation calls.
If any prior-phase check fails or contract is missing, fix it FIRST in the owning file/tests and re-verify before building evals. No extra dependencies or unrelated refactors.
Output a concise Audit Pass/Fail table with actual commands/counts/evidence. Confirm readiness for Prompt 3.2 or NO-GO with exact blockers; stop.
```

### Prompt 3.2 — Bounded, Provenance-Aware LLM Judge

```markdown
Implement only TraceGuard Prompt 3.2 after 3.1 passes. Read STATE.md and prompts.md C0/C2/C3/C6.

Files to Read: src/traceguard/config.py, models.py, scrubber.py, storage.py judge fields; official SDK signatures for installed versions only as needed.
Files to Create/Modify: src/traceguard/evals/__init__.py, src/traceguard/evals/judge.py, tests/test_evals.py (judge tests).
Exact Function/API/Schema Contracts: C6 build_judge_payload/judge_trace, normalization/rubric_hash/trace_hash, bounded structured PASS/FAIL parsing, explicit remote enablement, Gemini->Groq->Ollama order, no automatic model substitution, null verdict on unavailability, safe codes and client cleanup. Use official google-genai and groq only, HTTPX for loopback Ollama /api/chat with stream=false. Model preflight evidence is a configuration prerequisite, not a claim of billing enforcement. Preserve required example defaults and handle known-unavailable endpoints explicitly.
Edge Cases to Handle: each span's bounded input_payload/output_payload/attributes actually visible; large retrieved context/tool args; rubric overhead within total cap; prioritization/omission markers; prompt injection; provider 401/403/404/429/5xx, timeouts/transports, missing keys, all providers disabled, missing Ollama model, redirects, invalid/non-JSON/schema-wrong responses, empty/long reasons, cancellation, resolved-model mismatch, and deadline exhaustion. Catch only C6 error families; no broad Exception masking code bugs. One call per provider, no hidden SDK retries.
Verification Commands: uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_evals.py; git diff --check. Mock SDK/HTTP transports; assert exact attempted provider order/counts, no calls by default, payload redaction/bounds, retained tool evidence, deterministic hashes, scrubbed diagnostics, and no fabricated PASS. No live API calls or credentials required.
Do not touch unrelated files or add dependencies. Report offline tests/provider limitations; stop before 3.3.
```

### Prompt 3.3 — Calibration with Explicit Positive Class

```markdown
Implement only TraceGuard Prompt 3.3 after 3.2 passes. Read STATE.md and prompts.md C3/C6 calibration contracts.

Files to Read: src/traceguard/models.py calibration/report shapes, storage.py review/run retrieval, evals/judge.py hash logic.
Files to Create/Modify: src/traceguard/evals/calibration.py, tests/test_evals.py (calibration tests).
Exact Function/API/Schema Contracts: implement pure calibrate(pairs: Sequence[CalibrationPair]) -> CalibrationReport and a typed cohort selector using stored TraceDetail values. Human BAD/Judge FAIL positive; exact C6 formulas, null undefined metrics, sample warnings, exclusion counts, latest successful nonstale run per trace, deterministic tie-break by created_at then id. Separate rubric/provider/requested/resolved-model cohorts; corrected output is not judged evidence. Cohort selection must never issue provider requests.
Edge Cases to Handle: zero rows, all GOOD, all BAD, all PASS, all FAIL, TP+FN=0, TN+FP=0, TP+FP=0, F1 denominator=0, 1-p_e=0, duplicate runs, failed runs, unlabeled traces, changed evidence, mixed cohorts, tiny/imbalanced samples, and nonfinite output rejection. No unrequested metric smoothing or changed formulas.
Verification Commands: uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_evals.py; git diff --check. Assert C6's TP=8/FN=2/TN=9/FP=1 golden case numerically with pytest.approx and show expected/actual metric values. Assert warnings and JSON nulls for undefined cases. Block all network transports during calibration tests.
Do not touch unrelated files or add dependencies. Report counts and formula evidence; stop before 3.4.
```

### Prompt 3.4 — Dual-Mode Pytest and Golden Dataset Export

```markdown
Implement only TraceGuard Prompt 3.4 after 3.3 passes. Read STATE.md and prompts.md C3/C6/C8 export contracts.

Files to Read: src/traceguard/models.py, scrubber.py, storage.py, seed.py; existing tests/test_evals.py.
Files to Create/Modify: src/traceguard/evals/exporter.py, tests/test_evals.py (export tests), tests/generated/test_traceguard_regressions.py (small sanitized generated example from seed data).
Exact Function/API/Schema Contracts: C6 validate_rules/export_tests/export_dataset, shared post-scrub eligibility, stable ExportReport, deterministic portable test generation, UTF-8 golden JSONL, atomic file writing, and safe overwrite behavior exposed to callers. Fixture mode makes zero API/target calls, requires every corrected-output rule passing AND at least one original BAD content rule failing. Live mode resolves only explicit TRACEGUARD_TARGET through importlib, executes sync/async fn(user_input), requires string output, asserts all rules and optional elapsed latency. No eval/exec of trace strings or runtime TraceGuard imports in generated tests.
Edge Cases to Handle: zero rules/corrections/eligible records, contradictory/empty rules, original already passing, nontext original, scrub-induced rule changes, multiline/quotes/backslashes/Unicode/code-like text, deterministic names without raw IDs, invalid hook/module/function, noncallable/async target, target exception/nonstring output, latency fail, unwritable target, existing file, and interrupted export cleanup. Fixture mode never asserts a live-latency promise or silently skips a case that should fail.
Verification Commands: uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_evals.py tests/generated/test_traceguard_regressions.py; git diff --check. In temp directories run generated pytest in subprocesses with TRACEGUARD_TARGET explicitly removed for fixture tests; provide temporary safe passing/failing sync/async targets for live tests. Assert expected subprocess pass AND failure codes, no accidental real network calls, standalone portability, valid JSONL, byte-for-byte deterministic output, and no leftover temp files.
Do not touch unrelated files or add dependencies. Report actual mode-specific results; stop before 3.5.
```

### Prompt 3.5 — Phase Audit, Gap Completion & Handoff

```markdown
Audit and finish TraceGuard Phase 3. Read STATE.md, prompts.md C0/C3/C6, Phase 3's checklist, and every eval/generated-test/test scope changed this phase.
Files to Create/Modify: Phase 3 files/tests and defective prerequisite files/tests only, plus STATE.md.
Audit P3-A through P3-F: actual judge evidence visibility/budgets/privacy; exact model/rubric/trace provenance; specific API failures and finite call budget; all calibration formulas/undefined cases/adequacy warnings; fixture regression detection; live-hook semantics and latency; safe deterministic dataset/test serialization. Verify useful diagnostics and truthful provider limitations. Check AI slop: dead code, TODO placeholders, hardcoded paths, missing error handling, unguarded except Exception, broken types, untested branches, and mocked results represented as live proof.
If ANY gap exists, write a concise fix plan, implement remaining fixes immediately, then rerun targeted tests and C1 PY/UI/hygiene gates. Include generated tests in the full suite with TRACEGUARD_TARGET unset. Show expected/actual golden calibration metrics and deliberate live-target failure evidence; never alter formulas or weaken assertions.
Update STATE.md under 60 lines with completed files, exact commands/test counts, eval signatures/cohort/hash contracts, dual-mode behavior, provider availability caveats, and next prompt 4.1. Tests stay offline; optional live evidence is explicitly separate and requires permitted configuration.
Output criterion/evidence/PASS-or-FAIL table and GO / NO-GO for a fresh Phase 4 chat. Stop; no commit/push.
```

## Phase 4 — FastAPI Backend & Typer CLI

**Exit checklist P4:** P4-A exact C7 routes/status/envelopes and validation; P4-B localhost CORS/Host/Origin/body/static-file protections; P4-C all seven CLI commands and clean help/exit behavior; P4-D reviews/judges/calibration/exports use shared services; P4-E lifecycle/offline doctor/idempotent ingest/UI missing-build behavior tested; P4-F full PY/UI/hygiene gates and compact handoff pass.

### Prompt 4.1 — Prior-Phase Audit

```markdown
Start a new chat for TraceGuard Phase 4. Read STATE.md and prompts.md C0-C3/C6-C8, Phase 3's exit checklist, and Phase 4's checklist. Inspect only evals/*.py named modules, tests/test_evals.py, generated tests, and their model/storage/config dependencies.
Run C1 PY/UI/hygiene gates with TRACEGUARD_TARGET removed from the test process environment. Independently verify every P3-A through P3-F criterion: bounded real payload fields, specific failover errors/no hidden retries, hash provenance, exact BAD/FAIL formulas with zero denominators, standalone dual-mode regressions, and golden JSONL. Confirm no API keys were required or called.
If any prior-phase check fails or contract is missing, repair it FIRST and re-verify before implementing server/CLI. No unrelated edits or unrequested dependencies.
Output a concise Audit Pass/Fail table with actual counts/evidence. Confirm readiness for Prompt 4.2 or NO-GO with blockers; stop.
```

### Prompt 4.2 — Local API, Reviews, and Safe Static Serving

```markdown
Implement only TraceGuard Prompt 4.2 after 4.1 passes. Read STATE.md and prompts.md C2-C3/C7.

Files to Read: src/traceguard/config.py, models.py, storage.py; ui/vite.config.ts and built ui/dist/index.html; existing tests/test_server_cli.py.
Files to Create/Modify: src/traceguard/server.py, tests/test_server_cli.py (API/static/security tests).
Exact Function/API/Schema Contracts: C7 create_app/lifespan ownership and routes GET health/list/detail, POST ingest, PUT review; all response models/status/error envelopes. Initialize owned storage in lifespan, run sqlite operations off event loop, scrub before persistence, enforce stable pagination and request bounds. Add loopback Host/Origin enforcement, explicit CORS, JSON content-type/body cap, security headers, local static serving with safe HTML-only SPA fallback, and missing-build API availability. Do not add eval routes until 4.3.
Edge Cases to Handle: malicious Host/Origin including null, absent Origin for CLI, preflight and actual simple cross-origin requests, no Content-Length/oversize streamed body, invalid JSON and schema with sensitive fields, unknown API routes, encoded traversal/symlink escape/missing assets, nested SPA route, absent dist, filenames with spaces, arbitrary launch cwd, shutdown with injected vs owned store, conflicting trace ID, and bounded query/selection. No raw FastAPI validation payloads in errors.
Verification Commands: uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_server_cli.py; pnpm --dir ui build; git diff --check. Use TestClient as a lifespan context; test nonallowed origins cause rejection/no mutation (not merely missing CORS headers), content types, API/static precedence, and a real built asset served from a temporary app configuration.
Do not touch unrelated files or add dependencies. Report route/security results; stop before 4.3.
```

### Prompt 4.3 — Judge, Calibration, and Export Endpoints

```markdown
Implement only TraceGuard Prompt 4.3 after 4.2 passes. Read STATE.md and prompts.md C3/C6-C7.

Files to Read: src/traceguard/server.py, models.py, storage.py; evals/judge.py, calibration.py, exporter.py; tests/test_evals.py fixtures.
Files to Create/Modify: src/traceguard/server.py, tests/test_server_cli.py (eval-route tests).
Exact Function/API/Schema Contracts: remaining C7 routes POST judge, GET calibration, POST export/tests and export/dataset. Persist one terminal JudgeRun with rubric/trace hashes; 503 contains sanitized error plus terminal run. Calibration is stored-data-only and explicitly cohort-filtered. Exports call shared C6 validation/serialization, return downloadable bytes and counts, accept selected IDs but never output paths/targets. Reject duplicate/oversize/unknown selection as specified; null means all eligible BAD reviews. Reuse exporter core through in-memory rendering or managed temporary files, never a shared fixed export path.
Edge Cases to Handle: missing/unreviewed traces, no providers, provider rate limit/malformed response, unexpected internal errors without data leakage, concurrent judge requests, stale evidence, unresolved model cohort, tiny calibration cohort, nonexportable/zero selected records, malicious filename/content, interrupted request/temp cleanup, and raw output carrying secrets. No response changes to locked frontend types without coordinated contract fixes.
Verification Commands: uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_server_cli.py tests/test_evals.py; git diff --check. Mock only provider boundaries; use real storage and export generation, execute downloaded fixture tests, parse downloaded JSONL, and assert calibration routes never cause network calls. Verify 200/404/422/503 envelopes and terminal run persistence.
Do not touch unrelated files or add dependencies. Report actual tests and stop before 4.4.
```

### Prompt 4.4 — Complete Typer Command Surface

```markdown
Implement only TraceGuard Prompt 4.4 after 4.3 passes. Read STATE.md and prompts.md C1-C2/C5-C8.

Files to Read: src/traceguard/config.py, storage.py, adapters/__init__.py, seed.py, server.py, evals/*.py named public interfaces; pyproject.toml.
Files to Create/Modify: src/traceguard/cli.py, pyproject.toml (console entry), uv.lock only if metadata requires refresh, tests/test_server_cli.py (CLI tests).
Exact Function/API/Schema Contracts: all seven C8 commands: ingest, ui, calibrate, export-tests, export-dataset, seed, doctor, plus the root --db option. Use existing services, explicit dotenv loading, exact flags/defaults/exit codes, bounded safe stderr warnings and machine-readable JSON where specified. Typer --help imports safely without initializing DB/providers. UI starts uvicorn on loopback, supports --no-open, and reports missing build. Doctor offline checks and opt-in --ping follow C8, including model caveats and sanitized key-presence reporting.
Edge Cases to Handle: stdin/UTF-8 BOM/paths with spaces/Windows, all-malformed vs partially valid JSONL, repeated imports, write conflict/partial progress, no exportable reviews, existing export file without --force, unwritable output, absent UI, missing keys/Ollama, invalid public host, unavailable DB, missing rubric, calibration with/without --run-judge, KeyboardInterrupt/port in use, and proper store/client cleanup on every path. --run-judge does not bypass remote enablement; default calibration is offline.
Verification Commands: uv sync --extra dev; uv run --no-sync traceguard --help; uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_server_cli.py; git diff --check. Use Typer CliRunner with isolated tmp paths/env; cover every command's help, happy/error exit, seed twice, ingest twice, export subprocess test, dataset parse, and doctor transport spies. Avoid opening a real browser or binding a public interface in tests.
Do not touch unrelated files or add dependencies. Report command/exit-code coverage and stop before 4.5.
```

### Prompt 4.5 — Phase Audit, Gap Completion & Handoff

```markdown
Audit and finish TraceGuard Phase 4. Read STATE.md, prompts.md C2-C3/C6-C8, Phase 4's checklist, and every changed server/CLI/packaging/test scope.
Files to Create/Modify: Phase 4 files/tests and defective prerequisite files/tests only, plus STATE.md.
Audit P4-A through P4-F: every C7 route and C8 command exists with correct types/status/exit behavior; schema errors and logs are private; CORS plus actual Origin/Host defenses; bounded bodies/queries/deadlines; lifecycle/threadpool use; safe built SPA/API fallback; usable CLI help/doctor warnings; no hidden provider calls. Check AI slop: dead code, TODO placeholders, hardcoded paths, missing error handling, unguarded except Exception, broken types, untested branches, and duplicated divergent business rules.
If ANY gap exists, write a concise fix plan, implement remaining fixes immediately, and rerun targeted tests then C1 PY/UI/hygiene gates. Exercise an isolated local CLI sequence seed -> doctor -> export-tests -> exported pytest -> export-dataset using a temporary DB and no keys; record real command output/counts. A missing UI check is repaired by the local build, never suppressed.
Update STATE.md under 60 lines with completed files, exact commands/test counts, route/error/CLI contracts, static path/launch behavior, provider caveats, and next prompt 5.1.
Output criterion/evidence/PASS-or-FAIL table and GO / NO-GO for a fresh Phase 5 chat. Stop; no commit/push or UI feature implementation.
```

## Phase 5 — Zero-CDN Single-Pane Reviewer UI

**Exit checklist P5:** P5-A typed API consumes actual backend contracts with abort/error handling; P5-B responsive 3-column reviewer/waterfall with bounded scrolling; P5-C durable GOOD/BAD reviews, golden editor, L1 chips, and unsaved-work guard; P5-D keyboard focus/IME/Cmd-Ctrl+Enter behavior proven; P5-E calibration/judge/export states are truthful and assets fully local; P5-F browser evidence, performance measurements, PY/UI/hygiene gates, and compact handoff pass.

### Prompt 5.1 — Prior-Phase Audit

```markdown
Start a new chat for TraceGuard Phase 5. Read STATE.md and prompts.md C0-C3/C6-C8, Phase 4's exit checklist, and Phase 5's checklist. Inspect only server.py/cli.py public routes/options, models.py response shapes, tests/test_server_cli.py, and the existing UI scaffold.
Run C1 PY/UI/hygiene gates and uv run --no-sync traceguard --help. Independently verify every P4-A through P4-F criterion, including live TestClient JSON shapes, saved review round trip, export bytes, doctor default offline behavior, Origin/Host rejection, loopback bind, and SPA/API routing. Do not code against guessed backend fields.
If any prior-phase check fails or contract is missing, fix it FIRST in its owning file/tests and re-verify. Do not introduce UI state for an unimplemented backend capability. No unrelated edits or new dependencies.
Output a concise Audit Pass/Fail table with actual evidence/counts and a short confirmed API-to-UI type mapping. Confirm readiness for Prompt 5.2 or NO-GO with blockers; stop.
```

### Prompt 5.2 — Typed API Client and Trace Navigation

```markdown
Implement only TraceGuard Prompt 5.2 after 5.1 passes. Read STATE.md and prompts.md C3/C7-C8.

Files to Read: src/traceguard/models.py response/input shapes; server.py routes; ui/src/App.tsx, styles.css; ui/tsconfig.json.
Files to Create/Modify: ui/src/types.ts, ui/src/api.ts, ui/src/components/TraceList.tsx, ui/src/App.tsx (wire list selection), tests/test_e2e.py (initial browser list tests). App wiring is a small integration edit for this slice.
Exact Function/API/Schema Contracts: mirror canonical snake_case TypeScript interfaces/unions and implement dependency-free runtime guards for JSON responses; unknown input never becomes unchecked any/cast. API functions cover C7 routes using relative /api paths, typed error codes including judge 503 run, AbortSignal, safe download handling, and no secrets. TraceList typed props: items, selectedTraceId, loading/error, pagination/filter state and typed callbacks; render source/status/label/latency/token metadata and empty/loading/retry states. App owns selected trace/query state; abort/ignore stale list/detail responses.
Edge Cases to Handle: no traces, server unavailable, malformed response, rapid selection/filter changes, deleted/unknown trace, long names, zero tokens, incomplete latency, pagination boundaries, duplicate effects in StrictMode, and error messages with hostile markup. Keep current selection stable where valid and no unhandled promise rejection.
Verification Commands: pnpm --dir ui typecheck; pnpm --dir ui build; uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_server_cli.py tests/test_e2e.py; git diff --check. Add a Python Playwright fixture in test_e2e.py that starts the real app with temp seeded SQLite and built dist on an ephemeral loopback port, waits for health by condition, and always cleans up. Provision Chromium through C1 only if missing. Verify actual list/filter/pagination/error behavior; no sleep-based readiness or fake fixtures labeled end-to-end.
Do not touch unrelated files or add dependencies. Report browser/server evidence and stop before 5.3.
```

### Prompt 5.3 — Span Waterfall and Single-Screen Layout

```markdown
Implement only TraceGuard Prompt 5.3 after 5.2 passes. Read STATE.md and prompts.md C3/C8.

Files to Read: ui/src/types.ts, api.ts, App.tsx, components/TraceList.tsx, styles.css; tests/test_e2e.py fixtures.
Files to Create/Modify: ui/src/components/SpanWaterfall.tsx, ui/src/App.tsx, ui/src/styles.css, tests/test_e2e.py (waterfall/layout cases).
Exact Function/API/Schema Contracts: SpanWaterfall typed props accept spans and selectedSpanId/onSelect; derive timing relative to trace start, indent by actual parent links, show duration/status/own tokens and scrubbed input/output/attributes for selected span. Stable ordering, accessible rows/buttons, local Lucide icons, clear incomplete/error states. App provides desktop three-pane 100vh/100dvh grid with independent scrolling and min-width/min-height constraints; narrow widths use accessible pane tabs/stacking. Reserve the third pane for the real review slice without fake controls.
Edge Cases to Handle: zero-duration spans (minimum visible marker without falsifying label), equal timestamps, unfinished spans, out-of-order/forest data, corrupted cycle defense, child range beyond trace range, long/unbroken JSON strings, many spans, no selected span, empty trace, 320px phone width, 1440px desktop, keyboard focus, reduced motion, and body overflow. Render text safely; no HTML interpretation or remote fonts/assets.
Verification Commands: pnpm --dir ui typecheck; pnpm --dir ui build; uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_e2e.py; git diff --check. Browser tests assert computed pane scrolling/body overflow, selected payload content, actual child timing/labels, and responsive accessibility at desktop and narrow widths. Inspect screenshots for clipping/focus/readability; use temporary artifacts and do not commit screenshots.
Do not touch unrelated files or add dependencies. Report observable layout evidence and stop before 5.4.
```

### Prompt 5.4 — Golden Review, Rules, Keyboard, and Calibration

```markdown
Implement only TraceGuard Prompt 5.4 after 5.3 passes. Read STATE.md and prompts.md C3/C6-C8.

Files to Read: ui/src/types.ts/api.ts, components/TraceList.tsx/SpanWaterfall.tsx, App.tsx, styles.css; server.py review/judge/export/calibration routes.
Files to Create/Modify: ui/src/components/ReviewPane.tsx, ui/src/App.tsx, ui/src/styles.css, tests/test_e2e.py (review/keyboard/eval cases). Edit api.ts/types.ts only for proven contract corrections and report them.
Exact Function/API/Schema Contracts: typed ReviewPane props for detail, draft ReviewInput, busy/errors and typed change/save/judge/export callbacks. Implement GOOD/BAD, notes, inline corrected_output, editable literal must_contain/must_not_contain chips, optional latency, rule violations/export eligibility, and persisted save feedback. Consume server-scrubbed saved state. Explicit judge action collects rubric, shows remote notice when enabled, and displays unavailable/failure/success states. Select an actual rubric/provider/model/resolved-model cohort from stored runs for the calibration badge; show N/sample warnings/N/A without fabricated precision. Export selected eligible trace as a browser download.
Implement exact C8 J/K/G/B/E and Cmd/Ctrl+Enter semantics, ancestor contentEditable/INPUT/TEXTAREA/SELECT/composition/modifier guards, listener cleanup, and single-save behavior. Unsaved changes use accessible Save/Discard/Cancel before selection changes; saving failure retains the draft. Use real accessible controls rather than global shortcuts as the only path.
Edge Cases to Handle: edits during save, rapid navigation/late responses, save conflict/error, stale detail/calibration request, empty corrections/rules, server-redacted rule changes, review label changes, no judge runs, provider unavailable, tiny cohort, export 422, composition, uppercase keys, nested contentEditable children, and focused textarea with Cmd/Ctrl+Enter. No background provider requests or silent loss of unsaved work.
Verification Commands: pnpm --dir ui typecheck; pnpm --dir ui build; uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_e2e.py tests/test_server_cli.py; git diff --check. Playwright must save/reload and confirm durable SQLite review, assert J/K/G/B/E inside each focus type leave selection/label unchanged, and assert Cmd/Ctrl+Enter saves from editable controls. Verify unsaved navigation decisions, disabled/error/loading states, rule chips, calibration warnings, and downloaded regression content against real endpoints; provider responses may be mocked at SDK boundary only.
Do not touch unrelated files or add dependencies. Report actual interactions/counts and stop before 5.5.
```

### Prompt 5.5 — Phase Audit, Gap Completion & Handoff

```markdown
Audit and finish TraceGuard Phase 5. Read STATE.md, prompts.md C0/C3/C6-C8, Phase 5's checklist, and every modified UI/browser-test scope.
Files to Create/Modify: Phase 5 files/tests and defective prerequisite files/tests only, plus STATE.md.
Audit P5-A through P5-F: exact typed API guards; actual three-column/100vh and responsive layout; readable waterfall; durable review/golden/rules; all focus/IME/keyboard/unsaved-work behaviors; truthful provider/calibration/export states; accessible labels/focus/status; system fonts and bundled icons/CSS. Check AI slop: dead code, TODO placeholders, hardcoded paths, missing error handling, unguarded except Exception, broken types, untested branches, dummy buttons, stale closures, and fabricated demo/metric claims.
If ANY gap exists, write a concise fix plan, implement remaining fixes immediately, and rerun targeted tests followed by C1 PY/UI/hygiene gates. Browser tests use the built production bundle and actual temp DB. Intercept every request: allow only the ephemeral loopback app origin, deny and count all other origins, and verify full navigation/review still works with zero external requests. Ignore browser-extension noise only if the clean automated browser independently proves the result.
Measure 30 cold-cache and 30 warm-cache navigations with the 15 seed traces. Report navigation-to-reviewer-ready p50/p95, HTML/asset timings, FCP, hardware/runtime, and cache conditions separately. C0's target is reviewer-ready p95 <50 ms in both groups; a faster asset response alone does not satisfy it. Use browser timing marks and observable readiness, not a guessed estimate. Inspect desktop/mobile screenshots and browser console/network errors. Fix causes within scope; if the target remains unmet, retain NO-GO and the measured limitation until explicitly accepted by the user.
Update STATE.md under 60 lines with completed files, exact commands/test counts, browser evidence, keyboard contract, measured performance, remaining platform/provider caveats, and next prompt 6.1. Output criterion/evidence/PASS-or-FAIL table and GO / NO-GO for a fresh Phase 6 chat. Stop; no commit/push.
```

## Phase 6 — E2E Integration, Security & Cross-Platform Hardening, CI & README

**Exit checklist P6:** P6-A real complete capture/ingest/review/judge/calibrate/export/pytest pipeline; P6-B secret/XSS/CORS/Host/path/body/concurrency defenses and offline behavior; P6-C portable source-install/runtime and explicit OS evidence; P6-D valid workflow with editable dev install, Ruff, pytest, frozen UI build, and no live APIs; P6-E concise accurate README with both modes/limitations; P6-F all required gates, measured offline performance, final clean scope, and complete compact handoff.

### Prompt 6.1 — Prior-Phase Audit

```markdown
Start a new chat for TraceGuard Phase 6. Read STATE.md and prompts.md C0-C8, Phase 5's exit checklist, and Phase 6's checklist. Inspect only relevant ui/src types/API/components/App/styles, server static integration, and tests/test_e2e.py scopes plus prior named contracts.
Run C1 PY/UI/hygiene gates. Independently verify every P5-A through P5-F criterion using the production bundle: durable review, exact editable-focus shortcuts, accessible responsive panes, zero external requests, truthful calibration/exports/provider errors, measured cold/warm reviewer-ready performance, and no console failures. Read measurements as evidence tied to the tested machine, not universal guarantees.
If any prior-phase check fails or contract is missing, fix it FIRST in its owning file/tests and re-verify before Phase 6 hardening/CI/docs. No unrelated feature work or dependencies.
Output a concise Audit Pass/Fail table with actual browser/test/performance evidence. Confirm readiness for Prompt 6.2 or NO-GO with precise blockers; stop.
```

### Prompt 6.2 — Full Integration and Adversarial Security Proof

```markdown
Implement only TraceGuard Prompt 6.2 after 6.1 passes. Read STATE.md and prompts.md C0-C8.

Files to Read: only public integration boundaries in collector.py, adapters/__init__.py and three adapters, storage.py, server.py, cli.py, evals/*.py, and the existing named tests.
Files to Create/Modify: tests/test_e2e.py, tests/test_server_cli.py, tests/test_evals.py. If a reproduced gap requires an implementation repair, edit only its owning named module plus its regression test and record that file explicitly; no speculative refactor.
Exact Function/API/Schema Contracts: one temp-DB pipeline collects nested sync/async SDK spans; ingests each adapter twice; reviews actual traces through HTTP/browser; judges original evidence with mocked provider transports; calibrates a fixed cohort with golden numeric expectations; downloads both exports; runs generated fixture pytest without TRACEGUARD_TARGET; and verifies live-hook passing/failing sync/async targets separately. Restart the server against the same DB and verify durability. Assert real row changes/counts and original BAD guardrail failure, not merely HTTP 200.
Edge Cases to Handle: payload/key/PII injection through SDK/adapters/API/reviews/judge rubric/reason and exports; XSS in trace names/output/rules; raw DB/WAL/export/response/log leak checks; hostile Origin/Host/CORS/preflight/simple requests; oversize/chunked body; traversal/symlink/static API collisions; unavailable DB/provider; concurrent root/pool use; canceled requests; missing UI; and corrupt adapter records. Use synthetic secret canaries and compare exact originals; inspect stdout/stderr without dumping confidential data. Browser script-injection probes must remain inert text under production CSP.
Verification Commands: pnpm --dir ui typecheck; pnpm --dir ui build; uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_e2e.py tests/test_server_cli.py tests/test_evals.py; git diff --check. Provider mocks sit at SDK/HTTP boundaries; real SQLite/server/browser/export subprocesses remain real. WAN-disabled browser navigation/review must pass; no real API keys or paid endpoints. Clean up only owned servers/temp files and assert no leaked handles/processes.
Do not touch unrelated files or add dependencies. Report supported proof and exact limitations; stop before 6.3.
```

### Prompt 6.3 — Cross-Platform Runtime and Free CI

```markdown
Implement only TraceGuard Prompt 6.3 after 6.2 passes. Read STATE.md and prompts.md C0-C2/C7-C8 plus Phase 6's checklist.

Files to Read: pyproject.toml/uv.lock, ui/package.json/pnpm-lock.yaml/vite.config.ts, config.py path handling, cli.py launch/exit handling, server.py static path resolution, storage.py handle cleanup, tests/test_server_cli.py/test_e2e.py.
Files to Create/Modify: .github/workflows/traceguard-evals.yml, tests/test_server_cli.py, tests/test_e2e.py. Repair config.py/cli.py/server.py/storage.py only for reproduced cross-platform defects, with matching tests; no new abstractions/services.
Exact Function/API/Schema Contracts: valid GitHub Actions YAML for push/pull_request, read-only contents permission, bounded job timeout/concurrency, and no secrets/provider calls. Use checkout, setup-python, astral-sh/setup-uv, pnpm/action-setup, and setup-node at verified supported action revisions. Configure Python 3.11 and a currently supported newer version compatible with the lock, macOS/Linux/Windows jobs, and Node/pnpm from package metadata. Use a small include matrix (Linux both Python versions, macOS and Windows one each). Pin third-party action revisions when practical and record what was validated; do not invent SHAs.
CI must use uv venv then uv pip install -e ".[dev]" for the explicitly requested editable dev install, and execute uv run --no-sync ruff check src tests plus uv run --no-sync pytest -v tests/. Also uv sync --frozen --extra dev to verify/install exact locked versions before checks; keep editable package installation intact. Use pnpm --dir ui install --frozen-lockfile and pnpm --dir ui build before server/browser tests. Provision Playwright Chromium (Linux system dependencies via supported install --with-deps); Windows/macOS use their supported install command. No shell activation, POSIX-only env assignment, awk/sed assumptions, npm/yarn, Docker, API keys, target hook, or model downloads. Use YAML env for test variables.
Edge Cases to Handle: spaces/Unicode paths, alternate cwd, HOME differences, Windows file replacement/locking/cleanup, ephemeral port races, IPv6 formatting, console entry discovery, subprocess timeouts, and platform-specific browser prerequisites. Verify E2E subprocesses terminate in finally. CI runs no remote judging/live target code. Hosted Actions availability/cost depends on repository/account; local checks remain free and authoritative. Do not create paid runners or publish workflow changes.
Verification Commands: C1 PY/UI/hygiene gates; uv run --no-sync python -c "import pathlib,yaml; yaml.safe_load(pathlib.Path('.github/workflows/traceguard-evals.yml').read_text())". Additionally validate workflow jobs/steps/matrix/env types and required command strings (account for YAML parsers treating on as a boolean unless configured). Exercise source install/CLI from a directory with spaces and an alternate cwd. Report each OS as actually run, CI-configured/not run, or blocked; writing a matrix is not execution evidence.
Do not touch unrelated files or add dependencies. Report validation/results and stop before 6.4.
```

### Prompt 6.4 — Accurate Portfolio README and Reproducible Walkthrough

```markdown
Implement only TraceGuard Prompt 6.4 after 6.3 passes. Read STATE.md and prompts.md C0-C8, actual pyproject/UI scripts, CLI --help, generated tests, workflow, and relevant verified E2E output.

Files to Read: README.md, .env.example, .gitignore, pyproject.toml, ui/package.json, .github/workflows/traceguard-evals.yml, tests/generated/test_traceguard_regressions.py; named implementation scopes only to resolve a factual question.
Files to Create/Modify: README.md, .env.example (clarify comments only), .gitignore (only proven missing private/generated artifact patterns).
Exact Function/API/Schema Contracts: write a concise portfolio-ready README with product purpose, single-process SQLite/SPA architecture, prerequisites and uv/pnpm setup, .env copy instructions for POSIX/PowerShell, seed -> ui -> review -> export-tests -> pytest -> export-dataset walkthrough, minimal working sync/async trace_span and record_usage examples, each accepted ingestion format with fixture-verified compatibility scope, and all seven CLI commands. Include three eval levels, locked BAD/FAIL-positive metrics/adequacy limits, provider opt-in/fallback and current model caveats, and doctor versus doctor --ping.
Explain Fixture Guardrail Mode proves a saved rule catches a saved BAD output with no API calls; Live Target Hook Mode actually runs a trusted user's callable using TRACEGUARD_TARGET, validates output/latency, and may call services chosen by that target. Show uv/pnpm commands only and cross-platform env setup; no marketing claim that fixtures test live behavior. Explain offline local assets, scrubbing limits, loopback threat model, no auth/public hosting, source/editable UI build requirement, data location/privacy, supported API routes, test commands, and measured performance/platform results with their limits. Do not claim provider free-tier availability from a key or guarantee arbitrary PII detection.
Edge Cases to Handle: fresh clone without .env/keys/UI, unavailable required default models, Windows path/quoting, empty export, fixture tests accidentally picking up a user's TRACEGUARD_TARGET, optional Ollama not installed, unsaved reviewer drafts, and user-originated secret strings in docs/examples. README contains no TODOs, invented badges, remote screenshots/fonts, unexecuted success claims, paid-service upsell, or absolute developer-machine paths.
Verification Commands: C1 PY/UI/hygiene gates. Execute the README quickstart commands in an isolated temp DB/output directory using the built app and no keys; confirm all option spellings against traceguard --help/subcommand --help, and exported pytest/dataset outcomes. Test both documented env conventions on available shells; mark unavailable platform runs explicitly. Do not overwrite the user's normal DB or generated file during the walkthrough.
Do not touch unrelated files or add dependencies. Report documentation-backed command evidence and stop before 6.5.
```

### Prompt 6.5 — Final Phase Audit, Gap Completion & Project Handoff

```markdown
Audit and finish TraceGuard Phase 6 and the complete project. Read STATE.md, prompts.md C0-C8/all phase exit checklists, and every file created/modified in Phase 6; inspect relevant earlier implementation scopes for each end-to-end criterion. Do not recursively index or use status prose as proof.
Files to Create/Modify: Phase 6 files/tests/docs and specifically defective prerequisite modules/tests only, plus STATE.md. Amend prompts.md only to document a necessary explicit contract correction consistently. No unrelated features or dependencies.
Audit every P6-A through P6-F criterion and verify earlier exit criteria remain covered: functional SDK/adapters/reviews/three-level eval/export pipeline; secret/PII and local-network boundaries; SQLite WAL/concurrency/migrations; safe generated code; bounded provider calls and truthful availability; zero-CDN responsive reviewer and keyboard behavior; measured performance; valid portable CI; runnable README. Check AI slop across phase changes: dead code, TODO placeholders, hardcoded paths, missing error handling, unguarded except Exception, broken types, untested branches, dummy UI, and fake runtime/provider/platform evidence. Keep the narrow justified scrubber/collector fail-safe guards; do not remove required host isolation merely to eliminate a keyword.
If ANY gap exists, write a concise fix plan, implement the remaining fixes immediately within the owning scope, and rerun targeted tests followed by frozen installs and full C1 PY/UI/hygiene gates. Run uv run --no-sync pytest -v tests/ with TRACEGUARD_TARGET absent and no provider keys; include generated tests and real browser E2E. Recheck production CSP/XSS/CORS/Host, raw DB/WAL/export/log canaries, end-to-end persisted review, failing/passing live-hook probes, and zero external browser requests. Repeat performance measurement only if a new change/failure invalidated prior evidence. Do not hide skips, retry an unstable test until green without diagnosis, or equate CI configuration with remote success.
Update STATE.md under 60 lines with completed files grouped compactly, exact verified commands and real passed/failed/skipped counts, locked schema/interfaces and provider model caveats, actual OS/browser/performance evidence, remaining limitations, and next action "implementation complete" only if local required gates pass. An unavailable optional provider or untested nonhost OS is a named capability limitation; a required local functional/security/UX/performance failure is NO-GO. A claim of three-OS verification requires actual matrix evidence; otherwise label it pending without pretending a green CI run. Do not commit/push to obtain that evidence unless separately requested.
Output a concise final criterion/evidence/PASS-or-FAIL table, actual changed-file scope, and GO / NO-GO for local TraceGuard delivery. There is no Phase 7: hand off the project with exact remaining external verification, if any. Stop without committing, pushing, deploying, or starting another build phase.
```
