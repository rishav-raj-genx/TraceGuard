import { useEffect, useRef, useState } from "react";
import type { KeyboardEvent, ReactElement } from "react";
import {
  ApiError,
  evaluateGuard,
  getGuardScenarios,
  getGuardState,
  listGuardAudit,
  setGuardPolicy,
  setKillSwitch,
  verifyGuardAudit,
} from "../api";
import GuardAuditLedger from "./GuardAuditLedger";
import GuardControls from "./GuardControls";
import GuardSimulator from "./GuardSimulator";
import "./guard.css";
import type {
  GuardAuditEntry,
  GuardAuditPage,
  GuardAuditVerification,
  GuardDecisionResponse,
  GuardEvaluationRequest,
  GuardKillSwitchUpdate,
  GuardRuleId,
  GuardScenarioList,
  GuardState,
} from "../types";

export interface GuardWorkspaceProps {
  visible: boolean;
  narrow: boolean;
  publicDemo: boolean | null;
  healthError: string | null;
  onRetryHealth: () => void;
  onInspectTrace?: ((traceId: string) => void) | undefined;
}

type GuardPane = "controls" | "simulator" | "ledger";
interface GuardPaneTab { id: GuardPane; label: string }
const guardTabs: GuardPaneTab[] = [
  { id: "controls", label: "Controls" },
  { id: "simulator", label: "Simulator" },
  { id: "ledger", label: "Audit ledger" },
];

interface GuardFrameData {
  loading: boolean;
  error: string | null;
  state: GuardState | null;
  scenarios: GuardScenarioList | null;
  audit: GuardAuditPage | null;
}

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === "rate_limit_exceeded" && error.retry_after !== null) {
      return `${error.message} Retry after ${error.retry_after}s.`;
    }
    return error.message;
  }
  return "Guard service could not be reached. Retry when it is available.";
}

function mergeAuditItems(
  newer: readonly GuardAuditEntry[],
  older: readonly GuardAuditEntry[],
): GuardAuditEntry[] {
  const seen = new Set<number>();
  const merged: GuardAuditEntry[] = [];
  for (const item of [...newer, ...older]) {
    if (!seen.has(item.seq)) {
      seen.add(item.seq);
      merged.push(item);
    }
  }
  return merged.sort((a, b) => b.seq - a.seq);
}

export default function GuardWorkspace({
  visible,
  narrow,
  publicDemo,
  healthError,
  onRetryHealth,
  onInspectTrace,
}: GuardWorkspaceProps): ReactElement {
  const [activePane, setActivePane] = useState<GuardPane>("controls");
  const tabButtons = useRef<Record<GuardPane, HTMLButtonElement | null>>({
    controls: null, simulator: null, ledger: null,
  });
  const [revision, setRevision] = useState<number>(0);
  const [frame, setFrame] = useState<GuardFrameData>({
    loading: true, error: null, state: null, scenarios: null, audit: null,
  });
  const [pendingKeys, setPendingKeys] = useState<Set<string>>(() => new Set());
  const pendingRef = useRef<Set<string>>(new Set());
  const [mutationError, setMutationError] = useState<string | null>(null);
  const [evalBusy, setEvalBusy] = useState<boolean>(false);
  const [evalError, setEvalError] = useState<string | null>(null);
  const [decision, setDecision] = useState<GuardDecisionResponse | null>(null);
  const [loadingMore, setLoadingMore] = useState<boolean>(false);
  const [loadMoreError, setLoadMoreError] = useState<string | null>(null);
  const [verifying, setVerifying] = useState<boolean>(false);
  const [verification, setVerification] = useState<GuardAuditVerification | null>(null);
  const [verifyStale, setVerifyStale] = useState<boolean>(false);
  const [verifyError, setVerifyError] = useState<string | null>(null);

  const evalController = useRef<AbortController | null>(null);
  const refreshController = useRef<AbortController | null>(null);
  const loadMoreController = useRef<AbortController | null>(null);
  const verifyController = useRef<AbortController | null>(null);
  const mutationControllers = useRef<Set<AbortController>>(new Set());
  const latestTotalCalls = useRef<number>(0);
  const hasLoadedOnce = useRef<boolean>(false);

  useEffect(() => {
    const controller = new AbortController();
    setFrame((current) => ({ ...current, loading: true, error: null }));
    async function load(): Promise<void> {
      try {
        const [state, scenarios, audit] = await Promise.all([
          getGuardState(controller.signal),
          getGuardScenarios(controller.signal),
          listGuardAudit({ limit: 50 }, controller.signal),
        ]);
        if (!controller.signal.aborted) {
          hasLoadedOnce.current = true;
          latestTotalCalls.current = state.metrics.total_calls;
          setFrame({ loading: false, error: null, state, scenarios, audit });
        }
      } catch (error: unknown) {
        if (!controller.signal.aborted) {
          setFrame((current) => ({
            loading: false,
            error: errorMessage(error),
            state: current.state,
            scenarios: current.scenarios,
            audit: current.audit,
          }));
        }
      }
    }
    void load();
    return () => controller.abort();
  }, [revision]);

  useEffect(() => {
    return () => {
      evalController.current?.abort();
      refreshController.current?.abort();
      loadMoreController.current?.abort();
      verifyController.current?.abort();
      for (const controller of mutationControllers.current) controller.abort();
    };
  }, []);

  async function refreshStateAndAudit(): Promise<void> {
    if (refreshController.current !== null) return;
    const controller = new AbortController();
    refreshController.current = controller;
    try {
      const [state, audit] = await Promise.all([
        getGuardState(controller.signal),
        listGuardAudit({ limit: 50 }, controller.signal),
      ]);
      if (!controller.signal.aborted) {
        if (state.metrics.total_calls !== latestTotalCalls.current) {
          latestTotalCalls.current = state.metrics.total_calls;
          setVerifyStale(true);
        }
        setFrame((current) => {
          if (current.audit === null) {
            return { ...current, state, audit };
          }
          const currentOldest = current.audit.items.at(-1)?.seq ?? null;
          const refreshedOldest = audit.items.at(-1)?.seq ?? null;
          const keptOlderPage = currentOldest !== null && refreshedOldest !== null && currentOldest < refreshedOldest;
          return {
            ...current,
            state,
            audit: {
              items: mergeAuditItems(audit.items, current.audit.items),
              next_before_seq: keptOlderPage ? current.audit.next_before_seq : audit.next_before_seq,
            },
          };
        });
      }
    } catch {
      // Preserve existing state if background refresh fails; explicit actions surface errors.
    } finally {
      if (refreshController.current === controller) {
        refreshController.current = null;
      }
    }
  }

  useEffect(() => {
    if (!visible) {
      refreshController.current?.abort();
      refreshController.current = null;
      return;
    }
    if (hasLoadedOnce.current && document.visibilityState === "visible") {
      void refreshStateAndAudit();
    }
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void refreshStateAndAudit();
      }
    }, 5000);
    function onVisibilityChange(): void {
      if (document.visibilityState === "visible") {
        void refreshStateAndAudit();
      }
    }
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibilityChange);
      refreshController.current?.abort();
      refreshController.current = null;
    };
  }, [visible]);

  function retryAll(): void {
    if (healthError !== null) onRetryHealth();
    setRevision((value) => value + 1);
  }

  function markPending(key: string, active: boolean): void {
    const next = new Set(pendingRef.current);
    if (active) next.add(key);
    else next.delete(key);
    pendingRef.current = next;
    setPendingKeys(next);
  }

  async function handleKillSwitch(update: GuardKillSwitchUpdate): Promise<void> {
    const key = update.scope === "global" ? "global" : `group:${update.target ?? ""}`;
    if (pendingRef.current.has(key)) return;
    markPending(key, true);
    setMutationError(null);
    const controller = new AbortController();
    mutationControllers.current.add(controller);
    try {
      const nextState = await setKillSwitch(update, controller.signal);
      if (!controller.signal.aborted) {
        setFrame((current) => ({ ...current, state: nextState }));
      }
    } catch (error: unknown) {
      if (!controller.signal.aborted) {
        setMutationError(errorMessage(error));
      }
    } finally {
      mutationControllers.current.delete(controller);
      markPending(key, false);
    }
  }

  async function handlePolicy(ruleId: GuardRuleId, enabled: boolean): Promise<void> {
    const key = `policy:${ruleId}`;
    if (pendingRef.current.has(key)) return;
    markPending(key, true);
    setMutationError(null);
    const controller = new AbortController();
    mutationControllers.current.add(controller);
    try {
      const nextState = await setGuardPolicy(ruleId, { enabled }, controller.signal);
      if (!controller.signal.aborted) {
        setFrame((current) => ({ ...current, state: nextState }));
      }
    } catch (error: unknown) {
      if (!controller.signal.aborted) {
        setMutationError(errorMessage(error));
      }
    } finally {
      mutationControllers.current.delete(controller);
      markPending(key, false);
    }
  }

  function handleSelectScenario(): void {
    if (evalController.current !== null) {
      evalController.current.abort();
      evalController.current = null;
      setEvalBusy(false);
    }
    setEvalError(null);
  }

  async function handleExecute(request: GuardEvaluationRequest): Promise<void> {
    if (evalController.current !== null) return;
    const controller = new AbortController();
    evalController.current = controller;
    setEvalBusy(true);
    setEvalError(null);
    try {
      const result = await evaluateGuard(request, controller.signal);
      if (!controller.signal.aborted) {
        setDecision(result);
        setVerifyStale(true);
        refreshController.current?.abort();
        refreshController.current = null;
        void refreshStateAndAudit();
      }
    } catch (error: unknown) {
      if (!controller.signal.aborted) {
        setEvalError(errorMessage(error));
      }
    } finally {
      if (evalController.current === controller) {
        evalController.current = null;
        setEvalBusy(false);
      }
    }
  }

  async function handleLoadMore(): Promise<void> {
    const cursor = frame.audit?.next_before_seq ?? null;
    if (cursor === null || loadMoreController.current !== null) return;
    const controller = new AbortController();
    loadMoreController.current = controller;
    setLoadingMore(true);
    setLoadMoreError(null);
    try {
      const page = await listGuardAudit({ limit: 50, before_seq: cursor }, controller.signal);
      if (!controller.signal.aborted) {
        setFrame((current) => ({
          ...current,
          audit: {
            items: mergeAuditItems(current.audit?.items ?? [], page.items),
            next_before_seq: page.next_before_seq,
          },
        }));
      }
    } catch (error: unknown) {
      if (!controller.signal.aborted) {
        setLoadMoreError(errorMessage(error));
      }
    } finally {
      if (loadMoreController.current === controller) {
        loadMoreController.current = null;
        setLoadingMore(false);
      }
    }
  }

  async function handleVerify(): Promise<void> {
    if (verifyController.current !== null) return;
    const controller = new AbortController();
    verifyController.current = controller;
    setVerifying(true);
    setVerifyError(null);
    try {
      const result = await verifyGuardAudit(controller.signal);
      if (!controller.signal.aborted) {
        setVerification(result);
        setVerifyStale(false);
      }
    } catch (error: unknown) {
      if (!controller.signal.aborted) {
        setVerifyError(errorMessage(error));
      }
    } finally {
      if (verifyController.current === controller) {
        verifyController.current = null;
        setVerifying(false);
      }
    }
  }

  function paneTabKey(event: KeyboardEvent<HTMLButtonElement>, index: number): void {
    if (event.altKey || event.ctrlKey || event.metaKey || event.nativeEvent.isComposing) return;
    const next = event.key === "ArrowRight" ? (index + 1) % guardTabs.length
      : event.key === "ArrowLeft" ? (index + guardTabs.length - 1) % guardTabs.length
        : event.key === "Home" ? 0 : event.key === "End" ? guardTabs.length - 1 : null;
    const tab = next === null ? undefined : guardTabs[next];
    if (tab === undefined) return;
    event.preventDefault();
    setActivePane(tab.id);
    tabButtons.current[tab.id]?.focus();
  }

  return (
    <>
      <div className="workspace-heading">
        <p className="eyebrow">Kill-switch &amp; MCP gate</p>
        <h1 id="guard-workspace-title">Inspect policy gates and kill-switch state.</h1>
        <p className="workspace-description">
          {publicDemo === true
            ? "Shared synthetic sandbox state with deterministic policy evaluation."
            : "Local deterministic MCP policy gate and tamper-evident audit ledger."}
        </p>
      </div>

      {narrow && (
        <div role="tablist" aria-label="Guard panes" className="pane-tabs">
          {guardTabs.map((tab, index) => (
            <button
              key={tab.id}
              type="button"
              role="tab"
              id={`guard-tab-${tab.id}`}
              aria-controls={`guard-panel-${tab.id}`}
              aria-selected={activePane === tab.id}
              tabIndex={activePane === tab.id ? 0 : -1}
              ref={(node) => { tabButtons.current[tab.id] = node; }}
              onClick={() => setActivePane(tab.id)}
              onKeyDown={(event) => paneTabKey(event, index)}
            >
              {tab.label}
            </button>
          ))}
        </div>
      )}

      <div className="reviewer-layout">
        <div
          className="pane-slot"
          id="guard-panel-controls"
          role={narrow ? "tabpanel" : undefined}
          aria-labelledby={narrow ? "guard-tab-controls" : "guard-controls-title"}
          hidden={narrow && activePane !== "controls"}
        >
          <GuardControls
            state={frame.state}
            loading={frame.loading}
            loadError={frame.error}
            pendingKeys={pendingKeys}
            mutationError={mutationError}
            onToggleKillSwitch={(update) => { void handleKillSwitch(update); }}
            onTogglePolicy={(ruleId, enabled) => { void handlePolicy(ruleId, enabled); }}
            onRetry={retryAll}
          />
        </div>

        <div
          className="pane-slot"
          id="guard-panel-simulator"
          role={narrow ? "tabpanel" : undefined}
          aria-labelledby={narrow ? "guard-tab-simulator" : "guard-simulator-title"}
          hidden={narrow && activePane !== "simulator"}
        >
          <GuardSimulator
            scenarios={frame.scenarios?.items ?? []}
            loading={frame.loading}
            loadError={frame.error}
            busy={evalBusy}
            error={evalError}
            decision={decision}
            metrics={frame.state?.metrics ?? null}
            onSelectScenario={handleSelectScenario}
            onExecute={(request) => { void handleExecute(request); }}
            onInspectTrace={onInspectTrace}
          />
        </div>

        <div
          className="pane-slot"
          id="guard-panel-ledger"
          role={narrow ? "tabpanel" : undefined}
          aria-labelledby={narrow ? "guard-tab-ledger" : "guard-ledger-title"}
          hidden={narrow && activePane !== "ledger"}
        >
          <GuardAuditLedger
            items={frame.audit?.items ?? []}
            nextBeforeSeq={frame.audit?.next_before_seq ?? null}
            loading={frame.loading}
            loadingMore={loadingMore}
            error={frame.error}
            loadMoreError={loadMoreError}
            verifying={verifying}
            verification={verification}
            verifyStale={verifyStale}
            verifyError={verifyError}
            onLoadMore={() => { void handleLoadMore(); }}
            onVerify={() => { void handleVerify(); }}
            onInspectTrace={(traceId) => onInspectTrace?.(traceId)}
          />
        </div>
      </div>
    </>
  );
}
