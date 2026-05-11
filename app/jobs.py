"""In-memory job runner that drives the full pipeline asynchronously."""
from __future__ import annotations

import asyncio
import logging
import secrets
import traceback
from datetime import UTC, datetime
from pathlib import Path

from .affiliate import wrap as wrap_affiliate
from .binaries import MissingBinaryError, ffmpeg, ffprobe
from .config import settings
from .models import GenerateRequest, JobStatus, Product, Script
from .render import RenderResult, cleanup_work_dirs, render_video
from .script import generate_script
from .shopee import fetch_product
from .templates import get_template
from .tts import synthesize_segments

log = logging.getLogger(__name__)


class JobManager:
    def __init__(self, storage_dir: Path) -> None:
        self.storage_dir = storage_dir
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self._jobs: dict[str, JobStatus] = {}
        self._lock = asyncio.Lock()

    def _new_job_id(self) -> str:
        ts = datetime.now(tz=UTC).strftime("%Y%m%d%H%M%S")
        return f"{ts}_{secrets.token_hex(4)}"

    async def get(self, job_id: str) -> JobStatus | None:
        async with self._lock:
            return self._jobs.get(job_id)

    async def list(self) -> list[JobStatus]:
        async with self._lock:
            # Newest first.
            return sorted(self._jobs.values(), key=lambda s: s.job_id, reverse=True)

    async def submit(self, req: GenerateRequest) -> JobStatus:
        job_id = self._new_job_id()
        status = JobStatus(job_id=job_id, state="queued", progress=0.0, message="Đã đưa vào hàng đợi")
        async with self._lock:
            self._jobs[job_id] = status

        asyncio.create_task(self._run(job_id, req))
        return status

    async def _update(self, job_id: str, **kwargs) -> JobStatus:
        async with self._lock:
            cur = self._jobs[job_id]
            data = cur.model_dump()
            data.update(kwargs)
            new = JobStatus(**data)
            self._jobs[job_id] = new
            return new

    async def _run(self, job_id: str, req: GenerateRequest) -> None:
        job_dir = self.storage_dir / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        try:
            # Validate ffmpeg/ffprobe up-front so users get a clear,
            # actionable error instead of a deep WinError 2 in mid-pipeline.
            try:
                ffmpeg()
                ffprobe()
            except MissingBinaryError as e:
                raise RuntimeError(str(e)) from e

            if req.manual is not None:
                await self._update(job_id, state="scraping", progress=0.2, message="Dùng dữ liệu sản phẩm thủ công...")
                m = req.manual
                product = Product(
                    item_id=0,
                    shop_id=0,
                    name=m.name,
                    price=m.price,
                    currency=m.currency,
                    images=m.images,
                    rating=m.rating,
                    sold=m.sold,
                    description=m.description,
                    url=m.url or "",
                )
            else:
                if not req.url.strip():
                    raise ValueError("Cần dán link Shopee hoặc dùng chế độ nhập thủ công.")
                await self._update(job_id, state="scraping", progress=0.1, message="Đang lấy dữ liệu Shopee...")
                product = await fetch_product(req.url)
            product.affiliate_url = wrap_affiliate(product.url, req.affiliate_network) if product.url else None
            await self._update(job_id, progress=0.25, product=product, message=f"Đã lấy sản phẩm: {product.name[:50]}")

            await self._update(job_id, state="scripting", progress=0.35, message="AI đang viết kịch bản...")
            template = get_template(req.template)
            script: Script = await generate_script(
                product, template, tone=req.tone, target_duration_sec=req.target_duration_sec
            )
            await self._update(job_id, progress=0.5, script=script, message="Kịch bản xong, bắt đầu lồng tiếng...")

            await self._update(job_id, state="tts", progress=0.55, message="Đang sinh giọng đọc (TTS)...")
            audio_path = job_dir / "voice.mp3"
            # One TTS segment per logical script piece, so the renderer can map
            # each spoken segment 1:1 to a video clip and a subtitle line group.
            segments = [script.hook, *[s.text for s in script.body], script.cta]
            tts = await synthesize_segments(segments, audio_path, voice=req.voice, rate=req.rate)
            await self._update(job_id, progress=0.7, message=f"TTS xong ({tts.duration_sec:.1f}s)")

            await self._update(job_id, state="rendering", progress=0.8, message="Đang render video 9:16...")
            result: RenderResult = await render_video(
                product, script, template, tts, job_dir,
                use_bgm=req.use_bgm, bgm_volume=req.bgm_volume,
            )

            # Write caption + hashtags side file.
            caption_path = job_dir / "caption.txt"
            caption_path.write_text(
                f"{script.caption}\n\n{' '.join(script.hashtags)}\n\n"
                f"🛒 Link mua: {product.affiliate_url or product.url}\n",
                encoding="utf-8",
            )

            cleanup_work_dirs(job_dir)
            await self._update(
                job_id,
                state="done",
                progress=1.0,
                message=f"Hoàn tất ({result.duration_sec:.1f}s).",
                video_url=f"/api/jobs/{job_id}/video",
                caption_url=f"/api/jobs/{job_id}/caption",
            )
        except Exception as e:  # noqa: BLE001
            log.exception("Job %s failed", job_id)
            # Build a non-empty error message even when ``str(e)`` is empty
            # (e.g. some httpx / edge-tts errors). Surface the exception type
            # and the deepest frame so the UI is actionable.
            exc_str = str(e).strip() or repr(e)
            tb = traceback.extract_tb(e.__traceback__)
            origin = ""
            if tb:
                last = tb[-1]
                origin = f" [{Path(last.filename).name}:{last.lineno} in {last.name}]"
            full = f"{type(e).__name__}: {exc_str}{origin}"
            await self._update(job_id, state="failed", error=full, message=f"Lỗi: {full}")


manager = JobManager(settings.storage_dir)


def get_video_path(job_id: str) -> Path:
    return settings.storage_dir / job_id / "video.mp4"


def get_caption_path(job_id: str) -> Path:
    return settings.storage_dir / job_id / "caption.txt"


def get_voice_path(job_id: str) -> Path:
    return settings.storage_dir / job_id / "voice.mp3"


def get_product_json_path(job_id: str) -> Path | None:
    p = settings.storage_dir / job_id / "product.json"
    return p if p.exists() else None
