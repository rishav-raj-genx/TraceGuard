import { Plus, Save, Trash2 } from "lucide-react";
import { useState } from "react";
import type { ReactElement, RefObject } from "react";
import type { CalibrationCohort, CalibrationReport, JudgeRun, Review, ReviewInput, ReviewLabel, TraceDetail } from "../types";

export type ReviewDraft = Required<ReviewInput>;
export type ExportKind = "tests" | "dataset";
export interface ReviewAssessment { errors: string[]; violations: string[]; eligibility: string[] }
export function reviewDraft(review: Review | null): ReviewDraft {
  return { label: review?.label ?? "GOOD", notes: review?.notes ?? "", corrected_output: review?.corrected_output ?? null,
    must_contain: review?.must_contain ?? [], must_not_contain: review?.must_not_contain ?? [], max_latency_ms: review?.max_latency_ms ?? null };
}
function normalized(rules: string[]): string[] { return [...new Set(rules.map((rule) => rule.trim()))]; }
function violations(output: string, draft: ReviewDraft): string[] {
  return [...normalized(draft.must_contain).flatMap((rule) => output.includes(rule) ? [] : [`Missing required literal: ${rule}`]),
    ...normalized(draft.must_not_contain).flatMap((rule) => output.includes(rule) ? [`Contains forbidden literal: ${rule}`] : [])];
}
export function assessReview(detail: TraceDetail, draft: ReviewDraft, hasLabel: boolean): ReviewAssessment {
  const errors: string[] = [];
  if (!hasLabel) errors.push("Choose GOOD or BAD before saving.");
  for (const [name, rules] of [["Required", draft.must_contain], ["Forbidden", draft.must_not_contain]] satisfies [string, string[]][]) {
    if (rules.length > 50 || rules.some((rule) => !rule.trim() || [...rule.trim()].length > 500)) errors.push(`${name} literals must be nonempty, at most 500 characters each, and at most 50 per list.`);
  }
  const required = normalized(draft.must_contain);
  const forbidden = normalized(draft.must_not_contain);
  if (required.some((rule) => forbidden.includes(rule))) errors.push("A literal cannot be both required and forbidden.");
  if ([...draft.notes].length > 20_000 || [...(draft.corrected_output ?? "")].length > 20_000) errors.push("Notes and corrected output must be at most 20,000 characters.");
  if (draft.max_latency_ms !== null && (!Number.isFinite(draft.max_latency_ms) || draft.max_latency_ms <= 0)) errors.push("Maximum latency must be a finite positive number or empty.");
  const eligibility = [...errors];
  if (draft.label !== "BAD") eligibility.push("Only BAD reviews can be exported.");
  if (!draft.corrected_output?.trim()) eligibility.push("Add a nonempty corrected output.");
  if (!required.length && !forbidden.length) eligibility.push("Add at least one content literal; latency alone is insufficient.");
  if (typeof detail.trace.output !== "string") eligibility.push("The original output must be text.");
  const correctedViolations = draft.corrected_output === null ? [] : violations(draft.corrected_output, draft);
  if (correctedViolations.length) eligibility.push("The corrected output must pass every content rule.");
  if (typeof detail.trace.output === "string" && !violations(detail.trace.output, draft).length) eligibility.push("At least one content rule must fail on the original output.");
  const ruleViolations = [...correctedViolations];
  if (draft.max_latency_ms !== null && detail.trace.latency_ms > draft.max_latency_ms) ruleViolations.push("Original trace exceeds the latency bound.");
  return { errors, violations: ruleViolations, eligibility };
}
export function cohortKey(cohort: CalibrationCohort): string { return JSON.stringify([cohort.rubric_hash, cohort.provider, cohort.model, cohort.resolved_model]); }
function newestRuns(runs: readonly JudgeRun[]): JudgeRun[] {
  function sortable(value: string): string { return `${value.slice(0, 19)}.${value.slice(19, -1).replace(/^\./, "").padEnd(6, "0")}Z`; }
  return [...runs].sort((a, b) => sortable(b.created_at).localeCompare(sortable(a.created_at)) || b.id.localeCompare(a.id));
}
export function storedCohorts(detail: TraceDetail): CalibrationCohort[] {
  const unique = new Map<string, CalibrationCohort>();
  for (const run of newestRuns(detail.judge_runs)) {
    if (run.provider === "none" || run.model === "none") continue;
    const cohort: CalibrationCohort = { rubric_hash: run.rubric_hash, provider: run.provider, model: run.model, resolved_model: run.resolved_model };
    unique.set(cohortKey(cohort), cohort);
  }
  return [...unique.values()];
}
export interface CalibrationState { loading: boolean; error: string | null; report: CalibrationReport | null }
export interface ReviewBusy { saving: boolean; judging: boolean; exporting: boolean }
export interface ReviewErrors { save: string | null; judge: string | null; export: string | null }
export interface ReviewPaneProps {
  detail: TraceDetail | null;
  loading: boolean;
  loadError: string | null;
  draft: ReviewDraft;
  hasLabel: boolean;
  dirty: boolean;
  busy: ReviewBusy;
  errors: ReviewErrors;
  feedback: string | null;
  exportFeedback: string | null;
  remoteEnabled: boolean | null;
  healthError: string | null;
  judgeRun: JudgeRun | null;
  cohort: CalibrationCohort | null;
  calibration: CalibrationState;
  editorRef: RefObject<HTMLTextAreaElement | null>;
  onChange: (draft: ReviewDraft) => void;
  onLabel: (label: ReviewLabel) => void;
  onSave: () => void;
  onJudge: (rubric: string) => void;
  onExport: (kind: ExportKind) => void;
  onCohort: (cohort: CalibrationCohort) => void;
  onRetryCalibration: () => void;
  onRetryHealth: () => void;
}
interface RuleEditorProps { kind: "required" | "forbidden"; values: string[]; onChange: (values: string[]) => void }
function RuleEditor({ kind, values, onChange }: RuleEditorProps): ReactElement {
  return <fieldset className="rule-editor"><legend>{kind === "required" ? "Must contain" : "Must not contain"}</legend>
    {values.map((value, index) => <div className="rule-chip" key={index}>
      <label className="sr-only" htmlFor={`${kind}-literal-${index}`}>{kind === "required" ? "Required" : "Forbidden"} literal {index + 1}</label>
      <input id={`${kind}-literal-${index}`} value={value} maxLength={500}
        onChange={(event) => onChange(values.map((item, position) => position === index ? event.currentTarget.value : item))} />
      <button type="button" aria-label={`Remove ${kind} literal ${index + 1}`} onClick={() => onChange(values.filter((_, position) => position !== index))}><Trash2 size={14} aria-hidden="true" /></button>
    </div>)}
    <button type="button" className="review-button" disabled={values.length >= 50} onClick={() => onChange([...values, ""])}><Plus size={13} aria-hidden="true" />Add {kind} literal</button>
  </fieldset>;
}
function metric(value: number | null): string { return value === null ? "N/A" : value.toLocaleString("en-US", { maximumFractionDigits: 3 }); }

export default function ReviewPane(props: ReviewPaneProps): ReactElement {
  const { detail, draft, busy, errors } = props;
  const [rubric, setRubric] = useState<string>(() => detail?.judge_runs.at(-1)?.rubric_text ?? "");
  const assessment = detail === null ? null : assessReview(detail, draft, props.hasLabel);
  const cohorts = detail === null ? [] : storedCohorts(detail);
  const run = newestRuns(detail?.judge_runs ?? [])[0] ?? props.judgeRun;
  const report = props.calibration.report;
  return <section className="reviewer-pane" aria-labelledby="review-title">
    <header className="pane-header"><span className="pane-number" aria-hidden="true">03</span><h2 id="review-title">Review</h2></header>
    <div className="pane-body pane-scroll review-content" role="region" aria-label="Review content" tabIndex={0}>
      {detail === null ? <p role="status">{props.loading ? "Loading review…" : props.loadError !== null ? "Review unavailable. Retry trace details." : "Select a trace to review."}</p> : <>
        <p className="review-trace-name">{detail.trace.name || "Untitled trace"}</p>
        <p className="muted">{detail.review === null ? "No saved review" : `Saved label: ${detail.review.label}`} · {props.dirty ? "Unsaved changes" : "Up to date"}</p>
        <div className="review-labels" role="group" aria-label="Human label">
          {(["GOOD", "BAD"] satisfies ReviewLabel[]).map((label) => <button type="button" key={label}
            aria-pressed={props.hasLabel && draft.label === label} onClick={() => props.onLabel(label)}>{label}</button>)}
        </div>
        <label className="review-field" htmlFor="review-notes">Notes</label>
        <textarea id="review-notes" value={draft.notes} maxLength={20_000} rows={3} onChange={(event) => props.onChange({ ...draft, notes: event.currentTarget.value })} />
        <label className="review-field" htmlFor="corrected-output">Corrected output</label>
        <textarea id="corrected-output" ref={props.editorRef} value={draft.corrected_output ?? ""} maxLength={20_000} rows={5}
          onChange={(event) => props.onChange({ ...draft, corrected_output: event.currentTarget.value || null })} />
        <p className="muted">Content rules are case-sensitive literal substrings.</p>
        <RuleEditor kind="required" values={draft.must_contain} onChange={(values) => props.onChange({ ...draft, must_contain: values })} />
        <RuleEditor kind="forbidden" values={draft.must_not_contain} onChange={(values) => props.onChange({ ...draft, must_not_contain: values })} />
        <label className="review-field" htmlFor="review-latency">Maximum latency (ms, optional)</label>
        <input id="review-latency" type="number" min="0" step="any" value={draft.max_latency_ms ?? ""}
          onChange={(event) => {
            const field = event.currentTarget;
            props.onChange({ ...draft, max_latency_ms: field.validity.badInput || (field.value !== "" && !Number.isFinite(field.valueAsNumber)) ? 0 : field.value === "" ? null : field.valueAsNumber });
          }} />
        {assessment !== null && <>
          {assessment.errors.length > 0 && <ul className="review-validation" aria-label="Review validation">{assessment.errors.map((error) => <li key={error}>{error}</li>)}</ul>}
          <div className="review-rule-status" aria-label="Rule preview"><strong>Rule preview</strong>
            {assessment.violations.length ? <ul>{assessment.violations.map((violation) => <li key={violation}>{violation}</li>)}</ul> : <p>No corrected-output content violations.</p>}
            <p>Export: {assessment.eligibility.length === 0 ? "eligible after server validation" : "not eligible"}</p>
            {assessment.eligibility.length > 0 && <ul>{assessment.eligibility.map((reason) => <li key={reason}>{reason}</li>)}</ul>}
          </div>
        </>}
        <button type="button" className="review-button review-primary" disabled={busy.saving || !props.dirty || assessment === null || assessment.errors.length > 0} onClick={props.onSave}>
          <Save size={14} aria-hidden="true" />{busy.saving ? "Saving review…" : "Save review"}</button>
        {errors.save !== null && <p role="alert">{errors.save}</p>}
        {props.feedback !== null && <p role="status" className="review-feedback">{props.feedback}</p>}
        <section className="review-section" aria-labelledby="judge-title"><h3 id="judge-title">Judge</h3>
          <p className="muted">{props.remoteEnabled === true ? "Remote judging is enabled. This action may send scrubbed trace evidence and the rubric to a configured remote provider."
            : props.remoteEnabled === false ? "Remote judging is disabled. An explicitly configured local model may be used." : props.healthError === null ? "Loading judge configuration…" : "Judge configuration is unavailable."}</p>
          {props.healthError !== null && <><p role="alert">{props.healthError}</p><button type="button" className="review-button" onClick={props.onRetryHealth}>Retry judge configuration</button></>}
          <label className="review-field" htmlFor="judge-rubric">Judge rubric</label>
          <textarea id="judge-rubric" rows={3} value={rubric} maxLength={8000} onChange={(event) => setRubric(event.currentTarget.value)} />
          <button type="button" className="review-button" disabled={busy.judging || props.remoteEnabled === null || !rubric.trim()} onClick={() => props.onJudge(rubric)}>{busy.judging ? "Judging…" : "Run judge"}</button>
          {errors.judge !== null && <p role="alert">{errors.judge}</p>}
          {run === null ? <p className="muted">No stored judge runs.</p> : <div className="judge-result" role="status">
            <p>Judge {run.status === "ok" ? run.verdict : run.status}: {run.reason ?? run.error_code}</p>
            <p className="muted">{run.provider} · {run.model} · resolved: {run.resolved_model ?? "unreported"}</p>
          </div>}
        </section>
        <section className="review-section" aria-labelledby="calibration-title"><h3 id="calibration-title">Stored agreement</h3>
          {cohorts.length === 0 ? <p className="muted">No stored provider/model cohort is available.</p> : <>
            <label className="review-field" htmlFor="calibration-cohort">Calibration cohort</label>
            <select id="calibration-cohort" value={props.cohort === null ? "" : cohortKey(props.cohort)} onChange={(event) => {
              const chosen = cohorts.find((cohort) => cohortKey(cohort) === event.currentTarget.value);
              if (chosen !== undefined) props.onCohort(chosen);
            }}>{cohorts.map((cohort) => <option key={cohortKey(cohort)} value={cohortKey(cohort)}>{cohort.rubric_hash.slice(0, 8)} · {cohort.provider} · {cohort.model} · {cohort.resolved_model ?? "unreported"}</option>)}</select>
            {props.cohort !== null && <dl className="cohort-details"><dt>Rubric hash</dt><dd>{props.cohort.rubric_hash}</dd><dt>Provider</dt><dd>{props.cohort.provider}</dd><dt>Requested model</dt><dd>{props.cohort.model}</dd><dt>Resolved model</dt><dd>{props.cohort.resolved_model ?? "unreported"}</dd></dl>}
            {props.calibration.loading ? <p role="status">Loading stored agreement…</p> : props.calibration.error !== null ? <><p role="alert">{props.calibration.error}</p><button type="button" className="review-button" onClick={props.onRetryCalibration}>Retry calibration</button></> : report !== null && <div className="calibration-report" role="status">
              <p>N={report.n} · excluded={report.excluded_count}</p>
              <p>TP={report.tp} · FN={report.fn} · TN={report.tn} · FP={report.fp}</p>
              <dl>{(["recall", "specificity", "precision", "accuracy", "f1", "kappa"] satisfies (keyof Pick<CalibrationReport, "recall" | "specificity" | "precision" | "accuracy" | "f1" | "kappa">)[]).map((name) => <div key={name}><dt>{name}</dt><dd>{metric(report[name])}</dd></div>)}</dl>
              <ul aria-label="Calibration warnings">{report.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>
            </div>}
          </>}
        </section>
        <section className="review-section" aria-labelledby="export-title"><h3 id="export-title">Export selected trace</h3>
          {props.dirty && <p className="muted">Save changes before exporting.</p>}
          <div className="review-actions">{(["tests", "dataset"] satisfies ExportKind[]).map((kind) => <button type="button" key={kind} className="review-button"
            disabled={busy.exporting || busy.saving || props.dirty || detail.review === null || assessment === null || assessment.eligibility.length > 0}
            onClick={() => props.onExport(kind)}>{kind === "tests" ? "Download regression tests" : "Download golden dataset"}</button>)}</div>
          {busy.exporting && <p role="status">Preparing download…</p>}
          {errors.export !== null && <p role="alert">{errors.export}</p>}
          {props.exportFeedback !== null && <p role="status">{props.exportFeedback}</p>}
        </section>
      </>}
    </div>
  </section>;
}
