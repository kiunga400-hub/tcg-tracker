import json

import pytest
from scrapy.exceptions import CloseSpider
from scrapy.http import Request, TextResponse
from scrapy.utils.test import get_crawler

import adapter_fusion
from tcg_tracker.spiders.fantasyforged import STORE, STORE_URL, FantasyForgedSpider
from tcg_tracker.spiders.fusion import API_URL, PAGE_SIZE

SETTINGS = {
    "CONTACT_EMAIL": "test@example.com",
    "FANTASYFORGED_MAX_PAGES": 60,
    "FANTASYFORGED_COUNT_TOLERANCE": 0.01,
}


@pytest.fixture
def spider():
    return FantasyForgedSpider.from_crawler(get_crawler(FantasyForgedSpider, SETTINGS))


def json_response(request, body):
    return TextResponse(request.url, body=json.dumps(body).encode(), encoding="utf-8", request=request)


def products(start, n):
    return [{"shopifyId": i, "title": f"Card {i}"} for i in range(start, start + n)]


def run(request, response):
    return list(request.callback(response, **request.cb_kwargs))


def crawl(spider, total, available):
    req = spider.page_request(0)
    got = []
    while req is not None:
        offset = req.cb_kwargs["offset"]
        page_items = products(offset, max(0, min(PAGE_SIZE, available - offset)))
        out = run(req, json_response(req, {"count": total, "products": page_items}))
        got += [o for o in out if isinstance(o, dict)]
        req = next((o for o in out if isinstance(o, Request)), None)
    return got


def test_store_metadata_and_binderpos_request(spider):
    assert spider.name == "fantasyforged"
    assert spider.store == STORE == {
        "slug": "fantasyforged",
        "name": "Fantasy Forged",
        "base_url": "https://www.fantasyforged.ca",
    }
    req = spider.page_request(500)
    body = json.loads(req.body)
    assert req.url == API_URL and req.method == "POST"
    assert body["storeUrl"] == STORE_URL == "fantasy-forged.myshopify.com"
    assert body["game"] == "yugioh"
    assert body["instockOnly"] is True and body["overallQuantityGreaterThan"] == 0
    assert body["limit"] == PAGE_SIZE and body["offset"] == 500
    assert body["sortTypes"] == [{"type": "title", "asc": True, "order": 1}]


def test_full_crawl_reads_all_pages(spider):
    got = crawl(spider, total=5174, available=5174)
    assert len(got) == 5174 and spider.pages == 11
    assert spider.verdict("finished") is None


def test_truncated_crawl_fails_count_check(spider):
    crawl(spider, total=5174, available=2000)
    assert "differs from data.total" in spider.verdict("finished")


def test_page_cap_uses_fantasyforged_setting(spider):
    spider.pages = 59
    req = spider.page_request(59 * PAGE_SIZE)
    with pytest.raises(CloseSpider):
        run(req, json_response(req, {"count": 10 ** 6, "products": products(0, PAGE_SIZE)}))
    assert "more than 60 pages" in spider.failure


def test_parses_real_fantasy_forged_binderpos_item():
    raw = {
        "shopifyId": 9096461451487,
        "title": '"A Case for K9" [JUSH-EN040] Super Rare',
        "handle": "a-case-for-k9-jush-en040-super-rare",
        "productType": "Yugioh Single",
        "setName": "Justice Hunters",
        "img": "https://product-images.tcgplayer.com/645258.jpg",
        "tags": "1st Edition, Continuous Spell, Justice Hunters, Spell, Super Rare",
        "variants": [
            {"shopifyId": 47161807372511, "title": "Near Mint 1st Edition", "option1": "Near Mint 1st Edition",
             "sku": "JUSH-EN040-EN-1E-1", "price": 0.5, "quantity": 68},
            {"shopifyId": 47161807405279, "title": "Lightly Played 1st Edition", "option1": "Lightly Played 1st Edition",
             "sku": "JUSH-EN040-EN-1E-2", "price": 0.45, "quantity": 0},
        ],
    }
    rec = adapter_fusion.parse_item(raw)
    assert rec.product_id == 9096461451487
    assert rec.url_name == "a-case-for-k9-jush-en040-super-rare"
    assert rec.set_code == "JUSH" and rec.card_number == "JUSH-EN040" and rec.set_name == "Justice Hunters"
    assert rec.card_key == "JUSH-EN040|super-rare|base"
    assert rec.problems == []
    assert [(v.variant_id, v.condition, v.edition, v.price, v.quantity, v.in_stock) for v in rec.variants] == [
        (47161807372511, "NM", "1st Edition", 0.5, 68, True),
        (47161807405279, "LP", "1st Edition", 0.45, 0, False),
    ]
