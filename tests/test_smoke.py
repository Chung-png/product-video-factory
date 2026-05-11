"""Smoke tests: validate the pieces that don't require network access."""
from __future__ import annotations

import pytest

from app.affiliate import accesstrade, shopee_affiliate
from app.models import Product, Script, ScriptSegment
from app.script import _fallback_script
from app.shopee import PRODUCT_ID_RE, _parse_ids
from app.templates import TEMPLATES, get_template


def test_parse_ids_extracts_correct_pair():
    shop, item = _parse_ids("https://shopee.vn/Foo-bar-i.123456.7890123")
    assert shop == 123456
    assert item == 7890123


def test_parse_ids_invalid_raises():
    from app.shopee import ShopeeScrapeError

    with pytest.raises(ShopeeScrapeError):
        _parse_ids("https://shopee.vn/no-ids-here")


def test_product_id_regex_handles_query_string():
    assert PRODUCT_ID_RE.search("https://shopee.vn/x-i.99.88?xptdk=abc")


def test_all_templates_loaded():
    assert set(TEMPLATES.keys()) == {"hook_fast", "review_chill", "flash_sale", "compare"}


def test_fallback_script_is_complete():
    product = Product(
        item_id=1,
        shop_id=2,
        name="Tai nghe Bluetooth XYZ",
        price=199000,
        rating=4.8,
        sold=1234,
        images=["https://example.com/1.jpg"],
        url="https://shopee.vn/x-i.2.1",
    )
    s = _fallback_script(product, get_template("hook_fast"))
    assert s.hook
    assert s.body and all(isinstance(b, ScriptSegment) and b.text for b in s.body)
    assert s.cta
    assert s.caption
    assert s.hashtags


def test_full_text_concatenates_in_order():
    s = Script(
        hook="Hook here",
        body=[ScriptSegment(text="Body A"), ScriptSegment(text="Body B")],
        cta="CTA here",
        caption="cap",
        hashtags=["#a"],
    )
    assert s.full_text() == "Hook here Body A Body B CTA here"


def test_shopee_affiliate_appends_sub_id():
    out = shopee_affiliate("https://shopee.vn/x-i.1.2", sub_id="mysub")
    assert "sub_id=mysub" in out


def test_accesstrade_wraps_url():
    out = accesstrade("https://shopee.vn/x-i.1.2", publisher_id="pub1")
    assert out.startswith("https://gobiz.vn/aff_r?aff_code=pub1")
    assert "shopee.vn" in out
