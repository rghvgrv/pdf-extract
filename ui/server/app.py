"""FastAPI app: the JSON API, the event stream and the built frontend (5.4)."""
import asyncio
import hashlib
import json
import mimetypes
import os
import re
import shutil
import tempfile
import uuid
import zipfile
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import List

import pymupdf
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from pdf_extract import config as pconfig
from pdf_extract.config import TEXT_LAYER_MIN_CHARS
from ui import config
from ui.server import memory, presets, setup_check
from ui.server.jobs import TERMINAL, Conflict, JobManager
from ui.server.schemas import JobRequest, RetryRequest
from ui.server.store import Store
from ui.server.worker import TEST_HOOKS

# Windows can map .js / .mjs to text/plain from the registry; module scripts need a JS type
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/javascript", ".mjs")

PASSWORD_MESSAGE = "the PDF is password protected - remove the password and run again"


def inspect_pdf(name, data):
    """(pages, scanned pages) of an upload, or 422 with a clear message."""
    if not data.startswith(b"%PDF-"):
        raise HTTPException(422, f"{name}: not a PDF file (it does not start with %PDF-)")
    if len(data) > config.MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(422, f"{name}: larger than {config.MAX_UPLOAD_MB} MB")
    try:
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            if pdf.needs_pass:
                raise HTTPException(422, f"{name}: {PASSWORD_MESSAGE}")
            scanned = sum(1 for page in pdf if len(page.get_text().strip()) < TEXT_LAYER_MIN_CHARS)
            return len(pdf), scanned
    except HTTPException:
        raise
    except Exception as ex:
        raise HTTPException(422, f"{name}: the PDF cannot be read ({ex})")


def safe_name(name):
    name = re.sub(r"[^\w.-]+", "_", Path(name or "upload.pdf").name).strip("._") or "upload"
    return name if name.lower().endswith(".pdf") else name + ".pdf"


def create_app(data_dir=None, output_root=None):
    data_dir = Path(data_dir or config.DATA_DIR)
    output_root = Path(output_root or pconfig.OUTPUT_ROOT)
    data_dir.mkdir(parents=True, exist_ok=True)
    store = Store(data_dir / "jobs.sqlite")
    manager = JobManager(store, data_dir, output_root)
    state = {}

    @asynccontextmanager
    async def lifespan(app):
        state["hardware"] = setup_check.hardware()
        manager.start()
        yield
        manager.stop()

    # rule 5, no telemetry: FastAPI's OpenTelemetry hooks off, even if OTEL variables are set
    app = FastAPI(title="PDF Extract", lifespan=lifespan,
                  telemetry={"tracing": False, "metrics": False, "logs": False, "operation_spans": False,
                             "auto_configure": False})
    app.state.manager, app.state.store = manager, store

    def job_or_404(job_id):
        job = store.get(job_id)
        if job is None:
            raise HTTPException(404, "no such job")
        return manager.view(job)

    def output_dir(job, engine=None):
        engine = engine or ("docling" if job["engine"] == "both" else job["engine"])
        folder = job["mineru_output_dir"] if engine == "mineru" else job["output_dir"]
        if not folder or not Path(folder).is_dir():
            raise HTTPException(404, "no output yet")
        return Path(folder)

    # ------------------------------------------------------------ setup and memory

    @app.get("/api/setup")
    def setup(recheck: bool = False):
        return setup_check.setup_report(state["hardware"], recheck)

    @app.get("/api/memory")
    def memory_state():
        return {"state": manager.mem.state, "available_gb": round(memory.available_gb(), 2),
                "queue_paused": manager.mem.state != "normal"}

    @app.get("/api/limits")
    def limits():
        return {"cancel_grace_s": config.CANCEL_GRACE_S, "max_upload_mb": config.MAX_UPLOAD_MB,
                "heartbeat_stale_s": config.HEARTBEAT_STALE_S}

    if os.environ.get(TEST_HOOKS) == "1":       # end-to-end tests only: a fake memory probe
        real_available = memory.available_gb

        @app.post("/api/test/memory")
        def test_memory(body: dict):
            gb = body.get("available_gb")
            memory.available_gb = real_available if gb is None else (lambda: float(gb))
            if body.get("sustain_s") is not None:
                config.MEMORY_SUSTAIN_S = float(body["sustain_s"])
            return {"available_gb": memory.available_gb(), "sustain_s": config.MEMORY_SUSTAIN_S}

    @app.get("/api/presets")
    def get_presets():
        return {name: {"settings": s, "estimate_gb": memory.estimate_gb(s)}
                for name, s in presets.preset_settings().items()}

    # ------------------------------------------------------------ jobs

    def gate(settings, scanned, engine, force, preset):
        """507 when the disk is too full; 409 when memory or disk do not fit and force is false."""
        disk = memory.disk_free_gb(output_root if output_root.exists() else output_root.anchor)
        if disk < config.DISK_MIN_FREE_GB:
            raise HTTPException(507, f"only {disk:.1f} GB free on the output drive; "
                                     f"at least {config.DISK_MIN_FREE_GB} GB is needed")
        if force:
            return
        est = manager.estimate_for({"settings": settings, "scanned_pages": scanned, "engine": engine,
                                    "preset": preset})
        avail = memory.available_gb()
        problems = []
        if avail < est:
            problems.append(f"{avail:.1f} GB available, this run needs about {est} GB")
        if disk < config.DISK_WARN_GB:
            problems.append(f"only {disk:.1f} GB free on the output drive")
        if not problems:
            return
        suggested, overrides = "fast", {"ocr": False}
        order = presets.ORDER
        for name in order[order.index(preset) + 1 if preset in order else 0:]:
            if memory.estimate_gb(presets.preset_settings()[name], scanned, engine) <= avail:
                suggested, overrides = name, {}
                break
        raise HTTPException(409, {"needs_confirm": True, "message": "; ".join(problems),
                                  "estimate_gb": est, "available_gb": round(avail, 2),
                                  "suggested_preset": suggested, "suggested_overrides": overrides})

    @app.post("/api/jobs", status_code=201)
    async def submit(files: List[UploadFile] = File(...), settings: str = Form("{}")):
        try:
            req = JobRequest(**json.loads(settings or "{}"))
        except Exception as ex:
            raise HTTPException(422, f"settings: {ex}")
        hooks = os.environ.get(TEST_HOOKS) == "1"
        if req.engine not in ("docling", "mineru", "both"):
            raise HTTPException(422, f"engine must be docling, mineru or both, not '{req.engine}'")
        if req.engine != "docling":
            if req.mineru_tier not in config.MINERU_TIERS:
                raise HTTPException(422, f"mineru_tier must be one of {', '.join(config.MINERU_TIERS)}")
            mineru = setup_check.mineru_status()
            fake = hooks and req.test_mineru_cmd
            if not mineru["installed"] and not fake:
                raise HTTPException(422, "MinerU is not installed. Install it with: "
                                         + " && ".join(config.MINERU_INSTALL))
            if req.mineru_tier in mineru["models_ok"] and not mineru["models_ok"][req.mineru_tier] and not fake:
                raise HTTPException(422, f"MinerU models for the {req.mineru_tier} tier are missing. Run: "
                                         f"{config.MINERU_INSTALL[2].replace('basic', req.mineru_tier)}")
        try:
            s, preset = presets.build(req.preset, req.overrides)
        except (ValueError, TypeError) as ex:
            raise HTTPException(422, str(ex))
        s = asdict(s)
        if req.engine != "docling":
            s["mineru_tier"] = req.mineru_tier
        uploads = []
        for f in files:
            data = await f.read(int(config.MAX_UPLOAD_MB * 1024 * 1024) + 1)
            pages, scanned = inspect_pdf(f.filename, data)
            uploads.append((f.filename, data, pages, scanned))
        gate(s, max(u[3] for u in uploads), req.engine, req.force, preset)
        test = {k: v for k, v in (("test_block_s", req.test_block_s), ("test_block_step", req.test_block_step),
                                  ("test_mineru_cmd", req.test_mineru_cmd)) if v} if hooks else {}
        test = test if test.get("test_block_s") or test.get("test_mineru_cmd") else None
        out = []
        for name, data, pages, scanned in uploads:
            sha = hashlib.sha256(data).hexdigest()
            dup = next((j for j in store.all("WHERE status = 'done' AND sha256 = ? AND engine = ?",
                                             (sha, req.engine)) if j["settings"] == s), None)
            if dup:
                out.append({**manager.view(dup), "duplicate_of": dup["id"]})
                continue
            job_id = uuid.uuid4().hex
            folder = manager.dirs["uploads"] / job_id
            folder.mkdir(parents=True)
            (folder / safe_name(name)).write_bytes(data)
            out.append(manager.create({"id": job_id, "filename": name, "sha256": sha, "pages": pages,
                                       "scanned_pages": scanned, "engine": req.engine, "preset": preset,
                                       "settings": s, "forced": req.force, "cancel_forced": False,
                                       "partial": False}, test))
        return out

    @app.get("/api/jobs")
    def list_jobs():
        return [manager.view(j) for j in store.all()]

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str):
        return job_or_404(job_id)

    @app.post("/api/jobs/{job_id}/cancel", status_code=202)
    def cancel(job_id: str):
        job_or_404(job_id)
        try:
            return manager.cancel(job_id)
        except Conflict as ex:
            return JSONResponse({"detail": f"the job is already {ex}", "status": str(ex)}, status_code=409)

    @app.post("/api/jobs/{job_id}/start", status_code=202)
    def start_anyway(job_id: str):
        """Start anyway: a queued job held for memory is dispatched without the gate."""
        job_or_404(job_id)
        return manager.force_start(job_id)

    @app.post("/api/jobs/{job_id}/retry", status_code=201)
    def retry(job_id: str, body: RetryRequest = None):
        job = job_or_404(job_id)
        if body and body.preset:
            try:
                settings, preset = presets.build(body.preset)
            except ValueError as ex:
                raise HTTPException(422, str(ex))
            settings = asdict(settings)
            if "mineru_tier" in job["settings"]:
                settings["mineru_tier"] = job["settings"]["mineru_tier"]
        else:
            settings, preset = job["settings"], job["preset"]
        source = next((manager.dirs["uploads"] / job_id).glob("*.pdf"), None)
        if source is None:
            raise HTTPException(404, "the uploaded file is gone")
        new_id = uuid.uuid4().hex
        (manager.dirs["uploads"] / new_id).mkdir(parents=True)
        shutil.copy2(source, manager.dirs["uploads"] / new_id / source.name)
        return manager.create({k: job[k] for k in ("filename", "sha256", "pages", "scanned_pages", "engine")}
                              | {"id": new_id, "preset": preset, "settings": settings, "forced": False,
                                 "cancel_forced": False, "partial": False})

    @app.delete("/api/jobs/{job_id}", status_code=204)
    def delete(job_id: str):
        with manager.lock:
            job = job_or_404(job_id)
            if job["status"] in ("running", "cancelling"):
                return JSONResponse({"detail": f"the job is {job['status']}"}, status_code=409)
            if job["status"] == "queued":
                manager.queue.remove(job_id)
            manager.delete_files(job)
            store.delete(job_id)
        return Response(status_code=204)

    @app.get("/api/jobs/{job_id}/diagnostics")
    def diagnostics(job_id: str):
        job = job_or_404(job_id)
        path = manager.dirs["diagnostics"] / f"{job_id}.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else (job["diagnostics"] or {})

    @app.get("/api/jobs/{job_id}/pdf")
    def pdf(job_id: str):
        job_or_404(job_id)
        path = next((manager.dirs["uploads"] / job_id).glob("*.pdf"), None)
        if path is None:
            raise HTTPException(404, "the uploaded file is gone")
        return FileResponse(path, media_type="application/pdf")

    @app.get("/api/jobs/{job_id}/document")
    def document(job_id: str, engine: str = None):
        path = output_dir(job_or_404(job_id), engine) / "document.json"
        if not path.exists():
            raise HTTPException(404, "no document.json yet")
        return FileResponse(path, media_type="application/json")

    @app.get("/api/jobs/{job_id}/files")
    def file_list(job_id: str, engine: str = None):
        base = output_dir(job_or_404(job_id), engine)
        return sorted(f.relative_to(base).as_posix() for f in base.rglob("*") if f.is_file())

    @app.get("/api/jobs/{job_id}/files/{path:path}")
    def files(job_id: str, path: str, engine: str = None):
        base = output_dir(job_or_404(job_id), engine).resolve()
        target = (base / path).resolve()
        if not target.is_relative_to(base) or not target.is_file():
            raise HTTPException(404, "no such file")
        return FileResponse(target)

    def compare_path(job):
        return Path(job["mineru_output_dir"]).parent / "compare.json" if job["mineru_output_dir"] else None

    @app.get("/api/jobs/{job_id}/compare")
    def compare(job_id: str):
        path = compare_path(job_or_404(job_id))
        if path is None or not path.exists():
            raise HTTPException(404, "no comparison: only Both jobs compare, once both parts have finished")
        return FileResponse(path, media_type="application/json")

    @app.get("/api/jobs/{job_id}/export.zip")
    def export(job_id: str):
        job = job_or_404(job_id)
        tmp = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for engine, folder in (("docling", job["output_dir"]), ("mineru", job["mineru_output_dir"])):
                if folder and Path(folder).is_dir():
                    prefix = engine if job["engine"] == "both" else ""
                    for f in sorted(Path(folder).rglob("*")):
                        if f.is_file():
                            z.write(f, str(Path(prefix) / f.relative_to(folder)))
            diag = manager.dirs["diagnostics"] / f"{job_id}.json"
            if diag.exists():
                z.write(diag, "diagnostics.json")
            if compare_path(job) and compare_path(job).exists():
                z.write(compare_path(job), "compare.json")
        tmp.close()
        return FileResponse(tmp.name, media_type="application/zip", filename=f"{Path(job['filename']).stem}.zip",
                            background=BackgroundTask(os.unlink, tmp.name))

    @app.get("/api/jobs/{job_id}/events")
    async def events(job_id: str, request: Request):
        job_or_404(job_id)
        try:
            last = int(request.headers.get("last-event-id", -1))
        except ValueError:
            last = -1

        async def stream():
            nonlocal last
            quiet = 0.0
            while True:
                evs = manager.events_for(job_id)
                for e in evs[last + 1:]:
                    last = e["id"]
                    yield f"id: {e['id']}\nevent: {e['type']}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n"
                    quiet = 0.0
                final = evs and evs[-1]["type"] == "job" and evs[-1]["job"]["status"] in TERMINAL
                if final and last == evs[-1]["id"]:
                    return
                if await request.is_disconnected():
                    return
                await asyncio.sleep(0.25)
                quiet += 0.25
                if quiet >= config.SSE_KEEPALIVE_S:
                    quiet = 0.0
                    yield ": keep-alive\n\n"
        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # ------------------------------------------------------------ frontend (SPA fallback)

    @app.get("/{path:path}", include_in_schema=False)
    def frontend(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "no such API path")
        dist = config.WEB_DIST.resolve()
        target = (dist / path).resolve()
        if path and target.is_relative_to(dist) and target.is_file():
            return FileResponse(target)
        if (dist / "index.html").exists():
            return FileResponse(dist / "index.html")
        return HTMLResponse("<h1>PDF Extract</h1><p>The frontend is not built yet: "
                            "<code>cd ui/web && npm run build</code>. The API is at /api.</p>")

    return app
