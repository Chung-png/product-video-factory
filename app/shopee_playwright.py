"""Playwright-based Shopee scraper.

Shopee's pages are single-page React apps and the public JSON endpoints
(``/api/v4/item/get`` etc.) are guarded by request signing that we don't want
to reverse-engineer. The robust approach is to render the page in a real
browser and intercept the JSON response Shopee itself fetches.

We do this with Playwright + headless Chromium:

1. Open the canonical product URL.
2. Listen for any response whose URL contains ``/api/v4/`` and ``get`` and
   looks like a product payload.
3. Capture the first match, parse it into our ``Product`` model.

If no response comes within ``timeout`` seconds we fall back to scraping
visible DOM text + meta tags as a best-effort.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from playwright.async_api import Browser, Page, async_playwright

from .models import Product
from .shopee import (
    PRODUCT_ID_RE,
    ShopeeScrapeError,
    _build_product,
)

log = logging.getLogger(__name__)

UA = (
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"
)

API_RE = re.compile(r"/api/v4/(?:item/get|pdp/get_pc|pdp/get_ssr)")


def _parse_ids(url: str) -> tuple[int, int]:
    m = PRODUCT_ID_RE.search(url)
    if not m:
        raise ShopeeScrapeError(
            f"Không tìm thấy itemid/shopid trong URL: {url}. "
            "Hãy dán link Shopee dạng đầy đủ."
        )
    return int(m.group("shop")), int(m.group("item"))


def _extract_item_from_payload(data: Any) -> dict[str, Any] | None:
    """The JSON shape differs across endpoints. Drill down to the ``item`` dict."""
    if not isinstance(data, dict):
        return None
    if "data" in data and isinstance(data["data"], dict):
        d = data["data"]
        # pdp/get_pc layout
        if "item" in d and isinstance(d["item"], dict):
            return d["item"]
        # item/get layout
        if any(k in d for k in ("name", "title", "images", "price")):
            return d
    if "item" in data and isinstance(data["item"], dict):
        return data["item"]
    return None


async def _dom_fallback(page: Page, url: str, shop_id: int, item_id: int) -> Product:
    """Build a Product from rendered DOM if no API response was captured."""
    name = await page.title()
    name = name.split("|")[0].strip() or "Sản phẩm Shopee"

    images: list[str] = []
    for og in await page.locator('meta[property="og:image"]').all():
        c = await og.get_attribute("content")
        if c:
            images.append(c)

    description = ""
    og_desc = page.locator('meta[property="og:description"]').first
    if await og_desc.count() > 0:
        description = (await og_desc.get_attribute("content")) or ""

    price = 0.0
    # Look for a "₫" price in the DOM.
    try:
        price_text = await page.locator('text=/₫[\\s\\d.,]+/').first.inner_text(timeout=2000)
        digits = re.sub(r"[^\d]", "", price_text)
        if digits:
            price = float(digits)
    except Exception:  # noqa: BLE001
        pass

    if not images:
        # Final fallback so the pipeline can still finish.
        images = ["https://placehold.co/1080x1920/333/fff?text=No+Image"]

    return Product(
        item_id=item_id,
        shop_id=shop_id,
        name=name,
        price=price,
        currency="VND",
        images=images,
        description=description,
        url=url,
    )


async def _scrape_one(browser: Browser, url: str, timeout_s: float) -> Product:
    shop_id, item_id = _parse_ids(url)

    context = await browser.new_context(
        user_agent=UA,
        locale="vi-VN",
        viewport={"width": 412, "height": 915},
        extra_http_headers={"Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8"},
    )
    page = await context.new_page()

    captured: asyncio.Future[dict[str, Any]] = asyncio.get_event_loop().create_future()

    async def _on_response(resp) -> None:
        if captured.done():
            return
        u = resp.url
        if API_RE.search(u) and resp.status == 200:
            try:
                body = await resp.json()
            except Exception:  # noqa: BLE001
                return
            item = _extract_item_from_payload(body)
            if item:
                captured.set_result(item)

    page.on("response", lambda r: asyncio.create_task(_on_response(r)))

    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=int(timeout_s * 1000))
        try:
            item = await asyncio.wait_for(asyncio.shield(captured), timeout=timeout_s)
            product = _build_product(item, url, item_id, shop_id)
            if not product.images:
                product = await _dom_fallback(page, url, shop_id, item_id)
            return product
        except TimeoutError:
            log.warning("Shopee API not intercepted in %.1fs — falling back to DOM scrape.", timeout_s)
            return await _dom_fallback(page, url, shop_id, item_id)
    finally:
        await context.close()


async def fetch_product_via_browser(url: str, timeout_s: float = 25.0) -> Product:
    """Public entrypoint. Reuses a single browser per call."""
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
            ],
            headless=True,
        )
        try:
            return await _scrape_one(browser, url, timeout_s)
        finally:
            await browser.close()


__all__ = ["fetch_product_via_browser"]
