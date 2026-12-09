import { CheckCircle2, ExternalLink, ShieldAlert } from "lucide-react";
import type { ReactElement } from "react";
import type { GuardAuditEntry, GuardAuditVerification, GuardDecision } from "../types";

export interface GuardAuditLedgerProps {
  items: readonly GuardAuditEntry[];
  nextBeforeSeq: number | null;
  loading: boolean;
  loadingMore: boolean;
  error: string | null;
  loadMoreError: string | null;
  verifying: boolean;
  verification: GuardAuditVerification | null;
  verifyStale: boolean;
  verifyError: string | null;
  onLoadMore: () => void;
  onVerify: () => void;
  onInspectTrace: (traceId: string) => void;
}

function decisionLabel(decision: GuardDecision, httpStatus: 200 | 403 | 409): string {
  if (decision === "ALLOW") return `ALLOW ${httpStatus}`;
  if (decision === "BLOCK_POLICY") return `BLOCKED ${httpStatus}`;
  return `HALTED ${httpStatus}`;
}

function decisionClass(decision: GuardDecision): string {
  if (decision === "ALLOW") return "guard-status-allow";
  if (decision === "BLOCK_POLICY") return "guard-status-block";
  return "guard-status-halt";
}

export default function GuardAuditLedger({
  items,
  nextBeforeSeq,
  loading,
  loadingMore,
  error,
  loadMoreError,
  verifying,
  verification,
  verifyStale,
  verifyError,
  onLoadMore,
  onVerify,
  onInspectTrace,
}: GuardAuditLedgerProps): ReactElement {
  return (
    <section
      className="reviewer-pane"
      aria-labelledby="guard-ledger-title"
      aria-busy={loading || verifying || loadingMore}
    >
      <header className="pane-header justify-between">
        <div className="flex items-center gap-2.5">
          <span className="pane-number" aria-hidden="true">03</span>
          <h2 id="guard-ledger-title">Audit Ledger</h2>
        </div>
        <button
          type="button"
          className="review-button"
          disabled={verifying || loading}
          onClick={onVerify}
        >
          {verifying ? "Verifying…" : "Verify Hash Chain"}
        </button>
      </header>
      <div className="pane-body pane-scroll grid gap-3 self-start text-sm [overflow-wrap:anywhere]">
        {verifyError !== null && (
          <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-2.5 text-xs text-red-900">
            {verifyError}
          </p>
        )}

        {verification !== null && (
          <div
            role={verification.valid ? "status" : "alert"}
            className={`rounded-md border p-2.5 text-xs ${
              verification.valid
                ? "border-[#cbd9cb] bg-[#eaf0e5] text-[#214c38]"
                : "border-red-300 bg-red-50 text-red-900"
            }`}
          >
            <div className="flex items-center gap-1.5 font-semibold">
              {verification.valid
                ? <CheckCircle2 size={14} aria-hidden="true" />
                : <ShieldAlert size={14} aria-hidden="true" />}
              <span>
                {verification.valid ? "Hash chain valid" : "Hash chain verification failed"}
                {verifyStale ? " (stale — new evaluations committed)" : ""}
              </span>
            </div>
            <p className="mt-1">
              Total entries: <strong>{verification.total_entries}</strong>
              {verification.broken_at_seq !== null && (
                <> · Broken at seq <strong>#{verification.broken_at_seq}</strong></>
              )}
              {!verification.valid && verification.broken_at_seq === null && (
                <> · Orphan gate trace mismatch detected</>
              )}
            </p>
            <details className="mt-1">
              <summary className="cursor-pointer font-medium">
                Latest hash: <span className="font-mono">{verification.latest_hash.slice(0, 16)}…</span>
              </summary>
              <code className="mt-1 block break-all font-mono text-[11px]">
                {verification.latest_hash}
              </code>
            </details>
          </div>
        )}

        {loading && items.length === 0 ? (
          <p role="status">Loading audit ledger…</p>
        ) : error !== null && items.length === 0 ? (
          <p role="alert" className="rounded-md border border-red-200 p-3 text-xs">
            {error}
          </p>
        ) : items.length === 0 ? (
          <p role="status">No audit entries recorded yet.</p>
        ) : (
          <>
            <p role="status" className="text-xs text-[#586a61]">
              {items.length} committed audit {items.length === 1 ? "entry" : "entries"} loaded.
            </p>
            <ul aria-label="Audit ledger entries" className="grid gap-2">
              {items.map((entry) => (
                <li key={entry.seq} className="guard-audit-row">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono text-xs font-semibold">#{entry.seq}</span>
                    <span className={`guard-status-badge ${decisionClass(entry.decision)}`}>
                      {decisionLabel(entry.decision, entry.http_status)}
                    </span>
                    <span className="text-xs text-[#586a61]">{entry.latency_ms.toFixed(3)} ms</span>
                  </div>
                  <p className="mt-1 text-xs font-medium">
                    {entry.tool_name} · {entry.agent_group} · {entry.agent_id}
                  </p>
                  <p className="mt-0.5 text-xs text-[#586a61]">
                    {entry.rule_id} · {entry.timestamp}
                  </p>
                  <details className="mt-1 text-xs">
                    <summary className="cursor-pointer text-[#586a61]">
                      Hash: <span className="font-mono">{entry.entry_hash.slice(0, 14)}…</span>
                    </summary>
                    <dl className="mt-1 grid gap-0.5 font-mono text-[11px]">
                      <dt className="font-sans font-semibold">Entry hash</dt>
                      <dd className="break-all">{entry.entry_hash}</dd>
                      <dt className="font-sans font-semibold">Previous hash</dt>
                      <dd className="break-all">{entry.prev_hash}</dd>
                    </dl>
                  </details>
                  <div className="mt-2">
                    <button
                      type="button"
                      className="review-button"
                      onClick={() => onInspectTrace(entry.trace_id)}
                    >
                      <ExternalLink size={12} aria-hidden="true" />
                      Inspect trace
                    </button>
                  </div>
                </li>
              ))}
            </ul>
            {loadMoreError !== null && (
              <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-2.5 text-xs text-red-900">
                {loadMoreError}
              </p>
            )}
            {nextBeforeSeq !== null && (
              <button
                type="button"
                className="review-button justify-center"
                disabled={loadingMore}
                onClick={onLoadMore}
              >
                {loadingMore ? "Loading older entries…" : "Load older entries"}
              </button>
            )}
          </>
        )}
      </div>
    </section>
  );
}
