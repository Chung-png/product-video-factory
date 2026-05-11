"""Pydantic models exchanged between the API, pipeline, and frontend."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

TemplateId = Literal["hook_fast", "review_chill", "flash_sale", "compare"]


class Product(BaseModel):
    """Normalized Shopee product info."""

    item_id: int
    shop_id: int
    name: str
    price: float
    price_min: float | None = None
    price_max: float | None = None
    currency: str = "VND"
    images: list[str] = Field(default_factory=list)
    rating: float | None = None
    sold: int | None = None
    description: str = ""
    url: str
    affiliate_url: str | None = None


class ScrapeRequest(BaseModel):
    url: str


class ManualProductInput(BaseModel):
    """Provide product info directly (skip Shopee scraping)."""

    name: str
    price: float = 0.0
    currency: str = "VND"
    images: list[str] = Field(default_factory=list)
    rating: float | None = None
    sold: int | None = None
    description: str = ""
    url: str = ""


class GenerateRequest(BaseModel):
    """Kick off the full pipeline.

    Either ``url`` is set (Shopee scraping path) or ``manual`` is set (manual
    entry path). The two are mutually exclusive; if both are provided ``manual``
    wins.
    """

    url: str = ""
    manual: ManualProductInput | None = None
    template: TemplateId = "hook_fast"
    voice: str = "vi-VN-HoaiMyNeural"
    rate: str = "+0%"
    use_bgm: bool = True
    bgm_volume: float = 0.12
    tone: str = "trẻ trung, hài hước, FOMO"
    target_duration_sec: int = 25
    affiliate_network: Literal["shopee", "accesstrade", "none"] = "shopee"


class ScriptSegment(BaseModel):
    """One spoken segment (typically one sentence)."""

    text: str
    image_index: int = 0
    duration_hint_sec: float | None = None


class Script(BaseModel):
    hook: str
    body: list[ScriptSegment]
    cta: str
    caption: str
    hashtags: list[str]

    def full_text(self) -> str:
        parts = [self.hook]
        parts.extend(seg.text for seg in self.body)
        parts.append(self.cta)
        return " ".join(p.strip() for p in parts if p and p.strip())


class JobStatus(BaseModel):
    job_id: str
    state: Literal["queued", "scraping", "scripting", "tts", "rendering", "done", "failed"]
    progress: float = 0.0
    message: str = ""
    product: Product | None = None
    script: Script | None = None
    video_url: str | None = None
    caption_url: str | None = None
    error: str | None = None
