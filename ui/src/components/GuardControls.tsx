import { RefreshCw, ShieldAlert, ShieldCheck } from "lucide-react";
import { useState } from "react";
import type { ReactElement } from "react";
import type {
  GuardAgentGroup,
  GuardKillSwitchUpdate,
  GuardRuleId,
  GuardState,
} from "../types";

export interface GuardControlsProps {
  state: GuardState | null;
  loading: boolean;
  loadError: string | null;
  pendingKeys: ReadonlySet<string>;
  mutationError: string | null;
  onToggleKillSwitch: (update: GuardKillSwitchUpdate) => void;
  onTogglePolicy: (ruleId: GuardRuleId, enabled: boolean) => void;
  onRetry: () => void;
}

const groupLabels: Record<GuardAgentGroup, string> = {
  "finance-agents": "Finance agents",
  "ot-scada-agents": "OT / SCADA agents",
  "support-agents": "Support agents",
};

const policyLabels: Record<GuardRuleId, string> = {
  block_pii_bulk_export: "Block PII bulk export",
  enforce_plc_safety_bounds: "Enforce PLC safety bounds",
  block_sql_and_prompt_injection: "Block SQL & prompt injection",
  block_unauthorized_destructive_ops: "Block unauthorized destructive ops",
};

const buttonClass = "inline-flex items-center gap-1.5 rounded-md border border-[#cbd9cb] px-2.5 py-1 text-xs font-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#315c48] disabled:opacity-40";
const inputClass = "w-full min-w-0 rounded-md border border-[#cbd9cb] bg-white px-2 py-1 text-xs focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#315c48]";

export default function GuardControls({
  state,
  loading,
  loadError,
  pendingKeys,
  mutationError,
  onToggleKillSwitch,
  onTogglePolicy,
  onRetry,
}: GuardControlsProps): ReactElement {
  const [globalReason, setGlobalReason] = useState<string>("");
  const [groupReasons, setGroupReasons] = useState<Partial<Record<GuardAgentGroup, string>>>({});
  const [validationError, setValidationError] = useState<string | null>(null);

  function submitGlobal(nextEnabled: boolean): void {
    const trimmed = globalReason.trim() || (nextEnabled ? "Global operator halt" : "Global halt cleared");
    if ([...trimmed].length > 500) {
      setValidationError("Kill-switch reason must be at most 500 characters.");
      return;
    }
    setValidationError(null);
    onToggleKillSwitch({
      scope: "global",
      target: null,
      enabled: nextEnabled,
      reason: trimmed,
    });
  }

  function submitGroup(group: GuardAgentGroup, nextEnabled: boolean): void {
    const draft = groupReasons[group] ?? "";
    const trimmed = draft.trim() || (nextEnabled ? `Halt ${group}` : `Clear ${group} halt`);
    if ([...trimmed].length > 500) {
      setValidationError("Kill-switch reason must be at most 500 characters.");
      return;
    }
    setValidationError(null);
    onToggleKillSwitch({
      scope: "group",
      target: group,
      enabled: nextEnabled,
      reason: trimmed,
    });
  }

  return (
    <section className="reviewer-pane" aria-labelledby="guard-controls-title" aria-busy={loading}>
      <header className="pane-header">
        <span className="pane-number" aria-hidden="true">01</span>
        <h2 id="guard-controls-title">Kill-Switch Controls</h2>
      </header>
      <div className="pane-body pane-scroll grid gap-4 self-start text-sm [overflow-wrap:anywhere]">
        <p className="text-xs text-[#586a61]">
          Enabling a kill switch (<strong>HALT</strong>) immediately blocks matching tool calls with HTTP 409.
        </p>

        {loading && state === null ? (
          <p role="status">Loading guard controls…</p>
        ) : loadError !== null && state === null ? (
          <div role="alert" className="rounded-md border border-red-200 p-3">
            <p>{loadError}</p>
            <button type="button" className={`${buttonClass} mt-3`} onClick={onRetry}>
              <RefreshCw size={13} aria-hidden="true" />
              Retry guard state
            </button>
          </div>
        ) : state !== null && (
          <>
            {(validationError !== null || mutationError !== null) && (
              <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-2.5 text-xs text-red-900">
                {validationError ?? mutationError}
              </p>
            )}

            <div className={`guard-control-card ${state.global_enabled ? "guard-control-halted" : ""}`}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  {state.global_enabled
                    ? <ShieldAlert size={15} className="text-red-700" aria-hidden="true" />
                    : <ShieldCheck size={15} className="text-[#315c48]" aria-hidden="true" />}
                  <span className="font-semibold">GLOBAL KILL SWITCH</span>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={state.global_enabled}
                  aria-label="Global kill switch"
                  disabled={pendingKeys.has("global")}
                  className={`guard-switch-btn ${state.global_enabled ? "guard-switch-halted" : "guard-switch-active"}`}
                  onClick={() => submitGlobal(!state.global_enabled)}
                >
                  {pendingKeys.has("global")
                    ? "Updating…"
                    : state.global_enabled ? "HALTED" : "Active"}
                </button>
              </div>
              <p className="mt-1.5 text-xs text-[#586a61]">
                Persisted: {state.global_enabled ? "HALTED" : "Active"}
                {state.reason ? ` · ${state.reason}` : ""} · {state.updated_at}
              </p>
              <label className="mt-2 grid gap-1 text-xs">
                Global switch reason
                <input
                  type="text"
                  maxLength={500}
                  value={globalReason}
                  placeholder={state.reason || "Operator reason"}
                  className={inputClass}
                  onChange={(event) => setGlobalReason(event.currentTarget.value)}
                />
              </label>
            </div>

            <fieldset className="grid gap-2.5">
              <legend className="mb-1 text-xs font-semibold uppercase tracking-wider text-[#53735c]">
                Agent group kill switches
              </legend>
              {state.groups.map((group) => {
                const key = `group:${group.agent_group}`;
                const pending = pendingKeys.has(key);
                return (
                  <div
                    key={group.agent_group}
                    className={`guard-control-card ${group.enabled ? "guard-control-halted" : ""}`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-medium">{groupLabels[group.agent_group]}</span>
                      <button
                        type="button"
                        role="switch"
                        aria-checked={group.enabled}
                        aria-label={`Kill switch for ${group.agent_group}`}
                        disabled={pending}
                        className={`guard-switch-btn ${group.enabled ? "guard-switch-halted" : "guard-switch-active"}`}
                        onClick={() => submitGroup(group.agent_group, !group.enabled)}
                      >
                        {pending ? "Updating…" : group.enabled ? "HALTED" : "Active"}
                      </button>
                    </div>
                    <p className="mt-1 text-xs text-[#586a61]">
                      {group.reason || "No reason recorded"} · {group.updated_at}
                    </p>
                    <label className="mt-1.5 grid gap-1 text-xs">
                      <span className="sr-only">Reason for {group.agent_group}</span>
                      <input
                        type="text"
                        maxLength={500}
                        value={groupReasons[group.agent_group] ?? ""}
                        placeholder={group.reason || `Reason for ${group.agent_group}`}
                        className={inputClass}
                        onChange={(event) => {
                          const value = event.currentTarget.value;
                          setGroupReasons((prev) => ({ ...prev, [group.agent_group]: value }));
                        }}
                      />
                    </label>
                  </div>
                );
              })}
            </fieldset>

            <fieldset className="grid gap-2">
              <legend className="mb-1 text-xs font-semibold uppercase tracking-wider text-[#53735c]">
                Deterministic MCP policies
              </legend>
              {state.policies.map((policy) => {
                const key = `policy:${policy.rule_id}`;
                const pending = pendingKeys.has(key);
                return (
                  <div key={policy.rule_id} className="guard-control-card">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-medium">{policyLabels[policy.rule_id]}</span>
                      <button
                        type="button"
                        role="switch"
                        aria-checked={policy.enabled}
                        aria-label={`Policy ${policy.rule_id}`}
                        disabled={pending}
                        className={`guard-switch-btn ${policy.enabled ? "guard-switch-active" : "guard-switch-disabled"}`}
                        onClick={() => onTogglePolicy(policy.rule_id, !policy.enabled)}
                      >
                        {pending ? "Updating…" : policy.enabled ? "Enabled" : "Disabled"}
                      </button>
                    </div>
                    <p className="mt-1 text-xs text-[#586a61]">{policy.description}</p>
                    <p className="mt-0.5 text-[11px] text-[#6b7d73]">Updated: {policy.updated_at}</p>
                  </div>
                );
              })}
            </fieldset>
          </>
        )}
      </div>
    </section>
  );
}
