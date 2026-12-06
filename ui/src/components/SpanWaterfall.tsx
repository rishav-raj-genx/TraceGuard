import { Bot, Braces, Circle, Search, TriangleAlert, Wrench } from "lucide-react";
import type { ReactElement } from "react";
import type { JsonValue, Span, SpanKind } from "../types";

export interface SpanWaterfallProps {
  spans: readonly Span[];
  traceStartedAt: string;
  traceEndedAt: string | null;
  traceLatencyMs: number;
  selectedSpanId: string | null;
  onSelect: (spanId: string) => void;
}
export interface WaterfallRow { span: Span; depth: number; hierarchyWarning: boolean }
export interface WaterfallRows { rows: WaterfallRow[]; warnings: string[] }

function fractionalMs(timestamp: string): number {
  const digits = /\.(\d+)Z$/.exec(timestamp)?.[1] ?? "0";
  const milliseconds = Number(`0.${digits}`) * 1000;
  return milliseconds - Math.trunc(milliseconds);
}
export function relativeMs(timestamp: string, origin: string): number | null {
  const difference = Date.parse(timestamp) - Date.parse(origin);
  return Number.isFinite(difference) ? difference + fractionalMs(timestamp) - fractionalMs(origin) : null;
}
function time(value: number): string { return `${Number(value.toFixed(3))} ms`; }
function offset(value: number): string { return `${value >= 0 ? "+" : ""}${time(value)}`; }
function compareSpans(left: Span, right: Span): number {
  const difference = relativeMs(left.started_at, right.started_at) ?? 0;
  return difference || (left.span_id < right.span_id ? -1 : left.span_id > right.span_id ? 1 : 0);
}

export function buildWaterfallRows(spans: readonly Span[]): WaterfallRows {
  const sorted = [...spans].sort(compareSpans);
  const byId = new Map<string, Span>();
  const warnings: string[] = [];
  for (const span of sorted) {
    if (byId.has(span.span_id)) {
      if (!warnings.length) warnings.push("Duplicate span IDs were omitted from the waterfall.");
    } else byId.set(span.span_id, span);
  }
  const invalid = new Set<string>();
  const checked = new Set<string>();
  for (const span of byId.values()) {
    const chain = new Set<string>();
    let current: string | null = span.span_id;
    let broken = false;
    while (current !== null) {
      if (invalid.has(current) || chain.has(current)) { broken = true; break; }
      if (checked.has(current)) break;
      chain.add(current);
      const ancestor = byId.get(current);
      if (ancestor === undefined) { broken = true; break; }
      current = ancestor.parent_span_id;
    }
    for (const identity of chain) {
      if (broken) invalid.add(identity);
      checked.add(identity);
    }
  }
  if (invalid.size > 0) warnings.push("Missing or cyclic parent links are shown without nesting.");
  const children = new Map<string, Span[]>();
  const roots: Span[] = [];
  for (const span of byId.values()) {
    if (span.parent_span_id === null || invalid.has(span.span_id)) roots.push(span);
    else {
      const siblings = children.get(span.parent_span_id) ?? [];
      siblings.push(span);
      children.set(span.parent_span_id, siblings);
    }
  }
  const pending: WaterfallRow[] = roots.reverse().map((span) => ({ span, depth: 0, hierarchyWarning: invalid.has(span.span_id) }));
  const rows: WaterfallRow[] = [];
  const visited = new Set<string>();
  while (pending.length > 0) {
    const row = pending.pop();
    if (row === undefined || visited.has(row.span.span_id)) continue;
    visited.add(row.span.span_id);
    rows.push(row);
    for (const child of [...(children.get(row.span.span_id) ?? [])].reverse()) {
      pending.push({ span: child, depth: row.depth + 1, hierarchyWarning: false });
    }
  }
  return { rows, warnings };
}

function kindIcon(kind: SpanKind): ReactElement {
  const props = { size: 15, "aria-hidden": true };
  switch (kind) {
    case "agent": return <Bot {...props} />;
    case "llm": return <Braces {...props} />;
    case "retrieval": return <Search {...props} />;
    case "tool": return <Wrench {...props} />;
    case "other": return <Circle {...props} />;
  }
}
function payload(value: JsonValue): string {
  return typeof value === "string" ? value : JSON.stringify(value, null, 2);
}

export default function SpanWaterfall({
  spans, traceStartedAt, traceEndedAt, traceLatencyMs, selectedSpanId, onSelect,
}: SpanWaterfallProps): ReactElement {
  const { rows, warnings } = buildWaterfallRows(spans);
  const positions = rows.map(({ span }) => ({
    span,
    start: relativeMs(span.started_at, traceStartedAt),
    duration: Number.isFinite(span.latency_ms) && span.latency_ms >= 0 ? span.latency_ms : null,
  }));
  const traceEnd = traceEndedAt === null ? null : relativeMs(traceEndedAt, traceStartedAt);
  const minimum = Math.min(0, ...positions.map((item) => item.start ?? 0));
  const maximum = Math.max(0, traceEnd ?? 0, Number.isFinite(traceLatencyMs) ? traceLatencyMs : 0,
    ...positions.map((item) => item.start === null ? 0 : item.start + (item.duration ?? 0)));
  const range = Math.max(1, maximum - minimum);
  const selected = spans.find((span) => span.span_id === selectedSpanId) ?? null;
  return (
    <div className="waterfall">
      <div className="waterfall-heading">
        <h4>Spans <span className="muted">({rows.length})</span></h4>
        <p className="muted">{time(minimum)} – {time(maximum)} relative to trace start</p>
        <p className="muted">Trace: {Number.isFinite(traceLatencyMs) ? time(traceLatencyMs) : "duration unavailable"} recorded · {traceEnd === null ? "end unavailable" : `end ${offset(traceEnd)}`}</p>
        <p className="muted">Bars use recorded duration. Tiny spans have a minimum visible marker.</p>
      </div>
      {warnings.map((warning) => <p key={warning} role="status" className="span-warning">{warning}</p>)}
      {rows.length === 0 ? <p role="status">No spans were captured for this trace.</p> : (
        <div className="waterfall-scroll" role="region" aria-label="Span timeline" tabIndex={0}>
          <ul aria-label="Span rows" className="span-list">
            {rows.map(({ span, depth, hierarchyWarning }, index) => {
              const position = positions[index];
              const start = position?.start ?? null;
              const duration = position?.duration ?? null;
              const unfinished = span.ended_at === null || span.status === "incomplete";
              const left = start === null ? 0 : (start - minimum) / range * 100;
              const width = duration === null ? 0 : duration / range * 100;
              const outside = start !== null && (start < 0 || (traceEnd !== null && start + (duration ?? 0) > traceEnd));
              return (
                <li key={span.span_id}>
                  <button type="button" className="span-row" data-span-id={span.span_id} data-depth={depth}
                    aria-pressed={selected?.span_id === span.span_id} aria-controls="span-inspector"
                    onFocus={(event) => event.currentTarget.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "auto" })}
                    onClick={() => onSelect(span.span_id)}>
                    <span className="span-name" style={{ paddingInlineStart: `${Math.min(depth, 8) * 12}px` }}>
                      {kindIcon(span.kind)}<span>{span.name || "Untitled span"}</span>
                    </span>
                    <span className="span-meta">
                      {span.kind} · <span className={`span-status span-status-${span.status}`}>{span.status === "error" && <TriangleAlert size={12} aria-hidden="true" />}{span.status}</span>
                      {" · "}Level {depth + 1}{hierarchyWarning && " · Invalid parent link"}
                    </span>
                    <span className="span-meta">
                      Start {start === null ? "unavailable" : offset(start)} · {unfinished ? "Unfinished · recorded " : "Duration "}{duration === null ? "unavailable" : time(duration)}
                      {outside && " · Outside trace time range"}
                    </span>
                    <span className="span-meta">Own tokens: {span.input_tokens} input · {span.output_tokens} output</span>
                    {start !== null && duration !== null && <span className="span-track" aria-hidden="true">
                      <span className={`span-bar span-bar-${span.status}${unfinished ? " span-bar-unfinished" : ""}`}
                        data-start-ms={start} data-duration-ms={duration}
                        style={{ left: `${left}%`, width: `${width}%`, transform: left >= 100 ? "translateX(-100%)" : undefined }} />
                    </span>}
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      )}
      <section id="span-inspector" className="span-inspector" aria-labelledby="span-inspector-title">
        <h4 id="span-inspector-title">Selected span</h4>
        {selected === null ? <p className="muted" role="status">Select a span to inspect its input, output, and attributes.</p> : <>
          <p className="span-selected-name" role="status">{selected.name || "Untitled span"}</p>
          <dl>
            <dt>Input</dt><dd><pre>{payload(selected.input_payload)}</pre></dd>
            <dt>Output</dt><dd><pre>{payload(selected.output_payload)}</pre></dd>
            <dt>Attributes</dt><dd><pre>{payload(selected.attributes)}</pre></dd>
          </dl>
        </>}
      </section>
    </div>
  );
}
