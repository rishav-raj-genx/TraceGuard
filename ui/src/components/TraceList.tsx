import { Inbox, RefreshCw } from "lucide-react";
import type { ReactElement } from "react";
import { isReviewLabel, isSource } from "../types";
import type { TraceQuery, TraceSummary } from "../types";

export interface TraceListProps {
  items: TraceSummary[];
  selectedTraceId: string | null;
  loading: boolean;
  error: string | null;
  total: number;
  query: TraceQuery;
  onSelect: (traceId: string) => void;
  onQueryChange: (query: TraceQuery) => void;
  onRetry: () => void;
}

const fieldClass = "w-full min-w-0 rounded-md border border-[#cbd9cb] bg-white px-2 py-1.5 text-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#315c48]";
const buttonClass = "rounded-md border border-[#cbd9cb] px-3 py-1.5 text-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#315c48] disabled:opacity-40";

export default function TraceList({
  items, selectedTraceId, loading, error, total, query, onSelect, onQueryChange, onRetry,
}: TraceListProps): ReactElement {
  return (
    <section className="reviewer-pane" aria-labelledby="traces-title" aria-busy={loading}>
      <header className="pane-header">
        <span className="pane-number" aria-hidden="true">01</span>
        <h2 id="traces-title">Traces</h2>
      </header>
      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto p-4">
        <div className="grid gap-3">
          <label className="grid gap-1 text-xs">
            Search trace names
            <input type="search" value={query.q} maxLength={20_000} className={fieldClass}
              onChange={(event) => onQueryChange({ ...query, q: event.currentTarget.value, offset: 0 })} />
          </label>
          <div className="grid min-w-0 grid-cols-2 gap-2">
            <div className="grid min-w-0 gap-1 text-xs">
              <label htmlFor="trace-review-filter">Review label</label>
              <select id="trace-review-filter" value={query.label ?? ""} className={fieldClass} onChange={(event) => {
                const value = event.currentTarget.value;
                if (value === "" || value === "UNREVIEWED" || isReviewLabel(value)) {
                  onQueryChange({ ...query, label: value === "" ? null : value, offset: 0 });
                }
              }}>
                <option value="">All labels</option><option value="GOOD">GOOD</option>
                <option value="BAD">BAD</option><option value="UNREVIEWED">Unreviewed</option>
              </select>
            </div>
            <div className="grid min-w-0 gap-1 text-xs">
              <label htmlFor="trace-source-filter">Source</label>
              <select id="trace-source-filter" value={query.source ?? ""} className={fieldClass} onChange={(event) => {
                const value = event.currentTarget.value;
                if (value === "" || isSource(value)) onQueryChange({ ...query, source: value === "" ? null : value, offset: 0 });
              }}>
                <option value="">All sources</option><option value="sdk">SDK</option>
                <option value="otlp">OTLP</option><option value="gemini_cli">Gemini CLI</option>
                <option value="codex_cli">Codex CLI</option><option value="seed">Seed demos</option>
                <option value="mcp_policy_gate">MCP policy gate</option>
              </select>
            </div>
          </div>
        </div>
        <div className="my-3 flex flex-wrap items-center justify-between gap-2 text-xs">
          <p role="status" aria-live="polite">
            {loading ? "Loading traces…" : error !== null ? "Trace list unavailable" : `${total} ${total === 1 ? "trace" : "traces"}`}
          </p>
          <button type="button" className={buttonClass} onClick={onRetry} disabled={loading} aria-label="Refresh traces">
            <RefreshCw size={13} aria-hidden="true" />
          </button>
        </div>
        {error !== null && (
          <div role="alert" className="mb-3 rounded-md border border-red-200 p-3 text-sm [overflow-wrap:anywhere]">
            <p>{error}</p><button type="button" className={`${buttonClass} mt-2`} onClick={onRetry}>Retry traces</button>
          </div>
        )}
        {!loading && error === null && items.length === 0 && (
          <div className="empty-state py-8">
            <Inbox className="empty-icon" size={26} aria-hidden="true" />
            <h3>No traces found</h3><p>Try another filter or capture a trace locally.</p>
          </div>
        )}
        <ul aria-label="Trace results" className="grid content-start gap-2">
          {items.map((trace) => (
            <li key={trace.trace_id}>
              <button type="button" data-trace-id={trace.trace_id} aria-pressed={selectedTraceId === trace.trace_id}
                onClick={() => onSelect(trace.trace_id)}
                className={`w-full min-w-0 rounded-lg border p-3 text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#315c48] ${selectedTraceId === trace.trace_id ? "border-[#315c48] bg-[#eaf0e5]" : "border-[#d7dfd5] hover:bg-[#f4f5f1]"}`}>
                <span className="block text-sm font-medium [overflow-wrap:anywhere]">{trace.name || "Untitled trace"}</span>
                {trace.guard !== null && (
                  <span
                    className={`guard-status-badge mt-1 ${
                      trace.guard.decision === "ALLOW"
                        ? "guard-status-allow"
                        : trace.guard.decision === "BLOCK_POLICY"
                          ? "guard-status-block"
                          : "guard-status-halt"
                    }`}
                  >
                    {trace.guard.decision === "ALLOW"
                      ? `ALLOW ${trace.guard.http_status}`
                      : trace.guard.decision === "BLOCK_POLICY"
                        ? `BLOCKED ${trace.guard.http_status}`
                        : `HALTED ${trace.guard.http_status}`}
                  </span>
                )}
                <span className="mt-1 block text-xs text-[#586a61] [overflow-wrap:anywhere]">
                  {trace.source === "seed" ? "seed · demo" : trace.source} · {trace.status} · {trace.review_label ?? "Unreviewed"}
                </span>
                <span className="mt-1 block text-xs text-[#586a61]">
                  {trace.status === "incomplete" || trace.ended_at === null ? "Latency incomplete" : `${trace.latency_ms} ms`}
                  {" · "}{trace.total_tokens} tokens
                </span>
                <span className="sr-only">Input {trace.input_tokens} tokens; output {trace.output_tokens} tokens</span>
              </button>
            </li>
          ))}
        </ul>
        <nav aria-label="Trace pagination" className="mt-4 grid gap-2 border-t border-[#d7dfd5] pt-3">
          <div className="flex items-center gap-2 text-xs">
            <label htmlFor="trace-page-size">Per page</label>
            <select id="trace-page-size" className={fieldClass} value={query.limit} disabled={loading} onChange={(event) => {
              const limit = Number(event.currentTarget.value);
              if ([5, 10, 50, 200].includes(limit)) onQueryChange({ ...query, limit, offset: 0 });
            }}>
              <option value={5}>5</option><option value={10}>10</option><option value={50}>50</option><option value={200}>200</option>
            </select>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <button type="button" className={buttonClass} disabled={loading || query.offset === 0}
              onClick={() => onQueryChange({ ...query, offset: Math.max(0, query.offset - query.limit) })}>Previous</button>
            <span className="text-xs" aria-label="Trace range">
              {items.length === 0 ? "0" : `${query.offset + 1}–${query.offset + items.length}`} of {total}
            </span>
            <button type="button" className={buttonClass} disabled={loading || error !== null || query.offset + query.limit >= total}
              onClick={() => onQueryChange({ ...query, offset: query.offset + query.limit })}>Next</button>
          </div>
        </nav>
      </div>
    </section>
  );
}
