"""Shopee product scraping.

Shopee exposes a JSON API at `/api/v4/pdp/get_pc` and `/api/v4/item/get` that
returns the same payload its own SPA consumes. The endpoints are reachable
without authentication when called with a browser-like ``User-Agent`` and a
matching ``Referer`` header. Item / shop IDs are encoded in every product URL
in the form ``...-i.<shopid>.<itemid>`` (the *short* ``shope.ee`` links are
resolved transparently via HTTP 30x redirects).

If the JSON endpoints ever return a non-2xx response or a missing payload the
scraper falls back to parsing OpenGraph + JSON-LD tags from the rendered HTML
page, which still gives us the title and the cover image at minimum.
"""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from .models import Product

UA = (
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"
)

# Shopee image CDN prefix
IMG_CDN = "https://down-vn.img.susercontent.com/file/"

PRODUCT_ID_RE = re.compile(r"i\.(?P<shop>\d+)\.(?P<item>\d+)")


class ShopeeScrapeError(RuntimeError):
    pass


async def _follow_short_url(client: httpx.AsyncClient, url: str) -> str:
    """``shope.ee`` and ``s.shopee.vn`` short links redirect to the canonical URL."""
    if "shope.ee" in url or "s.shopee.vn" in url:
        r = await client.get(url, follow_redirects=True)
        return str(r.url)
    return url


def _parse_ids(url: str) -> tuple[int, int]:
    m = PRODUCT_ID_RE.search(url)
    if not m:
        raise ShopeeScrapeError(
            f"Không tìm thấy itemid/shopid trong URL: {url}. "
            "Hãy dán link Shopee dạng đầy đủ (vd: https://shopee.vn/...-i.SHOP.ITEM)."
        )
    return int(m.group("shop")), int(m.group("item"))


def _domain(url: str) -> str:
    host = urlparse(url).netloc
    # shopee.vn, shopee.com.my, shopee.sg ...
    return host or "shopee.vn"


def _image_url(image_hash: str) -> str:
    return f"{IMG_CDN}{image_hash}"


def _normalize_price(raw: Any) -> float:
    """Shopee stores prices in micro-units (price * 100000)."""
    if raw is None:
        return 0.0
    try:
        return float(raw) / 100_000.0
    except (TypeError, ValueError):
        return 0.0


async def fetch_product(url: str, client: httpx.AsyncClient | None = None) -> Product:
    own_client = client is None
    if client is None:
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(15.0, connect=10.0),
            headers={
                "User-Agent": UA,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
            },
            follow_redirects=True,
        )

    try:
        url = await _follow_short_url(client, url)
        shop_id, item_id = _parse_ids(url)
        domain = _domain(url)
        referer = f"https://{domain}/product/{shop_id}/{item_id}"

        # Try v4 item/get first.
        api = f"https://{domain}/api/v4/item/get?itemid={item_id}&shopid={shop_id}"
        product: Product | None = None
        try:
            r = await client.get(api, headers={"Referer": referer, "X-Requested-With": "XMLHttpRequest"})
            if r.status_code == 200:
                data = r.json()
                item = (data or {}).get("data")
                if item:
                    product = _build_product(item, url, item_id, shop_id)
        except (httpx.HTTPError, json.JSONDecodeError):
            product = None

        if product is None:
            try:
                product = await _scrape_html(client, url, item_id, shop_id)
            except ShopeeScrapeError:
                product = None

        if product is None:
            # Shopee blocks unauthenticated API + SSRs an empty SPA shell, so a
            # real browser is the only reliable path. We import lazily because
            # playwright is the heaviest dep we have and most calls succeed
            # without it.
            try:
                from .shopee_playwright import fetch_product_via_browser

                product = await fetch_product_via_browser(url)
            except Exception as e:  # noqa: BLE001
                raise ShopeeScrapeError(
                    "Không lấy được dữ liệu sản phẩm từ Shopee. "
                    "Có thể link bị block hoặc sản phẩm đã ẩn. "
                    f"(playwright fallback: {e})"
                ) from e

        return product
    finally:
        if own_client:
            await client.aclose()


def _build_product(item: dict[str, Any], url: str, item_id: int, shop_id: int) -> Product:
    name = item.get("name") or "Sản phẩm Shopee"
    description = (item.get("description") or "").strip()
    images_hashes = item.get("images") or []
    images = [_image_url(h) for h in images_hashes]
    if not images and item.get("image"):
        images = [_image_url(item["image"])]

    price = _normalize_price(item.get("price"))
    price_min = _normalize_price(item.get("price_min")) or None
    price_max = _normalize_price(item.get("price_max")) or None
    if price == 0 and price_min:
        price = price_min

    rating_info = item.get("item_rating") or {}
    rating = rating_info.get("rating_star")

    sold = item.get("historical_sold") or item.get("sold") or None

    return Product(
        item_id=item_id,
        shop_id=shop_id,
        name=name,
        price=price,
        price_min=price_min,
        price_max=price_max,
        currency=item.get("currency", "VND"),
        images=images,
        rating=float(rating) if rating else None,
        sold=int(sold) if sold else None,
        description=description,
        url=url,
    )


async def _scrape_html(
    client: httpx.AsyncClient, url: str, item_id: int, shop_id: int
) -> Product:
    """Fallback: parse OG / JSON-LD tags from the SSR HTML."""
    r = await client.get(url, headers={"Accept": "text/html"})
    if r.status_code != 200:
        raise ShopeeScrapeError(f"Shopee trả về HTTP {r.status_code} khi tải trang sản phẩm.")
    soup = BeautifulSoup(r.text, "lxml")

    name = ""
    og_title = soup.find("meta", property="og:title")
    if og_title and og_title.get("content"):
        name = og_title["content"].strip()

    description = ""
    og_desc = soup.find("meta", property="og:description")
    if og_desc and og_desc.get("content"):
        description = og_desc["content"].strip()

    images: list[str] = []
    for og_image in soup.find_all("meta", property="og:image"):
        c = og_image.get("content")
        if c:
            images.append(c)

    price = 0.0
    ld = soup.find("script", type="application/ld+json")
    if ld and ld.string:
        try:
            ldj = json.loads(ld.string)
            offers = ldj.get("offers") if isinstance(ldj, dict) else None
            if isinstance(offers, dict):
                p = offers.get("price") or offers.get("lowPrice")
                if p is not None:
                    price = float(p)
        except (json.JSONDecodeError, TypeError, ValueError):
            pass

    if not name:
        raise ShopeeScrapeError(
            "Không lấy được dữ liệu sản phẩm từ Shopee. "
            "Có thể link bị block hoặc sản phẩm đã ẩn."
        )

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
