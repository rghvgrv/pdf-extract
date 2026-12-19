// Types and calls for the local API (ui/server/app.py).

export type Status = "queued" | "running" | "cancelling" | "cancelled" | "done" | "failed";
export const TERMINAL: Status[] = ["done", "failed", "cancelled"];

export interface Settings {
  language: string;
  docling_ocr: string;
  scan_ocr: string;
  clean_scans: boolean;
  ocr: boolean;
  vision: boolean;
  llm: boolean;
  full_analysis: boolean;
  table_llm: string;
  text_model: string;
  vision_model: string;
}

export interface Summary {
  file: string;
  tables: number;
  charts: number;
  images: number;
  textRetention: number | null;
  toCheck: number;
  issues: number;
  timeSeconds: number;
  output: string;
}

export interface Diagnostics {
  estimate_gb?: number;
  started_below_estimate?: boolean;
  available_gb?: { start: number; min: number; end: number } | null;
  worker_rss_gb?: { start: number; peak: number; end: number } | null;
  children_rss_gb_peak?: number;
  ollama_rss_gb_peak?: number | string;
  stages?: { step: number; seconds?: number; available_before?: number; available_after?: number;
    worker_rss_before?: number; worker_rss_after?: number }[];
  worker?: { pid?: number; jobs_served?: number; recycled_after?: boolean; recycle_reasons?: string[] };
}

export interface Job {
  id: string;
  filename: string;
  pages: number | null;
  scanned_pages: number | null;
  preset: string;
  settings: Settings;
  status: Status;
  waiting_reason: string | null;
  forced: boolean;
  current_step: number | null;
  progress: number | null;
  eta_seconds: number | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  cancel_requested_at: string | null;
  cancel_forced: boolean;
  stop_reason: string | null;
  partial: boolean;
  output_dir: string | null;
  summary: Summary | null;
  diagnostics: Diagnostics | null;
  error: string | null;
  duplicate_of?: string;
  worker_not_responding?: boolean;
  worker_silent_s?: number | null;
}

export interface Setup {
  system: Record<string, unknown>;
  ollama: { running: boolean; models: string[]; how_to_start?: string; host?: string };
  models: { text: { name: string; installed: boolean }; vision: { name: string; installed: boolean } };
  estimates: Record<string, number>;
  recommended: { preset: string };
  reasons: string[];
  warnings: string[];
  pull_commands: string[];
}

export type Presets = Record<string, { settings: Settings; estimate_gb: number }>;
export interface Limits { cancel_grace_s: number; max_upload_mb: number; heartbeat_stale_s: number }
export interface MemoryState { state: "normal" | "low" | "critical"; available_gb: number; queue_paused: boolean }

export class ApiError extends Error {
  constructor(public status: number, public detail: any) {
    super(typeof detail === "string" ? detail : detail?.message || `error ${status}`);
  }
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, init);
  if (!r.ok) {
    let detail: any = r.statusText;
    try {
      detail = (await r.json()).detail ?? detail;
    } catch {
      /* not JSON */
    }
    throw new ApiError(r.status, detail);
  }
  return r.status === 204 ? (undefined as T) : r.json();
}

export const api = {
  setup: () => call<Setup>("/api/setup"),
  presets: () => call<Presets>("/api/presets"),
  limits: () => call<Limits>("/api/limits"),
  memory: () => call<MemoryState>("/api/memory"),
  jobs: () => call<Job[]>("/api/jobs"),
  job: (id: string) => call<Job>(`/api/jobs/${id}`),
  diagnostics: (id: string) => call<Diagnostics>(`/api/jobs/${id}/diagnostics`),
  cancel: (id: string) => call<Job>(`/api/jobs/${id}/cancel`, { method: "POST" }),
  startAnyway: (id: string) => call<Job>(`/api/jobs/${id}/start`, { method: "POST" }),
  retry: (id: string, preset?: string) =>
    call<Job>(`/api/jobs/${id}/retry`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(preset ? { preset } : {}),
    }),
  remove: (id: string) => call<void>(`/api/jobs/${id}`, { method: "DELETE" }),
  submit: (file: File, settings: object) => {
    const form = new FormData();
    form.append("files", file);
    form.append("settings", JSON.stringify(settings));
    return call<Job[]>("/api/jobs", { method: "POST", body: form });
  },
  file: (id: string, path: string) => `/api/jobs/${id}/files/${path}`,
  json: <T,>(id: string, path: string) => call<T>(api.file(id, path)),
  document: <T,>(id: string) => call<T>(`/api/jobs/${id}/document`),
  files: (id: string) => call<string[]>(`/api/jobs/${id}/files`),
  text: async (id: string, path: string) => {
    const r = await fetch(api.file(id, path));
    if (!r.ok) throw new ApiError(r.status, r.statusText);
    return r.text();
  },
};

// what each of the pipeline's 7 steps is called on screen: while it runs, and once done
export const STEPS = [["Reading the PDF…", "Read the PDF"], ["Cleaning up the text…", "Cleaned up the text"],
  ["Finding tables…", "Found the tables"], ["Looking at pictures and charts…", "Looked at pictures and charts"],
  ["Writing out the text…", "Wrote out the text"], ["Writing a summary…", "Wrote a summary"],
  ["Checking the result…", "Checked the result"]];

// the same 7 steps as pipeline nodes: short name, what runs it, what it does, what it writes
export const STAGES = [
  { name: "Parse", tool: "Docling + OpenCV", what: "Finds the layout and reading order. Scanned pages are cleaned " +
    "(straightened, lit evenly) and given a text layer first.", writes: ["blocks", "reading order", "table and picture boxes"] },
  { name: "Clean text", tool: "PyMuPDF", what: "Removes watermarks, page headers, footers and page numbers; joins " +
    "paragraphs split over columns or pages; fixes hyphens and ligatures.", writes: ["clean paragraphs"] },
  { name: "Tables", tool: "PyMuPDF grid", what: "Builds every table from the PDF's own words and ruling lines: merged " +
    "cells, multi-level headers, tables over several pages. Doubtful tables are flagged.", writes: ["tables/*.csv", "confidence per table"] },
  { name: "Images + charts", tool: "PaddleOCR · vision model", what: "Vector charts are read from the drawing, exact " +
    "to the axis, and text in pictures is read by OCR. Switched on, the vision model also describes pictures and reads " +
    "charts that are only images.", writes: ["charts/", "images/"] },
  { name: "Markdown", tool: "built in", what: "Writes the text in reading order with tables, captions and footnotes " +
    "in place, and collects contacts.", writes: ["document.md", "document.json"] },
  { name: "Analysis", tool: "text model", what: "Title, type, issuer, date, a short summary and the key facts. Every " +
    "key fact is then looked up in the PDF's text.", writes: ["analysis.json"] },
  { name: "Accuracy", tool: "self-check", what: "Share of the PDF's words found in the output, page by page; table " +
    "confidence; key facts found in the text. Anything doubtful is listed to check.", writes: ["quality report"] },
];

export const PRESET_NAME: Record<string, string> = { fast: "Quick (no AI)", standard: "With summary",
  full: "Full (AI + pictures)", custom: "Custom" };
export const presetName = (p: string) => PRESET_NAME[p] ?? title(p);

export function clock(seconds: number) {
  const s = Math.max(0, Math.round(seconds));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}` : `${m}:${String(r).padStart(2, "0")}`;
}

export function title(preset: string) {
  return preset.charAt(0).toUpperCase() + preset.slice(1);
}
