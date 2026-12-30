import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api, Job, STAGES } from "../api";
import { Copy, Grid, Pipeline, PipeNode } from "../components";
import PdfViewer, { Box, PdfViewerHandle } from "../PdfViewer";

type BBox = number[] | null;
export interface TableEntry { tableNumber: number; pages: string; caption: string; columns: string[]; rows: number;
  confidence: string | null; flags?: string[]; llm?: { status?: string }; csv: string; json: string; source?: string;
  note?: string; bbox?: BBox; parts?: { page: number; bbox: BBox }[]; layout?: string }
interface ChartEntry { chartNumber: number; page: number; title: string; chartType: string; estimated: boolean;
  csv: string; json: string; image?: string; bbox?: BBox }
interface ImageEntry { file: string; page: number; status: string; kind: string | null; description: string;
  ocrText: string; title: string; bbox?: BBox }
export interface Doc { tables: TableEntry[]; charts: ChartEntry[]; images: ImageEntry[];
  quality?: { textRetention: number | null; toCheck: { what: string; why: string }[] } }

interface DataFile { columns: string[]; data: Record<string, unknown>[]; spans?: number[][] | null;
  gridHeaderRows?: number }

export const tableBoxes = (t: TableEntry, kind = "table", label = `Table ${t.tableNumber}`): Box[] =>
  (t.parts?.length ? t.parts : [{ page: firstPage(t.pages), bbox: t.bbox ?? null }])
    .filter((p) => p.bbox).map((p, i) => ({ key: `table-${t.tableNumber}-${i}`, page: p.page, bbox: p.bbox!, kind, label }));
const chartBoxes = (c: ChartEntry): Box[] => (c.bbox ? [{ key: `chart-${c.chartNumber}`, page: c.page, bbox: c.bbox,
  kind: "chart", label: c.title || `Chart ${c.chartNumber}` }] : []);
const imageBoxes = (im: ImageEntry): Box[] => (im.bbox ? [{ key: `image-${im.file}`, page: im.page, bbox: im.bbox,
  kind: "image", label: `${im.kind ? im.kind.replace(/_/g, " ") : "image"} (page ${im.page})` }] : []);

// every box once: chart pictures are drawn as their chart
function docBoxes(doc: Doc): Box[] {
  const chartImages = new Set(doc.charts.map((c) => c.image));
  return [...doc.tables.flatMap((t) => tableBoxes(t)), ...doc.charts.flatMap(chartBoxes),
    ...doc.images.filter((im) => im.status === "ok" && !chartImages.has(im.file)).flatMap(imageBoxes)];
}
const cardId = (b: Box) => (b.kind === "table" ? `card-${b.key.replace(/-\d+$/, "")}` : `card-${b.key}`);

const TABS = ["Summary", "Markdown", "Tables", "Charts", "Images", "Analysis", "Rebuild"] as const;
type Tab = typeof TABS[number];

const firstPage = (pages: string) => parseInt(String(pages), 10) || 1;

// the run as a pipeline: what each stage found; a stage with a tab opens it
function trace(job: Job, doc: Doc, tab: Tab, setTab: (t: Tab) => void): PipeNode[] {
  const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? "" : "s"}`;
  const kept = doc.quality?.textRetention;
  const found: [string, Tab | null][] = [
    [job.pages == null ? "read" : plural(job.pages, "page"), null],
    ["text cleaned", null],
    [plural(doc.tables.length, "table"), "Tables"],
    [`${plural(doc.charts.length, "chart")} · ${plural(doc.images.length, "image")}`, "Charts"],
    ["document.md", "Markdown"],
    [job.settings.llm ? "summary, key facts" : "off in this run", "Analysis"],
    [kept == null ? "self-check" : `${kept} % kept`, "Summary"],
  ];
  const reached = job.status === "done" ? 8 : job.current_step ?? 1;
  return STAGES.map((st, i) => {
    const [meta, to] = found[i];
    const step = i + 1;
    return {
      step, name: st.name, meta, selected: !!to && tab === to,
      state: step === 6 && !job.settings.llm ? "skipped" : step < reached ? "done" : "waiting",
      onClick: to ? () => setTab(to) : undefined, label: to ? `${st.name}: ${meta}, open ${to}` : undefined,
    };
  });
}

export default function Results() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const [job, setJob] = useState<Job | null>(null);
  const [doc, setDoc] = useState<Doc | null>(null);
  const [files, setFiles] = useState<string[] | null>(null);
  const [tab, setTab] = useState<Tab>("Summary");
  const [left, setLeft] = useState(45);
  const [focus, setFocus] = useState("");
  const [params] = useSearchParams();
  const viewer = useRef<PdfViewerHandle>(null);
  const split = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api.job(id).then(setJob);
  }, [id]);
  useEffect(() => {
    if (!job) return;
    setDoc(null);
    setFiles(null);
    api.document<Doc>(id).then(setDoc).catch(() => setDoc(null));
    api.files(id).then(setFiles).catch(() => setFiles([]));
  }, [id, job?.id]);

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

  if (!job) return <p className="muted page">Loading…</p>;
  return (
    <div className="results">
      <header className="results-head">
        <div>
          <h1>{job.filename}</h1>
          <p className="muted"><Link to={`/jobs/${id}`}>How the run went</Link>
            {job.status !== "done" && " · partial results: the run did not finish"}</p>
        </div>
        <div className="row">
          {doc && <Link className="button" to={`/jobs/${id}/quality`}>How good is it?</Link>}
          {doc && <ExportMenu id={id} doc={doc} />}
          {job.status === "done" && <button type="button" title="Extract this PDF again, with the same settings"
            onClick={async () => navigate(`/jobs/${(await api.retry(id)).id}`)}>Run again</button>}
        </div>
      </header>
      {doc && <Pipeline compact label="What each stage found" nodes={trace(job, doc, tab, setTab)} />}
      <div className="split" ref={split}>
        <div className="pane" style={{ width: `${left}%` }}>
          <PdfViewer ref={viewer} url={`/api/jobs/${id}/pdf`} boxes={doc ? docBoxes(doc) : []} onBox={open} />
        </div>
        <div className="handle" onPointerDown={drag} role="separator" aria-orientation="vertical"
          aria-label="Resize the panes" />
        <div className="pane right">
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
                {tab === "Summary" && <Summary doc={doc} show={(n) => {
                  const t = doc.tables.find((x) => x.tableNumber === n);
                  setTab("Tables");
                  setFocus(`card-table-${n}`);
                  if (t) go(firstPage(t.pages), tableBoxes(t));
                }} go={go} />}
                {tab === "Markdown" && <MarkdownTab id={id} />}
                {tab === "Tables" && doc.tables.map((t) => <TableCard key={t.tableNumber} id={id} t={t} go={go}
                  focus={focus === `card-table-${t.tableNumber}`} />)}
                {tab === "Tables" && !doc.tables.length && <p className="muted">No tables found.</p>}
                {tab === "Charts" && doc.charts.map((c) => <ChartCard key={c.chartNumber} id={id} c={c} go={go}
                  focus={focus === `card-chart-${c.chartNumber}`} />)}
                {tab === "Charts" && !doc.charts.length && <p className="muted">No charts found.</p>}
                {tab === "Images" && <Images id={id} images={doc.images} go={go} focus={focus} />}
                {tab === "Analysis" && <Analysis id={id} />}
                {tab === "Rebuild" && <Rebuild id={id} go={go} />}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

// what the run found, and the list of things worth a look: a click opens the table and its page
function Summary({ doc, show, go }: { doc: Doc; show: (table: number) => void; go: Go }) {
  const check = doc.quality?.toCheck ?? [];
  const n = (k: number, one: string) => `${k} ${one}${k === 1 ? "" : "s"}`;
  const tablesToCheck = new Set(check.map((c) => Number(/table (\d+)/.exec(c.what)?.[1])).filter(Boolean));
  const pictures = doc.images.filter((im) => im.status === "ok").length;
  const kept = doc.quality?.textRetention;
  return (
    <div className="summary-tab">
      <p className="headline" data-testid="summary-line">
        {n(doc.tables.length, "table")}{tablesToCheck.size ? `, ${tablesToCheck.size} need${tablesToCheck.size === 1 ? "s" : ""} a look` : ""}
        {" · "}{n(doc.charts.length, "chart")} · {n(pictures, "picture")}
        {kept != null && ` · ${kept} % of the text kept`}</p>
      {check.length ? (
        <>
          <h2>Worth a look ({check.length})</h2>
          <ul className="to-check" data-testid="summary-to-check">{check.map((c, i) => {
            const table = Number(/table (\d+)/.exec(c.what)?.[1]);
            const page = Number(/page (\d+)/.exec(c.what)?.[1]);
            return (
              <li key={i}>
                <button type="button" className="link" disabled={!table && !page}
                  onClick={() => (table ? show(table) : go(page))}>{c.what}</button>: {c.why}
              </li>);
          })}</ul>
        </>
      ) : <p className="ok-text">Nothing needs a look.</p>}
      <p className="muted small">The PDF is on the left: click a box on it to open what was read from there.</p>
    </div>
  );
}

function ExportMenu({ id, doc }: { id: string; doc: Doc }) {
  const f = (p: string) => api.file(id, p);
  return (
    <details className="menu">
      <summary className="button">Export</summary>
      <div className="menu-items">
        <a href={`/api/jobs/${id}/export.zip`} download>Download zip</a>
        {["document.md", "document.json", "analysis.json", "table_chunks.jsonl", "text_chunks.jsonl"].map((p) => (
          <a key={p} href={f(p)} download>{p}</a>))}
        {doc.tables.map((t) => <a key={t.csv} href={f(t.csv)} download>{t.csv}</a>)}
        {doc.charts.map((c) => <a key={c.csv} href={f(c.csv)} download>{c.csv}</a>)}
      </div>
    </details>
  );
}

function Partial({ id, files }: { id: string; files: string[] | null }) {
  if (files === null) return <p className="muted">Loading…</p>;
  if (!files.length) return <p className="muted">The run stopped before it wrote any files.</p>;
  return (
    <div className="tab-body">
      <p>The run stopped before <code>document.json</code> was written. Files written so far:</p>
      <ul>{files.map((p) => <li key={p}><a href={api.file(id, p)} target="_blank" rel="noreferrer">{p}</a></li>)}</ul>
    </div>
  );
}

function MarkdownTab({ id }: { id: string }) {
  const [text, setText] = useState<string | null>(null);
  const [raw, setRaw] = useState(false);
  useEffect(() => { api.text(id, "document.md").then(setText).catch(() => setText("")); }, [id]);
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
              ? api.file(id, src) : src} />,
          }}>{text}</ReactMarkdown>
        </div>
      )}
    </div>
  );
}

function useData(id: string, path: string) {
  const [data, setData] = useState<DataFile | null>(null);
  useEffect(() => { api.json<DataFile>(id, path).then(setData).catch(() => undefined); }, [id, path]);
  return data;
}

type Go = (n: number, flash?: Box[]) => void;

// Spans are in grid coordinates; grid rows and data rows can differ (joined wrapped lines, removed
// group rows, an added Group column), so the marks are approximate, never exact.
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
  const data = useData(id, t.json);
  const marks = spanMarks(data);
  const merged = /[-,]/.test(String(t.pages));
  const llm = t.llm?.status && t.llm.status !== "not needed";
  return (
    <article className={`card${focus ? " focus" : ""}`} data-testid="table-card" id={`card-table-${t.tableNumber}`}>
      <header>
        <strong>Table {t.tableNumber} · page{merged ? "s" : ""} {t.pages} · {t.rows} × {t.columns.length}</strong>
        {t.confidence && <span className={`badge conf-${t.confidence}`}>{t.confidence}</span>}
        {merged && <span className="badge">merged across pages</span>}
        {llm && <span className="badge">layout checked by AI</span>}
        {data && data.spans === null && <span className="badge" title="This table has no grid to read merged cells from">
          merged cells unknown</span>}
        {data && !!data.spans?.length && <span className="badge" data-testid="span-badge"
          title="Positions are approximate: grid rows can differ from data rows (joined wrapped lines, removed group rows)">
          {data.spans.length} merged cell{data.spans.length > 1 ? "s" : ""}, approximate positions</span>}
      </header>
      {t.caption && <p className="caption">{t.caption}</p>}
      {!data ? <p className="muted">Loading…</p> : t.layout === "key-value" && data.columns.join() === "Field,Value" ? (
        <dl className="fields-list" data-testid="field-list">{data.data.map((r, i) => (
          <div key={i}><dt>{String(r.Field ?? "")}</dt><dd>{String(r.Value ?? "")}</dd></div>))}</dl>
      ) : <Grid columns={data.columns} rows={data.data} marks={marks} />}
      <div className="row">
        <button type="button" className="small-btn" onClick={() => go(firstPage(t.pages), tableBoxes(t))}>Go to page</button>
        <a className="small-btn button" href={api.file(id, t.csv)} download>Download CSV</a>
      </div>
    </article>
  );
}

function ChartCard({ id, c, go, focus }: { id: string; c: ChartEntry; go: Go; focus: boolean }) {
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
        <a className="small-btn button" href={api.file(id, c.csv)} download>Download CSV</a>
      </div>
    </article>
  );
}

function Images({ id, images, go, focus }: { id: string; images: ImageEntry[]; go: Go; focus: string }) {
  const shown = images.filter((i) => i.file && i.status === "ok");
  if (!shown.length) return <p className="muted">No images kept.</p>;
  return (
    <div className="images">
      {shown.map((im) => (
        <figure key={im.file} className={`card${focus === `card-image-${im.file}` ? " focus" : ""}`} id={`card-image-${im.file}`}>
          <a href={api.file(id, im.file)} target="_blank" rel="noreferrer" title="Open full size">
            <img src={api.file(id, im.file)} alt={im.title || im.description || im.file} loading="lazy" />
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
  const [a, setA] = useState<Record<string, any> | null | undefined>(undefined);
  useEffect(() => { api.json<Record<string, any>>(id, "analysis.json").then(setA).catch(() => setA(null)); }, [id]);
  if (a === undefined) return <p className="muted">Loading…</p>;
  if (!a || !Object.keys(a).length || a.error) {
    return <p className="muted">Not available: the text model was off for this run, or it failed.</p>;
  }
  return (
    <div className="analysis">
      {a.documentTitle && <h2>{a.documentTitle}</h2>}
      <p className="muted">{[a.documentType, a.issuer, a.documentDate].filter(Boolean).join(" · ")}</p>
      {(a.shortSummary || a.summary) && <p>{a.shortSummary || a.summary}</p>}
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

interface RebuildPage { page: number; score: number | null; words: number; inPlace: number; moved: number;
  missing: number; extra: number; inkMatch: number; diff: string; movedWords: string[]; missingWords: string[];
  extraWords: string[] }

// The PDF made again from the extracted data, next to the original in the left pane (rebuild.json)
function Rebuild({ id, go }: { id: string; go: Go }) {
  const [r, setR] = useState<{ score: number | null; linePt: number; acrossPt: number; pages: RebuildPage[] } | null | undefined>(undefined);
  const [diff, setDiff] = useState(false);
  useEffect(() => { api.json<any>(id, "rebuild.json").then(setR).catch(() => setR(null)); }, [id]);
  if (r === undefined) return <p className="muted">Loading…</p>;
  if (!r) return <p className="muted">This run has no rebuilt PDF. Runs made with this version have one.</p>;
  return (
    <div className="rebuild">
      <div className="row">
        <strong data-testid="rebuild-score">{r.score ?? "-"} % of the words in place</strong>
        <label><input type="checkbox" checked={diff} onChange={(e) => setDiff(e.target.checked)} /> Show differences</label>
        <a className="small-btn button" href={api.file(id, "rebuilt.pdf")} download>Download rebuilt.pdf</a>
      </div>
      <p className="muted small">The PDF made again from the extracted text, tables and pictures; the original is on
        the left. A word counts as in place when it is on the same line as in the original (within {r.linePt} pt) and
        at most {r.acrossPt} pt across from it.
        {diff && " Red: only in the original. Blue: only in the rebuilt page."}</p>
      <table className="grid small" data-testid="rebuild-pages">
        <thead><tr><th>Page</th><th>Score</th><th>Missing</th><th>Moved</th><th>Extra</th><th /></tr></thead>
        <tbody>{r.pages.map((p) => (
          <tr key={p.page}>
            <td>{p.page}</td>
            <td className={p.score != null && p.score < 80 ? "warn-text" : ""}>{p.score == null ? "no text" : `${p.score} %`}</td>
            <td title={p.missingWords.join(" ")}>{p.missing}</td>
            <td title={p.movedWords.join(" ")}>{p.moved}</td>
            <td title={p.extraWords.join(" ")}>{p.extra}</td>
            <td><button type="button" className="small-btn" onClick={() => go(p.page)}>Go to page</button></td>
          </tr>))}</tbody>
      </table>
      {diff
        ? r.pages.map((p) => (
          <figure key={p.page} className="diff-page">
            <figcaption className="small">Page {p.page} · ink in common {p.inkMatch} %</figcaption>
            <img src={api.file(id, p.diff)} alt={`Differences on page ${p.page}`} loading="lazy" data-testid="diff-image" />
          </figure>))
        : <div className="rebuilt-view"><PdfViewer url={api.file(id, "rebuilt.pdf")} /></div>}
    </div>
  );
}
