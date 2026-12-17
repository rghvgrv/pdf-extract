import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, api, Presets, Settings, Setup, title } from "../api";
import { Command, Dialog } from "../components";
import { pageCount } from "../pdf";

interface Picked { file: File; pages?: number; error?: string }
interface Conflict { status: number; detail: any; rest: Picked[]; created: string[] }

const DESCRIBE: Record<string, string> = {
  fast: "Text, tables and vector charts. No LLM, no vision model.",
  standard: "Fast plus the text model: summary and key facts.",
  full: "Standard plus the vision model: pictures, raster charts, table layout checks.",
};

function needs(preset: string, setup: Setup | null): string | null {
  if (!setup || preset === "fast") return null;
  if (!setup.ollama.running) return "Ollama is not running";
  const missing = [setup.models.text, ...(preset === "full" ? [setup.models.vision] : [])]
    .filter((m) => !m.installed).map((m) => m.name);
  return missing.length ? `${missing.join(", ")} not installed` : null;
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
  const [engine, setEngine] = useState("docling");
  const [tier, setTier] = useState<string | null>(null);

  const recheck = async (again = false) => {
    setChecking(true);
    try {
      const s = await api.setup(again);
      setTier((t) => t ?? s.recommended.mineru_tier);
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
    api.presets().then(setPresets);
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

  // one request per file, so a 422 lands on its own file
  async function submit(list: Picked[], body: object, created: string[] = []) {
    setBusy(true);
    setConflict(null);
    for (let i = 0; i < list.length; i++) {
      const p = list[i];
      try {
        const jobs = await api.submit(p.file, { engine, mineru_tier: tier ?? "basic", ...body });
        created.push(jobs[0].id);
        setFiles((old) => old.filter((x) => x.file !== p.file));
      } catch (e) {
        if (e instanceof ApiError && (e.status === 409 || e.status === 507)) {
          setConflict({ status: e.status, detail: e.detail, rest: list.slice(i), created });
          setBusy(false);
          return;
        }
        const msg = e instanceof ApiError ? String(e.detail) : String(e);
        setFiles((old) => old.map((x) => (x.file === p.file ? { ...x, error: msg } : x)));
      }
    }
    setBusy(false);
    if (created.length) navigate(`/jobs/${created[0]}`);
  }

  const ready = files.filter((f) => !f.error);
  const start = () => preset && submit(ready, { preset, overrides, force: false });

  return (
    <div className="page newrun">
      <section className="panel" aria-label="Setup">
        <div className="panel-head">
          <h2>This machine</h2>
          <button type="button" onClick={() => recheck(true)} disabled={checking}>{checking ? "Checking…" : "Recheck"}</button>
        </div>
        {setupError && <p className="error">Setup check failed: {setupError}</p>}
        {!setup && !setupError && <p className="muted">Checking the machine…</p>}
        {setup && <SetupPanel setup={setup} />}
      </section>

      <section className="panel" aria-label="Upload">
        <h2>PDFs</h2>
        <label className={`dropzone ${drag ? "over" : ""}`}
          onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
          onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); addFiles(e.dataTransfer.files); }}>
          <input type="file" accept="application/pdf,.pdf" multiple data-testid="file-input"
            onChange={(e) => { addFiles(e.target.files); e.target.value = ""; }} />
          <span>Drop PDFs here, or <u>choose files</u></span>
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
      </section>

      <section className="panel" aria-label="Settings">
        <h2>Settings {custom && <span className="badge">Custom</span>}</h2>
        <EngineChoice setup={setup} engine={engine} setEngine={setEngine} tier={tier ?? "basic"} setTier={setTier}
          avail={typeof avail === "number" ? avail : null} />
        {engine === "mineru" && <p className="muted small">Presets apply to the Docling part; this run has none.</p>}
        <div className="presets" role="radiogroup" aria-label="Preset">
          {presets && ["fast", "standard", "full"].map((name) => {
            const blocked = needs(name, setup);
            const est = presets[name].estimate_gb;
            const tight = typeof avail === "number" && avail < est;
            return (
              <label key={name} className={`preset ${preset === name ? "selected" : ""} ${blocked ? "disabled" : ""}`}>
                <input type="radio" name="preset" value={name} checked={preset === name} disabled={!!blocked}
                  onChange={() => { setPreset(name); setOverrides({}); }} />
                <strong>{title(name)}</strong>
                {setup?.recommended.preset === name && <span className="badge ok">Recommended</span>}
                <span className="small">{DESCRIBE[name]}</span>
                <span className={`small ${tight ? "warn-text" : "muted"}`}>
                  needs about {est} GB{typeof avail === "number" ? ` · ${avail} GB available` : ""}
                  {tight ? " · may not fit" : ""}
                </span>
                {blocked && <span className="small error">Unavailable: {blocked}</span>}
              </label>
            );
          })}
        </div>
        {settings && (
          <details className="advanced">
            <summary>Advanced</summary>
            <div className="fields">
              <label>Language <input value={settings.language} size={4}
                onChange={(e) => change("language", e.target.value.trim().toLowerCase())} /></label>
              <label>Docling OCR <select value={settings.docling_ocr} onChange={(e) => change("docling_ocr", e.target.value)}>
                {["auto", "on", "off"].map((v) => <option key={v}>{v}</option>)}</select></label>
              <label>Scan OCR engine <select value={settings.scan_ocr} onChange={(e) => change("scan_ocr", e.target.value)}>
                {["paddle", "docling"].map((v) => <option key={v}>{v}</option>)}</select></label>
              <label><input type="checkbox" checked={settings.clean_scans}
                onChange={(e) => change("clean_scans", e.target.checked)} /> Scan cleanup</label>
              <label><input type="checkbox" checked={settings.ocr}
                onChange={(e) => change("ocr", e.target.checked)} /> Picture OCR</label>
              <label>Table LLM <select value={settings.table_llm} onChange={(e) => change("table_llm", e.target.value)}>
                {["auto", "always", "off"].map((v) => (
                  <option key={v} disabled={!settings.vision && v !== "off"}>{v}</option>))}</select>
                {!settings.vision && <span className="muted small"> needs the vision model (Full)</span>}</label>
            </div>
          </details>
        )}
        <p className="muted small">The LLM never writes table values or extracted text: they always come from the PDF itself.</p>
        <div className="actions">
          <button type="button" className="primary" disabled={busy || !ready.length || !preset} onClick={start}>
            {busy ? "Starting…" : ready.length > 1 ? `Start ${ready.length} runs` : "Start"}
          </button>
        </div>
      </section>

      {conflict && <MemoryDialog conflict={conflict} preset={preset!} onClose={() => {
        setConflict(null);
        if (conflict.created.length) navigate(`/jobs/${conflict.created[0]}`);
      }} onSuggested={() => submit(conflict.rest, {
        preset: conflict.detail.suggested_preset, overrides: conflict.detail.suggested_overrides || {}, force: false,
      }, conflict.created)} onForce={() => submit(conflict.rest, { preset, overrides, force: true }, conflict.created)} />}
    </div>
  );
}

function SetupPanel({ setup }: { setup: Setup }) {
  const s = setup.system as Record<string, any>;
  const gpus = Array.isArray(s.gpus) ? s.gpus.join(", ") : s.gpus;
  const r = setup.recommended;
  return (
    <div className="setup">
      <p className="machine">
        {s.cpu_name} · {s.ram_total_gb} GB RAM, <strong>{s.ram_available_gb} GB available</strong> · GPU: {gpus}
        {" "}· {s.disk_free_gb} GB free disk{s.on_battery === true ? " · on battery" : ""}
      </p>
      <p><strong>Recommended for this machine:</strong> engine {title(r.engine)}, preset {title(r.preset)},
        MinerU tier {r.mineru_tier}</p>
      <ul className="reasons small">{setup.reasons.map((x, i) => <li key={i}>{x}</li>)}</ul>
      <div className="models" data-testid="models">
        {(["text", "vision"] as const).map((k) => (
          <p key={k}>{k === "text" ? "Text model" : "Vision model"}: <code>{setup.models[k].name}</code> ·{" "}
            <span className={setup.models[k].installed ? "ok-text" : "warn-text"}>
              {setup.models[k].installed ? "installed" : "missing"}</span></p>
        ))}
        <p>Ollama: <span className={setup.ollama.running ? "ok-text" : "warn-text"} data-testid="ollama-state">
          {setup.ollama.running ? "running" : "not running"}</span></p>
        {!setup.ollama.running && (
          <p className="warn">Ollama is not running, so only Fast can be used. Start it with <Command text="ollama serve" />
            {" "}or open the Ollama app.</p>
        )}
        {setup.ollama.running && setup.pull_commands.map((c) => (
          <p key={c} className="warn">Missing model: <Command text={c} /></p>
        ))}
        <p className="muted small">Models are set in <code>pdf_extract/config.py</code> (TEXT_MODEL, VISION_MODEL);
          restart the app after changing them.</p>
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
    ? `${title(d.suggested_preset)} without picture OCR` : title(d.suggested_preset);
  return (
    <Dialog title="This run may not fit in memory" onClose={onClose} actions={<>
      <button type="button" className="primary" onClick={onSuggested}>Use {lighter}</button>
      <button type="button" onClick={onForce}>Start anyway</button>
      <button type="button" onClick={onClose}>Back</button>
    </>}>
      <p>About {d.available_gb} GB is available; {title(preset)} needs about {d.estimate_gb} GB.
        Close other apps, or use a lighter preset.</p>
      {String(d.message || "").includes("disk") && <p className="warn">{d.message}</p>}
      <p className="muted small">The estimate is cautious until this machine has finished 3 runs with a preset; after
        that it comes from measured memory. <strong>Start anyway</strong> is usually fine: a run that gets short of
        memory stops at the next stage and keeps the files it has written.</p>
    </Dialog>
  );
}

const TIERS: [string, string][] = [["flash", "Flash: PDF text only, no models"],
  ["basic", "Basic: small models for OCR, formulas, tables (2 GB)"],
  ["standard", "Standard: basic + a 1.2B document model (8 GB, slow on CPU)"],
  ["advanced", "Advanced: standard with more compute (8 GB, slow on CPU)"]];

function EngineChoice({ setup, engine, setEngine, tier, setTier, avail }: {
  setup: Setup | null; engine: string; setEngine: (e: string) => void; tier: string; setTier: (t: string) => void;
  avail: number | null;
}) {
  const m = setup?.mineru;
  const ready = !!m?.installed;
  const tierOff = (t: string) => {
    const models = t === "flash" ? true : m?.models_ok?.[t === "advanced" ? "standard" : t];
    if (!models) return "models missing";
    if ((t === "standard" || t === "advanced") && avail !== null && avail < 8) return "needs 8 GB free";
    return "";
  };
  return (
    <div className="engine">
      <div className="row" role="radiogroup" aria-label="Engine">
        <strong>Engine</strong>
        {[["docling", "Docling"], ["mineru", "MinerU"], ["both", "Both (compare)"]].map(([v, label]) => (
          <label key={v} className={!ready && v !== "docling" ? "disabled" : ""}>
            <input type="radio" name="engine" value={v} checked={engine === v} disabled={!ready && v !== "docling"}
              onChange={() => setEngine(v)} /> {label}
          </label>
        ))}
        {ready && (
          <label>MinerU tier{" "}
            <select value={tier} onChange={(e) => setTier(e.target.value)} disabled={engine === "docling"}
              aria-label="MinerU tier">
              {TIERS.map(([v, text]) => <option key={v} value={v} disabled={!!tierOff(v)}>
                {text}{tierOff(v) ? ` · ${tierOff(v)}` : ""}</option>)}
            </select>
          </label>
        )}
      </div>
      {m && !ready && (
        <div className="warn small" data-testid="mineru-install">
          <p>MinerU is not installed, so only Docling can be used. To add it:</p>
          {m.install_commands.map((c) => <p key={c}><Command text={c} /></p>)}
        </div>
      )}
      {ready && <p className="muted small">MinerU {m!.version}. Its table values are read by its own models;
        Docling's come from the PDF's text layer.</p>}
    </div>
  );
}
