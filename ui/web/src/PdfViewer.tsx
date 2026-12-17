import { forwardRef, useCallback, useEffect, useImperativeHandle, useRef, useState } from "react";
import type { PDFDocumentProxy } from "pdfjs-dist";
import { getDocument } from "./pdf";

// bbox: PDF points, top-left origin (PyMuPDF), as in document.json
export interface Box { key: string; page: number; bbox: number[]; kind: string; label: string }
export interface PdfViewerHandle { goToPage: (n: number, flash?: Box[]) => void }

const FLASH_MS = 3000;

interface Size { w: number; h: number }

function PageCanvas({ doc, n, scale, size, className }: {
  doc: PDFDocumentProxy; n: number; scale: number; size: Size; className?: string;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const io = new IntersectionObserver(([e]) => e.isIntersecting && setVisible(true), { rootMargin: "400px" });
    io.observe(el);
    return () => io.disconnect();
  }, []);
  useEffect(() => {
    if (!visible || !ref.current) return;
    let task: { cancel: () => void; promise: Promise<void> } | null = null;
    let stop = false;
    doc.getPage(n).then((page) => {
      if (stop || !ref.current) return;
      const ratio = window.devicePixelRatio || 1;
      const vp = page.getViewport({ scale: scale * ratio });
      const canvas = ref.current;
      canvas.width = vp.width;
      canvas.height = vp.height;
      task = page.render({ canvas, viewport: vp });
      task.promise.catch(() => undefined);
    });
    return () => { stop = true; task?.cancel(); };
  }, [visible, doc, n, scale]);
  return <canvas ref={ref} className={className}
    style={{ width: size.w * scale, height: size.h * scale }} aria-label={`Page ${n}`} />;
}

function Outline({ b, zoom, flash, onClick }: { b: Box; zoom: number; flash?: boolean; onClick?: () => void }) {
  const [x0, y0, x1, y1] = b.bbox;
  const style = { left: x0 * zoom, top: y0 * zoom, width: (x1 - x0) * zoom, height: (y1 - y0) * zoom };
  return flash
    ? <div className={`outline flash k-${b.kind}`} style={style} data-testid="flash-box" data-key={b.key} aria-hidden />
    : <button type="button" className={`outline k-${b.kind}`} style={style} data-testid="box" data-key={b.key}
      data-kind={b.kind} title={b.label} aria-label={`Open ${b.label}`} onClick={onClick} />;
}

const PdfViewer = forwardRef<PdfViewerHandle, { url: string; boxes?: Box[]; onBox?: (b: Box) => void;
  showBoxes?: boolean }>(({ url, boxes = [], onBox, showBoxes = false }, ref) => {
  const [doc, setDoc] = useState<PDFDocumentProxy | null>(null);
  const [sizes, setSizes] = useState<Size[]>([]);
  const [zoom, setZoom] = useState(1);
  const [current, setCurrent] = useState(1);
  const [error, setError] = useState("");
  const scroller = useRef<HTMLDivElement>(null);
  const pages = useRef<(HTMLDivElement | null)[]>([]);
  const [show, setShow] = useState(showBoxes);
  const [flash, setFlash] = useState<Box[]>([]);
  const pending = useRef<[number, Box[] | undefined] | null>(null);
  const timer = useRef<number>(0);

  useEffect(() => {
    const task = getDocument({ url });
    task.promise.then(async (loaded) => {
      const out: Size[] = [];
      for (let i = 1; i <= loaded.numPages; i++) {
        const vp = (await loaded.getPage(i)).getViewport({ scale: 1 });
        out.push({ w: vp.width, h: vp.height });
      }
      setSizes(out);
      setDoc(loaded);
    }).catch((e) => setError(String(e)));
    return () => { task.destroy(); };
  }, [url]);

  // fit the page width to the pane on first load
  useEffect(() => {
    if (sizes.length && scroller.current) {
      setZoom(Math.max(0.3, Math.min(2, (scroller.current.clientWidth - 32) / sizes[0].w)));
    }
  }, [sizes]);

  const goToPage = useCallback((n: number, boxes?: Box[]) => {
    const el = pages.current[n - 1];
    if (!el || !scroller.current) {
      pending.current = [n, boxes];        // the PDF is still loading: go there once it is shown
      return;
    }
    const top = boxes?.find((b) => b.page === n)?.bbox[1] ?? 0;
    scroller.current.scrollTo({ top: el.offsetTop + Math.max(0, top * zoom - 40) - 8 });
    setCurrent(n);
    window.clearTimeout(timer.current);
    setFlash(boxes ?? []);
    if (boxes?.length) timer.current = window.setTimeout(() => setFlash([]), FLASH_MS);
  }, [zoom]);
  useImperativeHandle(ref, () => ({ goToPage }), [goToPage]);
  useEffect(() => {
    if (doc && pending.current) {
      const [n, b] = pending.current;
      pending.current = null;
      goToPage(n, b);
    }
  }, [doc, goToPage]);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const onScroll = () => {
    const top = (scroller.current?.scrollTop ?? 0) + 40;
    let n = 1;
    pages.current.forEach((el, i) => { if (el && el.offsetTop <= top) n = i + 1; });
    setCurrent(n);
  };

  if (error) return <p className="error">The PDF cannot be shown: {error}</p>;
  return (
    <div className="viewer" data-current-page={current}>
      <div className="viewer-bar">
        <button type="button" className="small-btn" onClick={() => setZoom((z) => Math.max(0.3, z / 1.2))}
          aria-label="Zoom out">−</button>
        <span className="small">{Math.round(zoom * 100)} %</span>
        <button type="button" className="small-btn" onClick={() => setZoom((z) => Math.min(4, z * 1.2))}
          aria-label="Zoom in">+</button>
        <span className="small" data-testid="current-page">Page {current} / {sizes.length || "…"}</span>
        {boxes.length > 0 && (
          <label className="small"><input type="checkbox" checked={show} onChange={(e) => setShow(e.target.checked)} />
            {" "}Show boxes</label>)}
      </div>
      <div className="viewer-body">
        <div className="thumbs" aria-label="Pages">
          {doc && sizes.map((s, i) => (
            <button type="button" key={i} className={`thumb ${current === i + 1 ? "on" : ""}`} onClick={() => goToPage(i + 1)}
              aria-label={`Go to page ${i + 1}`}>
              <PageCanvas doc={doc} n={i + 1} scale={90 / s.w} size={s} />
              <span>{i + 1}</span>
            </button>
          ))}
        </div>
        <div className="pages" ref={scroller} onScroll={onScroll}>
          {doc && sizes.map((s, i) => (
            <div key={`${i}-${zoom}`} className="page-box" ref={(el) => { pages.current[i] = el; }} data-page={i + 1}>
              <PageCanvas doc={doc} n={i + 1} scale={zoom} size={s} />
              {show && boxes.filter((b) => b.page === i + 1).map((b) => (
                <Outline key={b.key} b={b} zoom={zoom} onClick={onBox && (() => onBox(b))} />))}
              {flash.filter((b) => b.page === i + 1).map((b) => <Outline key={`f-${b.key}`} b={b} zoom={zoom} flash />)}
            </div>
          ))}
          {!doc && <p className="muted">Loading the PDF…</p>}
        </div>
      </div>
    </div>
  );
});

export default PdfViewer;
