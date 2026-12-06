# TraceGuard

Review agent executions locally, save human corrections, and turn BAD outputs into deterministic pytest guardrails and a golden JSONL dataset. TraceGuard combines a sync/async Python collector, JSONL importers, a three-pane reviewer, optional LLM judging, and stored-result calibration.

One Python/FastAPI process serves the API and built React SPA over loopback. SQLite schema version 1 uses WAL, atomic trace/span writes, foreign keys and a bounded connection pool. There are no hosted databases, CDNs, remote fonts or required provider accounts. Capture, review, fixture regressions and calibration work with WAN access blocked while loopback stays reachable.

## Setup

Use a source checkout, Python 3.11+, uv, Node `>=24.19.0 <25`, and pnpm `11.24.0` (see `ui/package.json`). The CI matrix configures Python 3.11/3.14; configured jobs are not evidence of execution. Installing dependencies and Chromium requires downloads; normal local review does not.

From the repository root:

```sh
uv sync --frozen --extra dev
pnpm --dir ui install --frozen-lockfile
pnpm --dir ui build
```

The editable/source installation resolves `ui/dist` from this checkout, independently of the launch directory. A wheel is not claimed to contain the UI. A missing build leaves the API available but makes `doctor` fail its required UI check.

For an isolated demo, copy the example environment and select a private database/output directory. Process environment overrides `.env`; the CLI explicitly loads `.env` in its working directory. Do not overwrite an existing `.env` when repeating setup.

POSIX shells:

```sh
cp .env.example .env
unset TRACEGUARD_TARGET GEMINI_API_KEY GROQ_API_KEY GOOGLE_API_KEY
export TRACEGUARD_ALLOW_REMOTE_JUDGE=false
export TRACEGUARD_OLLAMA_MODEL=""
export TRACEGUARD_DB_PATH="$PWD/.traceguard-demo/traceguard.db"
mkdir -p .traceguard-demo
```

PowerShell, instead of the preceding block:

```powershell
Copy-Item .env.example .env
Remove-Item Env:TRACEGUARD_TARGET, Env:GEMINI_API_KEY, Env:GROQ_API_KEY, Env:GOOGLE_API_KEY -ErrorAction SilentlyContinue
$env:TRACEGUARD_ALLOW_REMOTE_JUDGE = "false"
$env:TRACEGUARD_OLLAMA_MODEL = ""
$env:TRACEGUARD_DB_PATH = Join-Path $PWD ".traceguard-demo/traceguard.db"
New-Item -ItemType Directory -Force .traceguard-demo | Out-Null
```

## Review and export

With that environment, run:

```sh
uv run --no-sync traceguard seed
uv run --no-sync traceguard doctor
uv run --no-sync traceguard ui --no-open
```

Open `http://127.0.0.1:8765`. The seed inserts exactly 15 explicitly synthetic traces, including three exportable BAD corrections. Repeating it reports 15 duplicates and preserves saved reviews.

Select a trace, inspect its spans, choose GOOD or BAD, edit notes/corrected output and literal rules, and save. Reload to check persistence. J/K navigate, G/B label, E focuses the correction, and Cmd/Ctrl+Enter saves. Letter shortcuts ignore editable controls and IME composition. Save/Discard/Cancel protects unsaved navigation; a failed save retains the draft. Narrow screens expose keyboard-accessible pane tabs.

A BAD label alone is not exportable: the correction must be nonempty and pass every content rule, while at least one rule must fail on the textual original output. Latency alone is insufficient. Saving uses the server's scrubbed values. Export is disabled for unsaved/ineligible drafts; empty CLI exports exit 2 without replacing an existing artifact.

Stop the server with Ctrl+C, then use the same demo environment:

```sh
uv run --no-sync traceguard export-tests --out .traceguard-demo/test_regressions.py
uv run --no-sync pytest -q .traceguard-demo/test_regressions.py
uv run --no-sync traceguard export-dataset --out .traceguard-demo/golden.jsonl
```

An unchanged seed exports three cases; fixture pytest reports three passes. Existing destinations require an intentional `--force`. These demo outputs are ignored by Git. The commands use an isolated demo DB rather than your default database.

## Capture Python executions

This example is entirely local. Usage calls add deltas to the active span; root totals sum each span's own counts once.

```python
import asyncio

from traceguard import record_usage, trace_span


@trace_span("local answer", kind="llm")
def answer(question: str) -> str:
    record_usage(input_tokens=4, output_tokens=6)
    return f"Local example: {question}"


@trace_span("async agent", kind="agent")
async def agent(question: str) -> str:
    await asyncio.sleep(0)
    return answer(question)


answer("Which steps were captured?")
asyncio.run(agent("Show the nested call."))
```

The SDK reads process environment by default; it does not discover `.env` implicitly. Advanced callers can inject `Storage` with `configure_tracing`. Decorators preserve host results/exceptions and sync/async signatures; telemetry failures emit safe diagnostics and can lose capture without failing the host. Awaited child tasks are captured; detached work after root completion becomes a new trace. Generator iteration tracing is unsupported.

## Import JSONL and use the CLI

All commands accept root `--db PATH`, for example `uv run --no-sync traceguard --db "data folder/traces.db" seed`.

| Command | Behavior |
| --- | --- |
| `ingest FILE --format otlp\|gemini\|codex` | Stream a UTF-8 JSONL file; `FILE=-` reads stdin. Safe warnings identify malformed lines without their contents. |
| `ui [--host HOST] [--port PORT] [--no-open]` | Serve the built UI/API on loopback; no automatic build/download. |
| `calibrate --rubric-file PATH [--run-judge]` | Read stored judgments by default; `--run-judge` explicitly requests new judging. |
| `export-tests --out PATH [--force]` | Export standalone fixture/live-hook pytest; default path is the tracked sanitized regression example, so use a private `--out` for personal data. |
| `export-dataset --out PATH [--force]` | Export schema-version-1 golden JSONL; default `traceguard-golden.jsonl`. |
| `seed` | Insert 15 deterministic demos idempotently. |
| `doctor [--ping]` | Check runtime, DB/PRAGMAs/schema, build and provider configuration. Default is offline; `--ping` opts into bounded synthetic provider probes. |

Exit codes: 0 success/warnings/duplicates, 1 operational failure, 2 invalid arguments/no usable input/no eligible export. See each command's `--help` for exact flags.

Importer compatibility is fixture-verified, not a promise to accept arbitrary producer versions:

- **OTLP:** one JSON export object per line, `resourceSpans[].scopeSpans[].spans[]`, plus legacy `instrumentationLibrarySpans`; typed attributes, nanosecond times, IDs/parents and `gen_ai.usage.*` counts. This is a file importer, not an OTLP network collector.
- **Gemini CLI:** `init`, `message` role/content and deltas, `tool_use` tool ID/name/parameters, `tool_result` output/status, and `result` status/stats. Session usage is counted once.
- **Codex exec:** thread/turn events and item start/update/completion, user/agent text, command/MCP-tool payloads and turn usage. Item updates are snapshots; missing user input is explicitly marked unavailable.

Malformed records do not stop later valid records. Buffers/lines are bounded. Stable content identities make repeated imports idempotent; changed content under an existing explicit identity is a reported conflict, never an overwrite of human review.

## Evaluation levels and both pytest modes

**L1** checks trimmed, case-sensitive literal substrings and exports regressions. **L2** optionally judges original scrubbed evidence, excluding human corrections, and records rubric/trace hashes and requested/resolved model provenance. **L3** measures stored judge agreement against human labels; it does not train a model or establish ground truth.

**Fixture Guardrail Mode** is the default. With `TRACEGUARD_TARGET` unset, standalone exported tests require the saved correction to pass every content rule and the saved original BAD output to fail at least one. They import no target/TraceGuard/provider SDK and make no API calls. They do not prove current application behavior or live latency. Clear an inherited target before fixture tests:

```sh
unset TRACEGUARD_TARGET
uv run --no-sync pytest -q .traceguard-demo/test_regressions.py
```

PowerShell equivalent: `Remove-Item Env:TRACEGUARD_TARGET -ErrorAction SilentlyContinue` before the same pytest command.

**Live Target Hook Mode** activates only for an explicit trusted callable. It invokes `fn(user_input)` once per case with the stored JSON-compatible positional value, awaits async results, requires a string, checks all rules, and enforces an optional elapsed latency limit. Target failures do not fall back to fixtures. Your callable may access services or incur costs; TraceGuard cannot make it offline or free.

```sh
export TRACEGUARD_TARGET="my_app:answer"
uv run --no-sync pytest -q .traceguard-demo/test_regressions.py
unset TRACEGUARD_TARGET
```

In PowerShell use `$env:TRACEGUARD_TARGET = "my_app:answer"`, then the same pytest command, then `Remove-Item Env:TRACEGUARD_TARGET`. Replace the module/function with your own importable, trusted application entry point.

Calibration keeps each rubric hash/provider/requested-model/resolved-model cohort separate, selects the latest successful nonstale judgment per reviewed trace, and reports exclusions. **Human BAD and judge FAIL are positive**: TP=BAD/FAIL, FN=BAD/PASS, TN=GOOD/PASS, FP=GOOD/FAIL.

- Recall = TP/(TP+FN); specificity = TN/(TN+FP); precision = TP/(TP+FP).
- Accuracy = (TP+TN)/N; F1 = 2TP/(2TP+FP+FN).
- Kappa = (accuracy−pₑ)/(1−pₑ), where pₑ=((TP+FN)(TP+FP)+(TN+FP)(TN+FN))/N².

Undefined denominators produce JSON `null`/UI N/A and warnings. N<30, either human class below 10, and single-class/prediction samples trigger adequacy warnings, not confidence claims. The golden case TP=8/FN=2/TN=9/FP=1 gives recall=.8, specificity=.9, precision=8/9, accuracy=.85, F1=16/19, kappa=.7 and the small-sample warning.

## Optional providers

Remote judging is disabled by default, even with keys. Explicit enablement (`TRACEGUARD_ALLOW_REMOTE_JUDGE=true`), a configured key and a verified model are required. Eligible providers are attempted Gemini → Groq → configured loopback Ollama, at most once each, with SDK retries disabled, 10 seconds per provider and a 30-second total deadline. Failures/unavailability have a null verdict and sanitized codes; there is no silent model substitution.

Defaults are preserved as examples, **not verified working free-tier choices**. Checked 2026-12-07: Google documents `gemini-2.5-flash` deprecation and automatic routing; Groq documents retirement for free/developer usage of `llama-3.3-70b-versatile`. Review [Google deprecations](https://ai.google.dev/gemini-api/docs/deprecations), [pricing](https://ai.google.dev/gemini-api/docs/pricing), and [Groq deprecations](https://console.groq.com/docs/deprecations) before setting an explicit model override. A key does not establish free-tier eligibility, and the app cannot enforce an account's billing tier.

`TRACEGUARD_OLLAMA_MODEL` is blank by default. Local judging requires an already installed model and an explicit judge action; TraceGuard never pulls a model. `doctor` only reports configuration unless `--ping` is supplied. Missing optional providers are warnings. No live credentialed provider/model/account validation is claimed.

## Data, limits and local security

The default DB is `~/.traceguard/traceguard.db` (the current user's home on each OS); override `TRACEGUARD_DB_PATH` or root `--db`. SQLite creates neighboring WAL/SHM files. Keep DBs, `.env`, exports and backups private; they are not encrypted by this application.

Every persistence path scrubs configured secret-key families, credentials, email and phone patterns before storage; exports scrub again. This cannot detect arbitrary secrets or all PII. Inspect sensitive data and exports yourself. Text is bounded to 20,000 characters, containers to 1,000 items/depth 12, API bodies to 2 MiB, ingestion batches to 100 traces and traces to 1,000 spans. Oversize/malformed writes are rejected; bounded capture may be incomplete. Judge evidence is separately scrubbed and capped.

This is a loopback-only threat model with exact Host/Origin/CORS checks, safe static paths, text rendering and a self-only CSP. There is no authentication and no supported public-hosting mode. Do not expose it through a public bind, tunnel or reverse proxy. Reviewer drafts are unsaved until a successful save; save errors retain them.

API JSON is snake_case with UTC RFC3339 timestamps, finite numbers and rejected unknown fields. Routes:

| Method | Path |
| --- | --- |
| GET | `/api/health`, `/api/traces`, `/api/traces/{trace_id}`, `/api/calibration` |
| POST | `/api/ingest`, `/api/traces/{trace_id}/judge`, `/api/export/tests`, `/api/export/dataset` |
| PUT | `/api/traces/{trace_id}/review` (replacement review) |

Calibration requires an explicit cohort. Export requests select trace IDs or `null` for eligible BAD reviews; they accept no output path/target. Downloads include written/skipped counts. Judge unavailability returns a sanitized 503 plus its persisted terminal run.

## Verification and delivery limits

With provider keys and `TRACEGUARD_TARGET` cleared as above:

```sh
uv run --no-sync python -m playwright install chromium
uv run --no-sync ruff check src tests
pnpm --dir ui typecheck
pnpm --dir ui build
uv run --no-sync pytest -v tests/
```

On Linux, provision browser libraries with `uv run --no-sync python -m playwright install --with-deps chromium`. Python browser tests serve the production bundle against temporary file-backed SQLite, block external browser origins, exercise actual downloads/restarts and use provider transport mocks. Deliberate local sync/async live-hook failure probes are offline tests, not credentialed provider evidence.

The workflow uses four standard hosted jobs: Linux Python 3.11/3.14 and macOS/Windows Python 3.14. It creates a venv, performs the editable dev install, syncs the frozen lock, builds the frozen UI and runs Ruff/full pytest without provider credentials. Action release SHAs were resolved and their Node 24 runtimes checked on 2026-12-07. Hosted availability/cost depends on your repository/account. Hosted execution results must be verified separately; local configuration checks do not establish a green matrix.

The [verified hosted run](https://github.com/rishav-raj-genx/TraceGuard/actions/runs/47701260747) exercised Linux Python 3.11/3.14, macOS Python 3.14 and Windows Python 3.14 with the production Chromium E2E suite. Linux and macOS each passed 1,499 tests; Windows passed 1,494 with five existing OS-specific skips (three foreign-drive cases for POSIX, POSIX permissions and fork). No tests failed. Local macOS Python 3.12 also passed 1,499 tests. Exact commands, repair scope and evidence are in [STATE.md](STATE.md). The README environment blocks were executed in Bash/zsh; its PowerShell block has not been independently executed.

The locked load target is navigation-to-reviewer-ready p95 <50 ms with 15 seed traces, measured separately over 30 empty-HTTP-cache contexts and 30 warm navigations. Readiness includes list/detail/review/health, committed keyboard handling, usable controls and actual first contentful presentation; asset timing alone is insufficient. On the M2/16 GiB/macOS 26.6.2 reference machine with headless Chromium 159, the latest recovery suite recorded cold p50/p95 41.92/43.04 ms and warm 18.09/21.60 ms. That run met the target, but earlier unchanged-bundle cold p95 measurements of 52.16 and 53.83 ms did not. Startup experiments were reverted after failing to demonstrate an improvement. **Delivery remains NO-GO under C0: the user kept the strict gate on 2026-12-07, and those earlier cold-load misses still require a demonstrated fix.** These are machine/load-specific measurements, not universal guarantees. STATE.md retains the evidence and remaining plan; green functional CI does not close this performance gate.
