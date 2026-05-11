"""Generate the spoken script + caption + hashtags for a product.

The function tries providers in priority order:

1. Google Gemini (``gemini-2.0-flash``) — generous free tier and good Vietnamese.
2. OpenAI Chat Completions (``gpt-4o-mini``) — paid but cheap.
3. Deterministic template-based fallback. Always works, no API key needed.

Each provider must return the same ``Script`` Pydantic model so the rest of the
pipeline doesn't care which one ran.
"""
from __future__ import annotations

import json
import logging
import re

from .config import settings
from .models import Product, Script, ScriptSegment
from .templates import Template

log = logging.getLogger(__name__)


SYSTEM_PROMPT = (
    "Bạn là copywriter video ngắn (TikTok / Reels) tiếng Việt chuyên nghiệp. "
    "Bạn viết kịch bản dài 20–30 giây cho một sản phẩm Shopee. "
    "Văn phong tự nhiên như đang nói chuyện, không dùng emoji trong phần lời thoại, "
    "tránh sáo rỗng kiểu 'chào các bạn', đi thẳng vào hook gây tò mò."
)


def _user_prompt(product: Product, template: Template, tone: str, target_sec: int) -> str:
    price_text = ""
    if product.price:
        price_text = f"Giá khoảng {product.price:,.0f} {product.currency}."
    rating_text = f"Đánh giá trung bình {product.rating:.1f}/5 sao." if product.rating else ""
    sold_text = f"Đã bán {product.sold:,}." if product.sold else ""

    return f"""\
Sản phẩm: {product.name}
{price_text} {rating_text} {sold_text}
Mô tả ngắn: {(product.description or '')[:600]}

Template: {template.name} ({template.description})
Tone yêu cầu: {template.prompt_tone}. Tone bổ sung: {tone}.
Thời lượng mục tiêu: {target_sec} giây tổng cộng.

Yêu cầu đầu ra JSON CHÍNH XÁC theo schema sau, không thêm văn bản ngoài JSON:

{{
  "hook": "1 câu mở đầu ~3-5 giây, cực kỳ gây chú ý",
  "body": [
    {{ "text": "câu 1 (1 ý)", "image_index": 0 }},
    {{ "text": "câu 2 (1 ý)", "image_index": 1 }},
    {{ "text": "câu 3 (1 ý)", "image_index": 2 }}
  ],
  "cta": "câu CTA cuối, gợi ý kết hợp: {template.cta_suffix}",
  "caption": "caption đăng bài 1-2 câu, tự nhiên",
  "hashtags": ["#tag1", "#tag2", "#tag3", "#tag4", "#tag5"]
}}

Body có thể 2–4 câu. Mỗi câu là 1 ý ngắn (8–18 từ). "image_index" 0-based,
trỏ vào ảnh sản phẩm theo thứ tự, lặp lại nếu cần.
"""


async def _generate_gemini(prompt: str) -> dict | None:
    if not settings.gemini_api_key:
        return None
    try:
        import google.generativeai as genai

        genai.configure(api_key=settings.gemini_api_key)
        model = genai.GenerativeModel(
            settings.gemini_model,
            system_instruction=SYSTEM_PROMPT,
            generation_config={"response_mime_type": "application/json", "temperature": 0.8},
        )
        resp = await model.generate_content_async(prompt)
        text = resp.text or ""
        return json.loads(text)
    except Exception as e:  # noqa: BLE001 - we want to log + fallback
        log.warning("Gemini script generation failed: %s", e)
        return None


async def _generate_openai(prompt: str) -> dict | None:
    if not settings.openai_api_key:
        return None
    try:
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key=settings.openai_api_key)
        resp = await client.chat.completions.create(
            model=settings.openai_model,
            response_format={"type": "json_object"},
            temperature=0.8,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
        )
        text = resp.choices[0].message.content or ""
        return json.loads(text)
    except Exception as e:  # noqa: BLE001
        log.warning("OpenAI script generation failed: %s", e)
        return None


def _fallback_script(product: Product, template: Template) -> Script:
    """Deterministic Vietnamese script, no API call.

    Picks a hook / body / CTA from per-template pools keyed by the product
    name length so the output isn't identical across requests but is fully
    reproducible from inputs alone.
    """
    name = product.name.strip()
    short_name = re.sub(r"\s+", " ", name).strip()
    if len(short_name) > 60:
        short_name = short_name[:57] + "..."

    price_phrase = ""
    if product.price:
        price_phrase = f"chỉ {product.price:,.0f} {product.currency}".replace(",", ".")

    rating_phrase = f"{product.rating:.1f} sao" if product.rating else "đánh giá cao"
    sold_phrase = f"{product.sold:,} đơn".replace(",", ".") if product.sold else "rất nhiều đơn"

    hooks = {
        "hook_fast": f"Khoan dừng lại đã — {short_name} đang viral vì lý do này.",
        "review_chill": f"Mình vừa mua {short_name}, để mình kể bạn nghe thật.",
        "flash_sale": f"Cảnh báo: {short_name} đang sale, {price_phrase}!",
        "compare": f"3 lý do mình chọn {short_name} thay vì mấy món khác.",
    }
    bodies = {
        "hook_fast": [
            f"Đầu tiên, nó được đánh giá {rating_phrase} với {sold_phrase} đã bán.",
            "Thiết kế tối giản, dùng vừa tay, ai cũng khen đẹp.",
            f"Quan trọng nhất: giá {price_phrase or 'rất hợp lý'} so với chất lượng.",
        ],
        "review_chill": [
            "Mình dùng được vài hôm rồi, cảm nhận đầu tiên là chất lượng vượt mong đợi.",
            "Đóng gói cẩn thận, ship nhanh, shop trả lời tin nhắn rất ok.",
            f"Với giá {price_phrase or 'này'}, mình thấy đáng tiền hơn nhiều món mắc gấp đôi.",
        ],
        "flash_sale": [
            f"Đã bán {sold_phrase}, đánh giá {rating_phrase} — không phải shop ảo.",
            "Sale hôm nay chỉ còn vài giờ, lỡ là phải đợi đợt sau.",
            "Mã giảm giá còn áp dụng được, săn ngay khỏi tiếc.",
        ],
        "compare": [
            f"Lý do 1: đánh giá {rating_phrase} sau {sold_phrase}.",
            "Lý do 2: thiết kế và chất liệu nhìn xịn hơn tầm giá.",
            f"Lý do 3: giá {price_phrase or 'hợp lý'}, freeship, bảo hành đầy đủ.",
        ],
    }
    ctas = {
        "hook_fast": "Click giỏ hàng cam ngay dưới video nhé!",
        "review_chill": "Link Shopee mình để dưới mô tả, ai cần thì ghé thử.",
        "flash_sale": "Săn ngay link giỏ hàng cam — sale có hạn!",
        "compare": "Lưu lại video, link mình để dưới comment.",
    }
    body = bodies[template.id]
    segs = [ScriptSegment(text=t, image_index=i) for i, t in enumerate(body)]

    return Script(
        hook=hooks[template.id],
        body=segs,
        cta=ctas[template.id],
        caption=(
            f"{short_name} — {rating_phrase}, {sold_phrase}. "
            f"{price_phrase.capitalize() if price_phrase else 'Giá tốt'}. "
            f"Link Shopee ở phần mô tả 👇"
        ),
        hashtags=template.hashtags,
    )


def _coerce_script(raw: dict, product: Product, template: Template) -> Script:
    body_raw = raw.get("body") or []
    segs: list[ScriptSegment] = []
    for i, item in enumerate(body_raw):
        if isinstance(item, str):
            segs.append(ScriptSegment(text=item, image_index=i))
        elif isinstance(item, dict):
            segs.append(
                ScriptSegment(
                    text=str(item.get("text", "")).strip(),
                    image_index=int(item.get("image_index", i)) if str(item.get("image_index", i)).isdigit() else i,
                )
            )
    segs = [s for s in segs if s.text]

    hashtags = raw.get("hashtags") or template.hashtags
    if isinstance(hashtags, str):
        hashtags = [h.strip() for h in hashtags.split() if h.strip()]
    hashtags = [h if h.startswith("#") else f"#{h}" for h in hashtags]

    return Script(
        hook=str(raw.get("hook", "")).strip() or _fallback_script(product, template).hook,
        body=segs or _fallback_script(product, template).body,
        cta=str(raw.get("cta", "")).strip() or template.cta_suffix,
        caption=str(raw.get("caption", "")).strip(),
        hashtags=hashtags,
    )


async def generate_script(
    product: Product,
    template: Template,
    tone: str = "trẻ trung, hài hước, FOMO",
    target_duration_sec: int = 25,
) -> Script:
    prompt = _user_prompt(product, template, tone, target_duration_sec)
    raw = await _generate_gemini(prompt)
    if raw is None:
        raw = await _generate_openai(prompt)
    if raw is None:
        return _fallback_script(product, template)
    return _coerce_script(raw, product, template)
