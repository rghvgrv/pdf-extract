import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, clock, Diagnostics, ENGINE_NAME, Job, Limits, MemoryState, MINERU_STAGES, STAGES, TERMINAL, title } from "../api";
import { Dialog, useInterval } from "../components";

interface Ev { id: number; type: string; ts: number; step?: number; title?: string; seconds?: number;
  result?: string; done?: number; total?: number; unit?: string; message?: string; state?: string;
  available_gb?: number; job?: Job; engine?: string }

type StageState = "waiting" | "running" | "stopping" | "done" | "skipped" | "failed" | "cancelled";
interface Stage { step: number; name: string; state: StageState; text: string }

const UNIT: Record<string, string> = { pages: "page", tables: "table", pictures: "picture", "LLM calls": "LLM call" };

function stagesOf(events: Ev[], job: Job | null, engine: string): Stage[] {
  const names = engine === "mineru" ? MINERU_STAGES.slice(0, job?.engine === "both" ? 4 : 3) : STAGES;
  const st: Stage[] = names.map((name, i) => ({ step: i + 1, name, state: "waiting", text: "waiting" }));
  for (const e of events) {
    if ((e.engine ?? "docling") !== engine) continue;
    const s = e.step ? st[e.step - 1] : undefined;
    if (!s) continue;
    if (e.type === "step_start") {
      s.state = "running";
      s.text = "running";
      if (e.title) s.name = e.title.replace(/^\d+\/\d+\s*/, "");
    } else if (e.type === "step_end") {
      s.state = "done";
      const result = (e.result || "").split("; ")[0];
      s.text = `${(e.seconds ?? 0).toFixed(1)} s${result ? ` · ${result.length > 80 ? result.slice(0, 80) + "…" : result}` : ""}`;
    } else if (e.type === "progress" && s.state === "running" && e.total) {
      s.text = `running · ${UNIT[e.unit || ""] || e.unit} ${e.done} of ${e.total}`;
    }
  }
  if (job && engine === "docling" && !job.settings.llm) Object.assign(st[5], { state: "skipped", text: "skipped · LLM off" });
  const running = st.find((s) => s.state === "running");
  if (running && job) {
    if (job.status === "cancelling") Object.assign(running, { state: "stopping", text: "stopping" });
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
        `(the running step did not reach a stopping point within ${limits?.cancel_grace_s ?? 20} s).`;
    }
    return job.error ? `Cancelled by you. The worker also reported: ${job.error}` : "Cancelled by you.";
  }
  if (job.stop_reason === "low_memory") return "Stopped for low memory, at the start of the next stage.";
  if (job.stop_reason === "worker_crash") return `The worker stopped unexpectedly. ${job.error || ""}`;
  return job.error || "The run failed.";
}

export default function Run() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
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

  const groups = useMemo(() => (job ? (job.engine === "both" ? ["docling", "mineru"] : [job.engine]) : [])
    .map((engine) => ({ engine, stages: stagesOf(events, job, engine) })), [events, job]);
  const part = [...events].reverse().find((e) => e.type === "step_start")?.engine ?? (job?.engine === "mineru" ? "mineru" : "docling");
  const issues = events.filter((e) => e.type === "warning" || e.type === "error");

  if (error) return <p className="error">{error}</p>;
  if (!job) return <p className="muted">Loading…</p>;

  const cancelling = job.status === "cancelling" || (sent && !TERMINAL.includes(job.status));
  const pct = Math.round((job.status === "done" ? 1 : job.progress ?? 0) * 100);
  const total = part === "mineru" ? (job.engine === "both" ? 4 : 3) : 7;
  const step = job.current_step ?? (job.status === "done" ? total : 0);
  const inParse = job.status === "running" && part === "docling" && (job.current_step ?? 1) === 1;
  const retry = async (preset?: string) => navigate(`/jobs/${(await api.retry(id, preset)).id}`);

  return (
    <div className="page run">
      <header className="run-head">
        <div>
          <h1>{job.filename}</h1>
          <p className="muted">{job.pages ?? "?"} pages · {ENGINE_NAME[job.engine] ?? job.engine}
            {job.engine !== "docling" && ` (MinerU ${job.settings.mineru_tier ?? "basic"})`}
            {job.engine !== "mineru" && ` · ${title(job.preset)}`}
            {job.forced ? " · started anyway" : ""}</p>
        </div>
        <div className="status-line">
          <span className={`status ${job.status}`} data-testid="job-status">{title(job.status)}</span>
          {(job.status === "queued" || job.status === "running" || job.status === "cancelling") && (
            <button type="button" disabled={cancelling} onClick={() => setAsking(true)}>
              {cancelling ? "Cancelling…" : "Cancel"}</button>
          )}
        </div>
      </header>

      {memory && memory.state !== "normal" && (
        <div className={`banner ${memory.state}`} role="status">
          {memory.state === "low"
            ? `Low memory: ${memory.available_gb} GB available. New jobs wait until memory recovers.`
            : "Critical memory: the current job will stop at the next stage."}
        </div>
      )}
      {job.status === "queued" && job.waiting_reason && (
        <div className="banner low" role="status">
          Waiting for memory: {job.waiting_reason}.{" "}
          <button type="button" onClick={() => api.startAnyway(id).then(setJob)}>Start anyway</button>{" "}
          <button type="button" onClick={() => setAsking(true)}>Cancel</button>
        </div>
      )}
      {job.worker_not_responding && (
        <p className="notice">Worker busy, no response for {job.worker_silent_s ?? "?"} s. This can be normal during long
          stages.</p>
      )}

      <div className="progress-wrap">
        <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}>
          <div className={`bar ${job.status}`} style={{ width: `${pct}%` }} />
        </div>
        <p aria-live="polite" data-testid="progress-label">
          {job.status === "queued" ? "Queued"
            : `${job.engine === "both" ? `${ENGINE_NAME[part]} · ` : ""}Stage ${step} of ${total} · ${pct} %`}
          {job.started_at && ` · ${clock(since(job.started_at, active ? null : job.finished_at))} elapsed`}
          {active && job.eta_seconds != null && ` · about ${clock(job.eta_seconds)} left`}
        </p>
      </div>

      {groups.map((g) => (
        <section key={g.engine} aria-label={`${ENGINE_NAME[g.engine]} stages`}>
          {groups.length > 1 && <h2 className="group-title">{ENGINE_NAME[g.engine]}</h2>}
          <ol className="stages">
            {g.stages.map((s) => (
              <li key={s.step} className={`stage ${s.state}`}
                data-testid={g.engine === "docling" ? `stage-${s.step}` : `mineru-stage-${s.step}`}>
                <span className="dot" aria-hidden />
                <span className="stage-name">{s.step}. {s.name}</span>
                <span className="stage-text" title={s.text}>{s.text}</span>
              </li>
            ))}
          </ol>
        </section>
      ))}

      {job.status === "done" && job.cancel_requested_at && (
        <p className="notice">The job finished before it could be cancelled.</p>
      )}
      {job.status === "done" && job.summary && (
        <section className="summary" aria-label="Result">
          {job.engine === "both" && <h2 className="group-title">Docling</h2>}
          {job.engine !== "mineru" && <div className="tiles">
            <Tile label="tables" value={job.summary.tables} testid="tiles-tables" />
            <Tile label="charts" value={job.summary.charts} />
            <Tile label="images" value={job.summary.images} />
            <Tile label="text kept" value={job.summary.textRetention == null ? "-" : `${job.summary.textRetention} %`} />
            <Tile label="to check" value={job.summary.toCheck} />
            <Tile label="warnings" value={job.summary.issues} />
            <Tile label="time" value={clock(job.summary.timeSeconds)} />
          </div>}
          {job.mineru_summary && <>
            <h2 className="group-title">MinerU {job.mineru_summary.mineruVersion} · {job.mineru_summary.tier}</h2>
            <div className="tiles">
              <Tile label="tables" value={job.mineru_summary.tables} testid="mineru-tiles-tables" />
              <Tile label="images" value={job.mineru_summary.images} />
              <Tile label="text kept" value={job.mineru_summary.textRetention == null ? "-" : `${job.mineru_summary.textRetention} %`} />
              <Tile label="pages to check" value={job.mineru_summary.toCheck} />
              <Tile label="time" value={clock(job.mineru_summary.timeSeconds)} />
            </div>
          </>}
          <div className="actions">
            <Link className="button primary" to={`/jobs/${id}/results`}>Open results</Link>
            <Link className="button" to={`/jobs/${id}/quality`}>Quality</Link>
            {job.engine === "both" && <Link className="button" to={`/jobs/${id}/compare`}>Compare tables</Link>}
            <a className="button" href={`/api/jobs/${id}/export.zip`} download>Download zip</a>
          </div>
        </section>
      )}
      {(job.status === "failed" || job.status === "cancelled") && (
        <section className="summary" aria-label="Result">
          <p className={job.status === "failed" ? "error" : ""}>{stopReason(job, limits)}</p>
          <div className="actions">
            {job.partial && <Link className="button" to={`/jobs/${id}/results`}>Open partial results</Link>}
            <button type="button" onClick={() => retry()}>Retry</button>
            {job.preset !== "fast" && <button type="button" onClick={() => retry("fast")}>Retry with Fast</button>}
          </div>
        </section>
      )}

      <details className="panel">
        <summary>Warnings ({issues.length})</summary>
        {issues.length ? (
          <ul className="issues">{issues.map((e) => (
            <li key={e.id} className={e.type}>{e.step ? `stage ${e.step}: ` : ""}{e.message}</li>))}</ul>
        ) : <p className="muted">None.</p>}
      </details>

      <details className="panel" onToggle={(e) => (e.target as HTMLDetailsElement).open &&
        api.diagnostics(id).then(setDiag).catch(() => undefined)}>
        <summary>Diagnostics</summary>
        {diag ? <DiagView d={diag} /> : <p className="muted">Recorded at stage boundaries.</p>}
      </details>

      {queue.length > 0 && (
        <section className="panel" aria-label="Queue">
          <h2>Queued next</h2>
          <ul className="queue">{queue.map((q) => (
            <li key={q.id}><Link to={`/jobs/${q.id}`}>{q.filename}</Link> <span className="muted">{q.status}
              {q.waiting_reason ? ` · ${q.waiting_reason}` : ""}</span>
              <button type="button" className="small-btn" onClick={() => api.cancel(q.id)}>Cancel</button></li>))}
          </ul>
        </section>
      )}

      {asking && (
        <Dialog title="Cancel this extraction?" onClose={() => setAsking(false)} actions={<>
          <button type="button" className="danger" onClick={async () => {
            setAsking(false);
            setSent(true);
            try { setJob(await api.cancel(id)); } catch (e) { setError(String(e)); }
          }}>Cancel extraction</button>
          <button type="button" onClick={() => setAsking(false)}>Keep running</button>
        </>}>
          <p>Files from finished stages are kept.</p>
          {inParse && (
            <p className="warn">Stage 1 (reading the PDF) cannot be interrupted. If it does not finish within about{" "}
              {limits?.cancel_grace_s ?? 20} s, the worker is stopped by force; the next run then loads its models
              again, which takes a little longer.</p>
          )}
        </Dialog>
      )}
    </div>
  );
}

function Tile({ label, value, testid }: { label: string; value: string | number; testid?: string }) {
  return <div className="tile" data-testid={testid}><strong>{value}</strong><span>{label}</span></div>;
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
          <thead><tr><th>Stage</th><th>Seconds</th><th>Available before → after</th><th>Worker before → after</th></tr></thead>
          <tbody>{d.stages.map((s) => (
            <tr key={s.step}><td>{s.step}</td><td>{s.seconds ?? "-"}</td>
              <td>{f(s.available_before)} → {f(s.available_after)}</td>
              <td>{f(s.worker_rss_before)} → {f(s.worker_rss_after)}</td></tr>))}</tbody>
        </table>
      )}
    </div>
  );
}
