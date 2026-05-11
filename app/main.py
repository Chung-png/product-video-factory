"""FastAPI app entrypoint."""
from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import jobs as jobs_mod
from .affiliate import wrap as wrap_affiliate
from .binaries import check_all as check_binaries
from .config import settings
from .jobs import manager
from .models import GenerateRequest, JobStatus, Product, ScrapeRequest
from .shopee import ShopeeScrapeError, fetch_product
from .templates import TEMPLATES
from .tts import list_vietnamese_voices

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = ROOT / "frontend"

app = FastAPI(title="Product Video Factory", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
async def health() -> dict:
    bins = check_binaries()
    return {
        "ok": True,
        "gemini_configured": bool(settings.gemini_api_key),
        "openai_configured": bool(settings.openai_api_key),
        "shopee_affiliate_sub_id_configured": bool(settings.shopee_affiliate_sub_id),
        "ffmpeg_path": bins.get("ffmpeg"),
        "ffprobe_path": bins.get("ffprobe"),
        "ffmpeg_ready": all(bins.values()),
    }


@app.get("/api/templates")
async def templates_index() -> list[dict]:
    return [
        {"id": t.id, "name": t.name, "description": t.description}
        for t in TEMPLATES.values()
    ]


@app.get("/api/voices")
async def voices() -> list[dict]:
    vs = await list_vietnamese_voices()
    return [
        {
            "short_name": v.get("ShortName"),
            "gender": v.get("Gender"),
            "locale": v.get("Locale"),
        }
        for v in vs
    ]


@app.post("/api/scrape")
async def scrape(req: ScrapeRequest) -> Product:
    try:
        product = await fetch_product(req.url)
    except ShopeeScrapeError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    product.affiliate_url = wrap_affiliate(product.url, "shopee")
    return product


@app.post("/api/generate")
async def generate(req: GenerateRequest) -> JobStatus:
    return await manager.submit(req)


@app.get("/api/jobs")
async def list_jobs() -> list[JobStatus]:
    return await manager.list()


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str) -> JobStatus:
    job = await manager.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@app.get("/api/jobs/{job_id}/video")
async def get_job_video(job_id: str) -> FileResponse:
    path = jobs_mod.get_video_path(job_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Video not ready")
    return FileResponse(path, media_type="video/mp4", filename=f"product_{job_id}.mp4")


@app.get("/api/jobs/{job_id}/caption")
async def get_job_caption(job_id: str) -> FileResponse:
    path = jobs_mod.get_caption_path(job_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Caption not ready")
    return FileResponse(path, media_type="text/plain", filename=f"caption_{job_id}.txt")


@app.get("/api/jobs/{job_id}/voice")
async def get_job_voice(job_id: str) -> FileResponse:
    path = jobs_mod.get_voice_path(job_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Audio not ready")
    return FileResponse(path, media_type="audio/mpeg", filename=f"voice_{job_id}.mp3")


# Mount static frontend last so /api routes take precedence.
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
else:
    @app.get("/", response_class=HTMLResponse)
    async def root() -> str:
        return "<h1>Product Video Factory</h1><p>Frontend not built.</p>"


@app.exception_handler(Exception)
async def all_exception_handler(_request, exc: Exception) -> JSONResponse:
    log = logging.getLogger("uvicorn.error")
    log.exception("Unhandled error")
    return JSONResponse(status_code=500, content={"detail": str(exc)})
