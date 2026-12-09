export type JsonValue = null | boolean | number | string | JsonValue[] | { [key: string]: JsonValue };
export type Payload = JsonValue;
export type Source = "sdk" | "otlp" | "gemini_cli" | "codex_cli" | "seed" | "mcp_policy_gate";
export type GuardAgentGroup = "finance-agents" | "ot-scada-agents" | "support-agents";
export type GuardToolName =
  | "query_customer_db"
  | "export_pii_csv"
  | "modify_plc_setpoint"
  | "wire_transfer"
  | "delete_records"
  | "drop_table"
  | "truncate_table";
export type GuardRuleId =
  | "block_pii_bulk_export"
  | "enforce_plc_safety_bounds"
  | "block_sql_and_prompt_injection"
  | "block_unauthorized_destructive_ops";
export type GuardAuditRuleId = GuardRuleId | "global_kill_switch" | "group_kill_switch" | "allow";
export type GuardDecision = "ALLOW" | "BLOCK_POLICY" | "HALT_KILL_SWITCH";
export type GuardControlScope = "global" | "group";
export interface GuardTraceBadge { decision: GuardDecision; http_status: 200 | 403 | 409 }
export type SpanKind = "agent" | "llm" | "tool" | "retrieval" | "other";
export type TraceStatus = "ok" | "error" | "incomplete";
export type ReviewLabel = "GOOD" | "BAD";
export type JudgeVerdict = "PASS" | "FAIL";
export type JudgeStatus = "ok" | "error" | "unavailable";
export type Provider = "gemini" | "groq" | "ollama" | "none";

export interface TraceMetadata {
  trace_id: string;
  source: Source;
  name: string;
  started_at: string;
  ended_at: string | null;
  status: TraceStatus;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  latency_ms: number;
  created_at: string;
}
export interface Trace extends TraceMetadata {
  user_input: Payload;
  output: Payload;
  attributes: { [key: string]: JsonValue };
}
export interface Span {
  trace_id: string;
  span_id: string;
  parent_span_id: string | null;
  name: string;
  kind: SpanKind;
  started_at: string;
  ended_at: string | null;
  status: TraceStatus;
  input_payload: Payload;
  output_payload: Payload;
  attributes: { [key: string]: JsonValue };
  input_tokens: number;
  output_tokens: number;
  latency_ms: number;
}
export interface ReviewInput {
  label: ReviewLabel;
  notes?: string;
  corrected_output?: string | null;
  must_contain?: string[];
  must_not_contain?: string[];
  max_latency_ms?: number | null;
}
export interface Review extends Required<ReviewInput> {
  trace_id: string;
  updated_at: string;
}
export interface JudgeRun {
  id: string;
  trace_id: string;
  provider: Provider;
  model: string;
  resolved_model: string | null;
  rubric_hash: string;
  rubric_text: string;
  trace_hash: string;
  status: JudgeStatus;
  verdict: JudgeVerdict | null;
  reason: string | null;
  error_code: string | null;
  latency_ms: number;
  created_at: string;
}
export interface TraceBundle { trace: Trace; spans: Span[] }
export interface TraceDetail extends TraceBundle { review: Review | null; judge_runs: JudgeRun[] }
export interface TraceSummary extends TraceMetadata {
  review_label: ReviewLabel | null;
  guard: GuardTraceBadge | null;
}
export interface TracePage { items: TraceSummary[]; total: number; offset: number; limit: number }
export interface InitialSnapshot { health: HealthResponse; page: TracePage; detail: TraceDetail | null }
export interface TraceQuery {
  label: ReviewLabel | "UNREVIEWED" | null;
  source: Source | null;
  q: string;
  limit: number;
  offset: number;
}
export interface IngestRequest { traces: TraceBundle[] }
export interface IngestResult { inserted: number; duplicates: number; warnings: string[] }
export interface JudgeRequest { rubric: string }
export interface CalibrationPair { trace_id: string; human_label: ReviewLabel; judge_verdict: JudgeVerdict }
export interface CalibrationCohort {
  rubric_hash: string;
  provider: Exclude<Provider, "none">;
  model: string;
  resolved_model: string | null;
}
export interface CalibrationReport {
  n: number; tp: number; fn: number; tn: number; fp: number;
  recall: number | null; specificity: number | null; precision: number | null;
  accuracy: number | null; f1: number | null; kappa: number | null;
  warnings: string[];
  excluded_count: number;
  cohort: CalibrationCohort | null;
}
export interface ExportRequest { trace_ids?: string[] | null }
export interface ExportReport { written: number; skipped: number; warnings: string[] }
export interface ErrorDetail { code: string; message: string }
export interface ErrorResponse { error: ErrorDetail }
export interface JudgeErrorResponse extends ErrorResponse { run: JudgeRun }
export interface HealthResponse {
  status: "ok";
  schema_version: 2;
  ui_available: boolean;
  remote_judge_enabled: boolean;
  public_demo: boolean;
}
export interface GuardEvaluationRequest {
  agent_id: string;
  agent_group: GuardAgentGroup;
  tool_name: GuardToolName;
  arguments: { [key: string]: JsonValue };
  session_id?: string | null;
}
export interface GuardDecisionResponse {
  decision: GuardDecision;
  http_status: 200 | 403 | 409;
  rule_id: GuardAuditRuleId;
  reason: string;
  decision_latency_ms: number;
  total_latency_ms: number;
  trace_id: string;
  audit_seq: number;
  entry_hash: string;
  prev_hash: string;
  simulated_result: { [key: string]: JsonValue } | null;
}
export interface GuardGroupState {
  agent_group: GuardAgentGroup;
  enabled: boolean;
  reason: string;
  updated_at: string;
}
export interface GuardPolicyState {
  rule_id: GuardRuleId;
  enabled: boolean;
  updated_at: string;
  description: string;
}
export interface GuardMetrics {
  total_calls: number;
  blocked_count: number;
  halted_count: number;
  p95_latency_ms: number | null;
  p95_total_latency_ms: number | null;
  total_latency_samples: number;
}
export interface GuardState {
  global_enabled: boolean;
  reason: string;
  updated_at: string;
  groups: GuardGroupState[];
  policies: GuardPolicyState[];
  metrics: GuardMetrics;
}
export interface GuardKillSwitchUpdate {
  scope: GuardControlScope;
  target: GuardAgentGroup | null;
  enabled: boolean;
  reason: string;
}
export interface GuardPolicyUpdate { enabled: boolean }
export interface GuardAuditEntry {
  seq: number;
  trace_id: string;
  timestamp: string;
  agent_id: string;
  agent_group: GuardAgentGroup;
  tool_name: GuardToolName;
  decision: GuardDecision;
  http_status: 200 | 403 | 409;
  rule_id: GuardAuditRuleId;
  latency_ms: number;
  payload_sha256: string;
  prev_hash: string;
  entry_hash: string;
}
export interface GuardAuditPage { items: GuardAuditEntry[]; next_before_seq: number | null }
export interface GuardAuditVerification {
  valid: boolean;
  total_entries: number;
  latest_hash: string;
  broken_at_seq: number | null;
}
export interface GuardScenario {
  id: string;
  title: string;
  description: string;
  request: GuardEvaluationRequest;
  expected_decision: GuardDecision;
  expected_rule_id: GuardAuditRuleId;
}
export interface GuardScenarioList { items: GuardScenario[] }

export type Guard<T> = (value: unknown) => value is T;
type Shape<T> = { [K in keyof T]-?: Guard<T[K]> };
function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
function objectOf<T>(shape: Shape<T>): Guard<T> {
  return (value: unknown): value is T => {
    if (!record(value) || Object.keys(value).length !== Object.keys(shape).length) return false;
    for (const key in shape) {
      if (!Object.hasOwn(value, key) || !shape[key](value[key])) return false;
    }
    return true;
  };
}
function oneOf<const T extends string>(...values: T[]): Guard<T> {
  return (value: unknown): value is T => typeof value === "string" && values.some((item) => item === value);
}
function nullable<T>(guard: Guard<T>): Guard<T | null> {
  return (value: unknown): value is T | null => value === null || guard(value);
}
function arrayOf<T>(guard: Guard<T>, max: number): Guard<T[]> {
  return (value: unknown): value is T[] => Array.isArray(value) && value.length <= max && value.every(guard);
}
const text: Guard<string> = (v): v is string => typeof v === "string" && [...v].length <= 20_000;
const nonempty: Guard<string> = (v): v is string => text(v) && v.trim().length > 0;
const counter: Guard<number> = (v): v is number => typeof v === "number" && Number.isSafeInteger(v) && v >= 0;
const duration: Guard<number> = (v): v is number => typeof v === "number" && Number.isFinite(v) && v >= 0;
const timestamp: Guard<string> = (v): v is string => {
  if (typeof v !== "string" || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z$/.test(v)) return false;
  const date = new Date(v);
  return Number.isFinite(date.getTime()) && date.getUTCFullYear() > 0 && date.toISOString().slice(0, 19) === v.slice(0, 19);
};
function timestampOrder(value: string): string { return `${value.slice(0, 19)}.${value.slice(19, -1).replace(/^\./, "").padEnd(6, "0")}Z`; }
const id: Guard<string> = (v): v is string => typeof v === "string"
  && /^(?:[0-9a-f]{32}|(?:otlp|gemini_cli|codex_cli|seed|mcp_policy_gate):[0-9a-f]{64})$/.test(v);
const hash: Guard<string> = (v): v is string => typeof v === "string" && /^[0-9a-f]{64}$/.test(v);
const errorCode: Guard<string> = (v): v is string => typeof v === "string" && /^[A-Za-z][A-Za-z0-9_]{0,99}$/.test(v);
const boolean: Guard<boolean> = (v): v is boolean => typeof v === "boolean";
const rules: Guard<string[]> = (v): v is string[] => arrayOf(nonempty, 50)(v)
  && v.every((item) => item.trim() === item && [...item].length <= 500) && new Set(v).size === v.length;
const warnings = arrayOf(text, 1000);
export const isSource = oneOf("sdk", "otlp", "gemini_cli", "codex_cli", "seed", "mcp_policy_gate");
export const isGuardAgentGroup = oneOf("finance-agents", "ot-scada-agents", "support-agents");
export const isGuardToolName = oneOf(
  "query_customer_db", "export_pii_csv", "modify_plc_setpoint",
  "wire_transfer", "delete_records", "drop_table", "truncate_table",
);
export const isGuardRuleId = oneOf(
  "block_pii_bulk_export", "enforce_plc_safety_bounds",
  "block_sql_and_prompt_injection", "block_unauthorized_destructive_ops",
);
export const isGuardAuditRuleId = oneOf(
  "block_pii_bulk_export", "enforce_plc_safety_bounds",
  "block_sql_and_prompt_injection", "block_unauthorized_destructive_ops",
  "global_kill_switch", "group_kill_switch", "allow",
);
export const isGuardDecision = oneOf("ALLOW", "BLOCK_POLICY", "HALT_KILL_SWITCH");
const guardStatus = (v: unknown): v is 200 | 403 | 409 => v === 200 || v === 403 || v === 409;
function validDecisionStatus(decision: GuardDecision, httpStatus: 200 | 403 | 409): boolean {
  return (decision === "ALLOW" && httpStatus === 200)
    || (decision === "BLOCK_POLICY" && httpStatus === 403)
    || (decision === "HALT_KILL_SWITCH" && httpStatus === 409);
}
const badgeShape = objectOf<GuardTraceBadge>({ decision: isGuardDecision, http_status: guardStatus });
export const isGuardTraceBadge: Guard<GuardTraceBadge> = (v): v is GuardTraceBadge =>
  badgeShape(v) && validDecisionStatus(v.decision, v.http_status);
export const isReviewLabel = oneOf("GOOD", "BAD");
const status = oneOf("ok", "error", "incomplete");

function json(value: unknown, depth: number, ancestors: Set<object>): value is JsonValue {
  if (depth > 12) return false;
  if (value === null || typeof value === "boolean") return true;
  if (typeof value === "string") return text(value);
  if (typeof value === "number") return Number.isFinite(value);
  if (typeof value !== "object" || ancestors.has(value)) return false;
  if (!Array.isArray(value) && Object.getPrototypeOf(value) !== Object.prototype && Object.getPrototypeOf(value) !== null) return false;
  const entries: unknown[] = Array.isArray(value) ? value : Object.values(value);
  if (entries.length > 1000 || (!Array.isArray(value) && !Object.keys(value).every(text))) return false;
  ancestors.add(value);
  const valid = entries.every((item: unknown) => json(item, depth + 1, ancestors));
  ancestors.delete(value);
  return valid;
}
export const isJsonValue: Guard<JsonValue> = (v): v is JsonValue => json(v, 0, new Set());
const jsonObject: Guard<{ [key: string]: JsonValue }> = (v): v is { [key: string]: JsonValue } => record(v) && isJsonValue(v);
const metadata: Shape<TraceMetadata> = {
  trace_id: id, source: isSource, name: text, started_at: timestamp, ended_at: nullable(timestamp),
  status, input_tokens: counter, output_tokens: counter, total_tokens: counter,
  latency_ms: duration, created_at: timestamp,
};
function validMetadata(v: TraceMetadata): boolean {
  return v.total_tokens === v.input_tokens + v.output_tokens
    && (v.ended_at === null || timestampOrder(v.ended_at) >= timestampOrder(v.started_at))
    && (v.source === "sdk" ? v.trace_id.length === 32 : v.trace_id.startsWith(`${v.source}:`));
}
const traceShape = objectOf<Trace>({ ...metadata, user_input: isJsonValue, output: isJsonValue, attributes: jsonObject });
export const isTrace: Guard<Trace> = (v): v is Trace => traceShape(v) && validMetadata(v);
const summaryShape = objectOf<TraceSummary>({ ...metadata, review_label: nullable(isReviewLabel), guard: nullable(isGuardTraceBadge) });
export const isTraceSummary: Guard<TraceSummary> = (v): v is TraceSummary => summaryShape(v) && validMetadata(v);
const spanShape = objectOf<Span>({
  trace_id: id, span_id: id, parent_span_id: nullable(id), name: text,
  kind: oneOf("agent", "llm", "tool", "retrieval", "other"), started_at: timestamp,
  ended_at: nullable(timestamp), status, input_payload: isJsonValue, output_payload: isJsonValue,
  attributes: jsonObject, input_tokens: counter, output_tokens: counter, latency_ms: duration,
});
export const isSpan: Guard<Span> = (v): v is Span => spanShape(v) && v.span_id !== v.parent_span_id
  && (v.ended_at === null || timestampOrder(v.ended_at) >= timestampOrder(v.started_at));
const reviewShape = objectOf<Review>({
  trace_id: id, updated_at: timestamp, label: isReviewLabel, notes: text,
  corrected_output: nullable(nonempty), must_contain: rules, must_not_contain: rules,
  max_latency_ms: nullable((v): v is number => duration(v) && v > 0),
});
export const isReview: Guard<Review> = (v): v is Review => reviewShape(v)
  && !v.must_contain.some((rule) => v.must_not_contain.includes(rule));
const runShape = objectOf<JudgeRun>({
  id: (v): v is string => typeof v === "string" && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(v),
  trace_id: id, provider: oneOf("gemini", "groq", "ollama", "none"), model: nonempty,
  resolved_model: nullable(nonempty), rubric_hash: hash,
  rubric_text: (v): v is string => nonempty(v) && [...v].length <= 8000,
  trace_hash: hash, status: oneOf("ok", "error", "unavailable"), verdict: nullable(oneOf("PASS", "FAIL")),
  reason: nullable(text), error_code: nullable(errorCode), latency_ms: duration, created_at: timestamp,
});
export const isJudgeRun: Guard<JudgeRun> = (v): v is JudgeRun => runShape(v)
  && (v.status === "ok" ? v.verdict !== null && v.reason !== null && v.error_code === null : v.verdict === null && v.error_code !== null)
  && (v.provider === "none" ? v.model === "none" && v.resolved_model === null && v.status === "unavailable" : v.model !== "none");
const detailShape = objectOf<TraceDetail>({ trace: isTrace, spans: arrayOf(isSpan, 1000), review: nullable(isReview), judge_runs: arrayOf(isJudgeRun, 1000) });
export const isTraceDetail: Guard<TraceDetail> = (v): v is TraceDetail => {
  if (!detailShape(v)) return false;
  const byId = new Map(v.spans.map((span) => [span.span_id, span]));
  if (byId.size !== v.spans.length || (v.review !== null && v.review.trace_id !== v.trace.trace_id)
    || v.judge_runs.some((run) => run.trace_id !== v.trace.trace_id)
    || new Set(v.judge_runs.map((run) => run.id)).size !== v.judge_runs.length) return false;
  for (const span of v.spans) {
    if (span.trace_id !== v.trace.trace_id || (v.trace.source === "sdk" ? span.span_id.length !== 32 : !span.span_id.startsWith(`${v.trace.source}:`))) return false;
    const seen = new Set<string>();
    let current: string | null = span.span_id;
    while (current !== null) {
      if (seen.has(current)) return false;
      seen.add(current);
      const parent = byId.get(current);
      if (parent === undefined) return false;
      current = parent.parent_span_id;
    }
  }
  return v.spans.reduce((sum, span) => sum + span.input_tokens, 0) === v.trace.input_tokens
    && v.spans.reduce((sum, span) => sum + span.output_tokens, 0) === v.trace.output_tokens;
};
const pageShape = objectOf<TracePage>({ items: arrayOf(isTraceSummary, 200), total: counter, offset: counter, limit: (v): v is number => counter(v) && v >= 1 && v <= 200 });
export const isTracePage: Guard<TracePage> = (v): v is TracePage => pageShape(v) && v.items.length <= v.limit
  && (v.items.length === 0 || v.offset + v.items.length <= v.total)
  && new Set(v.items.map((item) => item.trace_id)).size === v.items.length;
export const isIngestResult = objectOf<IngestResult>({ inserted: counter, duplicates: counter, warnings });
export const isCalibrationCohort = objectOf<CalibrationCohort>({ rubric_hash: hash, provider: oneOf("gemini", "groq", "ollama"), model: (v): v is string => nonempty(v) && v !== "none", resolved_model: nullable(nonempty) });
const metric = nullable((v: unknown): v is number => duration(v) && v <= 1);
const calibrationShape = objectOf<CalibrationReport>({ n: counter, tp: counter, fn: counter, tn: counter, fp: counter, recall: metric, specificity: metric, precision: metric, accuracy: metric, f1: metric,
  kappa: nullable((v): v is number => typeof v === "number" && Number.isFinite(v) && v >= -1 && v <= 1), warnings, excluded_count: counter, cohort: nullable(isCalibrationCohort) });
export const isCalibrationReport: Guard<CalibrationReport> = (v): v is CalibrationReport => calibrationShape(v) && v.n === v.tp + v.fn + v.tn + v.fp;
export const isExportReport = objectOf<ExportReport>({ written: counter, skipped: counter, warnings });
const isErrorDetail = objectOf<ErrorDetail>({ code: errorCode, message: nonempty });
export const isErrorResponse = objectOf<ErrorResponse>({ error: isErrorDetail });
const judgeErrorShape = objectOf<JudgeErrorResponse>({ error: isErrorDetail, run: isJudgeRun });
export const isJudgeErrorResponse: Guard<JudgeErrorResponse> = (v): v is JudgeErrorResponse => judgeErrorShape(v) && v.run.status !== "ok" && v.error.code === v.run.error_code;
export const isHealthResponse = objectOf<HealthResponse>({ status: oneOf("ok"), schema_version: (v): v is 2 => v === 2, ui_available: boolean, remote_judge_enabled: boolean, public_demo: boolean });
const positiveInt: Guard<number> = (v): v is number => counter(v) && v >= 1;
const guardAgentId: Guard<string> = (v): v is string => typeof v === "string" && /^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$/.test(v);
const guardReason: Guard<string> = (v): v is string => nonempty(v) && [...v].length <= 500;
const guardText500: Guard<string> = (v): v is string => typeof v === "string" && [...v].length <= 500;
const gateTraceId: Guard<string> = (v): v is string => id(v) && v.startsWith("mcp_policy_gate:");
const decisionShape = objectOf<GuardDecisionResponse>({
  decision: isGuardDecision, http_status: guardStatus, rule_id: isGuardAuditRuleId,
  reason: guardReason, decision_latency_ms: duration, total_latency_ms: duration,
  trace_id: gateTraceId, audit_seq: positiveInt, entry_hash: hash, prev_hash: hash,
  simulated_result: nullable(jsonObject),
});
export const isGuardDecisionResponse: Guard<GuardDecisionResponse> = (v): v is GuardDecisionResponse =>
  decisionShape(v) && validDecisionStatus(v.decision, v.http_status)
  && (v.decision === "ALLOW" ? v.simulated_result !== null : v.simulated_result === null);
const isGuardGroupState = objectOf<GuardGroupState>({
  agent_group: isGuardAgentGroup, enabled: boolean, reason: guardText500, updated_at: timestamp,
});
const isGuardPolicyState = objectOf<GuardPolicyState>({
  rule_id: isGuardRuleId, enabled: boolean, updated_at: timestamp, description: nonempty,
});
const isGuardMetrics = objectOf<GuardMetrics>({
  total_calls: counter, blocked_count: counter, halted_count: counter,
  p95_latency_ms: nullable(duration), p95_total_latency_ms: nullable(duration),
  total_latency_samples: counter,
});
const stateShape = objectOf<GuardState>({
  global_enabled: boolean, reason: guardText500, updated_at: timestamp,
  groups: arrayOf(isGuardGroupState, 3), policies: arrayOf(isGuardPolicyState, 4),
  metrics: isGuardMetrics,
});
export const isGuardState: Guard<GuardState> = (v): v is GuardState =>
  stateShape(v) && v.groups.length === 3 && v.policies.length === 4;
const auditEntryShape = objectOf<GuardAuditEntry>({
  seq: positiveInt, trace_id: gateTraceId, timestamp, agent_id: guardAgentId,
  agent_group: isGuardAgentGroup, tool_name: isGuardToolName, decision: isGuardDecision,
  http_status: guardStatus, rule_id: isGuardAuditRuleId, latency_ms: duration,
  payload_sha256: hash, prev_hash: hash, entry_hash: hash,
});
export const isGuardAuditEntry: Guard<GuardAuditEntry> = (v): v is GuardAuditEntry =>
  auditEntryShape(v) && validDecisionStatus(v.decision, v.http_status);
export const isGuardAuditPage = objectOf<GuardAuditPage>({
  items: arrayOf(isGuardAuditEntry, 200), next_before_seq: nullable(positiveInt),
});
export const isGuardAuditVerification = objectOf<GuardAuditVerification>({
  valid: boolean, total_entries: counter, latest_hash: hash, broken_at_seq: nullable(positiveInt),
});
const evalRequestShape = objectOf<GuardEvaluationRequest>({
  agent_id: guardAgentId, agent_group: isGuardAgentGroup, tool_name: isGuardToolName,
  arguments: jsonObject, session_id: nullable((v): v is string => typeof v === "string" && v.length >= 1 && v.length <= 128),
});
export const isGuardEvaluationRequest: Guard<GuardEvaluationRequest> = (v): v is GuardEvaluationRequest => {
  if (!record(v)) return false;
  const normalized = Object.hasOwn(v, "session_id") ? v : { ...v, session_id: null };
  return evalRequestShape(normalized);
};
export const isGuardScenario = objectOf<GuardScenario>({
  id: nonempty, title: nonempty, description: nonempty,
  request: isGuardEvaluationRequest, expected_decision: isGuardDecision, expected_rule_id: isGuardAuditRuleId,
});
const scenarioListShape = objectOf<GuardScenarioList>({ items: arrayOf(isGuardScenario, 6) });
export const isGuardScenarioList: Guard<GuardScenarioList> = (v): v is GuardScenarioList =>
  scenarioListShape(v) && v.items.length === 6;
const snapshotShape = objectOf<InitialSnapshot>({ health: isHealthResponse, page: isTracePage, detail: nullable(isTraceDetail) });
export const isInitialSnapshot: Guard<InitialSnapshot> = (v): v is InitialSnapshot => snapshotShape(v)
  && v.health.ui_available && v.page.offset === 0 && v.page.limit === 50
  && (v.page.items.length === 0 ? v.detail === null : v.detail !== null
    && v.detail.trace.trace_id === v.page.items[0]?.trace_id);
