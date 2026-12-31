import json

import pytest
from scrapy.exceptions import CloseSpider
from scrapy.http import Request, TextResponse
from scrapy.utils.test import get_crawler

from tcg_tracker.spiders.fusion import API_URL, PAGE_SIZE, STORE_URL, FusionSpider

SETTINGS = {"CONTACT_EMAIL": "test@example.com", "FUSION_MAX_PAGES": 100, "FUSION_COUNT_TOLERANCE": 0.01}


@pytest.fixture
def spider():
    return FusionSpider.from_crawler(get_crawler(FusionSpider, SETTINGS))


def json_response(request, body):
    return TextResponse(request.url, body=json.dumps(body).encode(), encoding="utf-8", request=request)


def products(start, n):
    return [{"shopifyId": i, "title": f"Card {i}"} for i in range(start, start + n)]


def run(request, response):
    return list(request.callback(response, **request.cb_kwargs))


def crawl(spider, total, available):
    """Walk BinderPOS POST pages; `available` is how many products the API actually yields."""
    req = spider.page_request(0)
    got = []
    while req is not None:
        offset = req.cb_kwargs["offset"]
        page_items = products(offset, max(0, min(PAGE_SIZE, available - offset)))
        out = run(req, json_response(req, {"count": total, "products": page_items}))
        got += [o for o in out if isinstance(o, dict)]
        req = next((o for o in out if isinstance(o, Request)), None)
    return got


def test_request_posts_in_stock_alphabetical_binderpos_query(spider):
    req = spider.page_request(500)
    body = json.loads(req.body)
    assert req.url == API_URL and req.method == "POST"
    assert body["storeUrl"] == STORE_URL and body["game"] == "yugioh"
    assert body["instockOnly"] is True and body["overallQuantityGreaterThan"] == 0
    assert body["limit"] == PAGE_SIZE and body["offset"] == 500
    assert body["sortTypes"] == [{"type": "title", "asc": True, "order": 1}]


def test_full_crawl_reads_all_pages(spider):
    got = crawl(spider, total=13467, available=13467)
    assert len(got) == 13467 and spider.pages == 27
    assert spider.verdict("finished") is None


def test_feed_stopping_early_fails_the_count_check(spider):
    crawl(spider, total=13467, available=5000)
    assert "differs from data.total" in spider.verdict("finished")


def test_missing_count_fails(spider):
    req = spider.page_request(0)
    with pytest.raises(CloseSpider):
        run(req, json_response(req, {"oops": {}}))
    assert "unexpected BinderPOS response" in spider.verdict("failed")


def test_duplicates_are_skipped(spider):
    req = spider.page_request(0)
    out = run(req, json_response(req, {"count": 3, "products": products(0, 3) + products(0, 2)}))
    assert len([o for o in out if isinstance(o, dict)]) == 3
    assert spider.crawler.stats.get_value("fusion/duplicate_ids") == 2


def test_page_cap(spider):
    spider.pages = 99
    req = spider.page_request(99 * PAGE_SIZE)
    with pytest.raises(CloseSpider):
        run(req, json_response(req, {"count": 10 ** 6, "products": products(0, PAGE_SIZE)}))
    assert "more than 100 pages" in spider.failure


def test_adaptive_delay_speeds_up_on_success_and_backs_off_on_429():
    from types import SimpleNamespace

    from scrapy.exceptions import NotConfigured

    from tcg_tracker.middlewares import AdaptiveDelayMiddleware

    crawler = get_crawler(FusionSpider, {"ADAPTIVE_DELAY_ENABLED": True, "ADAPTIVE_DELAY_MIN": 3.0,
                                         "ADAPTIVE_DELAY_MAX": 120.0})
    slot = SimpleNamespace(delay=10.0)
    crawler.engine = SimpleNamespace(downloader=SimpleNamespace(slots={"s": slot}, get_slot_key=lambda r: "s"))
    mw = AdaptiveDelayMiddleware.from_crawler(crawler)
    req = Request("https://fusiongamingonline.com/x")
    ok, slow = TextResponse(req.url, status=200, body=b""), TextResponse(req.url, status=429, body=b"")
    mw.process_response(req, ok)
    assert slot.delay == pytest.approx(8.5)
    for _ in range(30):
        mw.process_response(req, ok)
    assert slot.delay == 3.0  # floor
    mw.process_response(req, slow)
    mw.process_response(req, slow)
    assert slot.delay == 12.0
    for _ in range(10):
        mw.process_response(req, slow)
    assert slot.delay == 120.0  # cap
    from scrapy import Spider

    with pytest.raises(NotConfigured):  # other spiders (Trinity, 401) don't turn it on
        AdaptiveDelayMiddleware.from_crawler(get_crawler(Spider))
