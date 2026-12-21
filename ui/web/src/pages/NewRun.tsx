import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, api, Limits, presetName, Presets, Settings, Setup, STAGES } from "../api";
import { Command, Pipeline, PipeNode } from "../components";
import { pageCount } from "../pdf";

interface Picked { file: File; pages?: number; error?: string }
// body: what was sent, so the answer acts on that and not on the form as it is now
interface Body { preset: string; overrides: object; force: boolean }
interface Conflict { status: number; detail: any; rest: Picked[]; created: string[]; body: Body }
interface Optional { vision: boolean; llm: boolean }

// the two optional stages: 4 (vision model) and 6 (text model)
const SWITCH: Record<number, { key: keyof Optional; label: string }> = {
  4: { key: "vision", label: "Describe pictures and image charts with the vision model" },
  6: { key: "llm", label: "Summary and key facts with the text model" },
};

// the switches are the presets: none = fast, analysis = standard, both = full, vision alone = fast + vision
const MODES: { preset: string; o: Optional; hint: string }[] = [
  { preset: "fast", o: { vision: false, llm: false }, hint: "Text, tables, vector charts" },
  { preset: "standard", o: { vision: false, llm: true }, hint: "+ summary and key facts" },
  { preset: "full", o: { vision: true, llm: true }, hint: "+ pictures and image charts" }];
const presetOf = (o: Optional) => (o.llm ? (o.vision ? "full" : "standard") : "fast");
const extraOf = (o: Optional): Partial<Settings> => (o.vision && !o.llm ? { vision: true } : {});
const optionalOf = (preset: string): Optional => ({ vision: preset === "full", llm: preset !== "fast" });

function needs(key: keyof Optional, setup: Setup | null): string | null {
  if (!setup) return null;
  if (!setup.ollama.running) return "needs Ollama, which is not running";
  const m = key === "vision" ? setup.models.vision : setup.models.text;
  return m.installed ? null : `needs ${m.name}, not installed`;
}

export default function NewRun() {
  const navigate = useNavigate();
  const [setup, setSetup] = useState<Setup | null>(null);
  const [setupError, setSetupError] = useState("");
  const [checking, setChecking] = useState(false);
  const [presets, setPresets] = useState<Presets | null>(null);
  const [wanted, setWanted] = useState<Optional | null>(null);
  const [picked, setPicked] = useState(3);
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
      setWanted((w) => w ?? optionalOf(s.recommended.preset));
    } catch (e) {
      setSetupError(String(e));
      setWanted((w) => w ?? optionalOf("fast"));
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
    setConflict(null);
    picked.filter((p) => !p.error).forEach((p) =>
      pageCount(p.file)
        .then((n) => setFiles((old) => old.map((x) => (x.file === p.file ? { ...x, pages: n } : x))))
        .catch(() => setFiles((old) => old.map((x) => (x.file === p.file ? { ...x, error: "cannot be read as a PDF" } : x)))));
  };

  // a stage that cannot run here is off, whatever was asked
  const on: Optional | null = wanted && {
    vision: wanted.vision && !needs("vision", setup), llm: wanted.llm && !needs("llm", setup) };
  const preset = on ? presetOf(on) : null;
  const base = preset && presets ? { ...presets[preset].settings, ...extraOf(on!) } : null;
  // an override that needs the vision model goes when that stage is off (Ollama gone after Check again)
  const kept: Partial<Settings> = on && !on.vision ? (({ table_llm: _, ...rest }) => rest)(overrides) : overrides;
  const settings = base ? { ...base, ...kept } : null;
  const custom = Object.keys(kept).length > 0;
  const avail = setup?.system.ram_available_gb as number | string | undefined;
  // vision alone has no preset of its own; the server adds the models up, so: fast + (full - standard)
  const need = presets && on ? (on.vision && !on.llm
    ? +(presets.fast.estimate_gb + presets.full.estimate_gb - presets.standard.estimate_gb).toFixed(2)
    : presets[preset!].estimate_gb) : null;

  const change = <K extends keyof Settings>(key: K, value: Settings[K]) => {
    if (!base) return;
    setConflict(null);
    setOverrides((o) => {
      const next = { ...o, [key]: value };
      if (base[key] === value) delete next[key];
      return next;
    });
  };
  const pick = (o: Optional) => {
    setWanted(o);
    setOverrides({});
    setConflict(null);
  };
  const flip = (key: keyof Optional) => {
    setWanted((w) => w && { ...w, [key]: !on![key] });
    setOverrides({});           // as choosing another preset did: More options start again from the stages
    setConflict(null);
  };

  // one request per file, so a 422 lands on its own file. Not enough memory: a lighter preset that
  // fits is taken without asking; only when none fits is the question put
  async function submit(list: Picked[], body: Body,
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
        // only a plain preset is swapped without asking: with overrides (vision alone, More options) the
        // server's suggestion can switch on a model that was off, so the callout asks
        if (e instanceof ApiError && e.status === 409 && d?.suggested_preset && !Object.keys(d.suggested_overrides || {}).length
            && d.suggested_preset !== body.preset && !Object.keys(body.overrides).length) {
          notice = `Not enough free memory for ${presetName(body.preset)}: ${presetName(d.suggested_preset)} was used.`;
          return submit(list.slice(i), { ...body, preset: d.suggested_preset, overrides: {} }, created, notice, reused);
        }
        if (e instanceof ApiError && (e.status === 409 || e.status === 507)) {
          setConflict({ status: e.status, detail: d, rest: list.slice(i), created, body });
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
  const extra = on ? extraOf(on) : {};
  const start = () => preset && submit(ready, { preset, overrides: { ...extra, ...kept }, force: false });

  const nodes: PipeNode[] = STAGES.map((s, i) => {
    const step = i + 1;
    const sw = SWITCH[step];
    const active = !sw || (on ? on[sw.key] : false);
    return {
      step, name: s.name, meta: s.tool, optional: !!sw, selected: picked === step,
      state: sw ? (active ? "on" : "off") : "always", tag: sw ? (active ? "On" : "Off") : "Always",
      label: `${s.name}: ${sw ? (active ? "on" : "off") : "always runs"}`, onClick: () => setPicked(step),
    };
  });
  const stage = STAGES[picked - 1];
  const sw = SWITCH[picked];
  const blocked = sw ? needs(sw.key, setup) : null;
  const short = typeof avail === "number" && need != null && avail < need;

  return (
    <div className="page newrun">
      <div className="page-head">
        <div>
          <p className="eyebrow">New run · nothing leaves this computer</p>
          <h1>Build the pipeline, drop the PDFs</h1>
        </div>
        <div className="modes" role="group" aria-label="Mode">
          {MODES.map((m) => {
            const why = (m.o.llm && needs("llm", setup)) || (m.o.vision && needs("vision", setup));
            return (
              <button type="button" key={m.preset} data-testid={`mode-${m.preset}`}
                aria-pressed={!!on && on.vision === m.o.vision && on.llm === m.o.llm}
                disabled={!on || !!why} onClick={() => pick(m.o)}>
                <strong>{presetName(m.preset)}</strong>
                <span>{why ? `Off: ${why}` : m.hint}</span>
                {presets && <span className="num">{presets[m.preset].estimate_gb} GB</span>}
              </button>);
          })}
        </div>
        <div className="legend small">
          <span><i className="key solid" />Always runs</span>
          <span><i className="key dashed" />Optional, uses a model</span>
        </div>
      </div>

      <section className={`builder card-l ${drag ? "over" : ""}`} aria-label="Pipeline"
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDrag(false); }}
        onDrop={(e) => { e.preventDefault(); setDrag(false); addFiles(e.dataTransfer.files); }}>
        <Pipeline label="Pipeline stages" nodes={nodes}
          start={<label className="drop">
            <input type="file" accept="application/pdf,.pdf" multiple data-testid="file-input"
              onChange={(e) => { addFiles(e.target.files); e.target.value = ""; }} />
            <svg width="26" height="26" viewBox="0 0 28 28" aria-hidden><path d="M14 20V8M9 13l5-5 5 5M6 22h16"
              fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" /></svg>
            <strong>Drop PDFs</strong>
            <span>or <u>choose files</u></span>
          </label>}
          end={<div className="out">
            <strong>Output</strong>
            <code>document.md</code><code>document.json</code><code>tables/*.csv</code><code>charts/</code>
            <code>table_chunks.jsonl</code><code>text_chunks.jsonl</code>
          </div>} />

        {files.length > 0 && (
          <ul className="files">
            {files.map((p, i) => (
              <li key={i} className={p.error ? "has-error" : ""}>
                <span className="name">{p.file.name}</span>
                <span className="muted">{p.pages ? `${p.pages} pages` : p.error ? "" : "…"}</span>
                {p.error && <span className="error">{p.error}</span>}
                <button type="button" className="small-btn" aria-label={`Remove ${p.file.name}`}
                  onClick={() => { setFiles((old) => old.filter((x) => x !== p)); setConflict(null); }}>Remove</button>
              </li>
            ))}
          </ul>
        )}
        {!files.length && limits && <p className="muted small hint">Drop PDFs anywhere on this card · up to{" "}
          {limits.max_upload_mb} MB each · scanned pages are fine</p>}

        <div className="stage-detail" data-testid="stage-detail">
          <div className="what">
            <span className="eyebrow muted">Stage {picked} of 7</span>
            <h2>{stage.name}</h2>
            <p>{stage.what}</p>
            <div className="chips">{stage.writes.map((w) => <code key={w}>→ {w}</code>)}</div>
          </div>
          <div className="how">
            <div className="kv"><span>Runs on</span><strong>{picked === 4 && on?.vision
              ? `${setup?.models.vision.name ?? "vision model"} + PaddleOCR`
              : picked === 6 ? setup?.models.text.name ?? stage.tool : stage.tool}</strong></div>
            {sw ? (
              <>
                <button type="button" role="switch" className={`switch ${on?.[sw.key] ? "is-on" : ""}`}
                  aria-checked={!!on?.[sw.key]} disabled={!!blocked || !on} onClick={() => flip(sw.key)}>
                  <span className="track" aria-hidden><span className="thumb" /></span>{sw.label}
                </button>
                {blocked && <span className="small warn-text">Not available: {blocked}</span>}
              </>
            ) : <span className="muted small">Always runs: values come from the PDF itself.</span>}
          </div>
        </div>

        {conflict && <ConflictCallout conflict={conflict} onClose={() => {
          setConflict(null);
          if (conflict.created.length) navigate(`/jobs/${conflict.created[0]}`);
        }} onSuggested={() => submit(conflict.rest, {
          preset: conflict.detail.suggested_preset, overrides: conflict.detail.suggested_overrides || {}, force: false,
        }, conflict.created)} onForce={() => submit(conflict.rest, { ...conflict.body, force: true }, conflict.created)} />}

        <div className="builder-foot">
          <div className="need">
            <div className="need-line small">
              <span className="muted">This pipeline needs about</span>
              <strong className="num" data-testid="need">{need != null ? `${need} GB` : "…"}
                {typeof avail === "number" ? ` of ${avail} GB free` : ""}</strong>
            </div>
            <div className="meter" aria-hidden><span className={short ? "short" : ""}
              style={{ width: `${need != null && typeof avail === "number" ? Math.min(100, (need / avail) * 100) : 0}%` }} /></div>
            <span className={`small ${short ? "warn-text" : "muted"}`}>
              {short ? "More than is free now: switch a model stage off, close other apps, or start anyway."
                : preset ? `${presetName(custom || extra.vision ? "custom" : preset)}${custom ? " (changed in More options)" : ""}`
                : "Loading the choices…"}</span>
          </div>
          <div className="go">
            {!ready.length && <span className="muted small">Add a PDF first.</span>}
            <button type="button" className="primary big" disabled={busy || !ready.length || !preset || !!conflict}
              onClick={start}>
              {busy ? "Starting…" : ready.length > 1 ? `Extract ${ready.length} PDFs` : "Extract"}
            </button>
          </div>
        </div>
      </section>

      {setup && !setup.ollama.running && (
        <p className="notice small">The model stages are off because Ollama is not running: Images + charts and
          Analysis cannot be switched on. Start it with <Command text="ollama serve" /> or open the Ollama app,
          then <button type="button" className="small-btn" onClick={() => recheck()}>Check again</button></p>
      )}
      {setupError && <p className="error">Could not check this computer: {setupError}. The stages without a model
        still work.</p>}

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
              {!settings.vision && <span className="muted small"> needs the vision model (stage 4)</span>}</label>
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

// not enough memory or disk: said in place, above the Extract button
function ConflictCallout({ conflict, onClose, onSuggested, onForce }: {
  conflict: Conflict; onClose: () => void; onSuggested: () => void; onForce: () => void;
}) {
  const d = conflict.detail || {};
  if (conflict.status === 507) {
    return (
      <div className="callout bad" role="alert" data-testid="conflict">
        <strong>Not enough disk space</strong>
        <p>{typeof d === "string" ? d : d.message}</p>
        <div className="confirm-actions"><button type="button" onClick={onClose}>Back</button></div>
      </div>
    );
  }
  const custom = Object.keys(conflict.body.overrides).length > 0;
  // never offer a "lighter" choice that switches on the text model the user had off (vision alone → With summary)
  const offer = d.suggested_preset && !(optionalOf(d.suggested_preset).llm && !optionalOf(conflict.body.preset).llm);
  const lighter = d.suggested_overrides?.ocr === false
    ? `${presetName(d.suggested_preset)} without reading text in pictures` : presetName(d.suggested_preset);
  return (
    <div className="callout" role="alert" data-testid="conflict">
      <strong>Not enough free memory</strong>
      <p>About {d.available_gb} GB is free; {custom ? "this pipeline" : presetName(conflict.body.preset)} needs about
        {" "}{d.estimate_gb} GB{custom ? "" : ", and no other choice fits as it is"}. Close other apps, use a lighter
        setting, or start anyway.</p>
      {String(d.message || "").includes("disk") && <p className="warn">{d.message}</p>}
      <p className="muted small"><strong>Start anyway</strong> is usually fine: if memory runs short, the run stops
        before its next step and keeps what it has written.</p>
      <div className="confirm-actions">
        {offer && <button type="button" className="primary" onClick={onSuggested}>Use {lighter}</button>}
        <button type="button" onClick={onForce}>Start anyway</button>
        <button type="button" onClick={onClose}>Back</button>
      </div>
    </div>
  );
}
