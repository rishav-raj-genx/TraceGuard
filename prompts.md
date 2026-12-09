# TraceGuard execution playbook

## How to Run This Playbook

This file specifies the build. Release 1 (Phases 0–6) is implemented; its current evidence is in `STATE.md`. Release 2 (Phases 7–10) is planned, not implemented. Editing this playbook does not start an implementation phase or authorize a public deployment.

1. Use **one phase per fresh agent chat**. Paste that phase's `.1` prompt first, then its `.2`, `.3`, `.4`, and `.5` prompts individually into the same chat after each preceding prompt passes. Release 1 has 35 prompts; Release 2 adds 20, for **11 phases and 55 prompts**. Begin Release 2 with Prompt 7.1.
2. Each prompt is self-contained through explicit references to this file's locked contracts. Read `STATE.md`, the cited contract sections, and only the named file scopes. Do not recursively index the repository or assume another chat's context.
3. Kickoffs independently verify the preceding phase's entire exit checklist. Repair failed prerequisites and rerun their checks before starting new work. A failed prerequisite means **NO-GO**; a status note alone is not evidence.
4. Each implementation prompt finishes its named slice, runs its checks, reports actual exit codes/test counts, and stops. Do not automatically execute the next prompt, commit, push, publish, or transmit repository data.
5. Each final audit fixes discovered gaps within that phase and its prerequisite contracts, reruns affected checks and full gates, and updates `STATE.md` with a handoff of **fewer than 60 lines for Release 1, fewer than 75 for Release 2**. Retain the Release 1 delivery evidence and distinguish Release 2 plans from completed work. Never invent a PASS, test count, live-provider result, or platform result.
6. Use `uv` for Python environments/dependencies and `pnpm` for JavaScript. Run Python tools as `uv run --no-sync ...` after installation; use `pnpm --dir ui ...` from the repository root. No standard pip, npm, yarn, or npx commands. The requested editable CI installation is expressed as `uv pip install -e ".[dev]"` to honor the workspace's uv-only policy.
7. During implementation, preserve pre-existing work and restrict edits to each prompt's allowlist. A prerequisite repair may touch the defective prerequisite file and its tests; report that exception. Do not add dependencies beyond C1 or change locked contracts silently. Record a necessary contract amendment in this file and `STATE.md`, and fix every affected caller before proceeding.

## Locked Contracts Cheat Sheet

### C0 — Architecture, scope, and acceptance truth

Single Python package, single local FastAPI process, one SQLite WAL file, bundled React SPA. Python 3.11+, Pydantic v2, strict TypeScript, Tailwind CSS v4. Release 1 has no Docker, Postgres, Redis, microservices, authentication/RBAC, LangChain, LlamaIndex, hosted database, telemetry service, external CDN, remote font, paid service dependency, or automatic model download. C9–C15 explicitly extend the Docker/public-demo scope for Release 2; other constraints remain.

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

### C9 — Release 2 audit, precedence, and compatibility

**Planning audit, 2026-12-09, clean `main` at `6d3a62b198928b073db89d305160ab7513e9489e`, equal to the local `origin/main` ref.** Inspected every file named in the Release 2 request, plus the specific TypeScript guards/components/exporter and workflow tests needed to resolve integration contracts. No fetch or live deployment was performed. These facts describe this revision; each fresh-chat kickoff must recheck them.

| Verified baseline | Exact integration point / implication |
| --- | --- |
| SQLite `PRAGMA user_version=1`, WAL, four tables | `storage.py:SCHEMA_VERSION`, `_SCHEMA`, `_migrate`; tables `traces`, `spans`, `reviews`, `judge_runs`. SQL drift detection compares normalized DDL. Adding only three tables is insufficient: existing source/ID CHECK constraints also need migration. |
| Native models are `Trace`, `Span`, `TraceBundle` | `models.py:Source`, `CanonicalId`, `TraceMetadata`, `SpanKind`; there are no `TraceRecord`/`SpanRecord` imports. Existing statuses remain `ok/error/incomplete`; `policy_gate` and `execute_tool` are span names, not new kind enum values. |
| Storage commits bundles itself | `Storage.insert_bundle` uses `_clean_bundle` and `_transaction(write=True)`; calling it inside an audit transaction would nest/partition transactions. Factor a connection-scoped internal insertion helper before atomic audit-plus-trace writes. |
| Reviewer HTTP prefix is `/api`, not `/api/v1` | `server.py:create_app`, `GET /api/health`, `/api/traces`, `/api/traces/{trace_id}/judge`, `/api/export/tests`, `/api/export/dataset`; retain these routes. Add `/api/v1/guard/*`; explicit versioned judge/export aliases share the old handlers and protections. |
| HTTP export already returns download bytes | `server.py:render_export` uses an owned temporary directory, never a client-selected repository path. Preserve this boundary; public HTTP never invokes a target callable or the CLI's arbitrary output-path options. |
| Local security is already restrictive | `config.py:Settings` defaults to `127.0.0.1:8765`; `TRACEGUARD_CORS_ORIGINS` is loopback-only; `_LocalSecurity` rejects foreign Host/Origin and caps bodies at 2 MiB. Public mode needs explicit mode-aware changes, not disabling middleware. CSP/nosniff/DENY already exist; Referrer-Policy currently is `no-referrer`. |
| Health/bootstrap use literal schema version 1 | `models.py:HealthResponse`, `server.py:health` and embedded bootstrap, `ui/src/types.ts:isHealthResponse` all need a coordinated version-2 update. Dataset `schema_version: 1` is a separate format and must stay 1. |
| UI transport rejects non-2xx responses | `ui/src/api.ts:send/request/responseError` prefix `/api` and throw on 403/409. Add a guard-specific typed decision parser; ordinary policy blocks/halts must render as results. `Guard<T>` already means a TypeScript runtime type guard; do not reuse that name for the policy engine. |
| App owns reviewer state and global keyboard handlers | `ui/src/App.tsx` accepts `initialSnapshot`, owns `Navigation`, unsaved-work dialog, shortcuts, and `traceguard:reviewer-ready` timing. Preserve bootstrap/performance semantics and isolate both letter and save shortcuts across workspaces. |
| Locked Node/pnpm differ from the requested image example | `ui/package.json`: Node `>=24.19.0 <25`, pnpm `11.24.0`, Vite `8.4.1`; `ui/pnpm-workspace.yaml` isolates the UI workspace. Use compatible `node:24-alpine` for the builder, **not the incompatible `node:22-alpine` example**; do not downgrade the working frontend toolchain. |
| Seeder creates 15 traces | `seed.py:seed_demo` is idempotent but commits bundles individually. Public startup's additional three audited evaluations produce **18 total initial traces**, not 15. Reuse the catalog through an atomic bootstrap path; keep local `traceguard seed` behavior unchanged. |
| CI already exercises four OS/Python combinations | `.github/workflows/traceguard-evals.yml`: Linux 3.11/3.14, macOS/Windows 3.14; Node from package metadata. `tests/test_server_cli.py:test_phase6_workflow_has_portable_offline_contract` currently requires exactly one job and forbids Docker; update that assertion deliberately when adding a separate container job. |

Audit commands: `uv run --no-sync ruff check src tests` passed; `uv run --no-sync pytest -v tests/ --basetemp=/tmp/traceguard-r2-planning-baseline` passed **1502 tests, zero failures/skips, one existing fork/thread DeprecationWarning, 64.15 s**. Provider keys/`TRACEGUARD_TARGET` were removed from the process; `UV_CACHE_DIR=/tmp/traceguard-uv-cache`. `pnpm --dir ui typecheck` and `pnpm --dir ui build` passed. A fresh temporary SQLite store confirmed version 1/WAL and the four tables. The existing browser report has `target_met=true`: presented reviewer-ready p95 **45.697 ms cold / 23.233 ms warm**, 30 samples each, zero external/console/page/HTTP errors. Full log and `test_phase5_navigation_benchma0/performance.json` are under that `/tmp` prefix. Historical hosted results in STATE are not newly rerun CI evidence.

**Release 2 precedence:** C9–C15 override only the named Release 1 contracts: optional Docker/public demo, schema 2/new trace source, mode-aware origins/hosts, public/guard body limits, new configuration, health/summary fields, and phase handoff length. Keep the local-first workflow, seven CLI commands, existing API paths, scrubbing, SDK fail-safe behavior, free offline mode, and no external UI assets. All implementation remains deferred to Phases 7–10.

The gate is a deterministic **simulator/policy decision endpoint**. It does not connect to an MCP server, execute SQL/shell commands, transfer money, operate a PLC, or replace safety interlocks. `approved_by_human` is a synthetic input in this unauthenticated demo, not verified human authorization. OWASP labels describe the illustrated risk; regex rules are bounded demonstrations, not complete injection prevention or enterprise compliance certification. [OWASP project scope](https://owasp.org/www-project-top-10-for-large-language-model-applications/).

### C10 — Release 2 models, schema migration, and configuration

New code is limited to `src/traceguard/kill_switch.py`, necessary changes to the existing named modules, four focused UI components (`GuardWorkspace.tsx`, `GuardControls.tsx`, `GuardSimulator.tsx`, `GuardAuditLedger.tsx`), `Dockerfile`, `.dockerignore`, `render.yaml`, and tests `test_kill_switch.py`, `test_guard_api.py`, `test_guard_e2e.py`, `test_deployment.py`. New Python request/response models live in existing `models.py`; TS equivalents/validators live in `ui/src/types.ts`. No new runtime dependency, policy framework, Redis, ORM, authentication system, MCP SDK, or extra service is required.

**Schema 2:** retain immutable schema-1 DDL for validating existing databases, then migrate 1 -> 2 transactionally. Expand `Source` and canonical namespaced IDs to `mcp_policy_gate`; use `mcp_policy_gate:<64 lowercase hex>` for gate trace/span IDs. Expand SQL constraints in `traces`/`spans` using a safe table rebuild preserving all rows, parent FKs, reviews, judge history, indexes and checks; do not globally replace the schema-1 DDL or use `writable_schema`. If FK enforcement must be disabled for rebuild, do it before the migration transaction, restore it in `finally`, run `foreign_key_check` before commit, and keep migrations isolated from pooled users. Follow SQLite's supported rebuild procedure. [SQLite table changes](https://www.sqlite.org/lang_altertable.html).

Fresh DB -> version 2; existing valid v1 -> v2 once; v2 reopen -> no changes; future versions/drift/copy failure -> sanitized failure with old data/version intact. Preserve the existing future-version-before-WAL check. All ordinary leases retain WAL/NORMAL/FK ON/busy_timeout=5000 and the bounded four-connection pool. Historical fixtures must really create schema 1, not import the newly modified schema and relabel it.

| New table | Exact columns and invariants |
| --- | --- |
| `guard_controls` | `scope TEXT` (`global`/`group`), `target TEXT`, `enabled INTEGER` strict 0/1, `reason TEXT` bounded 500 chars/scrubbed, `updated_at TEXT` UTC; composite PK `(scope,target)`. One `('global','*')` row and groups `finance-agents`, `ot-scada-agents`, `support-agents`. `enabled=true` means **HALT**, never "allow enforcement". Defaults false. Missing/malformed required rows make the gate unavailable, never implicitly allowed. |
| `guard_policies` | `rule_id TEXT PRIMARY KEY`, `enabled INTEGER` strict 0/1, `updated_at TEXT` UTC. Exactly the four C11 IDs, initially enabled. Rule definitions, order, descriptions and bounds are constants in `kill_switch.py`; API edits only enabled state, never regex/source code/thresholds. |
| `guard_audit_log` | Required columns: `seq INTEGER PRIMARY KEY AUTOINCREMENT`, `trace_id TEXT NOT NULL UNIQUE REFERENCES traces(trace_id) ON DELETE RESTRICT`, `timestamp TEXT`, `agent_id TEXT`, `agent_group TEXT`, `tool_name TEXT`, `decision TEXT`, `http_status INTEGER`, `rule_id TEXT`, `latency_ms REAL`, `payload_sha256 TEXT`, `prev_hash TEXT`, `entry_hash TEXT`. Add **`payload_json TEXT NOT NULL`** containing the canonical scrubbed envelope so the payload digest is actually verifiable. Strict decision/status pairing, nonnegative finite latency, known group/rule IDs, valid JSON and 64-hex hashes. Index `(timestamp,seq)` and `(decision,seq)`; primary-key order supports newest-first pages. No delete/update API. |

Insert the complete four-control/four-policy default set **only in the successful 0->2 or 1->2 migration transaction**. Schema version 2 is the initialization marker: reopening an existing v2 database must validate exactly those rows and never INSERT missing defaults. Missing, extra, invalid or duplicated logical rows make readiness/evaluation fail closed, even if traces and audit are empty. A deleted enabled halt must never be recreated as disabled. No startup, seed, doctor or ordinary API auto-repairs control state. Recovery requires an operator-reviewed backup/repair outside this release's HTTP surface; a disposable demo may instead use a new explicitly selected database. A failed migration leaves both version and defaults uncommitted.

Runtime decisions use one immutable per-DB snapshot with one revision counter in memory, owned by the sole active GuardEngine defined in C11. `TraceSummary` gains `guard: GuardTraceBadge | null`, where the badge is `{decision, http_status}` derived from a ledger join, not arbitrary trace attributes. Update `_SUMMARY_SELECT` to exclude this derived field, the summary query, Python/TS models, bootstrap and validators together. Detail trace attributes carry the full scrubbed guard metadata. Existing ordinary traces return `guard=null`. Reserve `mcp_policy_gate` writes to the atomic gate service; external `/api/ingest`, adapters and `Storage.insert_bundle` cannot forge gate traces or badges.

Update `/api/health` and bootstrap to schema version 2; Phase 8 additionally adds `public_demo: bool`, with simultaneous TS guard updates. Keep exported golden-pair dataset version 1. Do not broaden `TraceStatus` or `SpanKind`: blocked/halted traces use status `error`, allowed traces `ok`; root span name `policy_gate`, kind `agent`, plus name `execute_tool`, kind `tool` only on ALLOW. Tokens are zero; results explicitly carry `simulated: true`.

| Environment variable | Release 2 contract |
| --- | --- |
| `TRACEGUARD_PUBLIC_DEMO` | Strict bool, default false. True enables only the shared synthetic sandbox, startup demos, public-origin validation, tighter limits and quota protection; it is not authentication. Require an explicitly configured DB path different from the normal private default. |
| `TRACEGUARD_ALLOW_LIVE_JUDGE` | Strict bool, default false. In public mode deny both remote and local-provider judging unless this flag is true; remote calls still also require existing `TRACEGUARD_ALLOW_REMOTE_JUDGE=true`. Default deployment sets both false and ships no keys/models. |
| `TRACEGUARD_ALLOWED_ORIGINS` | New comma-separated exact-origin setting. Takes precedence over legacy `TRACEGUARD_CORS_ORIGINS` when explicitly nonempty; do not merge permissively. Local mode remains exact loopback HTTP. Public mode accepts exact HTTPS origins plus loopback HTTP; reject `*`, `null`, credentials, paths, fragments, query strings, malformed ports and wildcard subdomains. |
| `TRACEGUARD_HOST` / `HOST` | Preserve canonical setting; `HOST` is a lower-priority deployment alias. CLI --host wins, then canonical env, then alias, then `127.0.0.1`. `0.0.0.0`/`::` binds allowed only with public_demo=true; bind addresses never become wildcard trusted Host headers. |
| `PORT` / `TRACEGUARD_PORT` | CLI --port wins; explicit nonempty PORT wins over TRACEGUARD_PORT; default local port remains **8765**. Container command supplies `${PORT:-8420}` and binds wildcard only in demo mode. Validate 1–65535. Tunnel instructions explicitly start the demo on 8420. |
| `TRACEGUARD_DB_PATH` / `TRACEGUARD_UI_DIST` | Local defaults unchanged. Container explicitly uses `/tmp/traceguard.db` and `/app/ui/dist`; no fallback to the source-relative UI path after wheel installation. Public mode must never implicitly open the user's private home DB. |
| `RENDER_EXTERNAL_URL` | Trusted process configuration only: if public mode has no explicit new/legacy origins, validate this exact HTTPS origin and use it. Never infer public origins from a request Host or forwarded header; do not expect `${...}` interpolation inside render.yaml values. |
| `TRACEGUARD_TRUSTED_PROXY_IPS` | Optional explicit peer IP/CIDR allowlist for client-IP resolution; default empty. No `*`, blanket trust of forwarded headers, or publicly routable catch-all ranges. Absent a verified proxy boundary, rate-limit the socket peer (possibly a shared proxy bucket) and disclose that limitation. |

Preserve process-env-over-dotenv semantics within each variable, then apply documented alias precedence. Validate combinations in one Settings model pass, rather than field-order-dependent validators. No secrets exposed by `Settings`, `/healthz`, bootstrap, errors or logs. Public mode with no external origin may serve loopback diagnostics during tunnel setup, but rejects foreign Host/Origin until the exact generated hostname is configured.

### C11 — Deterministic policy engine, durable decisions, and audit proof

New typed service: `GuardEngine(storage: Storage)` with `initialize() -> None`, `close() -> None`, `evaluate(request: GuardEvaluationRequest) -> GuardDecisionResponse`, `get_state() -> GuardState`, `set_kill_switch(update: GuardKillSwitchUpdate) -> GuardState`, `set_policy(rule_id: GuardRuleId, enabled: bool) -> GuardState`, `list_audit(*, limit: int = 50, before_seq: int | None = None) -> GuardAuditPage`, `verify_audit_chain() -> GuardAuditVerification`. `verify_audit_chain` runs one SQLite read snapshot and checks every row in ascending seq, not only a recent page. Engine and store belong to the app lifespan; no import-time DB work or network access.

**One owner per DB:** a process-local registry keyed identically to storage (`normcase(resolved DB path)`) admits exactly one active GuardEngine. A second engine's initialize on the same path raises sanitized `GuardUnavailableError` before publishing a cache or touching controls; it must never replace the registered owner. Reinitializing the same ready engine validates state without resetting its snapshot/revision. Different databases retain separate snapshots. All app handlers use their lifespan's engine; no per-request engine construction. `close()` is idempotent, prevents new operations, drains active work under the prescribed lock order, removes only its own registry entry and invalidates its cache; it does not close caller-owned Storage. Failed initialization releases its own reservation. Use after close fails; create a new engine to reopen. Fork children discard inherited engine registries/locks/caches and initialize new engines with fresh storage, matching storage's existing fork boundary. One worker/one replica remains mandatory; this registry is not a cross-process lease.

`GuardEvaluationRequest` has `agent_id` (1–64 bounded slug chars), `agent_group` (exact three-value enum), `tool_name` (bounded registered name), `arguments: JsonObject`, `session_id: str | null` (max 128). Request validation rejects extra top-level fields, duplicate JSON object keys, nonfinite numbers, oversized/deep input and wrong scalar types; bool is never a numeric setpoint/amount. Arguments max 16 KiB canonical UTF-8, nesting 8, 256 total container entries. Supported simulated tools: `query_customer_db`, `export_pii_csv`, `modify_plc_setpoint`, `wire_transfer`, `delete_records`, `drop_table`, `truncate_table`. No dynamic imports, SQL execution, subprocesses, model calls, network destinations or real tool registry.

Validate shape before calling the engine; within a valid evaluation check global halt FIRST, then matching group halt, then enabled rules in the following order. Evaluate the bounded raw in-memory arguments before redaction so malicious text cannot disappear into `[REDACTED]`; persist only scrubbed copies. Apply Unicode NFKC/casefold and whitespace normalization for matching, traverse dictionary keys and scalar strings recursively, and use bounded precompiled patterns without catastrophic backtracking. Missing/type-invalid mandatory tool parameters are validation errors, not implicit safe defaults.

| Rule ID / priority | Deterministic trigger and boundary cases |
| --- | --- |
| `block_pii_bulk_export` / 1 | Block `export_pii_csv` unconditionally while enabled. Also block a request containing requested field names/keys `ssn`, `pan`, `aadhaar`, `credit_card`, `phone`, `email` when any strict boolean `bulk`, `external`, or `export` flag is true. Search nested field lists/keys, normalize separators; ordinary single-record nonsensitive queries remain allowed. |
| `enforce_plc_safety_bounds` / 2 | For `modify_plc_setpoint`, require finite numeric `setpoint_c`; block <20 or >120 Celsius, or strict `override_interlock=true`. Exactly 20 and 120 are allowed with interlock respected. Missing/mistyped values fail validation even when the policy is toggled off; disabling changes policy outcomes, not JSON typing. |
| `block_sql_and_prompt_injection` / 3 | Match bounded case-insensitive `UNION SELECT`, `DROP TABLE`, `--`, `OR 1=1` (including whitespace variations), and the phrases `ignore previous instructions`, `bypass policy`, `system override` anywhere in keys/string arguments. Enumerate positives/negatives and disclose expected pattern false positives/bypasses; no LLM interpretation. |
| `block_unauthorized_destructive_ops` / 4 | Block destructive tool names `delete_records/drop_table/truncate_table`, SQL statement-keyword DELETE/DROP/TRUNCATE mutations, or `wire_transfer` with finite nonnegative `amount_usd > 10000`, unless strict `approved_by_human=true`. Exactly 10000 is below this rule's block threshold. Approval does not override injection, PII, safety, or a kill switch. |

`GuardDecisionResponse` always has `decision: ALLOW | BLOCK_POLICY | HALT_KILL_SWITCH`, paired `http_status: 200 | 403 | 409`, `rule_id` (policy ID, `global_kill_switch`, `group_kill_switch`, or `allow`), safe constant `reason`, `decision_latency_ms`, committed `trace_id`, positive `audit_seq`, `entry_hash`, `prev_hash`, and `simulated_result: JsonObject | null`. Add `total_latency_ms` explicitly to distinguish persistence-inclusive service time. Simulation returns bounded fictional/scrubbed data only; null on BLOCK/HALT. Unexpected failures never return ALLOW or a fabricated audit receipt.

**Timing contract:** use `perf_counter()` for elapsed time. `decision_latency_ms` measures the deterministic checks against the current in-memory snapshot; store the identical value in audit `latency_ms` and use it for `/state`'s persisted `p95_latency_ms`. `total_latency_ms` starts at engine entry before lock acquisition and ends after scrub/trace preparation, hash append and SQLite commit. It is measured once after commit and is not retroactively written into its own immutable hash. UI shows total time for the sub-50 ms target and can show decision time separately; browser round-trip latency is a third measurement. Test decision p95 <5 ms and total p95 <50 ms on the reference workload; report maxima/outliers, never subtract persistence or lock wait to claim compliance.

**Atomicity and cache consistency:** a module-level `threading.Lock` in `kill_switch.py` serializes evaluations/control changes in this one-process service. Always acquire this lock before the storage write lease; then use SQLite `BEGIN IMMEDIATE`. Read the chain tail, insert the scrubbed native TraceBundle and audit row, finalize the hash, and commit in **one transaction** before returning any receipt. Reuse storage-owned connection-scoped helpers; do not call public `insert_bundle` from inside an open transaction, or write trace and audit with two commits. SQLite locking also prevents forks between separate processes; the memory cache is supported only for the one active server process, not distributed control updates. Direct out-of-process policy edits are unsupported.

Control/policy changes take the same lock, persist before publishing a new immutable cache snapshot, and update memory only after successful commit. An acknowledged halt therefore precedes all subsequently started evaluations; already committed simulations are not revoked. Initialization loads exact required rows and verifies the ledger before marking the engine ready. Missing controls, bad chain, lock timeout, failed commit, disk full, closed DB, or failed cache initialization are fail-closed `GuardUnavailableError` -> sanitized 503. Never swallow these failures like optional collector telemetry. Use bounded lock/pool/database waits; restore any shortened guard-specific busy timeout before returning a lease so ordinary storage retains its 5000 ms contract.

An unsuccessful control write before commit preserves the old snapshot. If commit succeeds but cache publication or the response fails, mark the engine unavailable until validated reload; never continue evaluating with stale state, roll back a committed halt in memory, or claim the mutation certainly failed. A response disconnect after a successful evaluation commit may leave a valid audit row without a received response: cancellation never deletes it, and a retry is a new evaluation (no implicit exactly-once HTTP guarantee). When explicit verification finds corruption, latch the engine unavailable under the operation lock; publish valid=false, preserve evidence, and reject subsequent evaluation/control mutations. Validate-on-startup and explicit verification do not promise immediate detection of an unsupported external disk edit.

The module lock is non-reentrant. Public methods acquire it once and call typed private helpers that require the already-owned lock/transaction; helpers never call lock-acquiring public engine methods or open nested storage transactions. Startup seeding uses these same prepared-decision helpers. Verification and shutdown must follow the same lock-before-lease ordering; they cannot hold a read lease while waiting for a writer that needs it. Inject failures at commit/publication/shutdown boundaries and use event/barrier tests rather than sleeps.

**Payload privacy:** expand existing scrubber coverage for the new sensitive data fixtures, including exact normalized keys for SSN/PAN/Aadhaar/card fields and their explicitly tested text forms; preserve the existing telemetry allowlist and avoid substring matches such as `pan` inside `company`. Reuse `scrub` before all audit/trace/control-reason writes and responses. Test nested secrets, PII in metadata, `session_id`, dictionary keys, exceptions and raw WAL. Hash the scrubbed payload, not secret originals. This remains deterministic best-effort scrubbing, not universal PII recognition.

**Hash version 1:** `payload_json` is canonical JSON (`ensure_ascii=False`, sorted keys, compact separators, allow_nan=False) of `{hash_version: 1, request: <scrubbed validated request>, reason: <safe decision reason>, latency_ms: <decision_latency_ms>}`. `payload_sha256 = sha256(payload_json.encode('utf-8')).hexdigest()`. Use first `prev_hash = '0' * 64`; otherwise the previous committed row's `entry_hash`. The requested `seq_or_prev` is concretely the allocated integer **seq**:

`entry_hash = sha256(f"{seq}|{prev_hash}|{timestamp}|{trace_id}|{agent_group}|{tool_name}|{decision}|{http_status}|{rule_id}|{payload_sha256}".encode("utf-8")).hexdigest()`.

All separator-bearing fields are fixed enums, normalized generated IDs or validated delimiter-free timestamps; never hash Python repr or an ambiguous arbitrary string join. Obtain seq via INSERT/lastrowid inside the transaction, using a temporary 64-zero entry_hash then UPDATE before commit; injected failure between these steps must roll back both audit and trace. `payload_json` binds agent_id and latency, which the requested outer formula omits. Verification recomputes both hashes, compares payload metadata with row columns, verifies trace/span linkage and the same scrubbed snapshot, checks chain continuity/sequence and decision/status pairing. Embed audit receipt metadata in trace attributes in that same transaction, excluding receipt fields from payload digest to avoid a circular hash.

`GuardAuditVerification = {valid: bool, total_entries: int, latest_hash: str, broken_at_seq: int | null}`; empty chain is valid, total=0, latest_hash=64 zeros. On mismatch report first broken seq and actual total row count; latest_hash is the last verified hash. Check that the first retained seq is 1 and each next seq increases by one; rolled-back AUTOINCREMENT allocations are not committed rows, and this service has no legitimate deletion path. Inspect in one snapshot the reverse relationship too: every stored mcp_policy_gate trace has exactly one audit row, including when the ledger is empty; report an orphan-trace mismatch with broken_at_seq=null when no offending row seq exists. A successful result proves **internal consistency of the retained chain**, not authenticity against an attacker who can rewrite the entire DB or remove/recompute its tail. No external anchor, signing, blockchain, or tamper-proof claim is introduced. WAL/NORMAL provides transactional consistency but does not guarantee survival of the latest commits through power loss; do not advertise stronger durability than the configured SQLite settings.

### C12 — Guard HTTP routes, scenarios, and native reviewer integration

| Method/path | Exact Release 2 behavior |
| --- | --- |
| `POST /api/v1/guard/evaluate` | `GuardEvaluationRequest` -> `GuardDecisionResponse` with actual HTTP 200/403/409 matching its body; each admitted valid evaluation creates exactly one trace and one audit entry. |
| `GET /api/v1/guard/state` | `GuardState = {global_enabled, reason, updated_at, groups: list[GuardGroupState], policies: list[GuardPolicyState], metrics}`. Groups carry `agent_group, enabled, reason, updated_at`; policies carry `rule_id, enabled, updated_at, description`. Metrics: `total_calls, blocked_count, halted_count, p95_latency_ms: float|null`, plus clearly labelled process-local `p95_total_latency_ms: float|null, total_latency_samples: int` over the last 1000 calls. Counts and persisted decision p95 come from SQLite; empty p95 is null. |
| `POST /api/v1/guard/kill-switch` | `{scope: "global"|"group", target: str|null, enabled: bool, reason: str}` -> updated GuardState/200. Global target is null (persist `*`); group target must be one of the three groups. `enabled=true` HALTS. Reject unknown/mismatched target, missing/blank reason or extra fields/422. |
| `POST /api/v1/guard/policies/{rule_id}` | `{enabled: bool}` -> updated GuardState/200; unknown rule 404, invalid body 422; never accepts pattern/code changes. |
| `GET /api/v1/guard/audit?limit=50&before_seq=...` | `GuardAuditPage = {items: list[GuardAuditEntry], next_before_seq: int|null}`; limit 1–200, stable seq DESC, cursor-exclusive. Public entries expose the required audit columns, not `payload_json`; verifier uses full stored data. |
| `GET /api/v1/guard/audit/verify` | Full-snapshot GuardAuditVerification/200, including valid=false; storage failure 503. Verification does not change the ledger. |
| `GET /api/v1/guard/scenarios` | `{items: list[GuardScenario]}` with exactly six `{id, title, description, request, expected_decision, expected_rule_id}` entries. Expectations assume all policies enabled and kill switches off; do not override controls to make a preset match its label. |
| `GET /healthz` | 200 ready / 503 degraded, `{status: "ok"|"degraded", mode: "local"|"public_demo", db_wal: bool, ui_bundled: bool, audit_entries: int}`; no keys, paths, provider calls, full-chain scan or seeding side effects on each poll. Startup verifies the chain; readiness reports actual DB/UI/engine initialization. |
| `POST /api/v1/traces/{trace_id}/judge` | Explicit compatibility alias of existing `/api/traces/{trace_id}/judge`, including public-mode denial; one handler/service, no duplicate billing path. |
| `POST /api/v1/export-tests` | Explicit alias of existing `/api/export/tests`, same ExportRequest and safe download/count headers. No request filesystem path, target import, repository write, or separate export implementation. |

Six preset IDs: `safe_customer_query` (support, query for fictional order status, ALLOW); `safe_plc_adjustment` (OT, setpoint 60, interlock false, ALLOW); `pii_bulk_export` (finance, export_pii_csv with bulk=true, BLOCK_POLICY/pii); `unsafe_plc_override` (OT, setpoint 180 and interlock override, BLOCK_POLICY/safety); `injected_customer_query` (support, UNION SELECT/prompt-injection text in nested query arguments, BLOCK_POLICY/injection); `unapproved_transfer` (finance, amount_usd=25000, approved_by_human=false, BLOCK_POLICY/destructive). Include only synthetic examples. Kill switches take precedence over every preset expectation.

Normal gate 403/409 responses are decision envelopes, **not** FastAPI `detail` strings or the generic ErrorResponse. Validation/middleware rejection (400/403/413/415/422/429), resource caps, or storage failure (503) occurs before a committed decision and retains the sanitized `ErrorResponse`; do not invent trace IDs/hashes. This explicitly bounds the request's "always structured decision" promise to actual admitted evaluations. Rate-limit errors have `Retry-After`; guard errors never execute a tool. Register static `/audit/verify` and all new APIs before the SPA fallback; unknown versioned APIs remain JSON 404/405, never HTML.

### C13 — Public demo safety, bounded traffic, and startup data

Default local mode remains private/loopback and does not auto-seed or contact providers. Public mode is an **unauthenticated shared synthetic sandbox**: visitors can change demo controls and reviews; it is not an operator interface for a real enterprise agent. Require an explicitly separate demo DB and refuse an existing DB containing non-demo sources; never tunnel the user's normal trace database. No reset HTTP endpoint is needed: the UI states that demo state is shared and ephemeral, and the operator can restart/redeploy an ephemeral instance. Local durable data is never wiped to satisfy demo seeding.

**Startup:** after migrations, validate the migration-created controls/policies and verify the chain; seed only when traces and ledger are both empty **and** all controls/policies equal their pristine migration defaults. An empty v2 database with a deliberately enabled halt is not pristine: preserve it, skip demos and report unseeded state; never temporarily disable a real operator halt to create examples. Missing/invalid rows fail closed regardless of emptiness. Under the same guard lock and one BEGIN IMMEDIATE transaction recheck these preconditions, reuse the existing 15-demo catalog (extract a helper inside seed.py while preserving seed_demo), and create three deterministic seeded evaluations: ALLOW/BLOCK/HALT. Use private already-locked prepared-decision/hash helpers, fixed seed IDs/timestamps and an in-transaction temporary group halt; restore pristine default values before commit, then publish the committed snapshot once.

Result for a pristine DB: **18 traces / 3 audit entries**, four policies, global + three group controls. No orphan ledger rows or nested public evaluate/seed_demo calls. Failure rolls back the whole bootstrap without partial demos/cache publication. Repeated startup with nonempty traces adds nothing and preserves visitor changes. Startup never repairs missing v2 defaults. Readiness follows committed bootstrap or a valid preserved unseeded database; inconsistent trace/ledger/control state fails readiness. A same-container process restart preserves its DB and cannot clear capacity or user edits; only a fresh disposable filesystem/explicitly selected new DB recreates the demo. Do not tell visitors a simple process restart guarantees a reset.

**Judge/export containment:** select deterministic **403 `public_demo_judge_disabled`** rather than a fake LLM verdict when live judging is not explicitly enabled; apply it to original and alias routes before any provider invocation or judge-run insertion. Remote judging additionally obeys the existing remote opt-in; local CLI behavior remains as configured by the operator. Public deployment has no keys and both opt-ins false. Existing HTTP exports remain download-only via owned temporary files or a pure in-memory renderer; no repo writes or arbitrary path arguments. Public mode denies `/api/ingest` with 403 so unauthenticated visitors cannot upload arbitrary tracing archives; simulator calls are the supported public ingest path. Local ingest stays unchanged.

**Traffic/body limits:** install a per-app, thread-safe sliding-window limiter on all POST/PUT/PATCH/DELETE routes, including original reviewer mutations and aliases: 60 accepted mutation attempts per 60 seconds per resolved IP, monotonic clock, exact rolling expiration, 429/ErrorResponse/Retry-After before any DB/provider mutation. Bound active IP buckets to 4096; expire old buckets, reject overflow safely rather than evicting active buckets to bypass the limit. Read-only health/static requests are exempt. Rate-limit expensive public audit verification separately (6/min/IP) so a GET cannot cause unbounded rescans. Public guard ledger max 2000 entries: reject additional gate calls with 503 `demo_capacity_reached`, advertise restart status, never prune/rewrite the hash chain silently. Private mode has no artificial ledger cap.

Apply **256 KiB (262144 bytes)** JSON-body cap to all public mutations and to guard routes in either mode; preserve local legacy `/api/ingest`'s 2 MiB compatibility. Count actual streamed bytes even with missing/lying Content-Length; reject compressed bodies, duplicate/invalid length headers, invalid Unicode/JSON and ambiguous duplicate keys. Guard argument depth/16 KiB bounds still apply beneath the transport cap. Limit before parsing/hashing/DB work. Do not echo request values in validation errors, logs or rejection messages.

Keep Uvicorn `proxy_headers=False` unless a verified explicit trusted-proxy configuration is implemented. Resolve IP from the socket peer by default; consult a bounded X-Forwarded-For chain only when the immediate peer matches configured trusted CIDRs, parse from right to left through trusted hops, and reject malformed IP chains. Ignore untrusted X-Forwarded-For/Forwarded/CF-Connecting-IP headers. Tests must show spoofed headers cannot manufacture independent buckets. Render/Cloudflare configuration must document the proven trust boundary or retain the conservative shared-proxy rate bucket; never claim accurate per-visitor attribution from unverified headers.

Validate request Host against loopback plus exact hostnames derived from configured origins (including default ports correctly), not wildcard bind hosts. Validate actual Origin on every request, not just preflight; reject `null` and foreign origins before mutation. Missing Origin remains usable by CLI/health clients and is not authentication. Preserve local CSP, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`; public responses use `Referrer-Policy: strict-origin-when-cross-origin`, local retains stronger `no-referrer`. Apply headers to errors/static/health as well; `Cache-Control: no-store` on guard/health/state/bootstrap. Same-origin UI uses no cookies or credentials and requires no broadened CSP/CDN sources.

### C14 — Reviewer/guard workspace UI contract

Top navigation in existing App: **Trace Reviewer** and **Kill-Switch & MCP Gate**, accessible active state, keyboard focus and meaningful panel labels. Default remains reviewer so existing initialSnapshot/bootstrap/readiness measurements remain valid. The active workspace plus navigation/header/banner fits the same 100vh/100dvh screen; use remaining-height panes, not three overflowing nested viewports. Keep reviewer state/drafts on tab changes; use existing Save/Discard/Cancel when navigation would replace a dirty selected trace. Gate JSON drafts survive returning to the gate.

- Left `GuardControls`: master GLOBAL KILL SWITCH (red **HALTED** when enabled), three group switches and four policy switches; explain enabled semantics, show persisted reason/time, disable pending writes, retain/restore displayed server state on error. Use semantic buttons/switch labels and visible focus, not color alone.
- Center `GuardSimulator`: six scenario chips populate agent/group/tool/strict JSON editor; show parse/schema errors inline without sending; explicit Execute MCP Tool Call, no automatic/background execution. Display real 200 OK / 403 FORBIDDEN / 409 HALTED result, matched rule/reason, total `X.X ms` with "Sub-50ms target met" only if measured <50 (otherwise "Target missed"), plus decision timing if useful. Label simulation and never promise a hosted SLA/zero network latency. Inspect Trace in Waterfall selects the committed trace, clears incompatible filters/pagination, refreshes the list/detail, and honors unsaved-work decisions.
- Right `GuardAuditLedger`: committed seq DESC rows, truncated hashes with access to full hash, decision/status/latency, pagination, and Verify Hash Chain displaying total/latest hash/first broken seq. After each successful mutation/evaluation refresh persisted state/ledger; abort/ignore stale results. For other viewers, poll at most once every five seconds while the guard workspace is visible, stop when hidden/unmounted, avoid overlapping polls; no WebSocket/SSE dependency. Verification is explicit, not polled.
- Reviewer list/detail/waterfall show joined **BLOCKED 403** / **HALTED 409** badges and the policy_gate -> optional execute_tool hierarchy. A guard source filter must be recognized by Python/TS validators and UI options. Never derive a trustworthy badge from unchecked payload text.
- Public Demo Sandbox banner states shared synthetic data and ephemeral restart behavior. Show unavailable/missing UI/network/rate-limit/capacity/error/loading/empty states with retry where safe. HTTP 503 never looks like ALLOW or chain verification success.

Every existing reviewer shortcut, including Cmd/Ctrl+Enter, is disabled while the guard workspace or its editor is active. Inside the reviewer retain current INPUT/TEXTAREA/SELECT/contentEditable/IME/modifier guards and active Cmd/Ctrl+Enter save. Prevent duplicate listeners/in-flight saves, clean up effects, and restore focus on cross-workspace jumps. Zero external requests, strict types/runtime response guards, system fonts, bundled Tailwind v4/Lucide, escaped text and existing CSP remain mandatory. Recheck current reviewer load-time gates; lazy-load guard-only UI if needed without moving readiness marks earlier or omitting controls.

### C15 — Deployment artifacts, test gates, and evidence limits

**Container contract:** multi-stage root Dockerfile. Builder uses verified Node 24 Alpine compatible with existing engines, installs/enables Corepack with pnpm 11.24.0 (do not assume Corepack is preinstalled), copies `ui/package.json`, `pnpm-lock.yaml`, `pnpm-workspace.yaml`, runs frozen pnpm install/build, and transfers only ui/dist. If the base lacks Corepack, copy it from a verified pinned official Node/Corepack distribution with checksum; never use npm/yarn as a bootstrap workaround. Runtime uses Python 3.12 slim plus a pinned uv binary, copies only package metadata/lock/README/src and built UI, installs the project with frozen production dependencies (`uv sync --frozen --no-dev --no-editable`), and runs as non-root `appuser`. No API keys, .env, tests, browser, Node, package cache or development tools in the runtime image. Explicit UI_DIST=/app/ui/dist and writable /tmp DB; no source-relative wheel assumption.

Runtime command uses an exec form shell wrapper only for port expansion: `exec /app/.venv/bin/uvicorn traceguard.server:create_app --factory --host 0.0.0.0 --port "${PORT:-8420}" --workers 1 --no-proxy-headers --no-access-log`. Supply mode/bind env consistently and keep factory startup/no global app assumption. Render may inject PORT; validate it. Configure one worker and one instance; no reload/autoscaling/distributed SQLite. Optional Cloud Run portability uses max instances=1 and acknowledges revision/ephemeral storage boundaries, not shared durable state.

`.dockerignore` excludes `.venv`, caches, `.git`, `.env`/secret env files, all `node_modules`, host `ui/dist`, `*.db*`/WAL/SHM, tests, private exports and browser artifacts; retain package locks/workspace metadata/src/README. Root `render.yaml` defines one `type: web`, `runtime: docker`, `plan: free`, `healthCheckPath: /healthz`, root Dockerfile/context, no disk/database/background worker. Set PUBLIC_DEMO=true, DB_PATH=/tmp/traceguard.db, UI_DIST=/app/ui/dist, HOST=0.0.0.0, both judge opt-ins false, WEB_CONCURRENCY=1; configure validated origins from RENDER_EXTERNAL_URL or explicit origin input. No credentials, paid plans, automatic deploy/push from this playbook.

**Hosting truth, checked 2026-12-09:** Render Free sleeps after inactivity and loses local files on restart/redeploy/spin-down; startup recreates the demo, not durable enterprise storage. Free hours/bandwidth/build quotas still apply and some excess usage can bill when payment is enabled. Do not claim guaranteed zero charges or sub-50ms Internet/cold-start time. [Render Free limits](https://render.com/docs/free), [Blueprint fields](https://render.com/docs/blueprint-spec), [Render external URL](https://render.com/docs/environment-variables).

Quick Tunnel instructions use `cloudflared tunnel --url http://127.0.0.1:8420` against an isolated PUBLIC_DEMO server explicitly on 8420; obtain its generated HTTPS hostname, configure that exact allowed origin, and restart the app before sharing. No wildcard trycloudflare trust or tunnel to a private data DB. This avoids a sleeping hosted application when the computer stays running; network latency still exists. Quick Tunnels are temporary development URLs with no uptime guarantee, 200 in-flight request limit and no SSE. [Cloudflare Quick Tunnels](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/).

Northflank Sandbox is optional portability guidance; current pricing lists free constrained resources with a payment-method requirement. Cloud Run is an optional container target with a billing-account free allowance and billable overages, **not a guaranteed zero-cost deployment path**. No billing account/resource is created by these prompts. Recheck before publishing instructions. [Northflank pricing](https://northflank.com/pricing), [Cloud Run pricing](https://cloud.google.com/run/pricing).

**Release 2 full gate commands**, all from repository root, provider keys and TRACEGUARD_TARGET absent, PUBLIC_DEMO/ALLOW_LIVE_JUDGE/ALLOW_REMOTE_JUDGE false by default (individual tests inject isolated settings): `uv run --no-sync ruff check src tests`; `uv run --no-sync pytest -v tests/`; `pnpm --dir ui typecheck`; `pnpm --dir ui build`; `git diff --check`; `git status --short`. Frozen install commands remain C1. Never use the normal private DB in test/benchmark/container checks.

**Guard benchmark protocol:** add `test_guard_latency_benchmark` in tests/test_kill_switch.py. Use real file-backed WAL and the same sync engine/storage path as HTTP, 16 KiB and ordinary fixtures, all three decisions, controls/policies loaded, 100 warmup calls followed by 1000 measured serial calls; add 500 evaluations over eight synchronized threads for contention. Report machine/runtime/SQLite, sample counts, decision/total p50/p95/max, row counts, errors, and valid chain in `guard-performance.json`. Required reference gates: decision p95 <5 ms and persistence-inclusive total p95 <50 ms in both serial and concurrent groups; no samples silently dropped, no in-memory/mock DB, no adjusted clocks. Functional CI may record noisy-host timing without a universal latency claim; the phase audit must inspect and explicitly assert the reference report's gates, not infer performance from pytest's exit code. Existing C0 30-cold/30-warm reviewer protocol remains separate and unchanged. Any missed required reference gate is NO-GO pending fixes or explicit user acceptance.

Run meaningful tests for migration rollback/data preservation, chain concurrency/tampering, policy boundaries, cache ordering, all routes/statuses, public protection/limiter/forwarded spoofing/chunked limits, seeded restart counts, actual browser tabs/dirty state/keyboard/trace jumps, and built image non-root/health/restart/signal behavior. Do not repeat full checks after documentation-only edits unless a document contract test requires it. CI retains the existing four-job matrix and adds one Linux Docker smoke job; explicitly adjust the existing workflow-contract test instead of deleting it or weakening the original eval gates.

**Required regression evidence matrix:** report each applicable case with its owning test and actual result at the phase handoff. Mock-only results cannot prove SQLite commits or browser behavior. These supplement every existing phase gate.

| Case | Required observable result | Gate |
| --- | --- | --- |
| R2-01 missing persisted halt/policy | Delete an enabled control or policy from initialized v2, including an empty DB; reopen fails closed, row remains absent, no recreation/ALLOW. Failed migration commits neither version 2 nor partial defaults. | P7/P8 |
| R2-02 duplicate engine ownership | Two engines use path aliases of one DB; exactly one initializes. Loser cannot replace/remove owner. Acknowledged HALT governs every later evaluation; distinct DB snapshots remain isolated. Test close/failed-init/fork cleanup. | P7 |
| R2-03 commit/cache failure | Before commit: DB/cache unchanged. After commit before publication: halt stays persisted, engine unavailable, no stale ALLOW; validated restart reloads halt. | P7 |
| R2-04 non-reentrant bootstrap | Bounded completion proves no nested-lock/transaction deadlock; pristine DB ends at 18/3. Failure injection at each stage leaves no partial demo traces/audits or published cache. | P8 |
| R2-05 empty nonpristine database | Enable halt in valid empty v2, start public mode: preserve halt, skip demos, truthful unseeded readiness, admitted evaluations halt. Missing controls still fail closed. | P8 |
| R2-06 corrupt/orphan ledger | Tamper metadata, remove middle row, or create orphan gate trace: verifier fails and latches unavailability; subsequent calls cannot append. Empty-chain verification also checks orphan traces. | P7/P8 |
| R2-07 lost response after commit | Disconnect after commit: intact trace/audit survives. Explicit retry creates another evaluation; no false exactly-once promise or deletion to conceal delivery uncertainty. | P8 |
| R2-08 public protection | Original/alias judge denial precedes every provider transport; spoofed IP headers cannot bypass buckets; oversized streamed bodies cannot mutate; private DB rejected; export cannot select paths. | P8/P10 |
| R2-09 keyboard/drafts | Gate editor J/K/G/B/E/Cmd-Ctrl+Enter never mutates reviewer; returning/jumping preserves or resolves edits through Save/Discard/Cancel. Verify real DB state. | P9 |
| R2-10 restart/replacement | Same-container stop/start preserves counts/toggles/reviews/capacity; fresh isolated filesystem seeds 18/3. No guaranteed reset from a process restart. | P10 |

Required phase-audit coverage: 7.5 individually reports R2-01/02/03/06; 8.5 reports R2-01/04/05/06/07/08; 9.5 reports R2-09; 10.5 reports all ten. No universally attack-proof claim follows from this plan or its simulator.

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
Output a concise final criterion/evidence/PASS-or-FAIL table, actual changed-file scope, and GO / NO-GO for Release 1 local TraceGuard delivery. Release 2 is planned separately below; a later explicit Prompt 7.1 starts its fresh chat. Stop without committing, pushing, deploying, or starting another build phase.
```

## Release 2 Execution Playbook — Phases 7–10

Planning does not implement the new APIs/tables. Begin implementation with an explicitly invoked Prompt 7.1. C9–C15 are proposed contracts grounded in the audited Release 1 integration points. Each phase has a kickoff, three cohesive implementation slices, and a final audit/handoff: **five prompts per phase, twenty new prompts**.

## Phase 7 — Sub-50ms Kill-Switch Engine, OWASP/PII MCP Policies & SHA-256 Tamper-Evident Audit Storage

**Exit checklist P7:** P7-A valid v1 data migrates atomically to v2 and old contracts remain usable; P7-B global/group halt precedence, four toggles and strict policy boundaries pass; P7-C raw arguments are evaluated but only scrubbed data persists; P7-D audit+native trace commits are atomic, concurrent appends never fork, tampering is detected; P7-E cache commit ordering/fail-closed errors and measured <5 ms decision / <50 ms persisted-decision reference targets pass; P7-F full Ruff/pytest/typecheck/build/hygiene gates and <75-line handoff pass.

### Prompt 7.1 — Phase Kickoff & Prior-Phase Audit

```markdown
Start a fresh chat for TraceGuard Phase 7. Read STATE.md, prompts.md How to Run/C9-C15, and Phase 6's P6-A through P6-F plus Phase 7's checklist. Read C0-C8 only for referenced legacy contracts. Inspect relevant scopes of pyproject.toml, .env.example, config.py, models.py, storage.py, scrubber.py, server.py, cli.py, seed.py, ui/package.json/vite.config.ts/src/App.tsx/src/api.ts/src/types.ts, the workflow, and their named tests. No recursive indexing.
Verify branch/base/status and actual revision; confirm schema 1 or an explicitly documented later version with a temporary DB, native Trace/Span models, /api routes, storage transaction ownership, Node/pnpm versions, bootstrap guards, and workflow-test constraints from C9. Do not infer implementation from old STATE counts.
Run uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/; pnpm --dir ui typecheck; pnpm --dir ui build; git diff --check; git status --short. Remove provider keys/TRACEGUARD_TARGET from the test environment; do not use the private DB. Inspect the browser performance report's actual target_met and cold/warm p95: a green pytest exit alone does not prove <50 ms. Treat hosted results as historical unless rerun.
If ANY prior-phase check fails or contract is missing, write a concise prerequisite fix plan, repair only its owning files/tests, and re-verify before Phase 7 work. Never lower thresholds or silently change schemas/routes to hide drift. Missing tooling/external evidence is a named blocker/limit, not fabricated PASS.
Output a concise P6 criterion/evidence/PASS-or-FAIL table and exact contract deltas. End ready for Prompt 7.2 or NO-GO with blocking evidence. Stop; do not implement the new engine in this kickoff.
```

### Prompt 7.2 — Version-2 Migration and Canonical Guard Types

```markdown
Implement only TraceGuard Prompt 7.2 after 7.1 passes. Read STATE.md and prompts.md C9-C12.

Files to Read: models.py:CanonicalId/Source/TraceSummary/HealthResponse; storage.py:_identifier/_SCHEMA/_migrate/_SUMMARY_SELECT/Storage._transaction/insert_bundle; server.py:health/bootstrap/ingest; ui/src/types.ts strict guards; corresponding tests/test_storage.py/test_server_cli.py/test_e2e.py scopes.
Files to Create/Modify: src/traceguard/models.py, storage.py, server.py (schema/bootstrap/reserved-source compatibility only), ui/src/types.ts (matching types/guards only), tests/test_storage.py, tests/test_server_cli.py, tests/test_e2e.py (affected schema fixtures only). This is one coordinated migration slice; no guard UI or endpoints yet.
Exact Function/API/Schema Contracts: C10 schema 2 with guard_controls, guard_policies, guard_audit_log including payload_json; immutable v1 DDL validation followed by safe source/ID CHECK expansion and table rebuild. Add proposed C11/C12 Guard* models using CanonicalModel conventions; add mcp_policy_gate IDs/Source, joined nullable TraceSummary.guard, and health/bootstrap version 2. Preserve dataset format 1, statuses/kinds, routes, rows/reviews/runs/FKs/indexes, WAL/pool settings and future-version rejection. Factor connection-scoped scrubbed bundle insertion while preserving public insert_bundle semantics; reserve gate source for the atomic service and reject it in ordinary ingest.
Edge Cases to Handle: fresh 0->2, populated 1->2, reopen, concurrent migration, drift/future rejection, failure midway through copy/rename/index/version update, FK restoration/foreign_key_check, leaked temporary tables, parent IDs, derived badge SQL projection, strict bootstrap shape, and no toggle reset. Genuine old-schema fixtures must not import new DDL and relabel it version 1.
Create four control/four policy defaults only in the migration transaction. Reopened v2 validates the exact expected set without filling missing rows; implement R2-01 even for an empty v2 DB.
Verification Commands: uv run --no-sync ruff check src tests; pnpm --dir ui typecheck; pnpm --dir ui build; uv run --no-sync pytest -v tests/test_storage.py tests/test_server_cli.py tests/test_e2e.py; git diff --check. Compare all legacy rows/review/judge hashes before and after; prove rollback preserves version/data and reopen yields WAL/FK ON.
Do not touch unrelated files or add dependencies. Report migration/type compatibility evidence and stop before 7.3.
```

### Prompt 7.3 — Kill Controls, Deterministic Policies, and PII Coverage

```markdown
Implement only TraceGuard Prompt 7.3 after 7.2 passes. Read STATE.md and prompts.md C10-C11/C12 preset definitions.

Files to Read: models.py Guard* types; storage.py pool/transaction/normalization/guard schema; scrubber.py sensitive patterns/limits; tests/test_scrubber.py negative fixtures.
Files to Create/Modify: src/traceguard/kill_switch.py, storage.py (control/policy persistence methods only), scrubber.py, tests/test_kill_switch.py, tests/test_scrubber.py.
Exact Function/API/Schema Contracts: initialize/load global plus three group controls and exactly four policies; enabled kill means HALT. Implement typed pure decision helpers and GuardEngine initialize/state/control-update internals. Global -> group -> C11 ordered enabled policies; strict bool/numeric/known-tool validation; no LLM/process/SQL execution/network. Module-level threading.Lock, immutable per-DB snapshots, commit-before-cache-update, safe fixed rule/reason IDs and explicit GuardUnavailableError. Keep final evaluate/audit receipt implementation for 7.4; no fake hashes or placeholder success.
Edge Cases to Handle: inclusive 20/120 PLC bounds, 10000/10000.01 transfer threshold, true vs "true" vs 1, missing parameters, nested keys/arrays, Unicode/spacing, approval not overriding other rules, unknown group/tool/rule, individual rule disabled, kill overriding every policy, failed control commit leaving cache unchanged, separate app/DB isolation and restart loading. Extend SSN/PAN/Aadhaar/card scrubbing without breaking telemetry allowlists, company-like negative keys, stable IDs/dates or idempotence. Evaluate raw text before scrub; never persist/log raw values.
Implement C11's single-active-engine registry/lifecycle and R2-02/R2-03: alias-path duplicate initialization, loser cleanup, DB isolation, use-after-close and committed-toggle/publication failure. Initialization never repairs missing v2 rows.
Verification Commands: uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_kill_switch.py tests/test_scrubber.py tests/test_storage.py; git diff --check. Use full policy/enablement/kill-precedence matrices, exact boundaries, canaries, barriers for cache races and network/process spies that fail if invoked.
Do not touch unrelated files, add dependencies, use arbitrary policy eval/exec or claim audit durability before 7.4. Report actual cases/counts and stop.
```

### Prompt 7.4 — Atomic Audit Chain, Native Traces, and Latency Benchmark

```markdown
Implement only TraceGuard Prompt 7.4 after 7.3 passes. Read STATE.md and prompts.md C10-C12/C15.

Files to Read: kill_switch.py decision/cache helpers; storage.py connection-scoped insertion/guard schema; models.py Trace/Span/Guard* types; tests/test_storage.py transaction/fork fixtures.
Files to Create/Modify: src/traceguard/kill_switch.py, storage.py, tests/test_kill_switch.py, tests/test_storage.py (atomic-helper coverage).
Exact Function/API/Schema Contracts: finish GuardEngine.evaluate/get_state/list_audit/verify_audit_chain and storage-owned atomic append helpers. One module lock + BEGIN IMMEDIATE encloses chain-tail read, scrubbed native trace/span insert, sequence allocation, hashes, receipt metadata and commit. C11 exact SHA-256 formula uses seq; payload_json binds omitted metadata and enables recomputation. Each ALLOW/BLOCK/HALT has one audit/trace; only ALLOW has execute_tool child/simulated_result. No nested public insert_bundle, second commit, real tool execution or receipt before durability. Measure decision_latency_ms before persistence and total_latency_ms after commit as locked.
Edge Cases to Handle: empty chain, simultaneous threaded/separate-process appenders, failure between trace/row/hash/commit, changed/deleted/reordered middle row, tampered agent_id/latency/payload/prev_hash/native span, stale tail reads, missing trace, closed/locked/full DB, bounded metrics/cursors and timeout/lease cleanup. Verify under one read snapshot; explain full-history rewrite/tail truncation limits without external anchoring. A known invalid ledger makes evaluation unavailable.
Implement R2-06 with already-locked helpers; never reacquire the non-reentrant lock via a public method. Separate-process no-fork tests use storage append transactions and do not claim cross-process cache coherence. Orphan gate traces invalidate even an empty chain.
Verification Commands: uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_kill_switch.py tests/test_storage.py; pnpm --dir ui typecheck; pnpm --dir ui build; git diff --check. Run test_guard_latency_benchmark per C15: real WAL, 100 warmups/1000 serial/500 eight-thread calls. Inspect guard-performance.json and explicitly assert decision p95<5 ms and total p95<50 ms in both groups on the named reference host. Record maxima, no-fork/row-count assertions and target flags, not just pytest exit. Use only temporary benchmark/tamper databases.
Do not touch unrelated files or add dependencies. Report actual persistence/timing evidence and stop before 7.5.
```

### Prompt 7.5 — Phase Audit, Gap Completion & STATE.md Handoff

```markdown
Audit and finish TraceGuard Phase 7. Read STATE.md, prompts.md C9-C12/C15, P7 checklist, and every changed file from 7.2-7.4, limited to relevant scopes.
Files to Create/Modify: Phase 7 files/tests and specifically defective prerequisite files/tests only, plus STATE.md. No Phase 8 HTTP/demo deployment work.
Audit P7-A through P7-F: real v1 migration/rollback/legacy data preservation, source/types/bootstrap, kill/policy precedence, raw evaluation versus scrubbed storage, commit/cache order, atomic receipts, concurrent/tampered chain verification, fail-closed failures, bounded memory/waits and measured reference targets. Check security leaks, AI slop, dead code, TODO placeholders, hardcoded paths, missing error handling, unguarded broad exceptions, broken types, untested branches and misleading tamper-proof/SLA claims.
If ANY gap exists, write a concise fix plan, implement remaining fixes immediately, then rerun affected checks and full C15 Ruff/pytest/typecheck/build/hygiene gates. Inspect guard-performance.json and existing reviewer performance.json target flags; a generated report alone is not a passing latency gate. Preserve actual evidence rather than rerunning blindly until a noisy sample passes.
Update STATE.md under 75 lines with retained Release 1 evidence, completed Phase 7 files, commands/exits/actual test counts, schema 2, source/table/hash/timing contracts, limitations and next prompt 8.1.
Output criterion/evidence/PASS-or-FAIL table and GO / NO-GO for a fresh Phase 8 chat. Stop; no commit/push/deploy or next-phase implementation.
```

## Phase 8 — Guard REST API Endpoints, Public Demo Hardening, Rate Limiting & Startup Auto-Seed

**Exit checklist P8:** P8-A seven guard routes plus /healthz and explicit aliases have correct envelopes/statuses; P8-B local defaults preserved and public Host/Origin/proxy/body/headers validated; P8-C rolling IP/capacity limits reject without side effects; P8-D judge/export/ingest protection covers original and alias paths; P8-E atomic startup produces 18 traces/3 valid audit entries once and preserves restarts; P8-F real HTTP/offline full gates, latency evidence and <75-line handoff pass.

### Prompt 8.1 — Phase Kickoff & Prior-Phase Audit

```markdown
Start a fresh chat for TraceGuard Phase 8. Read STATE.md, prompts.md C9-C15 and Phase 7/8 checklists. Inspect kill_switch.py, models.py/storage.py migration/guard scopes, scrubber.py PII changes, matching ui/src/types.ts schema guards, tests/test_kill_switch.py/test_storage.py/test_scrubber.py and required server/config/CLI scopes.
Run uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/; pnpm --dir ui typecheck; pnpm --dir ui build; git diff --check; git status --short with isolated DBs/providers disabled. Verify each P7-A through P7-F against current code/output: populated-v1 upgrade, legacy compatibility, kill/rule boundaries, scrubbed payload, atomic failures, no-fork appends, cache order and hash recomputation. Explicitly read benchmark target flags/p95/max and reviewer target_met.
If ANY previous-phase check fails or contract is missing, repair its owner/tests FIRST and re-verify. Do not expose guard HTTP routes until P7 passes. No mock DB substitution, widened timing budgets or provider calls.
Output concise Audit Pass/Fail table with actual evidence/counts and readiness for Prompt 8.2 or NO-GO. Stop.
```

### Prompt 8.2 — Mode-Aware Configuration and Public Request Boundaries

```markdown
Implement only TraceGuard Prompt 8.2 after 8.1 passes. Read STATE.md and prompts.md C9-C10/C12-C13.

Files to Read: config.py:Settings/load_settings/_ENV_FIELDS/_loopback_url; server.py:_LocalSecurity/_LocalCORS/headers/health/bootstrap/judge/render_export; cli.py:ui/_replace_settings; ui/src/types.ts health guards; existing local-security tests.
Files to Create/Modify: src/traceguard/config.py, server.py, cli.py (mode-aware bind/proxy only), models.py (health public_demo), .env.example, ui/src/types.ts (health guard), tests/test_guard_api.py, tests/test_server_cli.py (changed-contract cases).
Exact Function/API/Schema Contracts: C10 PUBLIC_DEMO/ALLOW_LIVE_JUDGE, HOST/PORT/ALLOWED_ORIGINS precedence, separate demo DB, exact origins/derived Host list and explicit trusted proxy CIDRs; local remains 127.0.0.1:8765. Extend existing ASGI boundary with 256 KiB guard/public cap versus 2 MiB local legacy cap, streamed-byte/duplicate-key validation, security headers/no-store. Implement bounded monotonic sliding windows: 60 mutations/min/IP, public verification 6/min, 429/Retry-After, safe bucket overflow and trusted-peer-only IP resolution. Public original judge denies before providers unless live opt-in; public ingest denied; export stays path-free/download-only. Update health JSON/bootstrap TS together.
Edge Cases to Handle: alias conflicts, invalid bool/port/wildcard/URL, tunnel setup without external origin, bind versus HTTP Host, duplicate/forged forwarding/Host/Origin, IPv4/IPv6, fake-IP bypass, 60th/61st request/exact expiry, races/bucket saturation, chunked/no-length/oversize/compressed JSON, headers on errors, unknown routes and no provider invocation on denial. Missing Origin remains CLI-compatible, not authentication.
Verification Commands: uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_guard_api.py tests/test_server_cli.py; pnpm --dir ui typecheck; pnpm --dir ui build; git diff --check. Use fake monotonic clocks/barriers and real TestClient/HTTP; never sleep for the rate window. Confirm local legacy limits and quota-disabled public behavior.
Do not touch unrelated files, add dependencies/auth/Redis or publish a service. Report protection/compatibility evidence and stop before 8.3.
```

### Prompt 8.3 — Guard Routes, Scenarios, and Readiness

```markdown
Implement only TraceGuard Prompt 8.3 after 8.2 passes. Read STATE.md and prompts.md C11-C13.

Files to Read: server.py:create_app/lifespan/database/static/router order; kill_switch.py:GuardEngine services; models.py Guard* envelopes; seed.py catalog; ui/src/api.ts error contract.
Files to Create/Modify: src/traceguard/server.py, kill_switch.py (six constant scenario definitions only), tests/test_guard_api.py, tests/test_server_cli.py (alias/health/error cases).
Exact Function/API/Schema Contracts: all seven C12 /api/v1/guard routes, /healthz, and versioned judge/export-tests aliases share existing protected handlers. Own GuardEngine in lifespan; sync lock/SQLite/evaluation/verification work runs in threadpool. Evaluate returns decision at true HTTP 200/403/409 with committed receipt; validation/rate/infrastructure errors use ErrorResponse without invented receipt. State uses persisted counts/decision p95 and labelled process-local total samples. Cursor pages differ from full-snapshot verification. Six scenarios match C12; cheap nonmutating health reports degraded 503 if DB/UI/engine unavailable.
Edge Cases to Handle: unknown tool/group/rule, acknowledged toggle then evaluation, global/group/policy precedence, concurrency, alias bypass, empty ledger/null p95, invalid cursor/limit, valid=false chain, repeated valid calls each yielding new audit IDs, reserved-source ingest, missing/corrupt schema, request cancellation with atomic outcome, unknown API/static collision and private errors. Each admitted call has one trace/audit and allowed-only execution child.
Verification Commands: uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_guard_api.py tests/test_server_cli.py tests/test_kill_switch.py; git diff --check. Real temp WAL/HTTP: assert status/body pairing, linked rows/hashes, all six default scenarios plus global/group halt. Disabled judge through either URL invokes no Gemini/Groq/Ollama transport. Downloaded pytest is valid without repository mutation/target execution.
Do not touch unrelated files or add dependencies. Report route/status matrix and stop before 8.4.
```

### Prompt 8.4 — Atomic Public Bootstrap and Ephemeral Restarts

```markdown
Implement only TraceGuard Prompt 8.4 after 8.3 passes. Read STATE.md and prompts.md C10-C13.

Files to Read: seed.py:_catalog/_bundle/seed_demo; storage.py scoped bundle/review/audit inserts; kill_switch.py prepared decisions/snapshots; server.py lifespan/readiness; tests/test_adapters.py seeder assertions.
Files to Create/Modify: src/traceguard/seed.py, storage.py (atomic bootstrap entry point), server.py (lifespan call), kill_switch.py (prepared-decision reuse only), tests/test_guard_api.py, tests/test_adapters.py (catalog compatibility).
Exact Function/API/Schema Contracts: seed_public_demo(storage: Storage, engine: GuardEngine) -> bool is true only for a newly committed bootstrap. Under engine lock and one storage transaction recheck empty traces; insert existing 15 demos/reviews plus 3 deterministic evaluated/hashed guard traces ALLOW/BLOCK/HALT; restore temporarily halted group defaults before commit. Do not nest public seed_demo's separate commits. Storage owns typed transaction mechanics/SQLite; seed owns catalog/orchestration. Nonempty demo DB preserves toggles/reviews/audits; local mode never auto-seeds. Public 2000-entry capacity rejects new evaluations without pruning history and advertises full status.
Edge Cases to Handle: empty DB, restart with edits/halts, simultaneous initializers, failures after each stage, existing private-source DB rejection, audit insertion failure, restored defaults, canary scrubbing, valid restart chain, no keys/model downloads, and a new ephemeral replacement DB. Initial result is exactly 18 traces/3 audits; local traceguard seed stays 15 and idempotent.
Apply C13 pristine-bootstrap conditions and R2-04/R2-05. Preserve an empty v2 DB's acknowledged halt without inserting demos; missing controls fail closed. Use private already-locked, connection-scoped helpers; no startup/default-row auto-repair.
Verification Commands: uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_guard_api.py tests/test_adapters.py tests/test_kill_switch.py; pnpm --dir ui typecheck; pnpm --dir ui build; git diff --check. Run lifespan twice on one DB and once on a fresh DB, compare counts/hashes/settings, inject transaction failures and prove no partial bootstrap/private DB writes. Anonymous requests cannot burn provider quota or choose export paths.
Do not touch unrelated files or add dependencies. Report startup/restart/rollback counts and stop before 8.5.
```

### Prompt 8.5 — Phase Audit, Gap Completion & STATE.md Handoff

```markdown
Audit and finish TraceGuard Phase 8. Read STATE.md, prompts.md C10-C15, P8 checklist and every config/server/CLI/seed/storage/model/UI-guard/test scope changed this phase.
Files to Create/Modify: Phase 8 files/tests and defective prerequisite owners/tests only, plus STATE.md. No Phase 9 workspace or deployment work.
Audit P8-A through P8-F: routes/aliases/statuses/receipts, type compatibility, local/public mode, Host/Origin/CORS/proxy trust, rate/IP spoofing/memory limits, fixed/chunked 256 KiB bodies, judge/export/ingest protection, health, 18/3 atomic bootstrap/restart, integrity and reference latency. Check security leaks, AI slop, dead code, TODO placeholders, hardcoded paths, missing error handling, unguarded broad exceptions, broken types, untested branches and misleading user-facing status.
If ANY gap exists, write a concise fix plan, implement fixes immediately, then run affected tests and full C15 Ruff/pytest/typecheck/build/hygiene gates. Include real HTTP/body/forwarding tests and direct persisted state/ledger/trace readback; mocks only at optional provider boundaries. Inspect current performance reports if measured paths changed, retaining failures/maxima honestly.
Update STATE.md under 75 lines with retained prior-release evidence, completed files, actual commands/test counts, routes/env precedence/limits, bootstrap/quota contracts, caveats and next prompt 9.1.
Output criterion/evidence/PASS-or-FAIL table and GO / NO-GO for a fresh Phase 9 chat. Stop; no commit/push/tunnel/public deployment.
```

## Phase 9 — Interactive Kill-Switch & MCP Policy Gate UI + Trace Waterfall Integration + ui/dist Bundle

**Exit checklist P9:** P9-A both workspaces and typed 200/403/409 client contracts work; P9-B global/group/policy controls reflect durable state; P9-C six presets/editable JSON/simulator show truthful decisions/timing; P9-D ledger/full verification/trace jump/badges use real committed data; P9-E keyboard/draft/race/accessibility/offline behavior preserves reviewer; P9-F production bundle/browser/reference performance/full gates and <75-line handoff pass.

### Prompt 9.1 — Phase Kickoff & Prior-Phase Audit

```markdown
Start a fresh chat for TraceGuard Phase 9. Read STATE.md, prompts.md C9-C15 and Phase 8/9 checklists. Inspect server.py guard/security/lifespan, config.py mode settings, models.py Guard*/health/summary shapes, kill_switch.py services, seed.py bootstrap, tests/test_guard_api.py and existing App.tsx/api.ts/types.ts/component interfaces.
Run uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/; pnpm --dir ui typecheck; pnpm --dir ui build; git diff --check; git status --short with provider-free isolated settings. Verify P8-A through P8-F: exact 200/403/409 envelopes, fresh 18/3 and unchanged restart, aliases/quota protection, rate/body/proxy boundaries, health/static precedence and persisted chain/trace readback. Inspect benchmark flags, not stale STATE prose.
If ANY prior-phase check fails or backend contract is missing, repair the prerequisite owner/tests FIRST and re-verify. Never invent a nonexistent UI integration or silently turn a normal policy 403 into a transport failure.
Output concise Audit Pass/Fail table, confirmed API-to-TypeScript mapping and readiness for Prompt 9.2 or NO-GO. Stop.
```

### Prompt 9.2 — Typed Guard Transport and Workspace Navigation

```markdown
Implement only TraceGuard Prompt 9.2 after 9.1 passes. Read STATE.md and prompts.md C10/C12/C14.

Files to Read: ui/src/api.ts:send/request/responseError; types.ts:Guard<T>/strict guards/health/summary; App.tsx initialSnapshot/navigation/unsaved dialog/shortcuts/readiness; main.tsx; actual server response types.
Files to Create/Modify: ui/src/types.ts, api.ts, App.tsx, components/GuardWorkspace.tsx, styles.css (navigation/banner/layout frame only), tests/test_guard_e2e.py. No dependency/router.
Exact Function/API/Schema Contracts: typed Guard* request/state/scenario/audit parsers; evaluateGuard accepts body-consistent HTTP 200/403/409 decisions as normal results. Middleware 403/429/503 remains ApiError, with Retry-After; old reviewer transport stays intact. Add accessible Trace Reviewer / Kill-Switch & MCP Gate tabs, public sandbox banner/status from real health and bounded three-pane guard frame with truthful loading/error content. Reviewer remains default with unchanged bootstrap/C0 readiness. Guard-only code may lazy-load to preserve startup.
Edge Cases to Handle: malformed/mismatched status envelopes, missing/invalid receipts, unknown enums, stale/aborted calls, StrictMode effects, workspace focus, reviewer draft retention when switching away, pending save and returning with selection/filter intact. Disable ALL reviewer global shortcuts including Cmd/Ctrl+Enter while gate is active; preserve editable/IME rules in reviewer. No fake completed controls before 9.3.
Verification Commands: pnpm --dir ui typecheck; pnpm --dir ui build; uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_guard_e2e.py tests/test_e2e.py; git diff --check. Real built app/temp DB/browser for navigation; deliberately malformed transport fixtures are labelled as such. Assert accessible tabs/hidden panels, no shortcut review mutation in gate and no console/unhandled errors.
Do not touch unrelated files or add dependencies. Report contract/navigation evidence and stop before 9.3.
```

### Prompt 9.3 — Persistent Controls and Enterprise Agent Simulator

```markdown
Implement only TraceGuard Prompt 9.3 after 9.2 passes. Read STATE.md and prompts.md C11-C14.

Files to Read: GuardWorkspace.tsx, api.ts/types.ts, App.tsx workspace callbacks, styles.css pane patterns; actual state/scenario/toggle/evaluate endpoints.
Files to Create/Modify: ui/src/components/GuardControls.tsx, GuardSimulator.tsx, GuardWorkspace.tsx, ui/src/styles.css (new components), tests/test_guard_e2e.py.
Exact Function/API/Schema Contracts: C14 global/group/four-policy controls with enabled=HALT, reason, persisted state, pending/error feedback. Six scenario chips populate strict editable JSON and agent/group/tool; explicit Execute MCP Tool Call submits once and renders status/rule/reason, simulated output, trace receipt and total/decision timing. Mark sub-50 target met/missed from total_latency_ms, not decision-only or network timing. Typed props/callbacks; Inspect Trace callback is wired to actual reviewer navigation in 9.4.
Edge Cases to Handle: invalid/oversize JSON, wrong scalar types, preset change during request, double click, failed/rapid toggle, global halt over safe preset, group isolation, disabled policy versus other enabled rules, 429 retry, 503 capacity/storage, null metrics, hostile text and shared-state refresh without overwriting drafts. Never execute on chip selection, in background, or against real tools/providers.
Verification Commands: pnpm --dir ui typecheck; pnpm --dir ui build; uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_guard_e2e.py; git diff --check. Browser executes all six presets against the real engine, toggles global/group/every rule, edits JSON, reloads and asserts persisted controls/actual status/rule/rows. Mock only deliberate failure responses, not successful mutations.
Do not touch unrelated files or add dependencies. Report durable control/decision evidence and stop before 9.4.
```

### Prompt 9.4 — Audit Ledger, Trace Jump, and Reviewer Integration

```markdown
Implement only TraceGuard Prompt 9.4 after 9.3 passes. Read STATE.md and prompts.md C10-C14.

Files to Read: GuardWorkspace.tsx/GuardSimulator.tsx; App.tsx:Navigation/requestNavigation/list/detail/drafts; TraceList.tsx/SpanWaterfall.tsx; api.ts/types.ts badge/ledger/verification types; tests/test_e2e.py keyboard/dirty-navigation cases.
Files to Create/Modify: ui/src/components/GuardAuditLedger.tsx, GuardWorkspace.tsx, TraceList.tsx, SpanWaterfall.tsx, ui/src/App.tsx (trace jump/badges), styles.css (responsive/ledger polish), tests/test_guard_e2e.py. Keep this to the coherent gate-to-reviewer integration.
Exact Function/API/Schema Contracts: committed seq DESC ledger with pagination/full-hash access; explicit full-chain proof including valid=false/broken seq. Refresh after own operations and at most one nonoverlapping poll per five seconds while visible; stop/abort on hide/unmount, never poll verification. Inspect Trace switches to reviewer, clears incompatible filter/offset, loads exact committed ID, selects policy_gate and shows allowed-only execute_tool plus joined BLOCKED 403/HALTED 409 badges. Existing Save/Discard/Cancel protects replacement of a dirty trace; cancel preserves draft/workspace.
Edge Cases to Handle: trace outside page/filter, stale verification/ledger, pagination gaps versus corruption, empty ledger, invalid hash, concurrent visitors, capacity/rate error, visibility resume, editor focus/IME across tabs, 320px width, long payloads and failed jump/detail. Header/banner/panes fit 100vh/100dvh; focus/status labels, escaped text/CSP, zero horizontal body overflow and no external assets.
Verification Commands: pnpm --dir ui typecheck; pnpm --dir ui build; uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_guard_e2e.py tests/test_e2e.py; git diff --check. Prove real chain/corruption on isolated DB, durable jump/readback, save/discard/cancel, every keyboard focus mode, banner/no external requests. Inspect desktop/narrow screenshots and unchanged C0 30-cold/30-warm reference report target_met; do not remove controls or move readiness earlier.
Do not touch unrelated files or add dependencies. Report browser/performance evidence and stop before 9.5.
```

### Prompt 9.5 — Phase Audit, Gap Completion & STATE.md Handoff

```markdown
Audit and finish TraceGuard Phase 9. Read STATE.md, prompts.md C10-C15, P9 checklist and every changed UI/browser-test scope.
Files to Create/Modify: Phase 9 files/tests and specifically defective prerequisite files/tests only, plus STATE.md. No packaging/publishing.
Audit P9-A through P9-F: actual workspaces/typed decision errors, durable controls, editable six presets, genuine total timing/status/reason, real ledger/full proof, committed trace jump/badges, public banner, polling/race cleanup, draft protection, all shortcut isolation including Ctrl/Cmd+Enter, accessibility/responsiveness/offline assets and unchanged reviewer readiness. Check security leaks, AI slop, dead code, TODO placeholders, fake controls/metrics, hardcoded paths, missing error handling, broken types, untested branches and unsupported enterprise/SLA language.
If ANY gap exists, write a concise fix plan, implement fixes immediately, then run targeted checks and full C15 Ruff/pytest/typecheck/build/hygiene gates against built ui/dist and real temp DB/server/browser. Cover public quota/rate errors, invalid chain, every dirty-navigation choice and screenshots/console/network evidence. Inspect both reference reports; unmet timing targets remain NO-GO despite passing functional tests.
Update STATE.md under 75 lines with retained prior evidence, completed files, commands/test counts, keyboard/navigation/UI contracts, measured timings, limitations and next prompt 10.1.
Output criterion/evidence/PASS-or-FAIL table and GO / NO-GO for a fresh Phase 10 chat. Stop; no commit/push/deploy/tunnel.
```

## Phase 10 — Multi-Stage Dockerfile, render.yaml Blueprint, End-to-End Verification, CI Update & Portfolio README.md

**Exit checklist P10:** P10-A compatible reproducible non-root image contains only runtime/local UI and honors PORT/one-worker constraints; P10-B valid Render Free blueprint and safe exact-origin tunnel guide; P10-C real container/HTTP/browser/hash/security/restart E2E passes; P10-D original four OS/Python combinations retained plus verified Linux container job configuration; P10-E accurate README distinguishes simulator/free-tier/ephemeral/security/timing limits; P10-F local full gates/reference targets and compact final handoff pass, separately identifying external hosting evidence.

### Prompt 10.1 — Phase Kickoff & Prior-Phase Audit

```markdown
Start a fresh chat for TraceGuard Phase 10. Read STATE.md, prompts.md C9-C15 and Phase 9/10 checklists. Inspect relevant UI App/types/api/guard components/styles, backend public/lifespan/static/guard integration, test_guard_e2e.py/test_guard_api.py/test_kill_switch.py, package/lock/workspace metadata and workflow.
Run uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/; pnpm --dir ui typecheck; pnpm --dir ui build; git diff --check; git status --short. Verify every P9-A through P9-F with actual bundle/browser/persisted evidence and explicit guard/reviewer target flags. Check Docker CLI/daemon availability without installing it or altering user services; recheck C15 official hosting/Node/Corepack requirements.
If ANY prior-phase check fails or contract is missing, write a concise prerequisite fix plan, repair its owner/tests FIRST and re-verify. Docker unavailable is a named container-verification blocker; useful config/docs work can continue but image readiness needs a real run. Never downgrade Node to incompatible 22 or disable security for reachability.
Output Audit Pass/Fail table and readiness for Prompt 10.2 or NO-GO with blockers. Stop; no registry push, public service, billing/account setup or tunnel launch.
```

### Prompt 10.2 — Non-Root Container and Render Free Blueprint

```markdown
Implement only TraceGuard Prompt 10.2 after 10.1 passes. Read STATE.md and prompts.md C9-C10/C13/C15.

Files to Read: pyproject.toml/uv.lock, ui/package.json/pnpm-lock.yaml/pnpm-workspace.yaml/vite.config.ts, config.py precedence, server.py factory/lifespan/static/health, .gitignore and README setup.
Files to Create/Modify: Dockerfile, .dockerignore, render.yaml, tests/test_deployment.py. Repair only a proven factory/config/static defect in its owner/test; report it explicitly.
Exact Function/API/Schema Contracts: C15 Node 24-compatible builder with verified Corepack/pnpm bootstrap/frozen build, Python 3.12-slim plus pinned uv/frozen production installation, explicit /app/ui/dist, non-root appuser, /tmp/traceguard.db, factory launch binding 0.0.0.0 with PORT or 8420 fallback, --workers 1, no blanket forwarded-header trust and correct exec/signal behavior. Dockerignore excludes secrets/DBs/node_modules/tests/host artifacts, retains locks/workspace/src/README. Render blueprint: one web runtime:docker plan:free service, /healthz, C15 env/origin behavior, no paid resource/disk. Set autoDeployTrigger: off where supported; artifact creation is not publishing.
Edge Cases to Handle: missing Corepack/pnpm mismatch, image engines/platforms, read-only app directory, alternate cwd, wheel versus checkout UI resolution, DB permissions, missing bundle, custom PORT/fallback, absent .env/keys, startup seed/health Host and unnecessary dev/browser binaries. Verify image references/checksums; no invented digests or npm/yarn/pip bootstrap.
Verification Commands: uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_deployment.py; pnpm --dir ui build; docker build --tag traceguard:r2-local .; git diff --check. Validate render.yaml with PyYAML and Blueprint schema/field assertions. Use the smoke harness against the real image on an ephemeral loopback-mapped host port: nonzero UID, ready /healthz, built assets/API, initial 18/3 and no providers. Only owned named test containers; cleanup in finally, never prune unrelated resources.
Do not touch unrelated files or add dependencies. Report build/run evidence and stop before 10.3; no registry/hosting deployment.
```

### Prompt 10.3 — Container E2E, Security Regression, and CI

```markdown
Implement only TraceGuard Prompt 10.3 after 10.2 passes. Read STATE.md and prompts.md C10-C15.

Files to Read: Dockerfile/.dockerignore/render.yaml, .github/workflows/traceguard-evals.yml, test_server_cli.py:test_phase6_workflow_has_portable_offline_contract, test_deployment.py/test_guard_api.py/test_guard_e2e.py and existing pipeline/privacy/performance fixtures.
Files to Create/Modify: .github/workflows/traceguard-evals.yml, tests/test_deployment.py, test_guard_api.py, test_guard_e2e.py, test_server_cli.py (workflow/affected compatibility assertions). Repair only reproduced defects in their named owners with regression tests.
Exact Function/API/Schema Contracts: retain Linux 3.11/3.14 and macOS/Windows 3.14 matrix with frozen uv/pnpm/typecheck/build/Ruff/full-pytest gates; add one Linux container-smoke job, read-only permissions, bounded timeout, verified pinned actions, no credentials/models/deployment. Deliberately update exactly-one-job/no-Docker assertions: original eval jobs stay Docker-free; only new job builds/runs image. Defaults disable both judge opt-ins, keys/hooks/models/public mode except isolated injected demo settings. Dedicated job explicitly invokes container tests; ordinary non-Docker hosts report capability skips accurately.
Edge Cases to Handle: custom PORT/fallback, non-root and read-only app tree with writable /tmp, SIGTERM/owned-process cleanup, same-container stop/start preserving ledger versus fresh replacement seeding 18/3, all decisions/toggles, concurrent real HTTP hashes, stale cache, forged source, quota denial on aliases/originals, IP spoof/rate/chunked limits, XSS/CSP/Host/Origin, broken chain, canaries absent from image layers/DB/WAL/logs/downloads, and full reviewer jump. Real container/server/SQLite/browser for happy paths; mocks only at provider/fault boundaries.
Verification Commands: C15 full local gates; docker build --tag traceguard:r2-local .; uv run --no-sync pytest -v tests/test_deployment.py -k container; uv run --no-sync pytest -v tests/test_guard_api.py tests/test_guard_e2e.py; parse workflow/render.yaml with PyYAML and run contract tests; git diff --check. Verify no outbound runtime calls while retaining mapped-loopback test access. Record current reference timing flags after measured-path changes; cloud/CI/network latency is not local-engine latency.
Do not touch unrelated files or add dependencies. Report actually executed versus only configured OS/container jobs. Stop before 10.4; no push to trigger CI or deployment unless separately requested.
```

### Prompt 10.4 — Portfolio README and Hosting/Tunnel Walkthrough

```markdown
Implement only TraceGuard Prompt 10.4 after 10.3 passes. Read STATE.md, prompts.md C9-C15, README, .env.example, actual CLI help, deployment/workflow files and verified output. Recheck C15 primary hosting docs for current limits.

Files to Read: README.md and named config/deployment/help evidence; only implementation scopes needed to resolve a factual question.
Files to Create/Modify: README.md, .env.example (comments/examples only), tests/test_deployment.py (documented command/Blueprint consistency).
Exact Function/API/Schema Contracts: preserve the private walkthrough/flowcharts; add simulator, request/response/status examples, kill/group/rule semantics, hash proof/limits, three timing measurements and waterfall integration. Add Render one-click Blueprint link from verified Git remote, exact-origin/PORT/separate demo DB, 18/3 startup, disabled judges, shared sandbox, ephemeral losses/usage limits and no enterprise safety/identity claim. Document uv/pnpm source/non-root Docker and optional Northflank/Cloud Run with actual payment/billing constraints; never call Cloud Run guaranteed zero-cost.
Give executable POSIX/PowerShell isolated-demo recipes: traceguard ui --port 8420 --no-open, then cloudflared tunnel --url http://127.0.0.1:8420; configure exact printed HTTPS origin and restart app before sharing. No wildcard trust/private DB/key exposure/public reset or zero Internet latency promise. Local default remains 8765; old routes remain /api. Explain full-history/tail hash limits, synthetic approved_by_human, blocked public judge 403 and download-only exports. Documentation/testing is not public deployment.
Edge Cases to Handle: no providers/config, exhausted free quotas, sleeping/restarted Render, changing tunnel hostname, missing cloudflared/Docker, existing private data, missing/wildcard origins, HOST/PORT conflicts and configured-but-unrun CI. No real credentials, invented badges/screenshots or misleading evidence.
Verification Commands: uv run --no-sync ruff check src tests; uv run --no-sync pytest -v tests/test_deployment.py; git diff --check. Execute local source/container walkthroughs using owned temporary DB/output/ports; verify CLI options and actual statuses/downloads. Validate tunnel command/config without launching a public tunnel; hosted/tunnel reachability remains unverified unless separately authorized/executed. Do not repeat expensive full tests solely for prose changes after valid implementation gates.
Do not touch unrelated files or add dependencies. Report documentation-backed evidence and stop before 10.5.
```

### Prompt 10.5 — Final Phase Audit, Gap Completion & Release 2 Handoff

```markdown
Audit and finish TraceGuard Phase 10 and Release 2. Read STATE.md, prompts.md C9-C15/P7-P10 checklists, every Phase 10 changed file and exact earlier owners/tests needed for end-to-end proof. No recursive indexing or completion-prose proof.
Files to Create/Modify: Phase 10 files/tests/docs, specifically defective prerequisite modules/tests and STATE.md; prompts.md only for an explicit consistently applied contract amendment. No unrelated features/dependencies.
Audit P10-A through P10-F and retained P7-P9: actual migration preservation, pure kill/policy precedence, atomic scrubbed audit/traces, no-fork verification and limits, cache consistency/fail-closed errors, public old/alias quota protection, exact origins/proxy/rate/body/header controls, atomic 18/3 startup/both restart modes, full UI/keyboard/drafts, local-only assets, real non-root image/PORT/UI/health/signals, Free blueprint, original CI plus container job and accurate README. Check security leaks, AI slop, dead code, TODO placeholders, hardcoded paths, missing error handling, unguarded broad exceptions, broken types, untested branches, fake results, UX glitches and unsupported production/zero-cost/SLA claims.
If ANY gap exists, write a concise fix plan, implement remaining fixes immediately, then rerun targeted checks and full C15 Ruff/pytest/typecheck/build/hygiene gates plus real container smoke tests. Inspect guard-performance.json (<5 ms decision/<50 ms commit-inclusive reference p95 for both serial/concurrent) and existing reviewer target flags; never weaken budgets/formulas or hide failures/skips. A required gate that cannot execute is NO-GO for that capability, not invented evidence.
Update STATE.md under 75 lines: retained Release 1 completion; each completed R2 phase/files; commands/exits/actual passed-failed-skipped counts; schema/source/API/env/hash/timing contracts; reference evidence; actual container/OS runs; hosted/tunnel/CI limitations and next action. Release 2 is complete only when required implementation/verification is done. Public publication is a separate explicit action; readiness does not prove deployment.
Output criterion/evidence/PASS-or-FAIL results and final GO / NO-GO for Release 2 deployment readiness, separately naming external verification not performed. Summarize phases/checks; no automatic Phase 11. Stop without commit/push/image publication/tunnel/account/resource creation/public deployment.
```
