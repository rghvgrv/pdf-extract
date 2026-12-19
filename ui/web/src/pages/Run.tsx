import { useEffect, useMemo, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { api, clock, Diagnostics, Job, Limits, MemoryState, presetName, STAGES, STEPS, TERMINAL } from "../api";
import { Confirm, Pipeline, PipeNode, useInterval } from "../components";

interface Ev { id: number; type: string; ts: number; step?: number; title?: string; seconds?: number;
  result?: string; done?: number; total?: number; unit?: string; message?: string; state?: string;
  available_gb?: number; job?: Job }

type StageState = "waiting" | "running" | "stopping" | "done" | "skipped" | "failed" | "cancelled";
interface Stage { step: number; name: string; state: StageState; text: string }

const UNIT: Record<string, string> = { pages: "page", tables: "table", pictures: "picture", "LLM calls": "AI answer" };
const STATUS: Record<string, string> = { queued: "Waiting", running: "Running", cancelling: "Stopping", done: "Done",
  failed: "Failed", cancelled: "Cancelled" };

function stagesOf(events: Ev[], job: Job | null): Stage[] {
  const st: Stage[] = STEPS.map(([name], i) => ({ step: i + 1, name, state: "waiting", text: "" }));
  for (const e of events) {
    const s = e.step ? st[e.step - 1] : undefined;
    if (!s) continue;
    if (e.type === "step_start") {
      s.state = "running";
      s.text = "";
    } else if (e.type === "step_end") {
      s.state = "done";
      s.name = STEPS[e.step! - 1][1];
      s.text = clock(e.seconds ?? 0);
    } else if (e.type === "progress" && s.state === "running" && e.total) {
      s.text = `${UNIT[e.unit || ""] || e.unit} ${e.done} of ${e.total}`;
    }
  }
  if (job && !job.settings.llm) Object.assign(st[5], { state: "skipped", name: "Summary", text: "not asked for" });
  const running = st.find((s) => s.state === "running");
  if (running && job) {
    if (job.status === "cancelling") Object.assign(running, { state: "stopping", text: "stopping…" });
    if (job.status === "cancelled") Object.assign(running, { state: "cancelled", text: "cancelled" });
    if (job.status === "failed") Object.assign(running, { state: "failed", text: job.error || "failed" });
  }
  return st;
}

function since(a: string | null, b?: string | null) {
  if (!a) return 0;
  return ((b ? Date.parse(b) : Date.now()) - Date.parse(a)) / 1000;
}

function stopReason(job: Job, limits: Limits | null) {
  if (job.status === "cancelled") {
    if (job.cancel_forced) {
      return `Stopped by force after ${Math.round(since(job.cancel_requested_at, job.finished_at))} s ` +
        `(the step that was running could not stop on its own within ${limits?.cancel_grace_s ?? 20} s).`;
    }
    return job.error ? `Cancelled by you. Also reported: ${job.error}` : "Cancelled by you.";
  }
  if (job.stop_reason === "low_memory") return "Stopped because memory ran low. What was done so far is kept.";
  if (job.stop_reason === "worker_crash") return `The extraction stopped unexpectedly. ${job.error || ""}`;
  return job.error || "The run failed.";
}

export default function Run() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const { notice, reused } = (useLocation().state as { notice?: string; reused?: boolean } | null) ?? {};
  const [job, setJob] = useState<Job | null>(null);
  const [events, setEvents] = useState<Ev[]>([]);
  const [memory, setMemory] = useState<MemoryState | null>(null);
  const [limits, setLimits] = useState<Limits | null>(null);
  const [diag, setDiag] = useState<Diagnostics | null>(null);
  const [queue, setQueue] = useState<Job[]>([]);
  const [asking, setAsking] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState("");
  const [, tick] = useState(0);

  useEffect(() => {
    setEvents([]);
    setJob(null);
    setSent(false);
    setDiag(null);
    api.job(id).then(setJob).catch((e) => setError(String(e)));
    api.memory().then(setMemory).catch(() => undefined);
    api.limits().then(setLimits).catch(() => undefined);
    const es = new EventSource(`/api/jobs/${id}/events`);
    const add = (m: MessageEvent) => {
      const e: Ev = JSON.parse(m.data);
      setEvents((old) => (old.length && old[old.length - 1].id >= e.id ? old : [...old, e]));
      if (e.type === "job" && e.job) {
        setJob(e.job);
        if (TERMINAL.includes(e.job.status)) es.close();
      }
      if (e.type === "memory") {
        setMemory({ state: e.state as MemoryState["state"], available_gb: e.available_gb ?? 0,
          queue_paused: e.state !== "normal" });
      }
    };
    for (const t of ["job", "run_start", "step_start", "step_end", "progress", "log", "warning", "error", "memory"]) {
      es.addEventListener(t, add as EventListener);
    }
    return () => es.close();
  }, [id]);

  const active = job && !TERMINAL.includes(job.status);
  useInterval(() => tick((n) => n + 1), active ? 1000 : null);
  useInterval(() => {
    api.jobs().then((all) => setQueue(all.filter((j) => j.id !== id && j.status === "queued").reverse()));
  }, 3000);
  useEffect(() => {
    if (job && TERMINAL.includes(job.status)) api.diagnostics(id).then(setDiag).catch(() => undefined);
  }, [job?.status, id]);

  const stages = useMemo(() => stagesOf(events, job), [events, job]);
  const issues = events.filter((e) => e.type === "warning" || e.type === "error");

  if (error) return <div className="page"><p className="error">Could not load this run: {error}</p>
    <p><Link to="/jobs">Back to History</Link></p></div>;
  if (!job) return <div className="page"><p className="muted">Loading…</p></div>;

  const cancelling = job.status === "cancelling" || (sent && !TERMINAL.includes(job.status));
  const pct = Math.round((job.status === "done" ? 1 : job.progress ?? 0) * 100);
  const now = stages.find((s) => s.state === "running" || s.state === "stopping");
  const inParse = job.status === "running" && (job.current_step ?? 1) === 1;
  const retry = async (preset?: string) => navigate(`/jobs/${(await api.retry(id, preset)).id}`);

  const nodes: PipeNode[] = stages.map((s) => ({
    step: s.step, name: STAGES[s.step - 1].name, state: s.state,
    meta: s.text || { waiting: "waiting", running: "running…", done: "done", skipped: "skipped" }[s.state as string] || s.state,
  }));
  const activity = events.filter((e) => ["step_end", "log", "warning", "error"].includes(e.type));
  const askCancel = () => setAsking(true);

  return (
    <div className="page run">
      <header className="page-head run-head">
        <div>
          <p className="eyebrow">{presetName(job.preset)} · {job.pages ?? "?"} page{job.pages === 1 ? "" : "s"}
            {job.forced ? " · started anyway" : ""}{job.started_at ? ` · started ${new Date(job.started_at)
              .toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}` : ""}</p>
          <h1>{job.filename}</h1>
        </div>
        <div className="status-line">
          {job.started_at && (
            <div className="clock">
              <strong className="num">{active && job.eta_seconds != null ? `~${clock(job.eta_seconds)}`
                : clock(since(job.started_at, active ? null : job.finished_at))}</strong>
              <span className="muted small">{active && job.eta_seconds != null
                ? `left · ${clock(since(job.started_at))} so far` : active ? "so far" : "in all"}</span>
            </div>
          )}
          <span className={`status ${job.status}`} data-testid="job-status">{STATUS[job.status] ?? job.status}</span>
          {(job.status === "queued" || job.status === "running" || job.status === "cancelling") && !asking && (
            <button type="button" className="danger-ghost" disabled={cancelling} onClick={askCancel}>
              {cancelling ? "Cancelling…" : "Cancel"}</button>
          )}
        </div>
      </header>

      {asking && (
        <Confirm testid="confirm-cancel" yes="Cancel extraction" no="Keep running" onNo={() => setAsking(false)}
          onYes={async () => {
            setAsking(false);
            setSent(true);
            try { setJob(await api.cancel(id)); } catch (e) { setError(String(e)); }
          }}>
          <strong>Cancel this extraction?</strong> Files from finished steps are kept.
          {inParse && (
            <p className="warn small">Reading the PDF cannot be interrupted. If it does not finish within about{" "}
              {limits?.cancel_grace_s ?? 20} s, it is stopped by force; the next run then takes a little longer to
              start.</p>
          )}
        </Confirm>
      )}

      {memory && memory.state !== "normal" && (
        <div className={`banner ${memory.state}`} role="status">
          {memory.state === "low"
            ? `Low memory: ${memory.available_gb} GB free. New runs wait until there is more.`
            : "Very low memory: this run stops after the current step and keeps what it has."}
        </div>
      )}
      {job.status === "queued" && job.waiting_reason && (
        <div className="banner low" role="status">
          Waiting for free memory: {job.waiting_reason}.{" "}
          <button type="button" onClick={() => api.startAnyway(id).then(setJob)}>Start anyway</button>{" "}
          {!asking && <button type="button" onClick={askCancel}>Cancel</button>}
        </div>
      )}
      {job.worker_not_responding && (
        <p className="notice">No news for {job.worker_silent_s ?? "?"} s. Long PDFs can take a while on one step.</p>
      )}

      <section className="card-l" aria-label="Steps">
        <Pipeline label="Pipeline stages" nodes={nodes} />
        <div className="progress-wrap">
          <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}>
            <div className={`bar ${job.status}`} style={{ width: `${pct}%` }} />
          </div>
          <p aria-live="polite" data-testid="progress-label">
            {job.status === "queued" ? "Waiting to start"
              : job.status === "done" ? "Finished · 100 %"
              : `${now ? STEPS[now.step - 1][0] : "Starting…"} ${pct} %`}
            {job.started_at && ` · ${clock(since(job.started_at, active ? null : job.finished_at))} elapsed`}
            {active && job.eta_seconds != null && ` · about ${clock(job.eta_seconds)} left`}
          </p>
        </div>
      </section>

      {notice && <p className="notice">{notice}</p>}
      {reused && job.status === "done" && (
        <p className="notice" data-testid="reused-notice">This PDF was already processed with these settings on{" "}
          {new Date(job.finished_at ?? job.created_at).toLocaleString()} - showing that result.{" "}
          <button type="button" onClick={() => retry()}>Run again</button></p>
      )}
      {job.status === "done" && job.cancel_requested_at && (
        <p className="notice">The run finished before it could be cancelled.</p>
      )}
      {job.status === "done" && job.summary && (
        <section className="summary card-l" aria-label="Result">
          <div className="tiles">
            <Tile label="tables" value={job.summary.tables} testid="tiles-tables" />
            <Tile label="charts" value={job.summary.charts} />
            <Tile label="images" value={job.summary.images} />
            <Tile label="text kept" value={job.summary.textRetention == null ? "-" : `${job.summary.textRetention} %`} />
            <Tile label="to look at" value={job.summary.toCheck} warn={job.summary.toCheck > 0} />
            <Tile label="warnings" value={job.summary.issues} warn={job.summary.issues > 0} />
            <Tile label="time" value={clock(job.summary.timeSeconds)} />
          </div>
          <div className="actions">
            <Link className="button primary" to={`/jobs/${id}/results`}>Open results</Link>
            <Link className="button" to={`/jobs/${id}/quality`}>How good is it?</Link>
            <button type="button" onClick={() => retry()}>Run again</button>
            <a className="button" href={`/api/jobs/${id}/export.zip`} download>Download zip</a>
          </div>
        </section>
      )}
      {(job.status === "failed" || job.status === "cancelled") && (
        <section className="summary card-l" aria-label="Result">
          <p className={job.status === "failed" ? "error" : ""}>{stopReason(job, limits)}</p>
          <div className="actions">
            {job.partial && <Link className="button" to={`/jobs/${id}/results`}>Open partial results</Link>}
            <button type="button" onClick={() => retry()}>Retry</button>
            {job.preset !== "fast" && <button type="button" onClick={() => retry("fast")}>Retry with {presetName("fast")}</button>}
          </div>
        </section>
      )}

      <div className="cols">
        <section className="card-l activity" aria-label="Activity">
          <div className="panel-head">
            <h2>Activity</h2>
            <span className={`small ${issues.length ? "warn-text" : "muted"}`}>{issues.length} warning
              {issues.length === 1 ? "" : "s"}</span>
          </div>
          {activity.length ? (
            <ol className="log">{activity.map((e) => (
              <li key={e.id} className={e.type}>
                <time className="num">{new Date(e.ts * 1000).toLocaleTimeString()}</time>
                <span className="mark" aria-hidden>{e.type === "step_end" ? "✓" : e.type === "log" ? "·" : "!"}</span>
                <span>{e.type === "step_end" ? `${STAGES[e.step! - 1]?.name ?? ""}: ${stages[e.step! - 1]?.state === "skipped"
                  ? "skipped" : `done in ${clock(e.seconds ?? 0)}`}`
                  : `${e.step ? `${STAGES[e.step - 1]?.name ?? ""}: ` : ""}${e.message ?? ""}`}</span>
              </li>))}</ol>
          ) : <p className="muted small">Nothing yet.</p>}
        </section>
        <aside className="side">
          {queue.length > 0 && (
            <section className="card-l" aria-label="Queue">
              <h2>Waiting next</h2>
              <ul className="queue">{queue.map((q) => (
                <li key={q.id}><Link to={`/jobs/${q.id}`}>{q.filename}</Link> <span className="muted small">{q.status}
                  {q.waiting_reason ? ` · ${q.waiting_reason}` : ""}</span>
                  <button type="button" className="small-btn" onClick={() => api.cancel(q.id)}>Cancel</button></li>))}
              </ul>
            </section>
          )}
          <details className="panel" onToggle={(e) => (e.target as HTMLDetailsElement).open &&
            api.diagnostics(id).then(setDiag).catch(() => undefined)}>
            <summary>Technical details</summary>
            {diag ? <DiagView d={diag} /> : <p className="muted">Memory and timings, recorded after each step.</p>}
          </details>
        </aside>
      </div>
    </div>
  );
}

function Tile({ label, value, testid, warn }: { label: string; value: string | number; testid?: string; warn?: boolean }) {
  return <div className={`tile ${warn ? "warn" : ""}`} data-testid={testid}><strong>{value}</strong><span>{label}</span></div>;
}

function DiagView({ d }: { d: Diagnostics }) {
  const f = (v: unknown) => (typeof v === "number" ? `${v.toFixed(2)} GB` : String(v ?? "-"));
  return (
    <div className="diag small">
      <p>Estimate {f(d.estimate_gb)}{d.started_below_estimate ? " · started below the estimate" : ""}</p>
      {d.available_gb && <p>Available RAM: start {f(d.available_gb.start)}, minimum {f(d.available_gb.min)},
        end {f(d.available_gb.end)}</p>}
      {d.worker_rss_gb && <p>Worker memory peak {f(d.worker_rss_gb.peak)} · child processes peak{" "}
        {f(d.children_rss_gb_peak)} · Ollama peak {f(d.ollama_rss_gb_peak)}</p>}
      {d.worker && <p>Worker pid {d.worker.pid}, {d.worker.jobs_served ?? "?"} jobs served,{" "}
        {d.worker.recycled_after ? `recycled afterwards (${(d.worker.recycle_reasons || []).join("; ") || "stopped"})`
          : "kept for the next job"}</p>}
      {d.stages && d.stages.length > 0 && (
        <table className="grid">
          <thead><tr><th>Step</th><th>Seconds</th><th>Available before → after</th><th>Worker before → after</th></tr></thead>
          <tbody>{d.stages.map((s) => (
            <tr key={s.step}><td>{STEPS[Number(s.step) - 1]?.[1] ?? s.step}</td><td>{s.seconds ?? "-"}</td>
              <td>{f(s.available_before)} → {f(s.available_after)}</td>
              <td>{f(s.worker_rss_before)} → {f(s.worker_rss_after)}</td></tr>))}</tbody>
        </table>
      )}
    </div>
  );
}
