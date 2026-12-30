// 7.2 Quality screen: every number comes from document.json (quality, tables, keyFacts), shown as stored.
import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, Job } from "../api";
import PdfViewer, { PdfViewerHandle } from "../PdfViewer";
import { Doc, tableBoxes } from "./Results";

interface PageQ { page: number; source: string; words: number; retention: number | null; ocrConfidence?: number | null }
interface AiPart { checked: number; confirmed: number; notConfirmed: string[] }
interface AiScore { score: number | null; checked: number; confirmed: number; summary?: AiPart; keyFacts?: AiPart; pictures?: AiPart }
interface Quality { textRetention: number | null; pageCheckRetention?: number; pages: PageQ[];
  aiScore?: AiScore | null; keyFactsFoundInText?: number | null; toCheck: { what: string; why: string }[] }
interface QDoc extends Doc { quality: Quality; keyFacts?: { field: string; value: string; foundInText?: boolean; problem?: string | null }[];
  file: { fileName: string; pageCount: number } }

const checkPct = (q: Quality) => q.pageCheckRetention ?? 90;   // runs before the field was stored used 90
const pct = (v: number | null | undefined) => (v == null ? "-" : `${v} %`);

// "table 12 (page 4)", "chart 1 (page 2)", "page 3": the page and the table, if any
function target(what: string) {
  const t = what.match(/^table (\d+) \(pages? (\d+)/);
  if (t) return { table: Number(t[1]), page: Number(t[2]) };
  const c = what.match(/^chart \d+ \(page (\d+)/) || what.match(/^page (\d+)/);
  return c ? { page: Number(c[1]) } : null;
}

const AI_NOTE = "Share of the numbers, names and key facts written by the AI that the PDF confirms. A key fact needs its "
  + "value and its label beside it. Whether a sentence is well concluded, or leaves something out, is not measured.";
// [part, confirmed of checked, what was not confirmed], only the parts this run has
function aiRows(ai?: AiScore | null) {
  const parts: [string, AiPart | undefined][] = [["Summary", ai?.summary], ["Key facts", ai?.keyFacts], ["Picture descriptions", ai?.pictures]];
  return parts.flatMap(([name, p]) => (p ? [[name, p.checked ? `${p.confirmed} of ${p.checked}` : "nothing to check",
    p.notConfirmed.join("; ") || "-"]] : []));
}

// one percentage for the values, one count for value + label: "100 % of the values found in the PDF, 0 of 1 confirmed"
const factsHead = (q: Quality) => `Key facts (${q.keyFactsFoundInText} % of the values found in the PDF`
  + (q.aiScore?.keyFacts ? `, ${q.aiScore.keyFacts.confirmed} of ${q.aiScore.keyFacts.checked} confirmed with their label)` : ")");
const factNote = (f: { foundInText?: boolean; problem?: string | null }) => f.problem ?? (f.foundInText ? "found" : "not found");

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
  const [job, setJob] = useState<Job | null>(null);
  const [doc, setDoc] = useState<QDoc | null>(null);
  const [error, setError] = useState("");
  const viewer = useRef<PdfViewerHandle>(null);

  useEffect(() => {
    api.job(id).then((j) => {
      setJob(j);
      return api.document<QDoc>(id).then(setDoc);
    }).catch((e) => setError(String(e.message || e)));
  }, [id]);

  if (error) return <p className="error">{error}</p>;
  if (!job || !doc) return <p className="muted">Loading…</p>;
  if (!doc.quality) return <p className="muted">This run has no quality report.</p>;
  const { q, conf, rated, low, scans, facts } = summary(doc);
  const go = (page: number, table?: number) => {
    const t = doc.tables.find((x) => x.tableNumber === table);
    viewer.current?.goToPage(page, t ? tableBoxes(t) : undefined);
  };
  const cardLink = (n: number) => `/jobs/${id}/results?table=${n}`;
  const download = () => {
    const url = URL.createObjectURL(new Blob([report(doc)], { type: "text/html" }));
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
          <h1>{job.filename}: quality</h1>
          <p className="muted"><Link to={`/jobs/${id}`}>Run details</Link> · <Link to={`/jobs/${id}/results`}>Results</Link></p>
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
            {!!q.aiScore?.checked && <div className="tile"><strong data-testid="q-ai">{pct(q.aiScore.score)}</strong><span>AI score</span></div>}
          </div>

          <h2>Text kept per page</h2>
          <p className="muted small">Share of the page's own words found in the output. Pages under {checkPct(q)} % are
            highlighted. Click a bar to open the page.</p>
          <div className="bars" role="list">
            {[...q.pages].sort((a, b) => a.page - b.page).map((p) => (
              <button key={p.page} type="button" role="listitem" data-testid={`bar-${p.page}`}
                className={`bar-col${p.retention != null && p.retention < checkPct(q) ? " low" : ""}`}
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
          ) : <p className="muted">{doc.tables.length ? "Not rated." : "No tables."}</p>}

          {!!q.aiScore?.checked && <>
            <h2>AI score: {pct(q.aiScore.score)}</h2>
            <p className="muted small">{AI_NOTE}</p>
            <table className="grid" data-testid="ai-score"><thead><tr><th>Part</th><th>Confirmed</th><th>Not confirmed</th></tr></thead>
              <tbody>{aiRows(q.aiScore).map((r) => <tr key={r[0]}>{r.map((c, i) => <td key={i}>{c}</td>)}</tr>)}</tbody>
            </table>
          </>}

          {facts.length > 0 && <>
            <h2 data-testid="facts-head">{factsHead(q)}</h2>
            <table className="grid"><thead><tr><th>Field</th><th>Value</th><th>In the PDF</th></tr></thead>
              <tbody>{facts.map((f, i) => (
                <tr key={i}><td>{f.field}</td><td>{f.value}</td>
                  <td className={f.foundInText && !f.problem ? "ok-text" : "warn-text"}>{factNote(f)}</td></tr>))}</tbody>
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
function report(doc: QDoc) {
  const { q, conf, rated, low, scans, facts } = summary(doc);
  const rows = (cells: unknown[][]) => cells.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("");
  const pages = [...q.pages].sort((a, b) => a.page - b.page).map((p) => [p.page, esc(p.source), p.words,
    `<div class="bar${p.retention != null && p.retention < checkPct(q) ? " low" : ""}"><span style="width:${p.retention ?? 0}%"></span></div> ${esc(pct(p.retention))}`]);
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
<p class="muted">Docling pipeline · ${doc.file.pageCount} pages · from document.json</p>
<div class="tiles"><div class="tile"><b>${esc(pct(q.textRetention))}</b>text kept</div>
<div class="tile"><b>${q.toCheck.length}</b>to check</div><div class="tile"><b>${rated ? low.length : "-"}</b>low-confidence tables</div>${q.aiScore?.checked ? `<div class="tile"><b>${esc(pct(q.aiScore.score))}</b>AI score</div>` : ""}</div>
<h2>Text kept per page</h2><table><tr><th>Page</th><th>Source</th><th>Words</th><th>Text kept</th></tr>${rows(pages)}</table>
<h2>To check (${q.toCheck.length})</h2>${q.toCheck.length ? `<ul>${q.toCheck.map((c) => `<li><b>${esc(c.what)}</b>: ${esc(c.why)}</li>`).join("")}</ul>` : "<p>Nothing to check.</p>"}
<h2>Tables by confidence</h2>${rated ? `<p>high ${conf.high} · medium ${conf.medium} · low ${conf.low}</p>${low.length ? `<ul>${low.map((t) => `<li>Table ${t.tableNumber} (page ${esc(t.pages)}): ${esc((t.flags ?? []).join("; ") || "low confidence")}</li>`).join("")}</ul>` : ""}` : `<p class="muted">Not rated.</p>`}
${q.aiScore?.checked ? `<h2>AI score: ${esc(pct(q.aiScore.score))}</h2><p class="muted">${esc(AI_NOTE)}</p><table><tr><th>Part</th><th>Confirmed</th><th>Not confirmed</th></tr>${rows(aiRows(q.aiScore).map((r) => r.map(esc)))}</table>` : ""}
${facts.length ? `<h2>${esc(factsHead(q))}</h2><table><tr><th>Field</th><th>Value</th><th>In the PDF</th></tr>${rows(facts.map((f) => [esc(f.field), esc(f.value), esc(factNote(f))]))}</table>` : ""}
${scans.length ? `<h2>Scanned pages</h2><table><tr><th>Page</th><th>Read by</th><th>OCR confidence</th></tr>${rows(scans.map((p) => [p.page, esc(p.source), esc(p.ocrConfidence ?? "-")]))}</table>` : ""}
</body></html>`;
}
