import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, Job } from "../api";
import PdfViewer, { Box, PdfViewerHandle } from "../PdfViewer";
import { Doc, tableBoxes } from "./Results";

// compare.json (ui/engines/compare.py, plan 8.6)
interface Measures { agreement: number | null; structure: number; content: number;
  text_layer: { docling: number | null; mineru: number | null; verifiable: boolean } }
interface ViewRow { d: number | null; m: number | null; dv: string[] | null; mv: string[] | null;
  dk?: string[]; mk?: string[]; repeated?: string }
interface Match {
  id: string; type: string; docling: string[]; mineru: string[]; score: number; uncertain: boolean;
  signals: Record<string, number>; pages: { docling: string; mineru: string };
  continuations: { from: string; to: string; score: number; signals: Record<string, number>; kind: string | null }[];
  structure: { rows: number[]; columns: number[]; header_rows: number[]; row_header_diffs: number;
    column_header_diffs: { docling: number; mineru: number; docling_header: string; mineru_header: string }[];
    merged_cells: (number | string)[]; empty_cells: number[]; repeated_headers_removed: number[];
    orientation: string; alignment: string[] };
  columns: { mapping: number[][]; missing: number[]; extra: number[]; shifted: boolean; order_changed: boolean };
  rows: { missing_in_mineru: number[]; missing_in_docling: number[]; repeated_headers: Record<string, number>;
    page_boundary_gaps: { missing_in: string; row: number; pages: number[]; text: string }[] };
  cells: Record<string, number> & { diffs: unknown[] };
  spans: { only_docling: unknown[]; only_mineru: unknown[]; unknown: string[] };
  measures: Measures;
  view: { docling_header: string[]; mineru_header: string[]; rows: ViewRow[] };
}
interface CompareJson {
  summary: Record<string, number>;
  pages: { page: number; docling_tables: number; mineru_tables: number; docling_text_kept: number | null;
    mineru_text_kept: number | null }[];
  matches: Match[];
  unmatched: { docling: { id: string; pages: string }[]; mineru: { id: string; pages: string }[] };
}

const TYPE: Record<string, string> = { one_to_one: "one to one", one_to_many: "split by MinerU",
  many_to_one: "split by Docling" };
const pct = (v: number | null | undefined) => (v == null ? "-" : `${Math.round(v * 1000) / 10} %`);
const firstPage = (pages: string) => parseInt(pages, 10) || 1;

export default function Compare() {
  const { id = "" } = useParams();
  const [job, setJob] = useState<Job | null>(null);
  const [data, setData] = useState<CompareJson | null>(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<Match | null>(null);
  const [tab, setTab] = useState<"Cells" | "Structure" | "Pages">("Cells");
  const viewer = useRef<PdfViewerHandle>(null);
  const [boxes, setBoxes] = useState<Box[]>([]);

  useEffect(() => {
    api.job(id).then(setJob).catch((e) => setError(String(e)));
    api.compare<CompareJson>(id).then(setData).catch((e) => setError(String(e.message || e)));
    // M3: both engines' table boxes, one colour each
    Promise.all((["docling", "mineru"] as const).map((e) => api.document<Doc>(id, e)
      .then((d) => d.tables.flatMap((t) => tableBoxes(t, e, `${e === "docling" ? "Docling" : "MinerU"} t${t.tableNumber}`)
        .map((b) => ({ ...b, key: `${e}-${b.key}` }))))
      .catch(() => [] as Box[]))).then((all) => setBoxes(all.flat()));
  }, [id]);
  const go = (n: number) => viewer.current?.goToPage(n);
  // a match's boxes: Docling "t3" is table 3 of the Docling document, and so on
  const matchBoxes = (m: Match) => boxes.filter((b) => {
    const [e, , n] = b.key.split("-");
    return (e === "docling" ? m.docling : m.mineru).includes(`t${n}`);
  });
  const show = (m: Match) => viewer.current?.goToPage(firstPage(m.pages.docling), matchBoxes(m));
  const openBox = (b: Box) => {
    const [e, , n] = b.key.split("-");
    const m = data?.matches.find((x) => (e === "docling" ? x.docling : x.mineru).includes(`t${n}`));
    if (m) { setOpen(m); setTab("Cells"); show(m); }
  };

  if (error) return <p className="error">{error}</p>;
  if (!job || !data) return <p className="muted">Loading…</p>;
  const s = data.summary;
  return (
    <div className="results">
      <header className="results-head">
        <div>
          <h1>{job.filename}: Docling and MinerU tables</h1>
          <p className="muted"><Link to={`/jobs/${id}`}>Run details</Link> · <Link to={`/jobs/${id}/results`}>Results</Link></p>
        </div>
      </header>
      <p className="notice" data-testid="not-proof">Agreement between Docling and MinerU is not proof that either is
        correct. Only the text-layer check verifies values, and only on digital pages: it looks for each cell's words in
        the PDF's own text inside the table's box.</p>
      <p className="box-legend small" data-testid="box-legend"><span><i className="k-docling" /> Docling table box</span>
        <span><i className="k-mineru" /> MinerU table box</span><span className="muted">Click a box to open its match.</span></p>
      <div className="split">
        <div className="pane" style={{ width: "42%" }}>
          <PdfViewer ref={viewer} url={`/api/jobs/${id}/pdf`} boxes={boxes} onBox={openBox} showBoxes />
        </div>
        <div className="handle" aria-hidden />
        <div className="pane right"><div className="tab-body">
          {!open ? (
            <>
              <div className="tiles compare-tiles">
                {[["Docling tables", s.docling_tables], ["MinerU tables", s.mineru_tables], ["matched", s.matched],
                  ["split", s.split], ["merged", s.merged], ["uncertain", s.uncertain], ["only Docling", s.only_docling],
                  ["only MinerU", s.only_mineru]].map(([label, v]) => (
                  <div className="tile" key={label}><strong>{v}</strong><span>{label}</span></div>))}
              </div>
              <h2>Pages</h2>
              <div className="grid-wrap"><table className="grid">
                <thead><tr><th>Page</th><th>Docling tables</th><th>MinerU tables</th><th>Docling text kept</th>
                  <th>MinerU text kept</th></tr></thead>
                <tbody>{data.pages.map((p) => (
                  <tr key={p.page}><td><button type="button" className="small-btn" onClick={() => go(p.page)}>{p.page}</button></td>
                    <td>{p.docling_tables}</td><td>{p.mineru_tables}</td>
                    <td>{p.docling_text_kept ?? "-"}{p.docling_text_kept != null && " %"}</td>
                    <td>{p.mineru_text_kept ?? "-"}{p.mineru_text_kept != null && " %"}</td></tr>))}</tbody>
              </table></div>
              <h2>Matches</h2>
              <table className="grid" data-testid="matches">
                <thead><tr><th>Match</th><th>Type</th><th>Pages (Docling / MinerU)</th><th>Engine agreement</th><th /></tr></thead>
                <tbody>{data.matches.map((m) => (
                  <tr key={m.id}>
                    <td>{m.docling.join(" + ")} ↔ {m.mineru.join(" + ")}</td>
                    <td><span className="badge">{TYPE[m.type]}</span>
                      {m.uncertain && <span className="badge conf-medium">uncertain, check by eye</span>}</td>
                    <td>{m.pages.docling} / {m.pages.mineru}</td>
                    <td>{pct(m.measures.agreement)}</td>
                    <td><button type="button" className="small-btn" onClick={() => show(m)}>Go to page</button>{" "}
                      <button type="button" className="small-btn" onClick={() => { setOpen(m); setTab("Cells"); show(m); }}>
                        Open</button></td>
                  </tr>))}</tbody>
              </table>
              {(data.unmatched.docling.length > 0 || data.unmatched.mineru.length > 0) && <>
                <h2>Found by one engine only</h2>
                <p>Only Docling: {data.unmatched.docling.map((u) => `${u.id} (page ${u.pages})`).join(", ") || "none"}</p>
                <p>Only MinerU: {data.unmatched.mineru.map((u) => `${u.id} (page ${u.pages})`).join(", ") || "none"}</p>
              </>}
            </>
          ) : (
            <MatchView m={open} tab={tab} setTab={setTab} back={() => setOpen(null)} />
          )}
        </div></div>
      </div>
    </div>
  );
}

function MatchView({ m, tab, setTab, back }: { m: Match; tab: string; setTab: (t: "Cells" | "Structure" | "Pages") => void;
  back: () => void }) {
  const t = m.measures.text_layer;
  return (
    <div>
      <div className="row">
        <button type="button" className="small-btn" onClick={back}>← All matches</button>
        <strong>Docling {m.docling.join(" + ")} ↔ MinerU {m.mineru.join(" + ")}</strong>
        <span className="badge">{TYPE[m.type]}</span>
        {m.uncertain && <span className="badge conf-medium">uncertain, check by eye</span>}
      </div>
      <div className="tiles measures" data-testid="measures">
        <div className="tile"><strong>{pct(m.measures.agreement)}</strong><span>engine agreement</span></div>
        <div className="tile"><strong>{pct(m.measures.structure)}</strong><span>structural similarity</span></div>
        <div className="tile"><strong>{pct(m.measures.content)}</strong><span>content similarity</span></div>
        <div className="tile verify"><strong>{t.verifiable ? `${pct(t.docling)} / ${pct(t.mineru)}` : "not verifiable"}</strong>
          <span>text-layer check (Docling / MinerU)</span></div>
      </div>
      <p className="muted small">Four separate measures, never combined. Agreement means both engines read the same; the
        text-layer check is the only one that compares with the PDF itself.</p>
      <div className="tabs" role="tablist">
        {(["Cells", "Structure", "Pages"] as const).map((x) => (
          <button key={x} type="button" role="tab" aria-selected={tab === x} className={tab === x ? "on" : ""}
            onClick={() => setTab(x)}>{x}</button>))}
      </div>
      {tab === "Cells" && <Cells m={m} />}
      {tab === "Structure" && <Structure m={m} />}
      {tab === "Pages" && <PagesTab m={m} />}
    </div>
  );
}

function Cells({ m }: { m: Match }) {
  const v = m.view;
  const cls = (k?: string) => (!k || k === "equal" ? "" : k === "different" ? "c-diff" : k === "missing" || k === "extra"
    ? "c-gap" : "c-soft");
  const side = (header: string[], pick: (r: ViewRow) => [string[] | null, string[] | undefined], name: string, rep: string) => (
    <div className="grid-wrap"><table className="grid" aria-label={`${name} cells`}>
      <thead><tr>{header.map((h, i) => <th key={i}>{h}</th>)}</tr></thead>
      <tbody>{v.rows.map((r, i) => {
        const [vals, kinds] = pick(r);
        if (r.repeated) {
          return <tr key={i} className="repeated">{header.map((_, j) => <td key={j}>
            {r.repeated === rep && vals ? vals[j] : ""}</td>)}</tr>;
        }
        return <tr key={i}>{header.map((_, j) => <td key={j} className={vals ? cls(kinds?.[j]) : "c-gap"}>
          {vals ? vals[j] : ""}</td>)}</tr>;
      })}</tbody>
    </table></div>
  );
  return (
    <div>
      <div className="legend small" data-testid="legend">
        <span><i className="sw" /> equal</span>
        <span><i className="sw c-soft" /> whitespace or number format only</span>
        <span><i className="sw c-diff" /> differs</span>
        <span><i className="sw c-gap" /> missing or extra</span>
        <span><i className="sw repeated" /> repeated header, left out</span>
      </div>
      <p className="small muted">{m.cells.equal} equal · {m.cells.whitespace} whitespace only · {m.cells.number_format} number
        format only · {m.cells.different} differ · {m.cells.missing} missing in MinerU · {m.cells.extra} extra in MinerU</p>
      <div className="side-by-side">
        <div><h3>Docling</h3>{side(v.docling_header, (r) => [r.dv, r.dk], "Docling", "docling")}</div>
        <div><h3>MinerU</h3>{side(v.mineru_header, (r) => [r.mv, r.mk], "MinerU", "mineru")}</div>
      </div>
    </div>
  );
}

function Structure({ m }: { m: Match }) {
  const st = m.structure;
  const rows: [string, string][] = [
    ["Rows", st.rows.join(" / ")], ["Columns", st.columns.join(" / ")], ["Header rows", st.header_rows.join(" / ")],
    ["Merged cells", st.merged_cells.join(" / ")], ["Empty cells", st.empty_cells.join(" / ")],
    ["Repeated headers left out", st.repeated_headers_removed.join(" / ")], ["Orientation", st.orientation],
    ["Row headers that differ", String(st.row_header_diffs)],
    ["Column mapping (Docling → MinerU)", m.columns.mapping.map(([a, b]) => `${a + 1}→${b + 1}`).join(", ") || "none"],
    ["Columns only in Docling", m.columns.missing.map((c) => c + 1).join(", ") || "none"],
    ["Columns only in MinerU", m.columns.extra.map((c) => c + 1).join(", ") || "none"],
    ["Alignment", st.alignment.join(", ") || "no shifts"],
    ["Merged cells only in Docling", String(m.spans.only_docling.length)],
    ["Merged cells only in MinerU", String(m.spans.only_mineru.length)],
  ];
  return (
    <div>
      <table className="grid"><thead><tr><th /><th>Docling / MinerU</th></tr></thead>
        <tbody>{rows.map(([k, v]) => <tr key={k}><td>{k}</td><td>{v}</td></tr>)}</tbody></table>
      {m.spans.unknown.length > 0 && <p className="muted">Merged cells unknown for {m.spans.unknown.join(" and ")}.</p>}
      <p className="muted small">Docling merged-cell positions are approximate: its spans are in grid rows, which can differ
        from data rows where wrapped lines were joined or group rows removed.</p>
      {st.column_header_diffs.length > 0 && <>
        <h3>Column headers that differ</h3>
        <ul>{st.column_header_diffs.map((d, i) => <li key={i}>“{d.docling_header}” / “{d.mineru_header}”</li>)}</ul>
      </>}
    </div>
  );
}

function PagesTab({ m }: { m: Match }) {
  return (
    <div>
      <p>Docling pages {m.pages.docling} · MinerU pages {m.pages.mineru}</p>
      <p>{m.type === "one_to_one" ? "Both engines read this as one table."
        : m.type === "one_to_many" ? `Docling read one table; MinerU split it into ${m.mineru.length}.`
          : `MinerU read one table; Docling split it into ${m.docling.length}.`}</p>
      <p>Repeated header rows left out: Docling {m.rows.repeated_headers.docling}, MinerU {m.rows.repeated_headers.mineru}</p>
      {m.continuations.length > 0 && <>
        <h3>Continuation evidence</h3>
        <ul>{m.continuations.map((c, i) => (
          <li key={i}>{c.from} → {c.to}: score {c.score}{c.kind === "repeat" ? ", header repeated"
            : c.kind === "no_header" ? ", no repeated header, column types match" : ""} ({Object.entries(c.signals)
            .map(([k, v]) => `${k} ${v}`).join(", ")})</li>))}</ul>
      </>}
      <h3>Rows at page boundaries</h3>
      {m.rows.page_boundary_gaps.length ? <ul>{m.rows.page_boundary_gaps.map((g, i) => (
        <li key={i}>{g.text} (row {g.row + 1}, missing in {g.missing_in === "mineru" ? "MinerU" : "Docling"})</li>))}</ul>
        : <p className="muted">No rows missing between pages.</p>}
      <p className="small muted">Match signals: {Object.entries(m.signals).map(([k, v]) => `${k} ${v}`).join(", ")} ·
        score {m.score}</p>
    </div>
  );
}
