import { Shield } from "lucide-react";
import { Suspense, lazy, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import type { KeyboardEvent, ReactElement } from "react";
import { ApiError, exportDataset, exportTests, getCalibration, getHealth, getTrace, judgeTrace, listTraces, saveDownload, saveReview } from "./api";
import TraceList from "./components/TraceList";
import SpanWaterfall from "./components/SpanWaterfall";
import ReviewPane, { assessReview, cohortKey, reviewDraft, storedCohorts } from "./components/ReviewPane";
import type { CalibrationState, ExportKind, ReviewDraft } from "./components/ReviewPane";
import type { CalibrationCohort, InitialSnapshot, JudgeRun, ReviewLabel, TraceDetail, TracePage, TraceQuery } from "./types";

const GuardWorkspace = lazy(() => import("./components/GuardWorkspace"));

type Workspace = "reviewer" | "guard";
interface WorkspaceTab { id: Workspace; label: string }
const workspaceTabs: WorkspaceTab[] = [
  { id: "reviewer", label: "Trace Reviewer" },
  { id: "guard", label: "Kill-Switch & MCP Gate" },
];

interface ListState { key: string; page: TracePage | null; loading: boolean; error: string | null }
interface DetailState { id: string | null; detail: TraceDetail | null; loading: boolean; error: string | null }
type DetailResult = { kind: "loaded"; detail: TraceDetail } | { kind: "failed"; error: unknown };
interface PrefetchedDetail { id: string; controller: AbortController; result: Promise<DetailResult> }
type Pane = "traces" | "waterfall" | "review";
interface PaneTab { id: Pane; label: string }
interface SpanSelection { traceId: string; spanId: string }
interface ReviewSession {
  traceId: string; draft: ReviewDraft; baseline: ReviewDraft; hasLabel: boolean; baselineHasLabel: boolean;
  error: string | null; feedback: string | null;
}
type Navigation =
  | { kind: "select"; id: string | null; reveal?: boolean }
  | { kind: "query"; query: TraceQuery; edge?: "first" | "last" }
  | { kind: "refresh" }
  | { kind: "inspect"; id: string };
interface OperationState { traceId: string | null; busy: boolean; error: string | null; feedback: string | null; run: JudgeRun | null }
function dirtySession(session: ReviewSession | null): boolean {
  return session !== null && (session.hasLabel !== session.baselineHasLabel || JSON.stringify(session.draft) !== JSON.stringify(session.baseline));
}
function mergeSaved<T>(current: T, submitted: T, saved: T): T { return JSON.stringify(current) === JSON.stringify(submitted) ? saved : current; }
const paneTabs: PaneTab[] = [{ id: "traces", label: "Traces" }, { id: "waterfall", label: "Waterfall" }, { id: "review", label: "Review" }];
function subscribeToNarrow(onChange: () => void): () => void {
  const media = window.matchMedia("(max-width: 959px)");
  media.addEventListener("change", onChange);
  return () => media.removeEventListener("change", onChange);
}
function isNarrow(): boolean { return window.matchMedia("(max-width: 959px)").matches; }
function errorMessage(error: unknown): string {
  return error instanceof ApiError ? error.message : "The request could not be completed. Try again.";
}

interface AppProps { initialSnapshot: InitialSnapshot | null }
function initialReview(detail: TraceDetail | null): ReviewSession | null {
  if (detail === null) return null;
  const draft = reviewDraft(detail.review);
  return { traceId: detail.trace.trace_id, draft, baseline: draft, hasLabel: detail.review !== null,
    baselineHasLabel: detail.review !== null, error: null, feedback: null };
}
export default function App({ initialSnapshot }: AppProps): ReactElement {
  const [workspace, setWorkspace] = useState<Workspace>("reviewer");
  const [guardMounted, setGuardMounted] = useState<boolean>(false);
  const workspaceRef = useRef<Workspace>(workspace);
  workspaceRef.current = workspace;
  const workspaceButtons = useRef<Record<Workspace, HTMLButtonElement | null>>({ reviewer: null, guard: null });
  const [query, setQuery] = useState<TraceQuery>({ label: null, source: null, q: "", limit: 50, offset: 0 });
  const [selectedTraceId, setSelectedTraceId] = useState<string | null>(initialSnapshot?.detail?.trace.trace_id ?? null);
  const [listRevision, setListRevision] = useState<number>(0);
  const [detailRevision, setDetailRevision] = useState<number>(0);
  const key = JSON.stringify(query);
  const [list, setList] = useState<ListState>({ key, page: initialSnapshot?.page ?? null, loading: initialSnapshot === null, error: null });
  const [detail, setDetail] = useState<DetailState>({ id: selectedTraceId, detail: initialSnapshot?.detail ?? null, loading: false, error: null });
  const initialListKey = useRef<string | null>(initialSnapshot === null ? null : key);
  const initialDetailId = useRef<string | null>(initialSnapshot?.detail?.trace.trace_id ?? null);
  const initialHealth = useRef<boolean>(initialSnapshot !== null);
  const prefetchedDetail = useRef<PrefetchedDetail | null>(null);
  const [spanSelection, setSpanSelection] = useState<SpanSelection | null>(null);
  const [activePane, setActivePane] = useState<Pane>("traces");
  const narrow = useSyncExternalStore(subscribeToNarrow, isNarrow);
  const tabButtons = useRef<Record<Pane, HTMLButtonElement | null>>({ traces: null, waterfall: null, review: null });
  const waterfallPanel = useRef<HTMLDivElement | null>(null);
  const focusWaterfall = useRef<boolean>(false);
  const [session, setSession] = useState<ReviewSession | null>(() => initialReview(initialSnapshot?.detail ?? null));
  const sessionRef = useRef<ReviewSession | null>(session);
  const selectedRef = useRef<string | null>(selectedTraceId);
  selectedRef.current = selectedTraceId;
  const [saving, setSaving] = useState<boolean>(false);
  const saveLock = useRef<boolean>(false);
  const [pendingNavigation, setPendingNavigation] = useState<Navigation | null>(null);
  const pendingRef = useRef<Navigation | null>(null);
  const navigationDialog = useRef<HTMLDialogElement | null>(null);
  const cancelNavigation = useRef<HTMLButtonElement | null>(null);
  const nextEdge = useRef<"first" | "last">("first");
  const jumpTargetRef = useRef<string | null>(null);
  const pendingSpanNameRef = useRef<string | null>(null);
  const editor = useRef<HTMLTextAreaElement | null>(null);
  const focusEditor = useRef<boolean>(false);
  const composing = useRef<boolean>(false);
  const [health, setHealth] = useState<{ remote: boolean | null; publicDemo: boolean | null; error: string | null }>({
    remote: initialSnapshot?.health.remote_judge_enabled ?? null,
    publicDemo: initialSnapshot?.health.public_demo ?? null,
    error: null,
  });
  const [healthRevision, setHealthRevision] = useState<number>(0);
  const [judging, setJudging] = useState<OperationState>({ traceId: null, busy: false, error: null, feedback: null, run: null });
  const judgeLock = useRef<boolean>(false);
  const [exporting, setExporting] = useState<OperationState>({ traceId: null, busy: false, error: null, feedback: null, run: null });
  const exportController = useRef<AbortController | null>(null);
  const mutations = useRef<Set<AbortController>>(new Set());
  const [cohortSelection, setCohortSelection] = useState<{ traceId: string; key: string } | null>(null);
  const [calibration, setCalibration] = useState<CalibrationState & { key: string }>({ key: "", loading: false, error: null, report: null });
  const [calibrationRevision, setCalibrationRevision] = useState<number>(0);

  function updateSession(update: (current: ReviewSession | null) => ReviewSession | null): void {
    const next = update(sessionRef.current);
    sessionRef.current = next;
    setSession(next);
  }
  function syncReview(loaded: TraceDetail): void {
    updateSession((current) => {
      if (current?.traceId === loaded.trace.trace_id && (dirtySession(current) || saveLock.current)) return current;
      const draft = reviewDraft(loaded.review);
      return { traceId: loaded.trace.trace_id, draft, baseline: draft, hasLabel: loaded.review !== null,
        baselineHasLabel: loaded.review !== null, error: null, feedback: current?.traceId === loaded.trace.trace_id ? current.feedback : null };
    });
  }
  useEffect(() => {
    if (focusEditor.current && (!narrow || activePane === "review") && editor.current !== null) {
      editor.current.focus();
      focusEditor.current = false;
    }
  });
  useEffect(() => {
    const dialog = navigationDialog.current;
    if (pendingNavigation !== null && dialog !== null && !dialog.open) { dialog.showModal(); cancelNavigation.current?.focus(); }
    if (pendingNavigation === null && dialog?.open) dialog.close();
  }, [pendingNavigation]);
  useEffect(() => {
    function beforeUnload(event: BeforeUnloadEvent): void {
      if (dirtySession(sessionRef.current) || saveLock.current) { event.preventDefault(); event.returnValue = ""; }
    }
    function compositionStart(): void { composing.current = true; }
    function compositionEnd(): void { composing.current = false; }
    window.addEventListener("beforeunload", beforeUnload);
    window.addEventListener("compositionstart", compositionStart);
    window.addEventListener("compositionend", compositionEnd);
    return () => {
      window.removeEventListener("beforeunload", beforeUnload);
      window.removeEventListener("compositionstart", compositionStart);
      window.removeEventListener("compositionend", compositionEnd);
      for (const controller of mutations.current) controller.abort();
    };
  }, []);
  useEffect(() => {
    if (initialHealth.current && healthRevision === 0) return;
    initialHealth.current = false;
    const controller = new AbortController();
    setHealth({ remote: null, publicDemo: null, error: null });
    async function load(): Promise<void> {
      try { const result = await getHealth(controller.signal); if (!controller.signal.aborted) setHealth({ remote: result.remote_judge_enabled, publicDemo: result.public_demo, error: null }); }
      catch (error: unknown) { if (!controller.signal.aborted) setHealth({ remote: null, publicDemo: null, error: errorMessage(error) }); }
    }
    void load();
    return () => controller.abort();
  }, [healthRevision]);

  useEffect(() => {
    if (narrow && activePane === "waterfall" && focusWaterfall.current) {
      waterfallPanel.current?.focus();
      focusWaterfall.current = false;
    }
  }, [narrow, activePane]);

  useEffect(() => {
    if (initialListKey.current === key && listRevision === 0) return;
    initialListKey.current = null;
    const controller = new AbortController();
    setList({ key, page: null, loading: true, error: null });
    async function load(): Promise<void> {
      try {
        const page = await listTraces(query, controller.signal);
        if (controller.signal.aborted) return;
        if (page.items.length === 0 && query.offset > 0) {
          setQuery((current) => ({ ...current, offset: page.total === 0 ? 0 : Math.floor((page.total - 1) / current.limit) * current.limit }));
          return;
        }
        setList({ key, page, loading: false, error: null });
        if (!page.items.some((item) => item.trace_id === selectedRef.current)) {
          if (jumpTargetRef.current !== null && jumpTargetRef.current === selectedRef.current) {
            nextEdge.current = "first";
            return;
          }
          const candidate = nextEdge.current === "last" ? page.items.at(-1) : page.items[0];
          if (selectedRef.current === null && candidate !== undefined) {
            const detailController = new AbortController();
            const result = getTrace(candidate.trace_id, detailController.signal).then<DetailResult, DetailResult>(
              (loaded) => ({ kind: "loaded", detail: loaded }),
              (error: unknown) => ({ kind: "failed", error }),
            );
            prefetchedDetail.current = { id: candidate.trace_id, controller: detailController, result };
          }
          requestNavigation({ kind: "select", id: candidate?.trace_id ?? null });
        }
        nextEdge.current = "first";
      } catch (error: unknown) {
        if (!controller.signal.aborted) setList({ key, page: null, loading: false, error: errorMessage(error) });
      }
    }
    void load();
    return () => {
      controller.abort();
      prefetchedDetail.current?.controller.abort();
      prefetchedDetail.current = null;
    };
  }, [query, key, listRevision]);

  useEffect(() => {
    if (initialDetailId.current !== null && initialDetailId.current === selectedTraceId && detailRevision === 0) return;
    initialDetailId.current = null;
    const prepared = prefetchedDetail.current?.id === selectedTraceId ? prefetchedDetail.current : null;
    if (prepared !== null) prefetchedDetail.current = null;
    const controller = prepared?.controller ?? new AbortController();
    setDetail({ id: selectedTraceId, detail: null, loading: selectedTraceId !== null, error: null });
    async function load(id: string): Promise<void> {
      try {
        const early = prepared === null ? null : await prepared.result;
        if (early?.kind === "failed") throw early.error;
        const result = early?.detail ?? await getTrace(id, controller.signal);
        if (!controller.signal.aborted) {
          setDetail({ id, detail: result, loading: false, error: null });
          syncReview(result);
          if (jumpTargetRef.current === id) jumpTargetRef.current = null;
          if (pendingSpanNameRef.current !== null) {
            const targetSpan = result.spans.find((span) => span.name === pendingSpanNameRef.current);
            if (targetSpan !== undefined) {
              setSpanSelection({ traceId: id, spanId: targetSpan.span_id });
            }
            pendingSpanNameRef.current = null;
          }
        }
      } catch (error: unknown) {
        if (!controller.signal.aborted) setDetail({ id, detail: null, loading: false, error: errorMessage(error) });
      }
    }
    if (selectedTraceId !== null) void load(selectedTraceId);
    return () => controller.abort();
  }, [selectedTraceId, detailRevision]);

  useEffect(() => {
    exportController.current?.abort();
    return () => exportController.current?.abort();
  }, [selectedTraceId]);

  const currentList = list.key === key ? list : { key, page: null, loading: true, error: null };
  const currentDetail = detail.id === selectedTraceId ? detail : { id: selectedTraceId, detail: null, loading: true, error: null };
  const currentSession = session?.traceId === selectedTraceId ? session : null;
  const dirty = dirtySession(currentSession);
  const cohorts = currentDetail.detail === null ? [] : storedCohorts(currentDetail.detail);
  const cohort = cohorts.find((item) => cohortSelection?.traceId === selectedTraceId && cohortKey(item) === cohortSelection.key) ?? cohorts[0] ?? null;
  const calibrationKey = JSON.stringify([selectedTraceId, cohort, currentDetail.detail?.review?.updated_at,
    currentDetail.detail?.judge_runs.map((run) => run.id), calibrationRevision]);
  useEffect(() => {
    if (cohort === null) return;
    const controller = new AbortController();
    setCalibration({ key: calibrationKey, loading: true, error: null, report: null });
    async function load(selected: CalibrationCohort): Promise<void> {
      try { const report = await getCalibration(selected, controller.signal); if (!controller.signal.aborted) setCalibration({ key: calibrationKey, loading: false, error: null, report }); }
      catch (error: unknown) { if (!controller.signal.aborted) setCalibration({ key: calibrationKey, loading: false, error: errorMessage(error), report: null }); }
    }
    void load(cohort);
    return () => controller.abort();
  }, [calibrationKey]);

  function refreshNow(): void {
    setHealthRevision((revision) => revision + 1);
    setListRevision((revision) => revision + 1);
    setDetailRevision((revision) => revision + 1);
    setCalibrationRevision((revision) => revision + 1);
    setJudging((current) => current.traceId === selectedRef.current ? { ...current, error: null, run: null } : current);
    setExporting((current) => current.traceId === selectedRef.current ? { ...current, error: null, feedback: null } : current);
  }
  function commitNavigation(action: Navigation): void {
    if (action.kind === "query") {
      jumpTargetRef.current = null;
      nextEdge.current = action.edge ?? "first";
      setQuery(action.query);
    } else if (action.kind === "refresh") {
      refreshNow();
    } else if (action.kind === "inspect") {
      jumpTargetRef.current = action.id;
      pendingSpanNameRef.current = "policy_gate";
      selectedRef.current = action.id;
      setSelectedTraceId(action.id);
      setQuery((current) => ({ label: null, source: null, q: "", limit: current.limit, offset: 0 }));
      setListRevision((revision) => revision + 1);
      setDetailRevision((revision) => revision + 1);
      selectWorkspace("reviewer");
      if (narrow) {
        focusWaterfall.current = true;
        setActivePane("waterfall");
      }
    } else {
      jumpTargetRef.current = null;
      selectedRef.current = action.id;
      setSelectedTraceId(action.id);
    }
    if (narrow && action.kind === "select" && action.id !== null && action.reveal) {
      focusWaterfall.current = true;
      setActivePane("waterfall");
    }
  }
  function setPending(action: Navigation | null): void { pendingRef.current = action; setPendingNavigation(action); }
  function requestNavigation(action: Navigation): void {
    if (pendingRef.current !== null) return;
    if (action.kind === "select" && action.id === selectedRef.current) {
      if (narrow && action.id !== null && action.reveal) { focusWaterfall.current = true; setActivePane("waterfall"); }
      return;
    }
    if (saveLock.current || (sessionRef.current?.traceId === selectedRef.current && dirtySession(sessionRef.current))) setPending(action);
    else commitNavigation(action);
  }
  function changeDraft(draft: ReviewDraft): void {
    updateSession((current) => current?.traceId === selectedRef.current ? { ...current, draft, error: null, feedback: null } : current);
  }
  function labelReview(label: ReviewLabel): void {
    updateSession((current) => current?.traceId === selectedRef.current ? { ...current, draft: { ...current.draft, label }, hasLabel: true, error: null, feedback: null } : current);
  }
  async function persistReview(): Promise<boolean> {
    const captured = sessionRef.current;
    const loaded = currentDetail.detail;
    if (saveLock.current || captured === null || loaded === null || captured.traceId !== selectedRef.current) return false;
    if (!dirtySession(captured)) return true;
    const errors = assessReview(loaded, captured.draft, captured.hasLabel).errors;
    if (errors.length) { updateSession((current) => current === null ? null : { ...current, error: errors.join(" ") }); return false; }
    saveLock.current = true;
    setSaving(true);
    updateSession((current) => current === null ? null : { ...current, error: null, feedback: null });
    const controller = new AbortController();
    mutations.current.add(controller);
    try {
      const saved = await saveReview(captured.traceId, captured.draft, controller.signal);
      const baseline = reviewDraft(saved);
      updateSession((current) => {
        if (current === null || current.traceId !== captured.traceId) return current;
        const draft: ReviewDraft = {
          label: mergeSaved(current.draft.label, captured.draft.label, baseline.label),
          notes: mergeSaved(current.draft.notes, captured.draft.notes, baseline.notes),
          corrected_output: mergeSaved(current.draft.corrected_output, captured.draft.corrected_output, baseline.corrected_output),
          must_contain: mergeSaved(current.draft.must_contain, captured.draft.must_contain, baseline.must_contain),
          must_not_contain: mergeSaved(current.draft.must_not_contain, captured.draft.must_not_contain, baseline.must_not_contain),
          max_latency_ms: mergeSaved(current.draft.max_latency_ms, captured.draft.max_latency_ms, baseline.max_latency_ms),
        };
        return { ...current, baseline, draft, hasLabel: true, baselineHasLabel: true, error: null,
          feedback: JSON.stringify(draft) === JSON.stringify(baseline) ? "Saved review. Server-normalized values loaded." : "Saved submitted review. New edits remain unsaved." };
      });
      setDetail((current) => current.id === captured.traceId && current.detail !== null ? { ...current, detail: { ...current.detail, review: saved } } : current);
      setList((current) => current.page === null ? current : { ...current, page: { ...current.page, items: current.page.items.map((item) => item.trace_id === saved.trace_id ? { ...item, review_label: saved.label } : item) } });
      return !dirtySession(sessionRef.current);
    } catch (error: unknown) {
      if (!controller.signal.aborted) updateSession((current) => current?.traceId === captured.traceId ? { ...current, error: errorMessage(error) } : current);
      return false;
    } finally { mutations.current.delete(controller); saveLock.current = false; setSaving(false); }
  }
  async function saveAndContinue(): Promise<void> {
    if (await persistReview()) { const action = pendingRef.current; setPending(null); if (action !== null) commitNavigation(action); }
  }
  function discardAndContinue(): void {
    if (saveLock.current) return;
    updateSession((current) => current === null ? null : { ...current, draft: current.baseline, hasLabel: current.baselineHasLabel, error: null, feedback: null });
    const action = pendingRef.current; setPending(null); if (action !== null) commitNavigation(action);
  }
  function appendRun(traceId: string, run: JudgeRun): void {
    setDetail((current) => current.id !== traceId || current.detail === null ? current : { ...current,
      detail: { ...current.detail, judge_runs: [...current.detail.judge_runs.filter((item) => item.id !== run.id), run] } });
  }
  async function runJudge(rubric: string): Promise<void> {
    const traceId = selectedRef.current;
    if (traceId === null || judgeLock.current || health.remote === null || !rubric.trim()) return;
    judgeLock.current = true;
    setJudging({ traceId, busy: true, error: null, feedback: null, run: null });
    const controller = new AbortController(); mutations.current.add(controller);
    try {
      const run = await judgeTrace(traceId, { rubric }, controller.signal);
      appendRun(traceId, run);
      setJudging({ traceId, busy: false, error: null, feedback: null, run });
    } catch (error: unknown) {
      const run = error instanceof ApiError ? error.run : null;
      if (run !== null) appendRun(traceId, run);
      if (!controller.signal.aborted) setJudging({ traceId, busy: false, error: errorMessage(error), feedback: null, run });
    } finally { mutations.current.delete(controller); judgeLock.current = false; }
  }
  async function download(kind: ExportKind): Promise<void> {
    const current = sessionRef.current;
    if (current === null || current.traceId !== selectedRef.current || dirtySession(current) || currentDetail.detail?.review === null || currentDetail.detail === null || assessReview(currentDetail.detail, current.draft, current.hasLabel).eligibility.length || exportController.current !== null) return;
    const traceId = current.traceId;
    const controller = new AbortController(); exportController.current = controller;
    setExporting({ traceId, busy: true, error: null, feedback: null, run: null });
    try {
      const result = await (kind === "tests" ? exportTests : exportDataset)({ trace_ids: [traceId] }, controller.signal);
      if (!controller.signal.aborted && selectedRef.current === traceId) {
        saveDownload(result);
        setExporting({ traceId, busy: false, error: null, feedback: `Downloaded ${result.written}; skipped ${result.skipped}.`, run: null });
      }
    } catch (error: unknown) { if (!controller.signal.aborted) setExporting({ traceId, busy: false, error: errorMessage(error), feedback: null, run: null }); }
    finally {
      if (exportController.current === controller) exportController.current = null;
      if (controller.signal.aborted) setExporting((current) => current.traceId === traceId ? { ...current, busy: false } : current);
    }
  }
  function moveTrace(direction: 1 | -1): boolean {
    const page = currentList.page;
    if (page === null || currentList.loading) return false;
    const index = page.items.findIndex((item) => item.trace_id === selectedRef.current);
    const item = page.items[index + direction];
    if (item !== undefined) { requestNavigation({ kind: "select", id: item.trace_id }); return true; }
    const offset = query.offset + direction * query.limit;
    if (offset < 0 || offset >= page.total) return false;
    requestNavigation({ kind: "query", query: { ...query, offset }, edge: direction === 1 ? "first" : "last" });
    return true;
  }
  useLayoutEffect(() => {
    function keydown(event: globalThis.KeyboardEvent): void {
      if (workspaceRef.current !== "reviewer" || composing.current || event.isComposing || event.keyCode === 229 || pendingRef.current !== null) return;
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter" && !event.altKey) {
        if (sessionRef.current?.traceId === selectedRef.current) { event.preventDefault(); if (!event.repeat) void persistReview(); }
        return;
      }
      const target = event.target instanceof Element ? event.target : document.activeElement;
      if (event.ctrlKey || event.metaKey || event.altKey || target?.closest('input,textarea,select,[contenteditable]:not([contenteditable="false"])')) return;
      const key = event.key.toLowerCase();
      let handled = false;
      if (key === "j" || key === "k") handled = moveTrace(key === "j" ? 1 : -1);
      else if ((key === "g" || key === "b") && currentSession !== null) { labelReview(key === "g" ? "GOOD" : "BAD"); handled = true; }
      else if (key === "e" && currentSession !== null) { focusEditor.current = true; setActivePane("review"); if (!narrow || activePane === "review") { editor.current?.focus(); focusEditor.current = false; } handled = true; }
      if (handled) event.preventDefault();
    }
    window.addEventListener("keydown", keydown);
    return () => window.removeEventListener("keydown", keydown);
  });
  const reviewerReady = !currentList.loading && currentList.error === null && currentList.page !== null
    && health.remote !== null && (currentList.page.items.length === 0 ? selectedTraceId === null
      : !currentDetail.loading && currentDetail.detail !== null && currentSession !== null);
  useLayoutEffect(() => {
    if (!reviewerReady || performance.getEntriesByName("traceguard:reviewer-ready").length > 0) return;
    const committed = performance.now();
    performance.mark("traceguard:reviewer-commit", { startTime: committed });
    if (performance.getEntriesByName("first-contentful-paint", "paint").length === 0) {
      const observer = new PerformanceObserver((entries) => {
        const paint = entries.getEntries().find((entry) => entry.name === "first-contentful-paint");
        if (paint !== undefined) {
          performance.mark("traceguard:reviewer-ready", { startTime: Math.max(committed, paint.startTime) });
          observer.disconnect();
        }
      });
      observer.observe({ type: "paint", buffered: true });
      return () => observer.disconnect();
    }
    let frame = 0;
    let timer = 0;
    function afterPaint(): void {
      frame = requestAnimationFrame(() => {
        timer = window.setTimeout(() => {
          const paint = performance.getEntriesByName("first-contentful-paint", "paint")[0];
          if (paint === undefined) afterPaint();
          else performance.mark("traceguard:reviewer-ready", { startTime: Math.max(performance.now(), paint.startTime) });
        }, 0);
      });
    }
    afterPaint();
    return () => { cancelAnimationFrame(frame); clearTimeout(timer); };
  }, [reviewerReady]);
  function tabKey(event: KeyboardEvent<HTMLButtonElement>, index: number): void {
    if (event.altKey || event.ctrlKey || event.metaKey || event.nativeEvent.isComposing) return;
    const next = event.key === "ArrowRight" ? (index + 1) % paneTabs.length
      : event.key === "ArrowLeft" ? (index + paneTabs.length - 1) % paneTabs.length
        : event.key === "Home" ? 0 : event.key === "End" ? paneTabs.length - 1 : null;
    const tab = next === null ? undefined : paneTabs[next];
    if (tab === undefined) return;
    event.preventDefault();
    setActivePane(tab.id);
    tabButtons.current[tab.id]?.focus();
  }
  function selectWorkspace(next: Workspace): void {
    workspaceRef.current = next;
    setWorkspace(next);
    if (next === "guard") setGuardMounted(true);
  }
  function workspaceTabKey(event: KeyboardEvent<HTMLButtonElement>, index: number): void {
    if (event.altKey || event.ctrlKey || event.metaKey || event.nativeEvent.isComposing) return;
    const next = event.key === "ArrowRight" ? (index + 1) % workspaceTabs.length
      : event.key === "ArrowLeft" ? (index + workspaceTabs.length - 1) % workspaceTabs.length
        : event.key === "Home" ? 0 : event.key === "End" ? workspaceTabs.length - 1 : null;
    const tab = next === null ? undefined : workspaceTabs[next];
    if (tab === undefined) return;
    event.preventDefault();
    selectWorkspace(tab.id);
    workspaceButtons.current[tab.id]?.focus();
  }
  return (
    <div className="app-shell flex min-h-dvh flex-col">
      <header className="app-header flex items-center justify-between gap-4">
        <div className="brand flex items-center gap-3">
          <span className="brand-mark" aria-hidden="true">
            <Shield size={23} strokeWidth={1.8} />
          </span>
          <div>
            <p className="brand-name">TraceGuard</p>
            <p className="brand-description">{health.publicDemo === true ? "Public demo sandbox" : "Local trace review"}</p>
          </div>
        </div>
        <div role="tablist" aria-label="Workspaces" className="workspace-tabs">
          {workspaceTabs.map((tab, index) => (
            <button
              key={tab.id}
              type="button"
              role="tab"
              id={`workspace-tab-${tab.id}`}
              aria-controls={`workspace-panel-${tab.id}`}
              aria-selected={workspace === tab.id}
              tabIndex={workspace === tab.id ? 0 : -1}
              className="workspace-tab"
              ref={(node) => { workspaceButtons.current[tab.id] = node; }}
              onClick={() => selectWorkspace(tab.id)}
              onKeyDown={(event) => workspaceTabKey(event, index)}
            >
              {tab.label}
            </button>
          ))}
        </div>
        <span className="scaffold-label">{health.publicDemo === true ? "Shared sandbox" : health.error !== null ? "Server unavailable" : "Local reviewer"}</span>
      </header>

      {health.publicDemo === true && (
        <aside className="sandbox-banner" role="status" aria-label="Public demo sandbox notice">
          Public Demo Sandbox: shared synthetic data only; state is ephemeral and resets on fresh instance restarts.
        </aside>
      )}

      <main
        id="workspace-panel-reviewer"
        role="tabpanel"
        aria-labelledby="workspace-tab-reviewer"
        hidden={workspace !== "reviewer"}
        className="workspace flex min-h-0 flex-1 flex-col"
        data-reviewer-ready={reviewerReady}
      >
        <div className="workspace-heading">
          <p className="eyebrow">Reviewer workspace</p>
          <h1 id="workspace-title">Every trace tells a story.</h1>
          <p className="workspace-description">
            Inspect the steps, review the outcome, and capture a better answer.
          </p>
        </div>

        {narrow && <div role="tablist" aria-label="Reviewer panes" className="pane-tabs">
          {paneTabs.map((tab, index) => <button key={tab.id} type="button" role="tab"
            id={`tab-${tab.id}`} aria-controls={`panel-${tab.id}`} aria-selected={activePane === tab.id}
            tabIndex={activePane === tab.id ? 0 : -1} ref={(node) => { tabButtons.current[tab.id] = node; }}
            onClick={() => setActivePane(tab.id)} onKeyDown={(event) => tabKey(event, index)}>{tab.label}</button>)}
        </div>}
        <div className="reviewer-layout">
          <div className="pane-slot" id="panel-traces" role={narrow ? "tabpanel" : undefined}
            aria-labelledby={narrow ? "tab-traces" : "traces-title"} hidden={narrow && activePane !== "traces"}>
          <TraceList items={currentList.page?.items ?? []} selectedTraceId={selectedTraceId}
            loading={currentList.loading} error={currentList.error} total={currentList.page?.total ?? 0}
            query={query} onSelect={(id) => requestNavigation({ kind: "select", id, reveal: true })}
            onQueryChange={(next) => requestNavigation({ kind: "query", query: next })} onRetry={() => requestNavigation({ kind: "refresh" })} />
          </div>

          <div className="pane-slot" id="panel-waterfall" ref={waterfallPanel} tabIndex={narrow ? 0 : undefined}
            role={narrow ? "tabpanel" : undefined} aria-labelledby={narrow ? "tab-waterfall" : "detail-title"}
            hidden={narrow && activePane !== "waterfall"}>
          <section className="reviewer-pane" aria-labelledby="detail-title" aria-busy={currentDetail.loading}>
            <header className="pane-header">
              <span className="pane-number" aria-hidden="true">02</span>
              <h2 id="detail-title">Span waterfall</h2>
            </header>
            <div className="pane-body pane-scroll" role="region" aria-label="Waterfall content" tabIndex={0}>
              <div className="min-w-0 self-start text-sm [overflow-wrap:anywhere]">
                {selectedTraceId === null ? <p role="status">Select a trace to inspect its details.</p>
                  : currentDetail.loading ? <p role="status">Loading trace details…</p>
                    : currentDetail.error !== null ? <div role="alert"><p>{currentDetail.error}</p>
                      <button type="button" className="mt-3 rounded border p-2 focus-visible:outline-2"
                        onClick={() => setDetailRevision((revision) => revision + 1)}>Retry details</button></div>
                      : currentDetail.detail !== null && (() => {
                        const matchedSummary = currentList.page?.items.find((item) => item.trace_id === currentDetail.detail?.trace.trace_id) ?? null;
                        const guardBadge = matchedSummary?.guard ?? null;
                        return <article aria-label="Selected trace" data-trace-id={currentDetail.detail.trace.trace_id}>
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="font-medium">{currentDetail.detail.trace.name || "Untitled trace"}</h3>
                          {guardBadge !== null && (
                            <span
                              className={`guard-status-badge ${
                                guardBadge.decision === "ALLOW"
                                  ? "guard-status-allow"
                                  : guardBadge.decision === "BLOCK_POLICY"
                                    ? "guard-status-block"
                                    : "guard-status-halt"
                              }`}
                            >
                              {guardBadge.decision === "ALLOW"
                                ? `ALLOW ${guardBadge.http_status}`
                                : guardBadge.decision === "BLOCK_POLICY"
                                  ? `BLOCKED ${guardBadge.http_status}`
                                  : `HALTED ${guardBadge.http_status}`}
                            </span>
                          )}
                        </div>
                        <p className="mt-2 text-xs text-[#586a61]">{currentDetail.detail.trace.source === "seed" ? "Seed demo" : currentDetail.detail.trace.source}
                          {" · "}{currentDetail.detail.spans.length} spans · {currentDetail.detail.trace.total_tokens} tokens</p>
                        <details className="trace-payloads"><summary>Trace input and output</summary>
                        <h4 className="mt-4 font-medium">Input</h4>
                        <pre className="mt-1 whitespace-pre-wrap font-sans text-xs [overflow-wrap:anywhere]">{JSON.stringify(currentDetail.detail.trace.user_input, null, 2)}</pre>
                        <h4 className="mt-4 font-medium">Output</h4>
                        <pre className="mt-1 whitespace-pre-wrap font-sans text-xs [overflow-wrap:anywhere]">{typeof currentDetail.detail.trace.output === "string" ? currentDetail.detail.trace.output : JSON.stringify(currentDetail.detail.trace.output, null, 2)}</pre>
                        </details>
                        <SpanWaterfall spans={currentDetail.detail.spans}
                          traceStartedAt={currentDetail.detail.trace.started_at}
                          traceEndedAt={currentDetail.detail.trace.ended_at}
                          traceLatencyMs={currentDetail.detail.trace.latency_ms}
                          selectedSpanId={spanSelection?.traceId === currentDetail.detail.trace.trace_id ? spanSelection.spanId : null}
                          onSelect={(spanId) => {
                            if (selectedTraceId !== null) setSpanSelection({ traceId: selectedTraceId, spanId });
                          }} />
                      </article>;
                      })()}
              </div>
            </div>
          </section>
          </div>

          <div className="pane-slot" id="panel-review" role={narrow ? "tabpanel" : undefined}
            aria-labelledby={narrow ? "tab-review" : "review-title"} hidden={narrow && activePane !== "review"}>
          <ReviewPane key={currentDetail.detail?.trace.trace_id ?? "empty"}
            detail={currentSession === null ? null : currentDetail.detail} loading={currentDetail.loading}
            loadError={currentDetail.error} draft={currentSession?.draft ?? reviewDraft(null)} hasLabel={currentSession?.hasLabel ?? false}
            dirty={dirty} busy={{ saving, judging: judging.busy, exporting: exporting.traceId === selectedTraceId && exporting.busy }}
            errors={{ save: currentSession?.error ?? null, judge: judging.traceId === selectedTraceId ? judging.error : null, export: exporting.traceId === selectedTraceId ? exporting.error : null }}
            feedback={currentSession?.feedback ?? null} exportFeedback={exporting.traceId === selectedTraceId ? exporting.feedback : null}
            remoteEnabled={health.remote} healthError={health.error} judgeRun={judging.traceId === selectedTraceId ? judging.run : null}
            cohort={cohort} calibration={calibration.key === calibrationKey ? calibration : { loading: cohort !== null, error: null, report: null }}
            editorRef={editor} onChange={changeDraft} onLabel={labelReview} onSave={() => { void persistReview(); }}
            onJudge={(rubric) => { void runJudge(rubric); }} onExport={(kind) => { void download(kind); }}
            onCohort={(chosen) => { if (selectedTraceId !== null) setCohortSelection({ traceId: selectedTraceId, key: cohortKey(chosen) }); }}
            onRetryCalibration={() => setCalibrationRevision((revision) => revision + 1)} onRetryHealth={() => setHealthRevision((revision) => revision + 1)} />
          </div>
        </div>
      </main>

      <section
        id="workspace-panel-guard"
        role="tabpanel"
        aria-labelledby="workspace-tab-guard"
        hidden={workspace !== "guard"}
        className="workspace flex min-h-0 flex-1 flex-col"
      >
        {guardMounted && (
          <Suspense fallback={<p role="status" className="text-sm">Loading Kill-Switch &amp; MCP Gate…</p>}>
            <GuardWorkspace
              visible={workspace === "guard"}
              narrow={narrow}
              publicDemo={health.publicDemo}
              healthError={health.error}
              onRetryHealth={() => setHealthRevision((revision) => revision + 1)}
              onInspectTrace={(traceId) => requestNavigation({ kind: "inspect", id: traceId })}
            />
          </Suspense>
        )}
      </section>

      <footer className="app-footer">
        {workspace === "reviewer"
          ? "Local trace review · J/K navigate · G/B label · E edit · Cmd/Ctrl+Enter save"
          : "Kill-Switch & MCP Gate · Deterministic policy simulator and audit ledger"}
      </footer>
      <dialog ref={navigationDialog} className="unsaved-dialog" aria-labelledby="unsaved-title" aria-describedby="unsaved-description"
        onCancel={(event) => { event.preventDefault(); setPending(null); }}>
        <h2 id="unsaved-title">{dirty ? "Unsaved review" : "Continue navigation"}</h2>
        <p id="unsaved-description">{saving ? "Wait for the submitted review to finish saving." : "Save your review, discard these edits, or cancel navigation."}</p>
        {currentSession?.error !== null && currentSession?.error !== undefined && <p role="alert">{currentSession.error}</p>}
        <div className="review-actions">
          <button type="button" className="review-button" disabled={saving || currentDetail.detail === null || currentSession === null || assessReview(currentDetail.detail, currentSession.draft, currentSession.hasLabel).errors.length > 0} onClick={() => { void saveAndContinue(); }}>Save and continue</button>
          <button type="button" className="review-button" disabled={saving} onClick={discardAndContinue}>Discard edits</button>
          <button type="button" className="review-button" ref={cancelNavigation} onClick={() => setPending(null)}>Cancel navigation</button>
        </div>
      </dialog>
    </div>
  );
}
