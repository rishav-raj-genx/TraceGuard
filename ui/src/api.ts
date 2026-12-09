import {
  isCalibrationReport, isErrorResponse, isGuardAuditPage, isGuardAuditVerification,
  isGuardDecisionResponse, isGuardScenarioList, isGuardState, isHealthResponse, isIngestResult,
  isInitialSnapshot, isJudgeErrorResponse, isJudgeRun, isReview, isTraceDetail, isTracePage,
} from "./types";
import type {
  CalibrationCohort, CalibrationReport, ExportRequest, Guard, GuardAuditPage,
  GuardAuditVerification, GuardDecisionResponse, GuardEvaluationRequest, GuardKillSwitchUpdate,
  GuardPolicyUpdate, GuardRuleId, GuardScenarioList, GuardState, HealthResponse,
  IngestRequest, IngestResult, InitialSnapshot, JudgeRequest, JudgeRun, Review, ReviewInput, TraceDetail, TracePage, TraceQuery,
} from "./types";

export function readInitialSnapshot(): InitialSnapshot | null {
  const element = document.getElementById("traceguard-bootstrap");
  if (element === null) return null;
  const text = element.textContent;
  element.remove();
  try {
    const value: unknown = JSON.parse(text ?? "");
    return isInitialSnapshot(value) ? value : null;
  } catch (error: unknown) {
    if (error instanceof SyntaxError) return null;
    throw error;
  }
}

export type ApiErrorCode = "network_error" | "invalid_response" | "aborted" | "server_error"
  | "validation_error" | "trace_not_found" | "not_found" | "trace_conflict"
  | "storage_unavailable" | "export_unavailable" | "export_validation_error"
  | "remote_judging_disabled" | "origin_forbidden" | "invalid_host"
  | "body_too_large" | "unsupported_media_type" | "internal_error"
  | "provider_rate_limited" | "provider_auth" | "provider_server_error" | "invalid_json"
  | "invalid_content_length" | "method_not_allowed" | "http_error" | "ui_unavailable"
  | "rate_limit_exceeded" | "guard_unavailable" | "demo_capacity_reached"
  | "public_demo_judge_disabled" | "public_demo_ingest_disabled" | "rule_not_found"
  | "cors_rejected" | "invalid_forwarded_header";
export class ApiError extends Error {
  constructor(
    public readonly code: ApiErrorCode,
    message: string,
    public readonly status: number | null = null,
    public readonly server_code: string | null = null,
    public readonly run: JudgeRun | null = null,
    public readonly retry_after: number | null = null,
  ) { super(message); this.name = "ApiError"; }
}
function knownCode(code: string): ApiErrorCode {
  switch (code) {
    case "validation_error": case "trace_not_found": case "not_found": case "trace_conflict":
    case "storage_unavailable": case "export_unavailable": case "export_validation_error":
    case "remote_judging_disabled": case "origin_forbidden": case "invalid_host":
    case "body_too_large": case "unsupported_media_type": case "internal_error":
    case "provider_rate_limited": case "provider_auth": case "provider_server_error":
    case "invalid_json": case "invalid_response": case "invalid_content_length":
    case "method_not_allowed": case "http_error": case "ui_unavailable":
    case "rate_limit_exceeded": case "guard_unavailable": case "demo_capacity_reached":
    case "public_demo_judge_disabled": case "public_demo_ingest_disabled": case "rule_not_found":
    case "cors_rejected": case "invalid_forwarded_header": return code;
    default: return "server_error";
  }
}
function aborted(signal: AbortSignal | undefined): void {
  if (signal?.aborted) throw new ApiError("aborted", "Request cancelled");
}
function transportError(error: unknown, signal: AbortSignal | undefined): ApiError {
  if (signal?.aborted || (error instanceof DOMException && error.name === "AbortError")) {
    return new ApiError("aborted", "Request cancelled");
  }
  return new ApiError("network_error", "Cannot reach the local TraceGuard server. Retry when it is available.");
}
async function readJson(response: Response, signal: AbortSignal | undefined): Promise<unknown> {
  try {
    if (response.headers.get("Content-Type")?.split(";")[0]?.trim() !== "application/json") {
      throw new ApiError("invalid_response", "The server returned an unexpected response.", response.status);
    }
    const value: unknown = await response.json();
    aborted(signal);
    return value;
  } catch (error: unknown) {
    if (error instanceof ApiError) throw error;
    if (signal?.aborted || (error instanceof DOMException && error.name === "AbortError")) throw transportError(error, signal);
    throw new ApiError("invalid_response", "The server returned invalid JSON.", response.status);
  }
}
function parseRetryAfter(response: Response): number | null {
  if (response.status !== 429) return null;
  const raw = response.headers.get("Retry-After")?.trim();
  if (raw === undefined || !/^\d+$/.test(raw)) return null;
  const seconds = Number(raw);
  return Number.isSafeInteger(seconds) ? seconds : null;
}
async function responseError(response: Response, signal: AbortSignal | undefined, judge: boolean): Promise<never> {
  const value = await readJson(response, signal);
  const retryAfter = parseRetryAfter(response);
  if (judge && response.status === 503 && isJudgeErrorResponse(value)) {
    throw new ApiError(knownCode(value.error.code), value.error.message, response.status, value.error.code, value.run, retryAfter);
  }
  if (isErrorResponse(value)) {
    throw new ApiError(knownCode(value.error.code), value.error.message, response.status, value.error.code, null, retryAfter);
  }
  throw new ApiError("invalid_response", "The server returned an invalid error response.", response.status, null, null, retryAfter);
}
async function send(path: string, method: "GET" | "POST" | "PUT", body: unknown, signal: AbortSignal | undefined): Promise<Response> {
  aborted(signal);
  try {
    return await fetch(`/api${path}`, {
      method, signal: signal ?? null, credentials: "omit", redirect: "error", cache: "no-store",
      headers: body === undefined ? { Accept: "application/json" } : { Accept: "application/json", "Content-Type": "application/json" },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });
  } catch (error: unknown) { throw transportError(error, signal); }
}
async function request<T>(path: string, method: "GET" | "POST" | "PUT", body: unknown, guard: Guard<T>, signal?: AbortSignal, judge = false): Promise<T> {
  const response = await send(path, method, body, signal);
  if (!response.ok) return responseError(response, signal, judge);
  const value = await readJson(response, signal);
  if (response.status !== 200 || !guard(value)) throw new ApiError("invalid_response", "The server response does not match the TraceGuard contract.", response.status);
  return value;
}
function tracePath(traceId: string): string { return `/traces/${encodeURIComponent(traceId)}`; }
export function getHealth(signal?: AbortSignal): Promise<HealthResponse> { return request("/health", "GET", undefined, isHealthResponse, signal); }
export async function listTraces(query: TraceQuery, signal?: AbortSignal): Promise<TracePage> {
  const params = new URLSearchParams({ q: query.q, limit: String(query.limit), offset: String(query.offset) });
  if (query.label !== null) params.set("label", query.label);
  if (query.source !== null) params.set("source", query.source);
  const page = await request(`/traces?${params}`, "GET", undefined, isTracePage, signal);
  if (page.offset !== query.offset || page.limit !== query.limit) throw new ApiError("invalid_response", "The server returned an unexpected page.");
  return page;
}
export async function getTrace(traceId: string, signal?: AbortSignal): Promise<TraceDetail> {
  const detail = await request(tracePath(traceId), "GET", undefined, isTraceDetail, signal);
  if (detail.trace.trace_id !== traceId) throw new ApiError("invalid_response", "The server returned a different trace.");
  return detail;
}
export function ingestTraces(input: IngestRequest, signal?: AbortSignal): Promise<IngestResult> { return request("/ingest", "POST", input, isIngestResult, signal); }
export async function saveReview(traceId: string, review: ReviewInput, signal?: AbortSignal): Promise<Review> {
  const saved = await request(`${tracePath(traceId)}/review`, "PUT", review, isReview, signal);
  if (saved.trace_id !== traceId) throw new ApiError("invalid_response", "The server returned a review for a different trace.");
  return saved;
}
export async function judgeTrace(traceId: string, input: JudgeRequest, signal?: AbortSignal): Promise<JudgeRun> {
  try {
    const run = await request(`${tracePath(traceId)}/judge`, "POST", input, isJudgeRun, signal, true);
    if (run.trace_id !== traceId || run.status !== "ok") throw new ApiError("invalid_response", "The server returned an unexpected judge result.");
    return run;
  } catch (error: unknown) {
    if (error instanceof ApiError && error.run !== null && error.run.trace_id !== traceId) {
      throw new ApiError("invalid_response", "The server returned a judge result for a different trace.", error.status);
    }
    throw error;
  }
}
export async function getCalibration(cohort: CalibrationCohort, signal?: AbortSignal): Promise<CalibrationReport> {
  const params = new URLSearchParams({ rubric_hash: cohort.rubric_hash, provider: cohort.provider, model: cohort.model });
  if (cohort.resolved_model !== null) params.set("resolved_model", cohort.resolved_model);
  const report = await request(`/calibration?${params}`, "GET", undefined, isCalibrationReport, signal);
  if (report.cohort === null || report.cohort.rubric_hash !== cohort.rubric_hash
    || report.cohort.provider !== cohort.provider || report.cohort.model !== cohort.model
    || report.cohort.resolved_model !== cohort.resolved_model) {
    throw new ApiError("invalid_response", "The server returned a different calibration cohort.");
  }
  return report;
}
export interface Download {
  blob: Blob;
  filename: "test_traceguard_regressions.py" | "traceguard-golden.jsonl";
  written: number;
  skipped: number;
}
function countHeader(response: Response, name: string): number {
  const value = response.headers.get(name);
  if (value === null || !/^(?:0|[1-9]\d*)$/.test(value) || !Number.isSafeInteger(Number(value))) {
    throw new ApiError("invalid_response", "The download is missing valid export counts.", response.status);
  }
  return Number(value);
}
async function exportFile(kind: "tests" | "dataset", selection: ExportRequest, signal?: AbortSignal): Promise<Download> {
  const response = await send(`/export/${kind}`, "POST", selection, signal);
  if (!response.ok) return responseError(response, signal, false);
  const filename = kind === "tests" ? "test_traceguard_regressions.py" : "traceguard-golden.jsonl";
  const media = kind === "tests" ? "text/x-python" : "application/x-ndjson";
  if (response.status !== 200 || response.headers.get("Content-Type")?.split(";")[0]?.trim() !== media
    || response.headers.get("Content-Disposition") !== `attachment; filename="${filename}"`) {
    throw new ApiError("invalid_response", "The server returned an unexpected download.", response.status);
  }
  const written = countHeader(response, "X-TraceGuard-Written");
  const skipped = countHeader(response, "X-TraceGuard-Skipped");
  if (written === 0) throw new ApiError("invalid_response", "The server returned an empty export.", response.status);
  try {
    const blob = await response.blob();
    aborted(signal);
    if (blob.size === 0) throw new ApiError("invalid_response", "The server returned an empty download.", response.status);
    return { blob, filename, written, skipped };
  } catch (error: unknown) {
    if (error instanceof ApiError) throw error;
    throw transportError(error, signal);
  }
}
export function exportTests(selection: ExportRequest, signal?: AbortSignal): Promise<Download> { return exportFile("tests", selection, signal); }
export function exportDataset(selection: ExportRequest, signal?: AbortSignal): Promise<Download> { return exportFile("dataset", selection, signal); }
export async function evaluateGuard(input: GuardEvaluationRequest, signal?: AbortSignal): Promise<GuardDecisionResponse> {
  const response = await send("/v1/guard/evaluate", "POST", input, signal);
  if (response.status !== 200 && response.status !== 403 && response.status !== 409) {
    return responseError(response, signal, false);
  }
  const value = await readJson(response, signal);
  if (response.status !== 200 && isErrorResponse(value)) {
    throw new ApiError(knownCode(value.error.code), value.error.message, response.status, value.error.code);
  }
  if (!isGuardDecisionResponse(value) || value.http_status !== response.status) {
    throw new ApiError("invalid_response", "The server response does not match the TraceGuard contract.", response.status);
  }
  return value;
}
export function getGuardState(signal?: AbortSignal): Promise<GuardState> {
  return request("/v1/guard/state", "GET", undefined, isGuardState, signal);
}
export function setKillSwitch(update: GuardKillSwitchUpdate, signal?: AbortSignal): Promise<GuardState> {
  return request("/v1/guard/kill-switch", "POST", update, isGuardState, signal);
}
export function setGuardPolicy(ruleId: GuardRuleId, update: GuardPolicyUpdate, signal?: AbortSignal): Promise<GuardState> {
  return request(`/v1/guard/policies/${encodeURIComponent(ruleId)}`, "POST", update, isGuardState, signal);
}
export function listGuardAudit(
  options?: { limit?: number; before_seq?: number | null },
  signal?: AbortSignal,
): Promise<GuardAuditPage> {
  const params = new URLSearchParams();
  if (options?.limit !== undefined) params.set("limit", String(options.limit));
  if (options?.before_seq !== undefined && options.before_seq !== null) params.set("before_seq", String(options.before_seq));
  const suffix = params.size > 0 ? `?${params}` : "";
  return request(`/v1/guard/audit${suffix}`, "GET", undefined, isGuardAuditPage, signal);
}
export function verifyGuardAudit(signal?: AbortSignal): Promise<GuardAuditVerification> {
  return request("/v1/guard/audit/verify", "GET", undefined, isGuardAuditVerification, signal);
}
export function getGuardScenarios(signal?: AbortSignal): Promise<GuardScenarioList> {
  return request("/v1/guard/scenarios", "GET", undefined, isGuardScenarioList, signal);
}
export function saveDownload(download: Download): void {
  const url = URL.createObjectURL(download.blob);
  const anchor = document.createElement("a");
  try {
    anchor.href = url;
    anchor.download = download.filename;
    anchor.hidden = true;
    document.body.append(anchor);
    anchor.click();
  } finally {
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 0);
  }
}
