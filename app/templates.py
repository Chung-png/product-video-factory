"""Video template definitions.

Each template is just a bundle of presentation parameters: which colors to use
for the karaoke subtitle, the BGM mood tag, the call-to-action phrasing and an
LLM prompt tweak. The renderer reads these to style the final MP4.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .models import TemplateId


@dataclass(frozen=True)
class Template:
    id: TemplateId
    name: str
    description: str
    # ASS subtitle palette (BGR hex with leading & in ASS color tag form).
    primary_color: str
    karaoke_color: str
    outline_color: str
    # Direction nudge for the LLM.
    prompt_tone: str
    cta_suffix: str
    bgm_tag: str  # used to pick a free BGM file from app/static/bgm/
    hashtags: list[str] = field(default_factory=list)


TEMPLATES: dict[TemplateId, Template] = {
    "hook_fast": Template(
        id="hook_fast",
        name="Hook Fast",
        description="Mở đầu giật gân, nhịp nhanh, dành cho TikTok / Reels.",
        primary_color="&H00FFFFFF",
        karaoke_color="&H0000FFFF",  # yellow
        outline_color="&H00000000",
        prompt_tone="cực kỳ gây tò mò trong 3 giây đầu, nhịp nhanh, ngôn ngữ Gen Z",
        cta_suffix="Click vào giỏ hàng cam bên dưới shop nhé!",
        bgm_tag="upbeat",
        hashtags=["#shopeefinds", "#review", "#fyp", "#xuhuong"],
    ),
    "review_chill": Template(
        id="review_chill",
        name="Review Chill",
        description="Giọng tâm tình, review thật, build niềm tin.",
        primary_color="&H00FFFFFF",
        karaoke_color="&H0000C2FF",  # peach
        outline_color="&H00000000",
        prompt_tone="thân thiện, kể chuyện cá nhân, chân thật, không hô hào",
        cta_suffix="Mua trên Shopee tại link mình để dưới mô tả nha.",
        bgm_tag="lofi",
        hashtags=["#review", "#shopeevn", "#dochat", "#mualasaymeh"],
    ),
    "flash_sale": Template(
        id="flash_sale",
        name="Flash Sale",
        description="Ưu đãi giới hạn, tạo FOMO, đếm ngược.",
        primary_color="&H00FFFFFF",
        karaoke_color="&H000000FF",  # red
        outline_color="&H00000000",
        prompt_tone="khẩn cấp, kích thích FOMO, nhấn vào giá / khuyến mãi",
        cta_suffix="Sale có hạn — chốt ngay link giỏ hàng bên dưới!",
        bgm_tag="energetic",
        hashtags=["#flashsale", "#sale", "#shopeesale", "#mualasaymeh"],
    ),
    "compare": Template(
        id="compare",
        name="So sánh",
        description="Liệt kê 3 lý do nên mua / điểm nổi bật.",
        primary_color="&H00FFFFFF",
        karaoke_color="&H0000FF00",  # green
        outline_color="&H00000000",
        prompt_tone="liệt kê 3 lý do nên mua một cách rõ ràng, dùng số thứ tự",
        cta_suffix="Lưu lại video, link Shopee mình để dưới comment.",
        bgm_tag="upbeat",
        hashtags=["#review", "#top3", "#shopeefinds", "#mualasaymeh"],
    ),
}


def get_template(template_id: TemplateId) -> Template:
    return TEMPLATES[template_id]
