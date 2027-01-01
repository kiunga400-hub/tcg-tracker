"""Hobbiesville StorePass spider tests: count + paged crawl, CAD currency, deduplication, and completeness checks."""
import json
from urllib.parse import parse_qs, urlparse

import pytest
from scrapy.exceptions import CloseSpider
from scrapy.http import Request, TextResponse
from scrapy.utils.test import get_crawler

from tcg_tracker.spiders.hobbiesville import API_URL, PAGE_SIZE, HobbiesvilleSpider

SETTINGS = {"CONTACT_EMAIL": "test@example.com", "HOBBIESVILLE_MAX_PAGES": 3, "HOBBIESVILLE_COUNT_TOLERANCE": 0.01}


def spider():
    return HobbiesvilleSpider.from_crawler(get_crawler(HobbiesvilleSpider, SETTINGS))


def respond(req, body):
    return list(req.callback(TextResponse(req.url, body=json.dumps(body).encode(), encoding="utf-8", request=req),
                             **req.cb_kwargs))


def test_crawls_storepass_count_then_pages_in_cad():
    s = spider()
    count_req = s.count_request()
    q = {k: v[0] for k, v in parse_qs(urlparse(count_req.url).query).items()}
    assert count_req.url.startswith(API_URL)
    assert q["with_count"] == "true" and q["in_stock"] == "true" and q["convert_to_currency"] == "CAD"
    assert q["override_buylist_gt_price"] == "true"
    assert "name" in q["fields"].split(",")

    page1 = respond(count_req, {"count": 1627, "pages": 7, "products": []})[0]
    pq = {k: v[0] for k, v in parse_qs(urlparse(page1.url).query).items()}
    assert pq["page"] == "1" and pq["limit"] == str(PAGE_SIZE) and pq["sort"] == "Alphabetical: A-Z"
    assert "with_count" not in pq and "cursor" not in pq

    out1 = respond(page1, {"products": [{"productId": i} for i in range(1000)], "next_cursor": "c2"})
    page2 = next(o for o in out1 if isinstance(o, Request))
    p2q = {k: v[0] for k, v in parse_qs(urlparse(page2.url).query).items()}
    assert p2q["cursor"] == "c2" and "page" not in p2q

    out2 = respond(page2, {"products": [{"productId": i} for i in range(1000, 1627)], "next_cursor": None})
    assert not any(isinstance(o, Request) for o in out2)
    assert s.verdict("finished") is None
    assert s.store["slug"] == "hobbiesville" and s.adapter.__module__ == "adapter_hobbiesville"


def test_duplicate_product_ids_are_skipped_and_counted():
    s = spider()
    s.total = 3
    out = respond(s.page_request(1), {
        "products": [{"productId": 1}, {"productId": 2}, {"productId": 2}, {"productId": 3}],
        "next_cursor": None,
    })
    assert len([o for o in out if isinstance(o, dict)]) == 3
    assert s.crawler.stats.get_value("hobbiesville/duplicate_ids") == 1
    assert s.verdict("finished") is None


def test_count_mismatch_fails_verdict():
    s = spider()
    s.total = 1000
    respond(s.page_request(1), {"products": [{"productId": i} for i in range(900)], "next_cursor": None})
    assert "differs from data.total" in s.verdict("finished")


def test_uses_its_own_page_cap():
    s = spider()
    s.total = 10 ** 6
    with pytest.raises(CloseSpider):
        respond(s.page_request(3), {"products": [{"productId": 1}], "next_cursor": "more"})
    assert "more than 3 pages" in s.failure


def test_bad_count_response_fails():
    s = spider()
    with pytest.raises(CloseSpider):
        respond(s.count_request(), {"error": "bad"})
    assert "could not read count" in s.verdict("failed")
