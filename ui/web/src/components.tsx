import { ReactNode, useEffect, useRef, useState } from "react";

// a question asked in place, next to what it is about: no popup
export function Confirm({ children, yes, no = "Keep", danger = true, onYes, onNo, testid }: {
  children: ReactNode; yes: string; no?: string; danger?: boolean; onYes: () => void; onNo: () => void; testid?: string;
}) {
  const first = useRef<HTMLButtonElement>(null);
  useEffect(() => first.current?.focus(), []);
  return (
    <div className="confirm" role="group" aria-label={yes} data-testid={testid}
      onKeyDown={(e) => { if (e.key === "Escape") onNo(); }}>
      <div className="confirm-text">{children}</div>
      <div className="confirm-actions">
        <button type="button" ref={first} className={danger ? "danger" : "primary"} onClick={onYes}>{yes}</button>
        <button type="button" onClick={onNo}>{no}</button>
      </div>
    </div>
  );
}

// one pipeline node. state: done / running / stopping / waiting / skipped / failed / cancelled (a run),
// on / off / always (the builder)
export interface PipeNode { step: number; name: string; meta?: ReactNode; tag?: string; state: string;
  optional?: boolean; selected?: boolean; onClick?: () => void; label?: string }

export function Pipeline({ nodes, start, end, label, compact }: {
  nodes: PipeNode[]; start?: ReactNode; end?: ReactNode; label: string; compact?: boolean;
}) {
  return (
    <div className={`pipeline-scroll ${compact ? "compact" : ""}`}>
      <ol className="pipeline" aria-label={label}>
        {start && <li className="pipe-end start">{start}</li>}
        {nodes.map((n, i) => {
          const prev = nodes[i - 1];
          // lit once the run got past the previous stage (a skipped stage is passed too)
          const lit = i === 0 ? !!start : prev.state === "done" || (prev.state === "skipped" && n.state === "done");
          const body = (
            <>
              <span className="pipe-dot" aria-hidden>
                {n.state === "done" ? <Tick /> : n.state === "failed" ? "!" : n.step}
              </span>
              <span className="pipe-name">{n.name}</span>
              {n.meta != null && <span className="pipe-meta">{n.meta}</span>}
              {n.tag && <span className={`pipe-tag ${n.state}`}>{n.tag}</span>}
            </>
          );
          return (
            <li key={n.step} className={`pipe-node ${n.state} ${n.optional ? "optional" : ""} ${n.selected ? "selected" : ""}
              ${lit ? "lit" : ""}`} data-testid={`stage-${n.step}`}>
              {n.onClick ? (
                <button type="button" className="pipe-hit" onClick={n.onClick} aria-pressed={n.selected}
                  aria-label={n.label}>{body}</button>
              ) : <div className="pipe-hit">{body}</div>}
            </li>
          );
        })}
        {end && <li className="pipe-end finish">{end}</li>}
      </ol>
    </div>
  );
}

const Tick = () => (
  <svg width="18" height="18" viewBox="0 0 22 22" aria-hidden><path d="M5 11.5l4 4 8-9" fill="none"
    stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" /></svg>
);

export function Copy({ text, label = "Copy" }: { text: string; label?: string }) {
  const [done, setDone] = useState(false);
  return (
    <button type="button" className="small-btn" onClick={async () => {
      await navigator.clipboard?.writeText(text);
      setDone(true);
      setTimeout(() => setDone(false), 1500);
    }}>{done ? "Copied" : label}</button>
  );
}

export function Command({ text }: { text: string }) {
  return <span className="command"><code>{text}</code> <Copy text={text} /></span>;
}

// marks: "row,col" of cells to outline as approximate merged cells
export function Grid({ columns, rows, marks }: { columns: string[]; rows: Record<string, unknown>[];
  marks?: Set<string> }) {
  return (
    <div className="grid-wrap">
      <table className="grid">
        <thead><tr>{columns.map((c, i) => <th key={i}>{c}</th>)}</tr></thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>{columns.map((c, j) => marks?.has(`${i},${j}`)
              ? <td key={j} className="span-approx" title="Merged cell, approximate position">{String(r[c] ?? "")}</td>
              : <td key={j}>{String(r[c] ?? "")}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function useInterval(fn: () => void, ms: number | null) {
  const saved = useRef(fn);
  saved.current = fn;
  useEffect(() => {
    if (ms === null) return;
    const t = setInterval(() => saved.current(), ms);
    return () => clearInterval(t);
  }, [ms]);
}
