"""Wrap a Shopee URL into an affiliate URL.

Shopee Affiliate URLs typically just need a ``sub_id`` (and the user's smile
ID, which Shopee adds when they actually log into the affiliate dashboard).
For pure programmatic use we just append the configured sub_id so the user can
paste the link into their Shopee Affiliate dashboard to convert it.
"""
from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from .config import settings


def shopee_affiliate(url: str, sub_id: str | None = None) -> str:
    sub = sub_id or settings.shopee_affiliate_sub_id
    if not sub:
        return url
    p = urlparse(url)
    q = dict(parse_qsl(p.query))
    q.setdefault("sub_id", sub)
    return urlunparse(p._replace(query=urlencode(q)))


def accesstrade(url: str, publisher_id: str | None = None) -> str:
    pid = publisher_id or settings.accesstrade_publisher_id
    if not pid:
        return url
    # Accesstrade's link format is: https://gobiz.vn/aff_r?aff_code=<pid>&url=<encoded>
    from urllib.parse import quote

    return f"https://gobiz.vn/aff_r?aff_code={pid}&url={quote(url, safe='')}"


def wrap(url: str, network: str = "shopee") -> str:
    if network == "shopee":
        return shopee_affiliate(url)
    if network == "accesstrade":
        return accesstrade(url)
    return url
