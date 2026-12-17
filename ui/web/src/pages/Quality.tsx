// 7.2 Quality screen: every number comes from document.json (quality, tables, keyFacts), shown as stored.
import { useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, Engine, Job } from "../api";
import PdfViewer, { PdfViewerHandle } from "../PdfViewer";
import { Doc, tableBoxes } from "./Results";

interface PageQ { page: number; source: string; words: number; retention: number | null; ocrConfidence?: number | null }
interface Quality { textRetention: number | null; pages: PageQ[]; keyFactsFoundInText?: number | null;
  toCheck: { what: string; why: string }[] }
interface QDoc extends Doc { quality: Quality; keyFacts?: { field: string; value: string; foundInText?: boolean }[];
  file: { fileName: string; pageCount: number } }

const CHECK_PCT = 95;   // the pipeline's PAGE_CHECK_RETENTION and MINERU_TO_CHECK_PCT
const pct = (v: number | null | undefined) => (v == null ? "-" : `${v} %`);

// "table 12 (page 4)", "chart 1 (page 2)", "page 3": the page and the table, if any
function target(what: string) {
  const t = what.match(/^table (\d+) \(pages? (\d+)/);
  if (t) return { table: Number(t[1]), page: Number(t[2]) };
  const c = what.match(/^chart \d+ \(page (\d+)/) || what.match(/^page (\d+)/);
  return c ? { page: Number(c[1]) } : null;
}

function summary(doc: QDoc) {
  const q = doc.quality;
  const conf = { high: 0, medium: 0, low: 0 } as Record<string, number>;
  doc.tables.forEach((t) => { if (t.confidence) conf[t.confidence] = (conf[t.confidence] ?? 0) + 1; });
  return { q, conf, rated: doc.tables.some((t) => t.confidence), low: doc.tables.filter((t) => t.confidence === "low"),
    scans: q.pages.filter((p) => p.ocrConfidence !== undefined),
    facts: q.keyFactsFoundInText != null ? doc.keyFacts ?? [] : [] };
}

export default function QualityPage() {
  const { id = "" } = useParams();
  const [params] = useSearchParams();
  const [job, setJob] = useState<Job | null>(null);
  const [doc, setDoc] = useState<QDoc | null>(null);
  const [error, setError] = useState("");
  const viewer = useRef<PdfViewerHandle>(null);

  useEffect(() => {
    api.job(id).then((j) => {
      setJob(j);
      const eng: Engine = j.engine === "mineru" || params.get("engine") === "mineru" ? "mineru" : "docling";
      return api.document<QDoc>(id, eng).then(setDoc);
    }).catch((e) => setError(String(e.message || e)));
  }, [id]);

  if (error) return <p className="error">{error}</p>;
  if (!job || !doc) return <p className="muted">Loading…</p>;
  if (!doc.quality) return <p className="muted">This run has no quality report.</p>;
  const { q, conf, rated, low, scans, facts } = summary(doc);
  const engine = doc.engine === "mineru" ? "mineru" : "docling";
  const go = (page: number, table?: number) => {
    const t = doc.tables.find((x) => x.tableNumber === table);
    viewer.current?.goToPage(page, t ? tableBoxes(t) : undefined);
  };
  const cardLink = (n: number) => `/jobs/${id}/results?table=${n}${engine === "mineru" ? "&engine=mineru" : ""}`;
  const download = () => {
    const url = URL.createObjectURL(new Blob([report(doc, engine)], { type: "text/html" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `${doc.file.fileName.replace(/\.pdf$/i, "")}_quality.html`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="results">
      <header className="results-head">
        <div>
          <h1>{job.filename}: quality{engine === "mineru" ? " (MinerU)" : ""}</h1>
          <p className="muted"><Link to={`/jobs/${id}`}>Run details</Link> · <Link
            to={`/jobs/${id}/results${engine === "mineru" ? "?engine=mineru" : ""}`}>Results</Link></p>
        </div>
        <button type="button" onClick={download}>Download report</button>
      </header>
      <div className="split">
        <div className="pane" style={{ width: "42%" }}>
          <PdfViewer ref={viewer} url={`/api/jobs/${id}/pdf`} />
        </div>
        <div className="handle" aria-hidden />
        <div className="pane right"><div className="tab-body quality">
          <div className="tiles" data-testid="headline">
            <div className="tile"><strong data-testid="q-text">{pct(q.textRetention)}</strong><span>text kept</span></div>
            <div className="tile"><strong data-testid="q-check">{q.toCheck.length}</strong><span>to check</span></div>
            <div className="tile"><strong data-testid="q-low">{rated ? low.length : "-"}</strong><span>low-confidence tables</span></div>
          </div>

          <h2>Text kept per page</h2>
          <p className="muted small">Share of the page's own words found in the output. Pages under {CHECK_PCT} % are
            highlighted. Click a bar to open the page.</p>
          <div className="bars" role="list">
            {[...q.pages].sort((a, b) => a.page - b.page).map((p) => (
              <button key={p.page} type="button" role="listitem" data-testid={`bar-${p.page}`}
                className={`bar-col${p.retention != null && p.retention < CHECK_PCT ? " low" : ""}`}
                aria-label={`Page ${p.page}: ${pct(p.retention)}`} title={`Page ${p.page}: ${pct(p.retention)} · ${p.source}`}
                onClick={() => go(p.page)}>
                <span className="bar-fill" style={{ height: `${p.retention ?? 0}%` }} />
                <span className="bar-label">{p.page}</span>
              </button>
            ))}
          </div>

          <h2>To check ({q.toCheck.length})</h2>
          {q.toCheck.length ? (
            <ul data-testid="to-check">{q.toCheck.map((c, i) => {
              const t = target(c.what);
              return (
                <li key={i}><strong>{c.what}</strong>: {c.why}{" "}
                  {t && <button type="button" className="small-btn" onClick={() => go(t.page, t.table)}>Go to page</button>}{" "}
                  {t?.table && <Link className="small-btn button" to={cardLink(t.table)}>Open card</Link>}
                </li>);
            })}</ul>
          ) : <p className="muted">Nothing to check.</p>}

          <h2>Tables by confidence</h2>
          {rated ? (
            <>
              <p data-testid="q-conf">high {conf.high} · medium {conf.medium} · low {conf.low}</p>
              {low.length > 0 && <ul>{low.map((t) => (
                <li key={t.tableNumber}><Link to={cardLink(t.tableNumber)}>Table {t.tableNumber}</Link> (page {t.pages}):{" "}
                  {(t.flags ?? []).join("; ") || "low confidence"}</li>))}</ul>}
            </>
          ) : <p className="muted">{doc.tables.length ? "Not rated: MinerU tables carry no confidence." : "No tables."}</p>}

          {facts.length > 0 && <>
            <h2>Key facts ({q.keyFactsFoundInText} % found in the text)</h2>
            <table className="grid"><thead><tr><th>Field</th><th>Value</th><th>In the text</th></tr></thead>
              <tbody>{facts.map((f, i) => (
                <tr key={i}><td>{f.field}</td><td>{f.value}</td>
                  <td className={f.foundInText ? "ok-text" : "warn-text"}>{f.foundInText ? "found" : "not found"}</td></tr>))}</tbody>
            </table>
          </>}

          {scans.length > 0 && <>
            <h2>Scanned pages</h2>
            <table className="grid"><thead><tr><th>Page</th><th>Read by</th><th>OCR confidence</th></tr></thead>
              <tbody>{scans.map((p) => (
                <tr key={p.page}><td>{p.page}</td><td>{p.source}</td><td>{p.ocrConfidence ?? "-"}</td></tr>))}</tbody>
            </table>
          </>}
        </div></div>
      </div>
    </div>
  );
}

const esc = (v: unknown) => String(v ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]!));

// One self-contained HTML file: inline CSS, no scripts, no links out (opens offline).
function report(doc: QDoc, engine: string) {
  const { q, conf, rated, low, scans, facts } = summary(doc);
  const rows = (cells: unknown[][]) => cells.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("");
  const pages = [...q.pages].sort((a, b) => a.page - b.page).map((p) => [p.page, esc(p.source), p.words,
    `<div class="bar${p.retention != null && p.retention < CHECK_PCT ? " low" : ""}"><span style="width:${p.retention ?? 0}%"></span></div> ${esc(pct(p.retention))}`]);
  return `<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Quality: ${esc(doc.file.fileName)}</title>
<style>
body{font:14px/1.45 system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;color:#1d1d1f}
table{border-collapse:collapse;width:100%;margin:.4rem 0 1rem}td,th{border:1px solid #ddd;padding:.25rem .5rem;text-align:left}
.tiles{display:flex;gap:1rem}.tile{border:1px solid #ddd;border-radius:8px;padding:.6rem 1rem}.tile b{display:block;font-size:1.4rem}
.bar{display:inline-block;width:200px;height:10px;background:#eee;vertical-align:middle}.bar span{display:block;height:100%;background:#15803d}
.bar.low span{background:#b91c1c}.muted{color:#666}
</style></head><body>
<h1>Quality report: ${esc(doc.file.fileName)}</h1>
<p class="muted">${engine === "mineru" ? `MinerU ${esc(doc.mineruVersion)}, tier ${esc(doc.tier)}` : "Docling pipeline"} · ${doc.file.pageCount} pages · from document.json</p>
<div class="tiles"><div class="tile"><b>${esc(pct(q.textRetention))}</b>text kept</div>
<div class="tile"><b>${q.toCheck.length}</b>to check</div><div class="tile"><b>${rated ? low.length : "-"}</b>low-confidence tables</div></div>
<h2>Text kept per page</h2><table><tr><th>Page</th><th>Source</th><th>Words</th><th>Text kept</th></tr>${rows(pages)}</table>
<h2>To check (${q.toCheck.length})</h2>${q.toCheck.length ? `<ul>${q.toCheck.map((c) => `<li><b>${esc(c.what)}</b>: ${esc(c.why)}</li>`).join("")}</ul>` : "<p>Nothing to check.</p>"}
<h2>Tables by confidence</h2>${rated ? `<p>high ${conf.high} · medium ${conf.medium} · low ${conf.low}</p>${low.length ? `<ul>${low.map((t) => `<li>Table ${t.tableNumber} (page ${esc(t.pages)}): ${esc((t.flags ?? []).join("; ") || "low confidence")}</li>`).join("")}</ul>` : ""}` : `<p class="muted">Not rated.</p>`}
${facts.length ? `<h2>Key facts (${q.keyFactsFoundInText} % found in the text)</h2><table><tr><th>Field</th><th>Value</th><th>In the text</th></tr>${rows(facts.map((f) => [esc(f.field), esc(f.value), f.foundInText ? "found" : "not found"]))}</table>` : ""}
${scans.length ? `<h2>Scanned pages</h2><table><tr><th>Page</th><th>Read by</th><th>OCR confidence</th></tr>${rows(scans.map((p) => [p.page, esc(p.source), esc(p.ocrConfidence ?? "-")]))}</table>` : ""}
</body></html>`;
}
