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
  mineru_tier?: string;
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
  engine: string;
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
  mineru_output_dir: string | null;
  mineru_summary: (Summary & { mineruVersion: string; tier: string }) | null;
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
  recommended: { engine: string; preset: string; mineru_tier: string };
  reasons: string[];
  warnings: string[];
  pull_commands: string[];
  mineru: { installed: boolean; version: string | null; models_ok: Record<string, boolean>;
    install_commands: string[] };
}

export type Engine = "docling" | "mineru";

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
  setup: (recheck = false) => call<Setup>(`/api/setup${recheck ? "?recheck=true" : ""}`),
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
  file: (id: string, path: string, engine?: Engine) => `/api/jobs/${id}/files/${path}${engine ? `?engine=${engine}` : ""}`,
  json: <T,>(id: string, path: string, engine?: Engine) => call<T>(api.file(id, path, engine)),
  document: <T,>(id: string, engine?: Engine) => call<T>(`/api/jobs/${id}/document${engine ? `?engine=${engine}` : ""}`),
  files: (id: string, engine?: Engine) => call<string[]>(`/api/jobs/${id}/files${engine ? `?engine=${engine}` : ""}`),
  compare: <T,>(id: string) => call<T>(`/api/jobs/${id}/compare`),
  text: async (id: string, path: string, engine?: Engine) => {
    const r = await fetch(api.file(id, path, engine));
    if (!r.ok) throw new ApiError(r.status, r.statusText);
    return r.text();
  },
};

export const STAGES = ["Parse", "Clean text", "Tables", "Images + charts", "Markdown + contacts",
  "Analysis + key facts", "Accuracy check"];
export const MINERU_STAGES = ["Parse (MinerU)", "Normalize", "Accuracy check", "Compare"];
export const ENGINE_NAME: Record<string, string> = { docling: "Docling", mineru: "MinerU", both: "Both" };

export function clock(seconds: number) {
  const s = Math.max(0, Math.round(seconds));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}` : `${m}:${String(r).padStart(2, "0")}`;
}

export function title(preset: string) {
  return preset.charAt(0).toUpperCase() + preset.slice(1);
}
