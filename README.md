# TraceGuard

**Understand what your AI application did, review its answers, and save useful checks for later.**

TraceGuard is a private workspace that runs on your computer. It records the steps inside a Python application or imports supported execution logs, shows those steps in a browser, and lets you save GOOD/BAD labels, corrections, and simple output rules.

You can use the core workflow without an API key, a cloud account, or a paid service. After the initial software downloads, capture, review, saved-example tests, and stored-result calibration work offline. Optional AI judging and code supplied through a live target can use services you choose.

## Start here

- [A plain-language overview](#what-the-main-words-mean)
- [Free manual deployment on your computer](#free-manual-deployment-on-your-computer)
- [Your first review and export](#your-first-review-and-export)
- [The complete pipeline](#the-complete-pipeline-step-by-step)
- [Python capture and log import](#capture-your-python-application)
- [Evaluation and test modes](#three-levels-of-evaluation)
- [Kill-Switch and MCP Gate simulator](#kill-switch-and-mcp-gate-simulator)
- [Public demo, Docker, Render, and Quick Tunnel](#public-demo-docker-render-and-quick-tunnel)
- [Privacy, maintenance, and troubleshooting](#privacy-and-security)
- [Developer API and verification](#developer-reference)

## What the main words mean

| Word | Simple meaning |
| --- | --- |
| **Trace** | One recorded application run, such as answering one question. |
| **Span** | One step inside that run, such as retrieving information or calling a tool. |
| **Review** | Your saved GOOD/BAD label, notes, and optional corrected answer. |
| **Guardrail** | A clear check, such as “the answer must contain this exact phrase.” |
| **Golden dataset** | An exported file containing selected reviewed examples and corrections. |
| **Judge** | An optional AI model that evaluates the original recorded evidence. |
| **Rubric** | The written instructions you give that judge. |
| **Calibration** | A comparison between stored judge decisions and your human labels. |
| **Cohort** | Results from the same rubric, provider, and requested/resolved model. |

The basic journey is:

```mermaid
flowchart LR
    accTitle: TraceGuard review journey
    accDescr: Record a run, inspect its steps, save a review, and export checks or examples.
    A["Record or import a run"] --> B["Inspect its steps"]
    B --> C["Mark GOOD or BAD"]
    C --> D["Save a correction and checks"]
    D --> E["Export tests or reviewed examples"]
```

A label or saved correction does not retrain an AI model. TraceGuard helps you inspect evidence and create explicit checks. You decide how exported examples are used afterward.

## Free manual deployment on your computer

Here, **deployment means installing and running the application privately on your own computer**. Your browser connects to `127.0.0.1`, which means this computer. Keep the terminal open while using the app.

This setup needs no hosting subscription, domain, container service, or provider account. Your normal computer, electricity, storage, and Internet connection for installation remain your responsibility. No public website is created.

```mermaid
flowchart TD
    accTitle: Free private deployment
    accDescr: Install tools, build the application, select private storage, and start the local reviewer.
    A["Install the required tools"] --> B["Download TraceGuard"]
    B --> C["Install locked packages and build the screen"]
    C --> D["Choose a private database"]
    D --> E["Run the installation check"]
    E --> F["Start the local server"]
    F --> G["Open the browser and review"]
    G --> H["Stop the server when finished"]
```

### 1. Install the required tools

Use a terminal: Terminal on macOS/Linux, or PowerShell on Windows.

| Tool | Required version | Purpose |
| --- | --- | --- |
| [Git](https://git-scm.com/downloads) | A current supported release | Download and update the source. |
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | The project is verified with `0.12.4` | Install Python packages and run Python commands. |
| Python | `3.11+`; CI covers `3.11` and `3.14` | Run the local server and tests. uv can provision a compatible Python. |
| [Node.js](https://nodejs.org/en/download) | `>=24.19.0 <25` | Build the browser interface. Select Node 24. |
| [pnpm](https://pnpm.io/installation) | `11.24.0` | Install and build the JavaScript packages. |

The Node/pnpm requirements come from [ui/package.json](ui/package.json). Use those versions rather than an unrelated latest major. Install Git and Node 24 with their official platform installers above. For uv and the pinned pnpm, the official standalone installer commands are:

```sh
curl -LsSf https://astral.sh/uv/0.12.4/install.sh | sh
curl -fsSL https://get.pnpm.io/install.sh | env PNPM_VERSION=11.24.0 sh -
```

PowerShell equivalent:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/0.12.4/install.ps1 | iex"
$env:PNPM_VERSION = "11.24.0"
Invoke-WebRequest https://get.pnpm.io/install.ps1 -UseBasicParsing | Invoke-Expression
Remove-Item Env:PNPM_VERSION
```

These download and run the official installation scripts; you can inspect them first. If your system blocks an installer, use another official installation method or your administrator's normal process rather than disabling security protections. Reopen the terminal after installation, then check the tools:

```sh
git --version
uv --version
node --version
pnpm --version
```

### 2. Download the project

```sh
git clone https://github.com/rishav-raj-genx/TraceGuard.git
cd TraceGuard
```

Run the remaining commands from this project folder. If you already have this checkout, open a terminal there instead of cloning another copy.

### 3. Install the locked packages and build the interface

These commands work in POSIX shells and PowerShell:

```sh
uv sync --frozen --extra dev
pnpm --dir ui install --frozen-lockfile
pnpm --dir ui build
```

“Frozen” means the committed lockfiles decide the package versions. `build` creates `ui/dist`, which the Python server serves locally. A development server is not needed for normal use. Node/pnpm are needed again when rebuilding after UI changes.

This is a source/editable installation: keep the checkout and its built `ui/dist` together. The distributed Python wheel is not claimed to include the interface.

### 4. Create a private demo environment

The following blocks preserve an existing `.env`, clear inherited target/provider variables, and select an ignored demo directory. Use **one** block for your shell.

macOS/Linux with Bash or zsh:

```sh
# traceguard-private-environment
if [ ! -e .env ]; then
    cp .env.example .env
fi
unset TRACEGUARD_TARGET GEMINI_API_KEY GROQ_API_KEY GOOGLE_API_KEY
export TRACEGUARD_ALLOW_REMOTE_JUDGE=false
export TRACEGUARD_OLLAMA_MODEL=""
export TRACEGUARD_DB_PATH="$PWD/.traceguard-demo/traceguard.db"
mkdir -p .traceguard-demo
```

Windows PowerShell:

```powershell
# traceguard-private-environment
if (!(Test-Path -LiteralPath ".env")) {
    Copy-Item .env.example .env
}
Remove-Item Env:TRACEGUARD_TARGET, Env:GEMINI_API_KEY, Env:GROQ_API_KEY, Env:GOOGLE_API_KEY -ErrorAction SilentlyContinue
$env:TRACEGUARD_ALLOW_REMOTE_JUDGE = "false"
$env:TRACEGUARD_OLLAMA_MODEL = " "
$env:TRACEGUARD_DB_PATH = Join-Path $PWD ".traceguard-demo/traceguard.db"
New-Item -ItemType Directory -Force .traceguard-demo | Out-Null
```

These environment settings apply to the current terminal. Repeat the block in a new terminal before continuing this demo. To persist your database choice for CLI launches from this folder, set `TRACEGUARD_DB_PATH=.traceguard-demo/traceguard.db` in your private `.env`. Process environment overrides that file.

The PowerShell model value is one space: settings trim it to empty, while older PowerShell versions may remove an environment variable assigned an empty string. This keeps local judging disabled even if an existing `.env` names a model.

Terminal commands (the CLI) explicitly load `.env` from their working directory. The Python SDK reads process environment by default; its explicit configuration option is explained below. Keep `.env`, databases, and personal exports private.

### 5. Add examples and check the installation

```sh
uv run --no-sync traceguard seed
uv run --no-sync traceguard doctor
```

The seed inserts **15 clearly synthetic traces**, including three exportable BAD corrections. Running it again reports duplicates and preserves saved reviews. You can skip seeding when using an empty database for your own work.

`doctor` checks the local database, schema, SQLite settings, interface build, and provider configuration. Missing optional providers produce warnings. A missing interface build is a required-check failure: run the UI build command again.

### 6. Start the application

```sh
uv run --no-sync traceguard ui --no-open
```

Open **http://127.0.0.1:8765** in your browser. If you configured another loopback host or port in `.env` or your terminal, use that configured address instead. Keep the terminal open. Save your work, then stop the server with **Ctrl+C** when finished; committed reviews remain in SQLite. A terminal `Interrupted` message/exit 1 on Ctrl+C is the CLI's interruption status.

If port 8765 is already occupied, choose another loopback port:

```sh
uv run --no-sync traceguard ui --port 8766 --no-open
```

Then open `http://127.0.0.1:8766`. There is no authentication or supported public-hosting mode. Keep the loopback bind; do not expose the app with a public bind, public tunnel, or reverse proxy.

## Your first review and export

1. **Choose a trace.** The left pane lists runs; search and label/source filters help you find them.
2. **Inspect the evidence.** The middle pane shows recorded spans, parent/child relationships, timing, usage, and selected span payloads.
3. **Review the answer.** In the right pane, choose GOOD or BAD and add notes.
4. **For a useful BAD example, add a correction and rules.** A required literal means an exact phrase must appear; a forbidden literal means it must not appear. Matching is case-sensitive.
5. **Save.** Reload the page to confirm persistence. Unsaved navigation offers Save, Discard, or Cancel. A failed save retains your draft.
6. **Export.** Download tests or the golden dataset from an eligible saved review, or use the CLI below for all eligible BAD reviews.

A BAD label alone is insufficient for export. The corrected output must be nonempty and pass every content rule, while the original text output must fail at least one. Latency alone does not make an example exportable. The server scrubs saved values, so inspect the normalized values after saving.

| Shortcut | Action |
| --- | --- |
| J / K | Next / previous trace, including page boundaries. |
| G / B | Choose GOOD / BAD. |
| E | Focus the corrected-output editor. |
| Cmd+Enter / Ctrl+Enter | Save the current review. |

Letter shortcuts ignore text inputs, textareas, selects, editable content, and IME composition. On narrow screens, use the accessible Traces, Waterfall, and Review tabs.

Stop the server, then export using the **same demo environment**:

```sh
uv run --no-sync traceguard export-tests --out .traceguard-demo/test_regressions.py
uv run --no-sync pytest -q .traceguard-demo/test_regressions.py
uv run --no-sync traceguard export-dataset --out .traceguard-demo/golden.jsonl
```

With the unchanged seed, this produces three test cases, three passing fixture tests, and three JSONL dataset rows. Existing output files require an intentional `--force`; an empty export exits 2 without replacing an existing artifact. The demo directory is ignored by Git.

## The complete pipeline, step by step

```mermaid
flowchart TD
    accTitle: Complete TraceGuard data pipeline
    accDescr: Capture or import evidence, scrub and save it, review it, then export rules or optionally judge and calibrate it.
    A["Python SDK: nested sync or async spans"] --> C["Validate and scrub sensitive patterns"]
    B["Supported JSONL log import"] --> C
    C --> D["Save traces and spans atomically in SQLite"]
    D --> E["Local API and browser reviewer"]
    E --> F["Human label, notes, correction and literal rules"]
    F --> G["Save the scrubbed review"]
    G --> H["L1: deterministic rule checks"]
    H --> I["Export standalone pytest guardrails"]
    H --> J["Export a golden JSONL dataset"]
    G --> K["Optional L2: judge original evidence"]
    K --> L["Store verdict, provenance or explicit failure"]
    L --> M["L3: compare stored judgments with human labels"]
    G --> M
```

1. **Capture or import.** Decorated Python functions create spans, or an adapter reads a supported JSONL event stream.
2. **Validate and scrub.** Models enforce the supported shapes and limits. Pattern-based scrubbing removes configured secret/PII patterns before persistence.
3. **Persist atomically.** A trace and its spans are committed together to one file-backed SQLite database. Repeated imports are idempotent; conflicting content does not replace human review.
4. **Serve locally.** One Python/FastAPI process serves both the API and the production React bundle. The initial HTML can carry a validated, escaped snapshot of the list and selected trace.
5. **Review and save.** The browser sends your replacement review through HTTP; the server validates, scrubs, and persists it. Drafts become durable only after a successful save.
6. **Apply L1 rules.** Deterministic checks establish whether a saved correction passes and its saved BAD original fails.
7. **Optionally judge with L2.** An explicitly requested, eligible provider receives bounded, scrubbed original evidence. Human corrections are excluded from judge evidence.
8. **Calibrate with L3.** Stored judgments are compared with human labels within separate rubric/provider/model cohorts. This measures agreement, not model training or objective truth.
9. **Export and verify.** Standalone pytest checks saved examples by default; an explicit trusted target can test current application behavior. The dataset export preserves selected reviewed examples for your own later workflow.

The technical architecture is deliberately small:

```mermaid
flowchart LR
    accTitle: Local application architecture
    accDescr: A local browser and SQLite database connect to one Python process, with optional explicitly requested model calls.
    S["Python SDK or JSONL files"] --> P["One Python process: validation, scrubber, API, evaluation and exports"]
    P <--> DB[("Local SQLite database with WAL")]
    U["Browser: locally built React assets"] <-->|"Loopback HTTP"| P
    P -. "Explicit optional judging" .-> M["Configured provider or installed local model"]
```

## Capture your Python application

Run this from the same terminal/environment as the demo. Save it as `.traceguard-demo/capture_example.py` and execute it with `uv run --no-sync python .traceguard-demo/capture_example.py`.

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

This creates a synchronous trace and an asynchronous trace with a nested synchronous span. `record_usage` adds deltas to the active span; root totals sum each span's own counts once. The example calls no AI provider.

The SDK does not discover `.env` automatically. Advanced applications can use `load_settings(Path(".env"))`, construct `Storage(settings.db_path)`, and inject it with `configure_tracing(storage)`. Close injected storage when your application finishes; `configure_tracing(None)` restores lazy default configuration.

Decorators preserve synchronous/asynchronous call signatures, results, and host exceptions. Telemetry failure can lose capture while allowing the host application to continue; safe diagnostics identify the capture problem. Awaited child tasks are captured. Detached work after root completion becomes a new trace. Generator iteration tracing is unsupported.

## Import execution logs

Importers read UTF-8 JSONL: one JSON record per line. Compatibility is verified against repository fixtures, rather than promised for every version of a producer.

| Format | Accepted compatibility scope |
| --- | --- |
| `otlp` | JSON export objects containing `resourceSpans[].scopeSpans[].spans[]`; legacy `instrumentationLibrarySpans`; typed attributes, nanosecond timestamps, IDs/parents, and `gen_ai.usage.*` usage. This is a file importer. |
| `gemini` | Gemini CLI `init`, role/content message events and deltas, tool use/result events, and terminal result status/stats. Session usage is counted once. |
| `codex` | Codex exec thread/turn events, item start/update/completion, user/agent text, command/MCP-tool payloads, and turn usage. Updates are snapshots; missing user input is marked unavailable. |

For a real file you have saved, replace the example path:

```sh
uv run --no-sync traceguard ingest "path/to/codex.jsonl" --format codex
```

Use `--format otlp` or `--format gemini` for those formats. `FILE=-` reads stdin. Malformed records produce bounded, sanitized line warnings while later valid records continue. Stable identities make re-importing idempotent; an existing explicit identity with changed content is a reported conflict.

## Three levels of evaluation

| Level | What it answers | Requirements |
| --- | --- | --- |
| **L1: rules** | Does text satisfy explicit literal checks? | Saved rules; no model or key. |
| **L2: judge** | Does a configured AI judge consider the original evidence PASS or FAIL? | Explicit judge action and an eligible configured provider/model. |
| **L3: calibration** | How do stored judge decisions compare with human labels? | Compatible saved judgments and human reviews; no new calls by default. |

### Saved-example tests versus live tests

```mermaid
flowchart TD
    accTitle: Fixture and live test modes
    accDescr: An unset target checks saved examples; an explicitly configured trusted target runs current application code.
    A["Exported pytest file"] --> B{"Is TRACEGUARD_TARGET explicitly set?"}
    B -->|"No"| C["Fixture mode: inspect the saved example"]
    C --> D["Saved BAD output must fail; correction must pass"]
    B -->|"Yes"| E["Live mode: call your trusted application function"]
    E --> F["Returned text must pass rules and optional latency bound"]
```

**Fixture Guardrail Mode is the default.** It proves that saved rules catch the saved BAD output and accept its saved correction. It imports no target, TraceGuard package, or provider SDK and makes no API calls. It does not test the current behavior or live latency of your application.

Clear an inherited target before running fixtures:

```sh
unset TRACEGUARD_TARGET
uv run --no-sync pytest -q .traceguard-demo/test_regressions.py
```

PowerShell equivalent: `Remove-Item Env:TRACEGUARD_TARGET -ErrorAction SilentlyContinue`, followed by the same pytest command.

**Live Target Hook Mode runs your code.** Set `TRACEGUARD_TARGET` to an importable `module:function` that you trust. Each case invokes `fn(user_input)` once using the saved JSON-compatible positional input, awaits asynchronous results, requires a string, checks all rules, and enforces an optional elapsed latency limit. Errors and failing rules do not fall back to fixture success.

```sh
export TRACEGUARD_TARGET="my_app:answer"
uv run --no-sync pytest -q .traceguard-demo/test_regressions.py
unset TRACEGUARD_TARGET
```

In PowerShell, use `$env:TRACEGUARD_TARGET = "my_app:answer"`, run the same pytest command, then `Remove-Item Env:TRACEGUARD_TARGET`. Replace the example module/function with your trusted callable. That callable may contact services or incur costs; TraceGuard cannot make arbitrary target code offline or free.

### Calibration: interpreting the numbers

Calibration separates each rubric hash, provider, requested model, and resolved model. It selects the latest successful, nonstale judgment per reviewed trace and reports exclusions. **Human BAD and judge FAIL are the positive class.**

| Human review | Judge verdict | Meaning |
| --- | --- | --- |
| BAD | FAIL | True positive: caught a bad answer. |
| BAD | PASS | False negative: missed a bad answer. |
| GOOD | PASS | True negative: accepted a good answer. |
| GOOD | FAIL | False positive: raised a false alarm. |

Recall is TP/(TP+FN); specificity is TN/(TN+FP); precision is TP/(TP+FP); accuracy is (TP+TN)/N; F1 is 2TP/(2TP+FP+FN). Cohen's kappa is (accuracy−pₑ)/(1−pₑ), with pₑ=((TP+FN)(TP+FP)+(TN+FP)(TN+FN))/N².

The fixed verified cohort TP=8/FN=2/TN=9/FP=1 gives recall .8, specificity .9, precision 8/9, accuracy .85, F1 16/19, and kappa .7. Undefined denominators produce JSON `null` and UI N/A. N<30, either human class below 10, and single-class/prediction samples produce adequacy warnings. Small samples do not establish reliable real-world quality.

The CLI reads stored results unless `--run-judge` is explicitly supplied. Create a UTF-8 rubric file with the same instructions used by your saved judgments, then run:

```sh
uv run --no-sync traceguard calibrate --rubric-file .traceguard-demo/rubric.txt
```

An empty result with no compatible stored judgments is expected. It does not indicate that a judge was called or that quality was measured.

## Optional AI judging

Remote judging stays disabled by default, including when keys are present. Opt-in requires `TRACEGUARD_ALLOW_REMOTE_JUDGE=true`, a configured key, a verified model, and an explicit judge action.

Eligible providers are attempted in order: Gemini, Groq, then explicitly configured loopback Ollama. Each is attempted at most once, SDK retries are disabled, the per-provider timeout is 10 seconds, and the total deadline is 30 seconds. Failure/unavailability produces a persisted terminal result with a null verdict and a sanitized code. No silent model substitution occurs.

The preserved example defaults are **not verified working free-tier choices**. Checked 2026-12-07: [Google's deprecation documentation](https://ai.google.dev/gemini-api/docs/deprecations) describes `gemini-2.5-flash` deprecation/automatic routing; [Groq's deprecation documentation](https://console.groq.com/docs/deprecations) lists `llama-3.3-70b-versatile` retirement for free/developer usage. Verify your chosen model and [account pricing](https://ai.google.dev/gemini-api/docs/pricing) before explicitly overriding these settings. A key does not establish free-tier eligibility or enforce a spending tier.

Ollama is optional and must already be running with an installed model. `TRACEGUARD_OLLAMA_MODEL` is blank by default; TraceGuard never downloads a model. `doctor` stays offline; `doctor --ping` explicitly performs bounded synthetic provider probes. Live credentialed inference and account eligibility have not been validated by the offline test suite.

## Kill-Switch and MCP Gate simulator

TraceGuard includes a **Kill-Switch & MCP Gate** workspace alongside **Trace Reviewer**. It is a deterministic **policy decision simulator**, not a live MCP server, SQL engine, PLC controller, payment processor, or enterprise safety interlock. `approved_by_human` is a synthetic request boolean, not verified human authentication.

### Kill switches, groups, and ordered rules

Evaluations follow strict precedence in a single-process `GuardEngine` (`enabled=true` means **HALT**):

1. **Global kill switch** (`scope: "global"`, target `*`): halts all tool calls with HTTP `409` (`HALT_KILL_SWITCH`).
2. **Group kill switch** (`scope: "group"`): halts matching `finance-agents`, `ot-scada-agents`, or `support-agents` with HTTP `409`.
3. **Four deterministic policies** (HTTP `403` `BLOCK_POLICY` when enabled):
   - `block_pii_bulk_export`: blocks `export_pii_csv`, or sensitive keys (`ssn`, `pan`, `aadhaar`, `credit_card`, `phone`, `email`) when `bulk`, `external`, or `export` is `true`.
   - `enforce_plc_safety_bounds`: requires finite numeric `setpoint_c` for `modify_plc_setpoint`; blocks `<20` or `>120` °C or `override_interlock=true`.
   - `block_sql_and_prompt_injection`: bounded case-insensitive pattern checks (`UNION SELECT`, `DROP TABLE`, `--`, `OR 1=1`, `ignore previous instructions`, `bypass policy`, `system override`).
   - `block_unauthorized_destructive_ops`: blocks `delete_records`, `drop_table`, `truncate_table`, SQL mutation keywords, or `wire_transfer` with `amount_usd > 10000` unless `approved_by_human=true`.

Six synthetic scenario chips populate the editable JSON payload in the simulator. Clicking **Execute MCP Tool Call** sends `POST /api/v1/guard/evaluate` and returns the committed receipt:

```json
// 200 OK (ALLOW)
{
  "decision": "ALLOW",
  "http_status": 200,
  "rule_id": "allow",
  "reason": "Allowed by policy engine",
  "decision_latency_ms": 0.014,
  "total_latency_ms": 0.842,
  "trace_id": "mcp_policy_gate:...",
  "audit_seq": 4,
  "entry_hash": "...",
  "prev_hash": "...",
  "simulated": true,
  "simulated_result": { "status": "simulated_ok" }
}
```

Policy blocks return HTTP `403` (`"decision": "BLOCK_POLICY"`, `"simulated_result": null`), and active kill switches return HTTP `409` (`"decision": "HALT_KILL_SWITCH"`, `"simulated_result": null`). Pre-evaluation rejections (invalid JSON, 256 KiB body cap, `429` rate limits, `503` capacity/storage errors) return `ErrorResponse` without creating a trace or audit row.

### Hash-chained audit ledger, timings, and waterfall jump

- **SHA-256 chain & limits:** Each admitted evaluation atomically writes a scrubbed `mcp_policy_gate` trace and a `guard_audit_log` row with `payload_sha256` and `entry_hash` (`seq|prev_hash|timestamp|trace_id|agent_group|tool_name|decision|http_status|rule_id|payload_sha256`). **Verify Hash Chain** (`GET /api/v1/guard/audit/verify`) scans the full chain in ascending `seq` and checks for orphan gate traces. This proves **internal consistency of the retained chain**, not tamper-proof security against an attacker with direct filesystem/DB write access; SQLite `WAL`/`NORMAL` does not guarantee survival of the latest commits across sudden power loss.
- **Three timing measurements:** `decision_latency_ms` measures in-memory checks (reference target p95 `<5 ms`); `total_latency_ms` includes lock wait, scrubbing, hashing, and SQLite commit (reference target p95 `<50 ms`); browser round-trip latency adds network time and carries no hosted SLA.
- **Waterfall integration:** **Inspect Trace** switches to **Trace Reviewer**, clears incompatible filters/pagination, honors the `Save/Discard/Cancel` unsaved-review dialog, selects `policy_gate` (plus `execute_tool` on `ALLOW`), and displays joined `BLOCKED 403` / `HALTED 409` badges. All reviewer shortcuts (including `Cmd/Ctrl+Enter`) are disabled while the Gate workspace is active.

## Public demo, Docker, Render, and Quick Tunnel

Local private mode remains the default (`127.0.0.1:8765`, `TRACEGUARD_PUBLIC_DEMO=false`). Public demo mode (`TRACEGUARD_PUBLIC_DEMO=true`) is an **unauthenticated shared synthetic sandbox**: visitors can toggle demo controls and reviews, `/api/ingest` is denied (`403`), live judging is denied (`403 public_demo_judge_disabled`), HTTP exports remain download-only, mutations are rate-limited (`60/min/IP`), and the public ledger is capped at `2,000` entries (`503 demo_capacity_reached`). Startup on a pristine demo DB atomically seeds **18 traces and 3 audit entries** (`15` catalog + `3` ALLOW/BLOCK/HALT evaluations).

### One-click Render Free Blueprint

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/rishav-raj-genx/TraceGuard)

- [render.yaml](render.yaml) defines one `type: web`, `runtime: docker`, `plan: free` service (`healthCheckPath: /healthz`, `autoDeployTrigger: "off"`), `TRACEGUARD_PUBLIC_DEMO=true`, `TRACEGUARD_DB_PATH=/tmp/traceguard.db`, `TRACEGUARD_UI_DIST=/app/ui/dist`, `TRACEGUARD_HOST=0.0.0.0`, `WEB_CONCURRENCY=1`, and both judge opt-ins `false`.
- Render injects `PORT` and `RENDER_EXTERNAL_URL` automatically; TraceGuard validates `RENDER_EXTERNAL_URL` as an exact HTTPS origin unless `TRACEGUARD_ALLOWED_ORIGINS` is explicitly set.
- **Render Free limits (checked 2026-12-09):** Render Free services spin down after 15 minutes of inactivity (30–50 s cold starts), lose `/tmp/traceguard.db` on restart/redeploy/spin-down (recreating the `18/3` demo on next boot), and share 750 free instance hours/month plus workspace bandwidth/build limits. Excess usage can bill if payment is enabled.

### Non-root Docker build & portable container targets

[Dockerfile](Dockerfile) builds the UI with `node:24-alpine`, Corepack (`pnpm@11.24.0`), and `pnpm install --frozen-lockfile`, then runs on `python:3.12-slim` with pinned `uv 0.12.4` (`uv sync --frozen --no-dev --no-editable`), `/app/ui/dist`, `/tmp/traceguard.db`, non-root `appuser`, and `--workers 1 --no-proxy-headers`. [.dockerignore](.dockerignore) excludes `.env*`, `.venv`, `node_modules`, host `ui/dist`, DBs, and `tests`.

```sh
docker build --tag traceguard:r2-local .
docker run --rm -p 127.0.0.1:8420:8420 --read-only --tmpfs /tmp:rw,noexec,nosuid traceguard:r2-local
```

- **Optional portability:** Northflank Sandbox provides constrained free resources with a payment-method requirement. Google Cloud Run (`--max-instances=1` for single-writer SQLite) has a billing-account free allowance with billable overages and is **not** a guaranteed zero-cost deployment path.

### Isolated Quick Tunnel recipe (port 8420)

Never tunnel your private `~/.traceguard/traceguard.db` or use wildcard `*.trycloudflare.com` origins. Start an isolated demo on `127.0.0.1:8420`, start `cloudflared`, copy the printed `https://...trycloudflare.com` URL, set `TRACEGUARD_ALLOWED_ORIGINS` to that exact origin, and restart the app before sharing. Quick Tunnels are temporary dev URLs with no uptime guarantee and a 200 in-flight request limit.

macOS/Linux (Bash/zsh):

```sh
unset TRACEGUARD_TARGET GEMINI_API_KEY GROQ_API_KEY GOOGLE_API_KEY
mkdir -p .traceguard-tunnel
export TRACEGUARD_PUBLIC_DEMO=true
export TRACEGUARD_ALLOW_LIVE_JUDGE=false
export TRACEGUARD_ALLOW_REMOTE_JUDGE=false
export TRACEGUARD_DB_PATH="$PWD/.traceguard-tunnel/demo.db"
# Step 1: start on 8420, then in another terminal run: cloudflared tunnel --url http://127.0.0.1:8420
# Step 2: set the exact printed origin and restart:
export TRACEGUARD_ALLOWED_ORIGINS="https://replace-with-printed-subdomain.trycloudflare.com"
uv run --no-sync traceguard ui --port 8420 --no-open
```

Windows PowerShell:

```powershell
Remove-Item Env:TRACEGUARD_TARGET, Env:GEMINI_API_KEY, Env:GROQ_API_KEY, Env:GOOGLE_API_KEY -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path .traceguard-tunnel | Out-Null
$env:TRACEGUARD_PUBLIC_DEMO = "true"
$env:TRACEGUARD_ALLOW_LIVE_JUDGE = "false"
$env:TRACEGUARD_ALLOW_REMOTE_JUDGE = "false"
$env:TRACEGUARD_DB_PATH = "$PWD\.traceguard-tunnel\demo.db"
# Step 1: start on 8420, then in another terminal run: cloudflared tunnel --url http://127.0.0.1:8420
# Step 2: set the exact printed origin and restart:
$env:TRACEGUARD_ALLOWED_ORIGINS = "https://replace-with-printed-subdomain.trycloudflare.com"
uv run --no-sync traceguard ui --port 8420 --no-open
```

## Privacy and security

- The default database is `~/.traceguard/traceguard.db`, using the current user's home directory on each OS. Override `TRACEGUARD_DB_PATH` or root `--db` to select a different private location.
- SQLite creates neighboring WAL/SHM files. Databases, `.env`, exports, and backups are sensitive and are not encrypted by this application.
- Persistence paths scrub built-in secret-key families, credential patterns, email addresses, and phone patterns; exports scrub again. This cannot detect arbitrary secrets or every kind of personal information. Inspect sensitive content and exports yourself.
- The browser uses local assets, text rendering, and a self-only content security policy. Exact Host/Origin/CORS checks and static-path isolation protect the loopback boundary.
- The app has no authentication and is intended for trusted local use. Keep it private; public binds, public tunnels, and public reverse proxies are unsupported.
- Text is bounded to 20,000 characters; containers to 1,000 items/depth 12; API bodies to 2 MiB; ingestion batches to 100 traces; and traces to 1,000 spans. Judge evidence has separate scrubbed limits. Rejected or bounded capture can be incomplete.

## Everyday use, backup, and updates

**Start again:** open a terminal in the checkout, repeat the private-environment block or use your saved `.env` settings, run `doctor`, then run `traceguard ui --no-open` through uv as shown above.

**Back up:** stop the UI and any SDK/CLI writers, wait for them to close, then copy your private data folder to a location outside the checkout. Keep any neighboring DB/WAL/SHM files together, and back up your private `.env` separately. Protect exported tests and datasets as carefully as the database. Backups contain your data, not just application settings.

**Update:** back up first, stop the app, inspect your local changes, then fetch the intended source revision. Repeat frozen Python/UI installs, rebuild the interface, run `doctor`, and start the server. Keep lockfiles intact. `uv sync` is normally needed only when installing or updating; `uv run --no-sync` runs the already installed application.

| Problem | What to do |
| --- | --- |
| A tool is not found | Complete its official installation and reopen the terminal; verify its version. |
| UI unavailable | From the checkout, run `pnpm --dir ui install --frozen-lockfile`, then `pnpm --dir ui build`. |
| Required doctor check fails | Resolve the named database/build issue before use. Missing optional providers remain warnings. |
| Port already in use | Choose another loopback port with `ui --port 8766 --no-open` and open that port. |
| An export has no eligible cases | Save a BAD review with a nonempty correction and a content rule that rejects the original but accepts the correction. |
| An output file already exists | Pick a new private path, or use `--force` only when replacement is intended. |
| Fixture tests unexpectedly run application code | Clear `TRACEGUARD_TARGET` in the test process environment. |
| Judge unavailable | Check explicit opt-in, model availability, and optional service configuration. An unavailable result is not PASS or FAIL. |
| Draft disappeared after closing the app | Only a successful save persists a review; unsaved drafts are browser state. |

## Developer reference

### All seven CLI commands

All commands accept root `--db PATH`, for example:

```sh
uv run --no-sync traceguard --db "data folder/traces.db" seed
```

| Command | Purpose |
| --- | --- |
| `ingest FILE --format otlp\|gemini\|codex` | Import supported UTF-8 JSONL; `FILE=-` reads stdin. |
| `ui [--host HOST] [--port PORT] [--no-open]` | Serve the built UI/API on loopback. |
| `calibrate --rubric-file PATH [--run-judge]` | Compare stored judgments; explicitly request fresh judging only with the flag. |
| `export-tests --out PATH [--force]` | Export standalone pytest. Default: `tests/generated/test_traceguard_regressions.py`; use a private `--out` for your data. |
| `export-dataset --out PATH [--force]` | Export schema-version-1 JSONL. Default: `traceguard-golden.jsonl`. |
| `seed` | Insert 15 deterministic demos without replacing saved work. |
| `doctor [--ping]` | Check local installation; explicitly opt into synthetic provider probes with `--ping`. |

Exit codes: **0** success/warnings/duplicates; **1** operational failure; **2** invalid arguments, no usable input, or no eligible export. Root and subcommand `--help` describe the exact flags.

### API and storage

| Method | Route |
| --- | --- |
| GET | `/api/health`, `/healthz`, `/api/traces`, `/api/traces/{trace_id}`, `/api/calibration` |
| GET | `/api/v1/guard/state`, `/api/v1/guard/audit`, `/api/v1/guard/audit/verify`, `/api/v1/guard/scenarios` |
| POST | `/api/ingest`, `/api/traces/{trace_id}/judge`, `/api/v1/traces/{trace_id}/judge`, `/api/export/tests`, `/api/v1/export-tests`, `/api/export/dataset` |
| POST | `/api/v1/guard/evaluate`, `/api/v1/guard/kill-switch`, `/api/v1/guard/policies/{rule_id}` |
| PUT | `/api/traces/{trace_id}/review` — replacement review |

API JSON uses snake_case, UTC RFC3339 timestamps, finite numbers, and rejected unknown fields. Calibration requires an explicit cohort. Exports accept selected trace IDs or `null` for eligible BAD reviews, not an output path or target. Downloads report written/skipped counts. Judge unavailability returns a sanitized 503 with its persisted terminal run (or `403 public_demo_judge_disabled` in public demo mode).

SQLite schema version 2 uses WAL, atomic trace/span/audit writes, foreign keys, serialized migrations, `guard_controls`, `guard_policies`, `guard_audit_log`, and a bounded connection pool. The schema/interfaces are locked in [prompts.md](prompts.md). [STATE.md](STATE.md) records verified commands, counts, source scope, platform evidence, and remaining limitations.

### Run verification

Clear provider keys and `TRACEGUARD_TARGET` using the private-environment block first:

```sh
uv sync --frozen --extra dev
pnpm --dir ui install --frozen-lockfile
uv run --no-sync python -m playwright install chromium
pnpm --dir ui typecheck
pnpm --dir ui build
uv run --no-sync ruff check src tests
uv run --no-sync pytest -v tests/
git diff --check
```

On Linux, provision supported browser libraries with `uv run --no-sync python -m playwright install --with-deps chromium` instead of the plain browser-install command.

The tests use real SQLite, production browser assets, HTTP servers, exports, and subprocess pytest. Provider transports are mocked. Separate passing/failing synchronous/asynchronous live-hook probes use trusted local stubs; they are not live-provider evidence. Injected secret/PII canaries, XSS, hostile network origins, concurrency, cancellation, unavailable resources, and resource cleanup are checked.

The workflow covers Linux Python 3.11/3.14 and macOS/Windows Python 3.14 in `evals`, plus a separate `container-smoke` job on `ubuntu-latest` that builds the Dockerfile and runs `tests/test_deployment.py`. It creates a venv, performs the editable dev install, installs the frozen lock, builds the frozen UI, provisions the supported browser, and runs Ruff/full pytest without provider credentials. Standard hosted availability/cost depends on the repository/account; no paid runners are required by the workflow. Actual executed results are recorded in [STATE.md](STATE.md) rather than inferred from a configured matrix (and `container-smoke` is configured in CI, not yet run on GitHub Actions or on hosts without Docker).

On the same Apple M2 reference machine, the Release 2 `guard-performance.json` benchmark (`100` warmup, `1,000` serial + `500` 8-thread evaluations, `1,600` total entries, `valid_chain: true`, `errors: 0`) met both reference targets (`target_met: true`): serial decision p95 `0.513 ms` (<5 ms) / total p95 `7.715 ms` (<50 ms), and 8-thread decision p95 `0.522 ms` (<5 ms) / total p95 `41.928 ms` (<50 ms).

The [verified cross-platform run](https://github.com/rishav-raj-genx/TraceGuard/actions/runs/47836524051) passed on all four jobs for source revision `0e78f4c`:

| Actual execution | Passed | Failed | Skipped |
| --- | ---: | ---: | ---: |
| Local macOS, Python 3.12 | 1,502 | 0 | 0 |
| Hosted Linux, Python 3.11 | 1,502 | 0 | 0 |
| Hosted Linux, Python 3.14 | 1,502 | 0 | 0 |
| Hosted macOS, Python 3.14 | 1,502 | 0 | 0 |
| Hosted Windows, Python 3.14 | 1,497 | 0 | 5 |

Windows skips are three foreign-drive rejection cases for POSIX, one POSIX permission case, and one unavailable fork case. Native Windows paths and all production browser cases ran. The README environment recipe was executed in Bash/zsh and in available PowerShell variants on the Windows runner, including preservation of an existing `.env`. Local and hosted macOS retain one existing fork/thread deprecation warning; it is not suppressed.

### Performance acceptance

The target is **navigation-to-reviewer-ready p95 <50 ms** for both 30 cold HTTP-cache contexts and 30 warm navigations, with 15 seed traces on the named reference machine. Readiness includes the actual list/detail/review/health state, usable controls, committed keyboard handling, and contentful presentation. HTTP response speed alone is insufficient.

Timing uses native browser presentation events and records FCP, HTML/assets, cache transfer sizes, runtime, load, and all samples. The timing harness blocks other origins while keeping loopback reachable; deliberate request-failure tests run separately. Measurements describe the tested machine and conditions, not every device or workload. The latest measured acceptance verdict and retained earlier failures are in [STATE.md](STATE.md).

The current harness uses native subresource blocking and a separate exact-origin document-navigation gate. Forbidden host, scheme, and port probes verify both boundaries. This removes debugger round-trips on local CSS/JS/API requests while preserving the same cold/warm cache checks, controls, readiness event, and <50 ms threshold. Earlier measurements using pauses on every request remain labelled in STATE.

On the Apple M2 reference machine (8 cores, 16 GiB, macOS 26.6.2, Python 3.12.13, Chromium 159.0.8154.6, Playwright 1.65.3, headless 1440×1000, no throttling), the same-bundle comparison under the corrected network policy was:

| Measurement | Cold p50 / p95 | Warm p50 / p95 |
| --- | --- | --- |
| Before the static-file fix | 46.49 / 53.87 ms | 18.90 / 22.60 ms |
| After the fix, first separate run | 41.81 / 46.83 ms | 18.40 / 22.45 ms |
| After the fix, full local suite | 41.53 / 45.64 ms | 18.04 / 22.01 ms |
| Final separate confirmation | 41.63 / 44.53 ms | 20.25 / 31.56 ms |

The server now resolves each requested asset once and reuses its file metadata. Path isolation, byte content, HEAD/range behavior, and rebuild-race checks remain covered. Three post-fix runs met both p95 targets; the highest cold p95 was 46.83 ms. This is measured reference-machine evidence, not a guarantee for arbitrary hardware or competing workloads.

Mermaid diagrams above render on GitHub. Their numbered steps and tables also explain the workflow when a Markdown viewer displays diagram source instead.
