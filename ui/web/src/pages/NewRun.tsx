import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, api, Limits, presetName, Presets, Settings, Setup } from "../api";
import { Command, Dialog } from "../components";
import { pageCount } from "../pdf";

interface Picked { file: File; pages?: number; error?: string }
interface Conflict { status: number; detail: any; rest: Picked[]; created: string[] }

const ORDER = ["fast", "standard", "full"];
const DESCRIBE: Record<string, string> = {
  fast: "Text, tables and charts. The fastest; no AI.",
  standard: "Adds a short summary and the key facts.",
  full: "Adds descriptions of pictures and a second look at tricky tables.",
};

function needs(preset: string, setup: Setup | null): string | null {
  if (!setup || preset === "fast") return null;
  if (!setup.ollama.running) return "needs Ollama, which is not running";
  const missing = [setup.models.text, ...(preset === "full" ? [setup.models.vision] : [])]
    .filter((m) => !m.installed).map((m) => m.name);
  return missing.length ? `needs ${missing.join(" and ")}, not installed` : null;
}

export default function NewRun() {
  const navigate = useNavigate();
  const [setup, setSetup] = useState<Setup | null>(null);
  const [setupError, setSetupError] = useState("");
  const [checking, setChecking] = useState(false);
  const [presets, setPresets] = useState<Presets | null>(null);
  const [preset, setPreset] = useState<string | null>(null);
  const [overrides, setOverrides] = useState<Partial<Settings>>({});
  const [files, setFiles] = useState<Picked[]>([]);
  const [busy, setBusy] = useState(false);
  const [conflict, setConflict] = useState<Conflict | null>(null);
  const [drag, setDrag] = useState(false);
  const [limits, setLimits] = useState<Limits | null>(null);

  const recheck = async () => {
    setChecking(true);
    try {
      const s = await api.setup();
      setSetup(s);
      setSetupError("");
      setPreset((p) => p ?? s.recommended.preset);
    } catch (e) {
      setSetupError(String(e));
      setPreset((p) => p ?? "fast");
    } finally {
      setChecking(false);
    }
  };
  useEffect(() => {
    recheck();
    api.presets().then(setPresets).catch(() => setSetupError("the settings could not be loaded"));
    api.limits().then(setLimits).catch(() => undefined);
  }, []);

  const addFiles = (list: FileList | null) => {
    const picked = Array.from(list || []).map((file): Picked =>
      file.name.toLowerCase().endsWith(".pdf") || file.type === "application/pdf"
        ? { file } : { file, error: "not a PDF" });
    setFiles((old) => [...old, ...picked]);
    picked.filter((p) => !p.error).forEach((p) =>
      pageCount(p.file)
        .then((n) => setFiles((old) => old.map((x) => (x.file === p.file ? { ...x, pages: n } : x))))
        .catch(() => setFiles((old) => old.map((x) => (x.file === p.file ? { ...x, error: "cannot be read as a PDF" } : x)))));
  };

  const base = preset && presets ? presets[preset].settings : null;
  const settings = base ? { ...base, ...overrides } : null;
  const custom = Object.keys(overrides).length > 0;
  const avail = setup?.system.ram_available_gb as number | string | undefined;

  const change = <K extends keyof Settings>(key: K, value: Settings[K]) => {
    if (!base) return;
    setOverrides((o) => {
      const next = { ...o, [key]: value };
      if (base[key] === value) delete next[key];
      return next;
    });
  };

  // one request per file, so a 422 lands on its own file. Not enough memory: a lighter preset that
  // fits is taken without asking; only when none fits is the question put
  async function submit(list: Picked[], body: { preset: string; overrides: object; force: boolean },
    created: string[] = [], notice = "", reused = new Set<string>()) {
    setBusy(true);
    setConflict(null);
    for (let i = 0; i < list.length; i++) {
      const p = list[i];
      try {
        const jobs = await api.submit(p.file, body);
        created.push(jobs[0].id);
        if (jobs[0].duplicate_of) reused.add(jobs[0].id);
        setFiles((old) => old.filter((x) => x.file !== p.file));
      } catch (e) {
        const d = e instanceof ApiError ? e.detail : null;
        if (e instanceof ApiError && e.status === 409 && d?.suggested_preset && !Object.keys(d.suggested_overrides || {}).length
            && d.suggested_preset !== body.preset) {
          notice = `Not enough free memory for ${presetName(body.preset)}: ${presetName(d.suggested_preset)} was used.`;
          return submit(list.slice(i), { ...body, preset: d.suggested_preset, overrides: {} }, created, notice, reused);
        }
        if (e instanceof ApiError && (e.status === 409 || e.status === 507)) {
          setConflict({ status: e.status, detail: d, rest: list.slice(i), created });
          setBusy(false);
          return;
        }
        const msg = e instanceof ApiError ? String(e.detail) : String(e);
        setFiles((old) => old.map((x) => (x.file === p.file ? { ...x, error: msg } : x)));
      }
    }
    setBusy(false);
    if (created.length) navigate(`/jobs/${created[0]}`, { state: { notice, reused: reused.has(created[0]) } });
  }

  const ready = files.filter((f) => !f.error);
  const start = () => preset && submit(ready, { preset, overrides, force: false });

  return (
    <div className="page newrun">
      <h1>Extract text and tables from PDFs</h1>
      <label className={`dropzone big ${drag ? "over" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); addFiles(e.dataTransfer.files); }}>
        <input type="file" accept="application/pdf,.pdf" multiple data-testid="file-input"
          onChange={(e) => { addFiles(e.target.files); e.target.value = ""; }} />
        <strong>Drop PDFs here</strong>
        <span>or <u>choose files</u>{limits ? ` · up to ${limits.max_upload_mb} MB each` : ""} · nothing leaves this computer</span>
      </label>
      {files.length > 0 && (
        <ul className="files">
          {files.map((p, i) => (
            <li key={i} className={p.error ? "has-error" : ""}>
              <span className="name">{p.file.name}</span>
              <span className="muted">{p.pages ? `${p.pages} pages` : p.error ? "" : "…"}</span>
              {p.error && <span className="error">{p.error}</span>}
              <button type="button" className="small-btn" aria-label={`Remove ${p.file.name}`}
                onClick={() => setFiles((old) => old.filter((x) => x !== p))}>Remove</button>
            </li>
          ))}
        </ul>
      )}

      <section aria-label="What to extract">
        <div className="presets" role="radiogroup" aria-label="What to extract">
          {!presets && <p className="muted">Loading the choices…</p>}
          {presets && ORDER.map((name) => {
            const blocked = needs(name, setup);
            const est = presets[name].estimate_gb;
            const tight = typeof avail === "number" && avail < est;
            return (
              <label key={name} className={`preset ${preset === name ? "selected" : ""} ${blocked ? "disabled" : ""}`}>
                <input type="radio" name="preset" value={name} checked={preset === name} disabled={!!blocked}
                  onChange={() => { setPreset(name); setOverrides({}); }} />
                <strong>{presetName(name)}</strong>
                {setup?.recommended.preset === name && <span className="badge ok">Fits this computer</span>}
                <span className="small">{DESCRIBE[name]}</span>
                {tight && !blocked && <span className="small warn-text">may be short of memory</span>}
                {blocked && <span className="small muted">Not available: {blocked}</span>}
              </label>
            );
          })}
        </div>
        {setup && !setup.ollama.running && (
          <p className="notice small">The AI choices are off because Ollama is not running: only Quick (no AI) can be
            used. Start it with <Command text="ollama serve" /> or open the Ollama app, then <button type="button"
            className="small-btn" onClick={() => recheck()}>Check again</button></p>
        )}
        {setupError && <p className="error">Could not check this computer: {setupError}. Quick (no AI) still works.</p>}
      </section>

      <div className="actions extract">
        <button type="button" className="primary big" disabled={busy || !ready.length || !preset} onClick={start}>
          {busy ? "Starting…" : ready.length > 1 ? `Extract ${ready.length} PDFs` : "Extract"}
        </button>
        {!ready.length && <span className="muted small">Add a PDF first.</span>}
        {custom && <span className="badge">changed in More options</span>}
      </div>
      <p className="muted small">Table values and text always come from the PDF itself; the AI only summarises and
        describes.</p>

      <details className="panel more">
        <summary>More options</summary>
        {settings && (
          <div className="fields">
            <label>Language of the text <input value={settings.language} size={4} aria-label="Language"
              onChange={(e) => change("language", e.target.value.trim().toLowerCase())} /></label>
            <label>Read text in scanned pages <select value={settings.docling_ocr}
              onChange={(e) => change("docling_ocr", e.target.value)}>
              {[["auto", "when a page is scanned"], ["on", "always"], ["off", "never"]].map(([v, t]) =>
                <option key={v} value={v}>{t}</option>)}</select></label>
            <label>Scan reader <select value={settings.scan_ocr} onChange={(e) => change("scan_ocr", e.target.value)}>
              {[["paddle", "PaddleOCR"], ["docling", "built in"]].map(([v, t]) => <option key={v} value={v}>{t}</option>)}
            </select></label>
            <label><input type="checkbox" checked={settings.clean_scans}
              onChange={(e) => change("clean_scans", e.target.checked)} /> Straighten and clean scans</label>
            <label><input type="checkbox" checked={settings.ocr}
              onChange={(e) => change("ocr", e.target.checked)} /> Read text inside pictures</label>
            <label>AI check of tricky tables <select value={settings.table_llm}
              onChange={(e) => change("table_llm", e.target.value)}>
              {[["auto", "when unsure"], ["always", "every table"], ["off", "never"]].map(([v, t]) => (
                <option key={v} value={v} disabled={!settings.vision && v !== "off"}>{t}</option>))}</select>
              {!settings.vision && <span className="muted small"> needs Full (AI + pictures)</span>}</label>
          </div>
        )}
        <div className="panel-head">
          <h2>This computer</h2>
          <button type="button" className="small-btn" onClick={() => recheck()} disabled={checking}>
            {checking ? "Checking…" : "Check again"}</button>
        </div>
        {!setup && !setupError && <p className="muted">Checking this computer…</p>}
        {setup && <SetupPanel setup={setup} />}
      </details>

      {conflict && <MemoryDialog conflict={conflict} preset={preset!} onClose={() => {
        setConflict(null);
        if (conflict.created.length) navigate(`/jobs/${conflict.created[0]}`);
      }} onSuggested={() => submit(conflict.rest, {
        preset: conflict.detail.suggested_preset, overrides: conflict.detail.suggested_overrides || {}, force: false,
      }, conflict.created)} onForce={() => submit(conflict.rest, { preset: preset!, overrides, force: true },
        conflict.created)} />}
    </div>
  );
}

function SetupPanel({ setup }: { setup: Setup }) {
  const s = setup.system as Record<string, any>;
  return (
    <div className="setup small">
      <p className="machine">{s.ram_total_gb} GB memory, <strong>{s.ram_available_gb} GB free</strong> ·{" "}
        {s.disk_free_gb} GB free disk{s.on_battery === true ? " · on battery" : ""}</p>
      <div className="models" data-testid="models">
        {(["text", "vision"] as const).map((k) => (
          <p key={k}>{k === "text" ? "Text model" : "Vision model"}: <code>{setup.models[k].name}</code> ·{" "}
            <span className={setup.models[k].installed ? "ok-text" : "warn-text"}>
              {setup.models[k].installed ? "installed" : "missing"}</span></p>
        ))}
        <p>Ollama: <span className={setup.ollama.running ? "ok-text" : "warn-text"} data-testid="ollama-state">
          {setup.ollama.running ? "running" : "not running"}</span></p>
        {setup.ollama.running && setup.pull_commands.map((c) => (
          <p key={c} className="warn">Missing model: <Command text={c} /></p>
        ))}
        <p className="muted">The models are set in <code>pdf_extract/config.py</code>; restart the app after a change.</p>
      </div>
      {setup.warnings.filter((w) => !w.startsWith("Start Ollama")).map((w, i) => <p key={i} className="warn">{w}</p>)}
    </div>
  );
}

function MemoryDialog({ conflict, preset, onClose, onSuggested, onForce }: {
  conflict: Conflict; preset: string; onClose: () => void; onSuggested: () => void; onForce: () => void;
}) {
  const d = conflict.detail || {};
  if (conflict.status === 507) {
    return (
      <Dialog title="Not enough disk space" onClose={onClose}
        actions={<button type="button" onClick={onClose}>Back</button>}>
        <p>{typeof d === "string" ? d : d.message}</p>
      </Dialog>
    );
  }
  const lighter = d.suggested_overrides?.ocr === false
    ? `${presetName(d.suggested_preset)} without reading text in pictures` : presetName(d.suggested_preset);
  return (
    <Dialog title="Not enough free memory" onClose={onClose} actions={<>
      {d.suggested_preset && <button type="button" className="primary" onClick={onSuggested}>Use {lighter}</button>}
      <button type="button" onClick={onForce}>Start anyway</button>
      <button type="button" onClick={onClose}>Back</button>
    </>}>
      <p>About {d.available_gb} GB is free; {presetName(preset)} needs about {d.estimate_gb} GB, and no other
        choice fits as it is. Close other apps, use a lighter setting, or start anyway.</p>
      {String(d.message || "").includes("disk") && <p className="warn">{d.message}</p>}
      <p className="muted small"><strong>Start anyway</strong> is usually fine: if memory runs short, the run stops
        before its next step and keeps what it has written.</p>
    </Dialog>
  );
}
