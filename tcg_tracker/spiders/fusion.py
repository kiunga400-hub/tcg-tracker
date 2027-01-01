"""Fusion Gaming (fusiongamingonline.com) Yu-Gi-Oh singles via BinderPOS's public Advanced Search API.

Shopify's storefront feed (`products.json`) answered bots with HTTP 429 at any pace (2026-10-26). Fusion's Advanced
Search page instead calls BinderPOS (`POST https://portal.binderpos.com/external/shopify/products/forStore`), which is
off Shopify's domain, returns real per-variant quantities and `setName`, and serves ~13,500 in-stock singles in ~27
requests at `limit=500`.

Flow: POST `forStore` with `instockOnly: true`, `overallQuantityGreaterThan: 0`, `sortTypes: title asc`, `limit: 500`,
paging `offset` by 500 until `offset + len(products) >= count` or an empty page arrives. Completeness is checked in
`verdict()` against `FUSION_COUNT_TOLERANCE` (1%).
"""
from __future__ import annotations

import json

import scrapy
from scrapy.exceptions import CloseSpider

import adapter_fusion
from tcg_tracker.spiders.trinity import count_problem

STORE = {"slug": "fusion", "name": "Fusion Gaming", "base_url": "https://fusiongamingonline.com"}
API_URL = "https://portal.binderpos.com/external/shopify/products/forStore"
STORE_URL = "fusiongamingonline.myshopify.com"
PAGE_SIZE = 500
HEADERS = {"Content-Type": "application/json; charset=utf-8"}


class FusionSpider(scrapy.Spider):
    name = "fusion"
    store = STORE
    store_url = STORE_URL
    setting_prefix = "FUSION"
    adapter = staticmethod(adapter_fusion.parse_item)
    # Off-domain BinderPOS API (~27 requests total, ~1.5 min).
    custom_settings = {"DOWNLOAD_DELAY": 0.5, "AUTOTHROTTLE_START_DELAY": 0.5, "AUTOTHROTTLE_MAX_DELAY": 30,
                       "RETRY_TIMES": 5, "DOWNLOAD_TIMEOUT": 60}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.seen_ids: set[int] = set()
        self.total: int | None = None
        self.pages = 0
        self.failure: str | None = None

    @property
    def _settings(self):
        return self.crawler.settings

    async def start(self):
        if not self._settings.get("CONTACT_EMAIL"):
            raise CloseSpider("TCG_CONTACT_EMAIL is not set; the User-Agent must carry a contact address")
        yield self.page_request(0)

    def page_request(self, offset: int) -> scrapy.Request:
        payload = {
            "storeUrl": self._settings.get(f"{self.setting_prefix}_STORE_URL", self.store_url),
            "game": "yugioh",
            "strict": False,
            "sortTypes": [{"type": "title", "asc": True, "order": 1}],
            "title": "",
            "variants": None,
            "priceGreaterThan": None,
            "priceLessThan": None,
            "instockOnly": True,
            "overallQuantityGreaterThan": 0,
            "limit": PAGE_SIZE,
            "offset": offset,
        }
        return scrapy.Request(
            API_URL,
            method="POST",
            body=json.dumps(payload),
            headers=HEADERS,
            callback=self.parse_page,
            errback=self.request_failed,
            cb_kwargs={"offset": offset},
            dont_filter=True,
        )

    def parse_page(self, response, offset: int):
        try:
            data = response.json()
            total, products = int(data["count"]), data["products"]
        except (ValueError, KeyError, TypeError) as e:
            self._fail(f"unexpected BinderPOS response at offset={offset}: {e!r}")
        self.pages += 1
        if self.total is not None and total != self.total:
            self.logger.warning("BinderPOS count changed mid-crawl: %s -> %s", self.total, total)
        self.total = total

        for p in products:
            pid = p.get("shopifyId") or p.get("id")
            if pid in self.seen_ids:
                self.crawler.stats.inc_value(f"{self.name}/duplicate_ids")
                continue
            self.seen_ids.add(pid)
            yield {"raw": p}

        if not products or offset + len(products) >= total:
            return
        max_pages = self._settings.getint(f"{self.setting_prefix}_MAX_PAGES", 100)
        if self.pages >= max_pages:
            self._fail(f"more than {self.pages} pages: the collection grew past what the spider expects")
        yield self.page_request(offset + PAGE_SIZE)

    def request_failed(self, failure):
        self._fail(f"request failed after retries: {failure.request.url} {failure.value!r}")

    def _fail(self, reason: str):
        self.failure = self.failure or reason
        self.logger.error("Run failed: %s", reason)
        raise CloseSpider("failed")

    def verdict(self, close_reason: str) -> str | None:
        """None if the crawl is complete and trustworthy, else the reason it isn't."""
        if self.failure:
            return self.failure
        if close_reason != "finished":
            return f"spider closed early: {close_reason}"
        tolerance = self._settings.getfloat(f"{self.setting_prefix}_COUNT_TOLERANCE", 0.01)
        return count_problem(len(self.seen_ids), self.total, tolerance)
