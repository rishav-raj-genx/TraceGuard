import { Play } from "lucide-react";
import { useEffect, useState } from "react";
import type { ReactElement } from "react";
import {
  isGuardAgentGroup,
  isGuardEvaluationRequest,
  isGuardToolName,
} from "../types";
import type {
  GuardAgentGroup,
  GuardDecisionResponse,
  GuardEvaluationRequest,
  GuardMetrics,
  GuardScenario,
  GuardToolName,
  JsonValue,
} from "../types";

export interface GuardSimulatorProps {
  scenarios: readonly GuardScenario[];
  loading: boolean;
  loadError: string | null;
  busy: boolean;
  error: string | null;
  decision: GuardDecisionResponse | null;
  metrics: GuardMetrics | null;
  onSelectScenario: () => void;
  onExecute: (request: GuardEvaluationRequest) => void;
  onInspectTrace?: ((traceId: string) => void) | undefined;
}

const agentGroups: GuardAgentGroup[] = ["finance-agents", "ot-scada-agents", "support-agents"];
const toolNames: GuardToolName[] = [
  "query_customer_db",
  "export_pii_csv",
  "modify_plc_setpoint",
  "wire_transfer",
  "delete_records",
  "drop_table",
  "truncate_table",
];

const fieldClass = "w-full min-w-0 rounded-md border border-[#cbd9cb] bg-white px-2 py-1.5 text-xs focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#315c48]";

function measureJsonBounds(
  value: unknown,
  depth: number,
): { ok: true; entries: number } | { ok: false; message: string } {
  if (depth > 8) return { ok: false, message: "Arguments exceed maximum nesting depth of 8." };
  if (value === null || typeof value === "boolean" || typeof value === "string") {
    return { ok: true, entries: 0 };
  }
  if (typeof value === "number") {
    return Number.isFinite(value)
      ? { ok: true, entries: 0 }
      : { ok: false, message: "Arguments must contain finite numbers only." };
  }
  if (Array.isArray(value)) {
    let entries = value.length;
    for (const item of value) {
      const child = measureJsonBounds(item, depth + 1);
      if (!child.ok) return child;
      entries += child.entries;
      if (entries > 256) return { ok: false, message: "Arguments exceed 256 container entries." };
    }
    return { ok: true, entries };
  }
  if (typeof value === "object") {
    const keys = Object.keys(value);
    let entries = keys.length;
    for (const key of keys) {
      const child = measureJsonBounds((value as Record<string, unknown>)[key], depth + 1);
      if (!child.ok) return child;
      entries += child.entries;
      if (entries > 256) return { ok: false, message: "Arguments exceed 256 container entries." };
    }
    return { ok: true, entries };
  }
  return { ok: false, message: "Arguments contain an unsupported value." };
}

function hasDuplicateObjectKeys(raw: string): boolean {
  let index = 0;
  const len = raw.length;
  function skipWs(): void {
    while (index < len && (raw[index] === " " || raw[index] === "\t" || raw[index] === "\n" || raw[index] === "\r")) {
      index += 1;
    }
  }
  function readString(): string {
    index += 1;
    let out = "";
    while (index < len) {
      const ch = raw[index];
      if (ch === "\"") {
        index += 1;
        return out;
      }
      if (ch === "\\") {
        const next = raw[index + 1];
        if (next === "u") {
          const hex = raw.slice(index + 2, index + 6);
          out += String.fromCharCode(Number.parseInt(hex, 16));
          index += 6;
        } else {
          const escaped: Record<string, string> = { '"': '"', "\\": "\\", "/": "/", b: "\b", f: "\f", n: "\n", r: "\r", t: "\t" };
          out += next !== undefined && next in escaped ? (escaped[next] ?? "") : (next ?? "");
          index += 2;
        }
      } else {
        out += ch;
        index += 1;
      }
    }
    return out;
  }
  function checkValue(): boolean {
    skipWs();
    const ch = raw[index];
    if (ch === "{") {
      index += 1;
      skipWs();
      if (raw[index] === "}") { index += 1; return false; }
      const keys = new Set<string>();
      while (index < len) {
        skipWs();
        if (raw[index] !== "\"") return false;
        const key = readString();
        if (keys.has(key)) return true;
        keys.add(key);
        skipWs();
        if (raw[index] !== ":") return false;
        index += 1;
        if (checkValue()) return true;
        skipWs();
        if (raw[index] === ",") { index += 1; continue; }
        if (raw[index] === "}") { index += 1; return false; }
        return false;
      }
      return false;
    }
    if (ch === "[") {
      index += 1;
      skipWs();
      if (raw[index] === "]") { index += 1; return false; }
      while (index < len) {
        if (checkValue()) return true;
        skipWs();
        if (raw[index] === ",") { index += 1; continue; }
        if (raw[index] === "]") { index += 1; return false; }
        return false;
      }
      return false;
    }
    if (ch === "\"") {
      readString();
      return false;
    }
    while (index < len && raw[index] !== "," && raw[index] !== "]" && raw[index] !== "}" && raw[index] !== " " && raw[index] !== "\t" && raw[index] !== "\n" && raw[index] !== "\r") {
      index += 1;
    }
    return false;
  }
  return checkValue();
}

function parseArgumentsJson(raw: string): { ok: true; value: { [key: string]: JsonValue } } | { ok: false; message: string } {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return { ok: false, message: "Arguments must be valid JSON." };
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    return { ok: false, message: "Arguments must be a JSON object." };
  }
  if (hasDuplicateObjectKeys(raw)) {
    return { ok: false, message: "Arguments must not contain duplicate object keys." };
  }
  const bounds = measureJsonBounds(parsed, 0);
  if (!bounds.ok) return bounds;
  if (bounds.entries > 256) return { ok: false, message: "Arguments exceed 256 container entries." };
  const encodedBytes = new TextEncoder().encode(JSON.stringify(parsed)).length;
  if (encodedBytes > 16 * 1024) {
    return { ok: false, message: "Arguments exceed the 16 KiB size limit." };
  }
  return { ok: true, value: parsed as { [key: string]: JsonValue } };
}

function formatMs(value: number | null): string {
  return value === null ? "N/A" : `${value.toFixed(2)} ms`;
}

export default function GuardSimulator({
  scenarios,
  loading,
  loadError,
  busy,
  error,
  decision,
  metrics,
  onSelectScenario,
  onExecute,
  onInspectTrace,
}: GuardSimulatorProps): ReactElement {
  const [selectedScenarioId, setSelectedScenarioId] = useState<string>("");
  const [agentId, setAgentId] = useState<string>("support-agent-1");
  const [agentGroup, setAgentGroup] = useState<GuardAgentGroup>("support-agents");
  const [toolName, setToolName] = useState<GuardToolName>("query_customer_db");
  const [sessionId, setSessionId] = useState<string>("");
  const [argsText, setArgsText] = useState<string>('{\n  "order_id": "ORD-1042"\n}');
  const [localError, setLocalError] = useState<string | null>(null);
  const [initialized, setInitialized] = useState<boolean>(false);

  useEffect(() => {
    if (!initialized && scenarios.length > 0) {
      const first = scenarios[0];
      if (first !== undefined) {
        setSelectedScenarioId(first.id);
        setAgentId(first.request.agent_id);
        setAgentGroup(first.request.agent_group);
        setToolName(first.request.tool_name);
        setSessionId(first.request.session_id ?? "");
        setArgsText(JSON.stringify(first.request.arguments, null, 2));
        setInitialized(true);
      }
    }
  }, [initialized, scenarios]);

  function applyScenario(scenario: GuardScenario): void {
    onSelectScenario();
    setSelectedScenarioId(scenario.id);
    setAgentId(scenario.request.agent_id);
    setAgentGroup(scenario.request.agent_group);
    setToolName(scenario.request.tool_name);
    setSessionId(scenario.request.session_id ?? "");
    setArgsText(JSON.stringify(scenario.request.arguments, null, 2));
    setLocalError(null);
  }

  function handleExecute(): void {
    if (busy) return;
    const parsedArgs = parseArgumentsJson(argsText);
    if (!parsedArgs.ok) {
      setLocalError(parsedArgs.message);
      return;
    }
    const candidate: GuardEvaluationRequest = {
      agent_id: agentId.trim(),
      agent_group: agentGroup,
      tool_name: toolName,
      arguments: parsedArgs.value,
      session_id: sessionId.trim() ? sessionId.trim() : null,
    };
    if (!isGuardEvaluationRequest(candidate)) {
      setLocalError("Invalid agent ID, session ID, or request structure.");
      return;
    }
    setLocalError(null);
    onExecute(candidate);
  }

  const statusLabel = decision === null
    ? null
    : decision.http_status === 200
      ? "200 OK"
      : decision.http_status === 403
        ? "403 FORBIDDEN"
        : "409 HALTED";

  const statusTone = decision === null
    ? ""
    : decision.http_status === 200
      ? "guard-status-allow"
      : decision.http_status === 403
        ? "guard-status-block"
        : "guard-status-halt";

  return (
    <section className="reviewer-pane" aria-labelledby="guard-simulator-title" aria-busy={loading || busy}>
      <header className="pane-header">
        <span className="pane-number" aria-hidden="true">02</span>
        <h2 id="guard-simulator-title">MCP Policy Simulator</h2>
      </header>
      <div className="pane-body pane-scroll grid gap-4 self-start text-sm [overflow-wrap:anywhere]">
        <p className="text-xs text-[#586a61]">
          Simulated deterministic policy gate — no real MCP servers, databases, or providers are called.
        </p>

        {loading && scenarios.length === 0 ? (
          <p role="status">Loading simulator presets…</p>
        ) : loadError !== null && scenarios.length === 0 ? (
          <p role="alert" className="rounded-md border border-red-200 p-3">{loadError}</p>
        ) : (
          <>
            <div>
              <p className="mb-1.5 text-xs font-semibold uppercase tracking-wider text-[#53735c]">
                Scenario presets
              </p>
              <div className="flex flex-wrap gap-1.5" role="group" aria-label="Scenario presets">
                {scenarios.map((scenario) => (
                  <button
                    key={scenario.id}
                    type="button"
                    aria-pressed={selectedScenarioId === scenario.id}
                    className={`guard-chip ${selectedScenarioId === scenario.id ? "guard-chip-active" : ""}`}
                    onClick={() => applyScenario(scenario)}
                  >
                    {scenario.title}
                  </button>
                ))}
              </div>
            </div>

            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <label className="grid gap-1 text-xs">
                Agent ID
                <input
                  type="text"
                  value={agentId}
                  maxLength={64}
                  className={fieldClass}
                  onChange={(event) => { setAgentId(event.currentTarget.value); setLocalError(null); }}
                />
              </label>
              <label className="grid gap-1 text-xs">
                Agent group
                <select
                  value={agentGroup}
                  className={fieldClass}
                  onChange={(event) => {
                    const value = event.currentTarget.value;
                    if (isGuardAgentGroup(value)) setAgentGroup(value);
                  }}
                >
                  {agentGroups.map((group) => (
                    <option key={group} value={group}>{group}</option>
                  ))}
                </select>
              </label>
              <label className="grid gap-1 text-xs">
                Tool name
                <select
                  value={toolName}
                  className={fieldClass}
                  onChange={(event) => {
                    const value = event.currentTarget.value;
                    if (isGuardToolName(value)) setToolName(value);
                  }}
                >
                  {toolNames.map((tool) => (
                    <option key={tool} value={tool}>{tool}</option>
                  ))}
                </select>
              </label>
              <label className="grid gap-1 text-xs">
                Session ID (optional)
                <input
                  type="text"
                  value={sessionId}
                  maxLength={128}
                  placeholder="Optional"
                  className={fieldClass}
                  onChange={(event) => { setSessionId(event.currentTarget.value); setLocalError(null); }}
                />
              </label>
            </div>

            <label className="grid gap-1 text-xs">
              Tool arguments (JSON object)
              <textarea
                rows={7}
                value={argsText}
                spellCheck={false}
                className={`${fieldClass} font-mono`}
                onChange={(event) => { setArgsText(event.currentTarget.value); setLocalError(null); }}
              />
            </label>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={busy}
                className="review-button review-primary"
                onClick={handleExecute}
              >
                <Play size={14} aria-hidden="true" />
                {busy ? "Evaluating…" : "Execute MCP Tool Call"}
              </button>
              {decision !== null && (
                <button
                  type="button"
                  disabled={onInspectTrace === undefined}
                  className="review-button"
                  onClick={() => onInspectTrace?.(decision.trace_id)}
                >
                  Inspect trace in waterfall
                </button>
              )}
            </div>

            {(localError !== null || error !== null) && (
              <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-2.5 text-xs text-red-900">
                {localError ?? error}
              </p>
            )}

            {decision !== null && (
              <div className="guard-decision-card" role="status" aria-label="Gate decision result">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className={`guard-status-badge ${statusTone}`}>{statusLabel}</span>
                  <span className="text-xs font-medium">
                    Total: {decision.total_latency_ms.toFixed(1)} ms ·{" "}
                    {decision.total_latency_ms < 50 ? "Sub-50ms target met" : "Target missed"}
                  </span>
                </div>
                <dl className="mt-2 grid gap-1 text-xs">
                  <div>
                    <dt className="inline font-semibold">Decision: </dt>
                    <dd className="inline">{decision.decision} ({decision.rule_id})</dd>
                  </div>
                  <div>
                    <dt className="inline font-semibold">Reason: </dt>
                    <dd className="inline">{decision.reason}</dd>
                  </div>
                  <div>
                    <dt className="inline font-semibold">Engine decision time: </dt>
                    <dd className="inline">{decision.decision_latency_ms.toFixed(3)} ms</dd>
                  </div>
                  <div>
                    <dt className="inline font-semibold">Receipt: </dt>
                    <dd className="inline font-mono">
                      seq #{decision.audit_seq} · {decision.trace_id}
                    </dd>
                  </div>
                  <div>
                    <dt className="inline font-semibold">Entry hash: </dt>
                    <dd className="inline font-mono" title={decision.entry_hash}>
                      {decision.entry_hash.slice(0, 16)}…
                    </dd>
                  </div>
                </dl>
                {decision.simulated_result !== null && (
                  <div className="mt-2">
                    <p className="text-xs font-semibold">Simulated output</p>
                    <pre className="mt-1 rounded border border-[#dce2da] bg-white p-2 text-xs whitespace-pre-wrap [overflow-wrap:anywhere]">
                      {JSON.stringify(decision.simulated_result, null, 2)}
                    </pre>
                  </div>
                )}
              </div>
            )}

            {metrics !== null && (
              <div className="rounded-md border border-[#e6ebe2] bg-[#fafbf7] p-2.5 text-xs text-[#586a61]">
                Total calls: <strong>{metrics.total_calls}</strong> · Blocked:{" "}
                <strong>{metrics.blocked_count}</strong> · Halted:{" "}
                <strong>{metrics.halted_count}</strong> · Decision p95:{" "}
                <strong>{formatMs(metrics.p95_latency_ms)}</strong> · Total p95:{" "}
                <strong>{formatMs(metrics.p95_total_latency_ms)}</strong>
              </div>
            )}
          </>
        )}
      </div>
    </section>
  );
}
