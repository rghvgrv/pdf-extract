import { createContext, useContext, useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api, Engine, ENGINE_NAME, Job } from "../api";
import { Copy, Grid } from "../components";
import PdfViewer, { Box, PdfViewerHandle } from "../PdfViewer";

type BBox = number[] | null;
export interface TableEntry { tableNumber: number; pages: string; caption: string; columns: string[]; rows: number;
  confidence: string | null; flags?: string[]; llm?: { status?: string }; csv: string; json: string; source?: string;
  note?: string; bbox?: BBox; parts?: { page: number; bbox: BBox }[] }
interface ChartEntry { chartNumber: number; page: number; title: string; chartType: string; estimated: boolean;
  csv: string; json: string; image?: string; bbox?: BBox }
interface ImageEntry { file: string; page: number; status: string; kind: string | null; description: string;
  ocrText: string; title: string; bbox?: BBox }
export interface Doc { tables: TableEntry[]; charts: ChartEntry[]; images: ImageEntry[]; engine?: string;
  mineruVersion?: string; tier?: string }

const Eng = createContext<Engine>("docling");
interface DataFile { columns: string[]; data: Record<string, unknown>[]; spans?: number[][] | null;
  gridHeaderRows?: number }

export const tableBoxes = (t: TableEntry, kind = "table", label = `Table ${t.tableNumber}`): Box[] =>
  (t.parts?.length ? t.parts : [{ page: firstPage(t.pages), bbox: t.bbox ?? null }])
    .filter((p) => p.bbox).map((p, i) => ({ key: `table-${t.tableNumber}-${i}`, page: p.page, bbox: p.bbox!, kind, label }));
const chartBoxes = (c: ChartEntry): Box[] => (c.bbox ? [{ key: `chart-${c.chartNumber}`, page: c.page, bbox: c.bbox,
  kind: "chart", label: c.title || `Chart ${c.chartNumber}` }] : []);
const imageBoxes = (im: ImageEntry): Box[] => (im.bbox ? [{ key: `image-${im.file}`, page: im.page, bbox: im.bbox,
  kind: "image", label: `${im.kind ? im.kind.replace(/_/g, " ") : "image"} (page ${im.page})` }] : []);

// every box once: chart pictures and MinerU table crops are drawn as their chart or table
function docBoxes(doc: Doc): Box[] {
  const chartImages = new Set(doc.charts.map((c) => c.image));
  return [...doc.tables.flatMap((t) => tableBoxes(t)), ...doc.charts.flatMap(chartBoxes),
    ...doc.images.filter((im) => im.status === "ok" && im.kind !== "table" && !chartImages.has(im.file)).flatMap(imageBoxes)];
}
const cardId = (b: Box) => (b.kind === "table" ? `card-${b.key.replace(/-\d+$/, "")}` : `card-${b.key}`);

const TABS = ["Markdown", "Tables", "Charts", "Images", "Analysis"] as const;
type Tab = typeof TABS[number];

const firstPage = (pages: string) => parseInt(String(pages), 10) || 1;

export default function Results() {
  const { id = "" } = useParams();
  const [job, setJob] = useState<Job | null>(null);
  const [doc, setDoc] = useState<Doc | null>(null);
  const [files, setFiles] = useState<string[] | null>(null);
  const [tab, setTab] = useState<Tab>("Markdown");
  const [left, setLeft] = useState(45);
  const [eng, setEng] = useState<Engine>("docling");
  const [focus, setFocus] = useState("");
  const [params] = useSearchParams();
  const viewer = useRef<PdfViewerHandle>(null);
  const split = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api.job(id).then((j) => { setJob(j); if (j.engine === "mineru" || params.get("engine") === "mineru") setEng("mineru"); });
  }, [id]);
  useEffect(() => {
    if (!job) return;
    setDoc(null);
    setFiles(null);
    api.document<Doc>(id, eng).then(setDoc).catch(() => setDoc(null));
    api.files(id, eng).then(setFiles).catch(() => setFiles([]));
  }, [id, eng, job?.id]);

  const drag = (e: React.PointerEvent) => {
    const box = split.current?.getBoundingClientRect();
    if (!box) return;
    const move = (m: PointerEvent) => setLeft(Math.min(80, Math.max(20, ((m.clientX - box.left) / box.width) * 100)));
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    e.preventDefault();
  };
  const go = (n: number, flash?: Box[]) => viewer.current?.goToPage(n, flash);
  const open = (b: Box) => {
    setTab(b.kind === "table" ? "Tables" : b.kind === "chart" ? "Charts" : "Images");
    setFocus(cardId(b));
  };
  useEffect(() => {          // ?table=N from the Quality screen: open that card and outline the table
    const n = Number(params.get("table"));
    const t = doc?.tables.find((x) => x.tableNumber === n);
    if (!t) return;
    const b = tableBoxes(t);
    setTab("Tables");
    setFocus(`card-table-${n}`);
    go(firstPage(t.pages), b);
  }, [doc]);
  useEffect(() => {
    if (!focus) return;
    document.getElementById(focus)?.scrollIntoView({ block: "start" });
    const t = window.setTimeout(() => setFocus(""), 3000);
    return () => window.clearTimeout(t);
  }, [focus, tab]);

  if (!job) return <p className="muted">Loading…</p>;
  return (
    <div className="results">
      <header className="results-head">
        <div>
          <h1>{job.filename}</h1>
          <p className="muted"><Link to={`/jobs/${id}`}>Run details</Link>
            {job.status !== "done" && " · partial results: the run did not finish"}</p>
        </div>
        <div className="row">
          {job.engine === "both" && (
            <div className="switch" role="radiogroup" aria-label="Engine">
              {(["docling", "mineru"] as Engine[]).map((e) => (
                <button key={e} type="button" role="radio" aria-checked={eng === e} className={eng === e ? "on" : ""}
                  onClick={() => { setEng(e); if (e === "mineru" && (tab === "Charts" || tab === "Analysis")) setTab("Tables"); }}>
                  {ENGINE_NAME[e]}</button>))}
            </div>
          )}
          {job.engine === "both" && <Link className="button" to={`/jobs/${id}/compare`}>Compare tables</Link>}
          {doc && <Link className="button" to={`/jobs/${id}/quality${eng === "mineru" ? "?engine=mineru" : ""}`}>Quality</Link>}
          {doc && <Eng.Provider value={eng}><ExportMenu id={id} doc={doc} /></Eng.Provider>}
        </div>
      </header>
      {eng === "mineru" && doc?.mineruVersion && <p className="notice small">MinerU {doc.mineruVersion} · tier {doc.tier}:
        table values and text are read by MinerU models, not taken from the PDF's text layer.</p>}
      <div className="split" ref={split}>
        <div className="pane" style={{ width: `${left}%` }}>
          <PdfViewer ref={viewer} url={`/api/jobs/${id}/pdf`} boxes={doc ? docBoxes(doc) : []} onBox={open} />
        </div>
        <div className="handle" onPointerDown={drag} role="separator" aria-orientation="vertical"
          aria-label="Resize the panes" />
        <div className="pane right">
          <Eng.Provider value={eng}>
          {!doc ? <Partial id={id} files={files} /> : (
            <>
              <div className="tabs" role="tablist">
                {TABS.map((t) => (
                  <button key={t} type="button" role="tab" aria-selected={tab === t} className={tab === t ? "on" : ""}
                    onClick={() => setTab(t)}>{t}{t === "Tables" ? ` (${doc.tables.length})` : ""}
                    {t === "Charts" ? ` (${doc.charts.length})` : ""}</button>
                ))}
              </div>
              <div className="tab-body">
                {tab === "Markdown" && <MarkdownTab id={id} />}
                {tab === "Tables" && doc.tables.map((t) => <TableCard key={t.tableNumber} id={id} t={t} go={go}
                  focus={focus === `card-table-${t.tableNumber}`} />)}
                {tab === "Tables" && !doc.tables.length && <p className="muted">No tables found.</p>}
                {tab === "Charts" && doc.charts.map((c) => <ChartCard key={c.chartNumber} id={id} c={c} go={go}
                  focus={focus === `card-chart-${c.chartNumber}`} />)}
                {tab === "Charts" && !doc.charts.length && <p className="muted">
                  {eng === "mineru" ? "Not produced by MinerU." : "No charts found."}</p>}
                {tab === "Images" && <Images id={id} images={doc.images} go={go} focus={focus} />}
                {tab === "Analysis" && (eng === "mineru" ? <p className="muted">Not produced by MinerU.</p> : <Analysis id={id} />)}
              </div>
            </>
          )}
          </Eng.Provider>
        </div>
      </div>
    </div>
  );
}

function ExportMenu({ id, doc }: { id: string; doc: Doc }) {
  const eng = useContext(Eng);
  const f = (p: string) => api.file(id, p, eng);
  return (
    <details className="menu">
      <summary className="button">Export</summary>
      <div className="menu-items">
        <a href={`/api/jobs/${id}/export.zip`} download>Download zip</a>
        {["document.md", "document.json", "analysis.json", "table_chunks.jsonl"].map((p) => (
          <a key={p} href={f(p)} download>{p}</a>))}
        {doc.tables.map((t) => <a key={t.csv} href={f(t.csv)} download>{t.csv}</a>)}
        {doc.charts.map((c) => <a key={c.csv} href={f(c.csv)} download>{c.csv}</a>)}
      </div>
    </details>
  );
}

function Partial({ id, files }: { id: string; files: string[] | null }) {
  const eng = useContext(Eng);
  if (files === null) return <p className="muted">Loading…</p>;
  if (!files.length) return <p className="muted">The run stopped before it wrote any files.</p>;
  return (
    <div className="tab-body">
      <p>The run stopped before <code>document.json</code> was written. Files written so far:</p>
      <ul>{files.map((p) => <li key={p}><a href={api.file(id, p, eng)} target="_blank" rel="noreferrer">{p}</a></li>)}</ul>
    </div>
  );
}

function MarkdownTab({ id }: { id: string }) {
  const eng = useContext(Eng);
  const [text, setText] = useState<string | null>(null);
  const [raw, setRaw] = useState(false);
  useEffect(() => { api.text(id, "document.md", eng).then(setText).catch(() => setText("")); }, [id, eng]);
  if (text === null) return <p className="muted">Loading…</p>;
  return (
    <div>
      <div className="row">
        <label><input type="checkbox" checked={raw} onChange={(e) => setRaw(e.target.checked)} /> Raw text</label>
        <Copy text={text} />
      </div>
      {raw ? <pre className="raw">{text}</pre> : (
        <div className="markdown">
          <ReactMarkdown remarkPlugins={[remarkGfm]} components={{
            img: ({ src, alt }) => <img alt={alt || ""} src={typeof src === "string" && !/^[a-z]+:|^\//i.test(src)
              ? api.file(id, src, eng) : src} />,
          }}>{text}</ReactMarkdown>
        </div>
      )}
    </div>
  );
}

function useData(id: string, path: string) {
  const eng = useContext(Eng);
  const [data, setData] = useState<DataFile | null>(null);
  useEffect(() => { api.json<DataFile>(id, path, eng).then(setData).catch(() => undefined); }, [id, path, eng]);
  return data;
}

type Go = (n: number, flash?: Box[]) => void;

// Spans are in grid coordinates; grid rows and data rows can differ (joined wrapped lines, removed
// group rows, an added Group column), so the marks are approximate, never exact (ui/NOTES.md, M1).
function spanMarks(d: DataFile | null) {
  const marks = new Set<string>();
  for (const [r, c, rs, cs] of d?.spans ?? []) {
    for (let i = 0; i < rs; i++) for (let j = 0; j < cs; j++) {
      const row = r + i - (d?.gridHeaderRows ?? 0);
      if (row >= 0) marks.add(`${row},${c + j}`);
    }
  }
  return marks;
}

function TableCard({ id, t, go, focus }: { id: string; t: TableEntry; go: Go; focus: boolean }) {
  const eng = useContext(Eng);
  const data = useData(id, t.json);
  const marks = spanMarks(data);
  const merged = /[-,]/.test(String(t.pages));
  const llm = t.llm?.status && t.llm.status !== "not needed";
  return (
    <article className={`card${focus ? " focus" : ""}`} data-testid="table-card" id={`card-table-${t.tableNumber}`}>
      <header>
        <strong>Table {t.tableNumber} · page{merged ? "s" : ""} {t.pages} · {t.rows} × {t.columns.length}</strong>
        {t.confidence ? <span className={`badge conf-${t.confidence}`}>{t.confidence}</span>
          : <span className="badge">{t.note || "values read by MinerU models"}</span>}
        {merged && <span className="badge">merged across pages</span>}
        {llm && <span className="badge">layout checked by LLM</span>}
        {data && data.spans === null && <span className="badge" title="This table has no grid to read merged cells from">
          merged cells unknown</span>}
        {data && !!data.spans?.length && <span className="badge" data-testid="span-badge"
          title="Positions are approximate: grid rows can differ from data rows (joined wrapped lines, removed group rows)">
          {data.spans.length} merged cell{data.spans.length > 1 ? "s" : ""}, approximate positions</span>}
      </header>
      {t.caption && <p className="caption">{t.caption}</p>}
      {data ? <Grid columns={data.columns} rows={data.data} marks={marks} /> : <p className="muted">Loading…</p>}
      <div className="row">
        <button type="button" className="small-btn" onClick={() => go(firstPage(t.pages), tableBoxes(t))}>Go to page</button>
        <a className="small-btn button" href={api.file(id, t.csv, eng)} download>Download CSV</a>
      </div>
    </article>
  );
}

function ChartCard({ id, c, go, focus }: { id: string; c: ChartEntry; go: Go; focus: boolean }) {
  const eng = useContext(Eng);
  const data = useData(id, c.json);
  return (
    <article className={`card${focus ? " focus" : ""}`} id={`card-chart-${c.chartNumber}`}>
      <header>
        <strong>{c.title || `Chart ${c.chartNumber}`}</strong>
        <span className="badge">{c.chartType.replace(/_/g, " ")}</span>
        <span className="muted small">page {c.page}</span>
        {c.estimated && <span className="badge conf-medium">estimated</span>}
      </header>
      {data ? <Grid columns={data.columns} rows={data.data} /> : <p className="muted">Loading…</p>}
      <div className="row">
        <button type="button" className="small-btn" onClick={() => go(c.page, chartBoxes(c))}>Go to page</button>
        <a className="small-btn button" href={api.file(id, c.csv, eng)} download>Download CSV</a>
      </div>
    </article>
  );
}

function Images({ id, images, go, focus }: { id: string; images: ImageEntry[]; go: Go; focus: string }) {
  const eng = useContext(Eng);
  const shown = images.filter((i) => i.file && i.status === "ok");
  if (!shown.length) return <p className="muted">No images kept.</p>;
  return (
    <div className="images">
      {shown.map((im) => (
        <figure key={im.file} className={`card${focus === `card-image-${im.file}` ? " focus" : ""}`} id={`card-image-${im.file}`}>
          <a href={api.file(id, im.file, eng)} target="_blank" rel="noreferrer" title="Open full size">
            <img src={api.file(id, im.file, eng)} alt={im.title || im.description || im.file} loading="lazy" />
          </a>
          <figcaption className="small">
            <strong>{im.kind ? im.kind.replace(/_/g, " ") : "image"}</strong> · page {im.page}
            {im.description && <p>{im.description}</p>}
            {im.ocrText && <p className="muted">OCR: {im.ocrText.slice(0, 200)}</p>}
            <button type="button" className="small-btn" onClick={() => go(im.page, imageBoxes(im))}>Go to page</button>
          </figcaption>
        </figure>
      ))}
    </div>
  );
}

function Analysis({ id }: { id: string }) {
  const eng = useContext(Eng);
  const [a, setA] = useState<Record<string, any> | null | undefined>(undefined);
  useEffect(() => { api.json<Record<string, any>>(id, "analysis.json", eng).then(setA).catch(() => setA(null)); }, [id, eng]);
  if (a === undefined) return <p className="muted">Loading…</p>;
  if (!a || !Object.keys(a).length || a.error) {
    return <p className="muted">Not available: the text model was off for this run, or it failed.</p>;
  }
  return (
    <div className="analysis">
      {a.title && <h2>{a.title}</h2>}
      <p className="muted">{[a.documentType, a.issuer, a.date].filter(Boolean).join(" · ")}</p>
      {a.summary && <p>{a.summary}</p>}
      {Array.isArray(a.keyFacts) && a.keyFacts.length > 0 && (
        <table className="grid">
          <thead><tr><th>Field</th><th>Value</th><th>Pages</th></tr></thead>
          <tbody>{a.keyFacts.map((k: any, i: number) => (
            <tr key={i}><td>{k.field}</td><td>{k.value}</td><td>{(k.pages || []).join(", ")}</td></tr>))}</tbody>
        </table>
      )}
    </div>
  );
}
