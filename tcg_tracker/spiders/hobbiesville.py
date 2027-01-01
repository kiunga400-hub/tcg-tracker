"""Hobbiesville (hobbiesville.com) Yu-Gi-Oh singles via StorePass's public search API.

Shopify began answering bots on hobbiesville.com/collections/yugioh-singles.json with HTTP 429 (2026-12), while the
storefront itself renders its singles grid through StorePass (https://storepass.co/saas/search; robots.txt allows all,
ratelimit-policy: 300/60s). Permission: the user phoned the store (2026-10-26).

Flow:
  1. Count request (`with_count=true&no_track=true`) -> expected total & page count.
  2. Pages of 250 sorted `Alphabetical: A-Z` (`in_stock=true`, `convert_to_currency=CAD`), following `next_cursor`
     until `next_cursor` is null or an empty page arrives (0 duplicates on the live crawl; price-sorted paging shifts
     price-tied cards across page boundaries).
  3. Completeness check in `verdict()` against `HOBBIESVILLE_COUNT_TOLERANCE` (1%).
"""
from __future__ import annotations

from urllib.parse import urlencode

import scrapy
from scrapy.exceptions import CloseSpider

import adapter_hobbiesville
from tcg_tracker.spiders.trinity import count_problem

STORE = {"slug": "hobbiesville", "name": "Hobbiesville", "base_url": "https://www.hobbiesville.com"}
API_URL = "https://storepass.co/saas/search"
PAGE_SIZE = 250
# `name` must be requested so StorePass populates `display_name` (the exact Shopify product title).
FIELDS = "id,productId,url,imageUrl,price,name,variantInfo,tags,inventoryLevels,productType"
DEFAULT_CONFIG = {"store_id": "cGCfZUZiX0", "collection_id": "281097830422", "location_id": "35200073750"}


class HobbiesvilleSpider(scrapy.Spider):
    name = "hobbiesville"
    store = STORE
    adapter = staticmethod(adapter_hobbiesville.parse_item)
    # Off-domain StorePass API (~16 requests total for the whole catalogue; 1 s pacing avoids burst 429s).
    custom_settings = {"DOWNLOAD_DELAY": 1.0, "AUTOTHROTTLE_START_DELAY": 1.0, "AUTOTHROTTLE_MAX_DELAY": 30,
                       "RETRY_TIMES": 5}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.seen_ids: set[int | str] = set()
        self.total: int | None = None
        self.total_pages: int = 0
        self.pages = 0
        self.failure: str | None = None

    @property
    def _settings(self):
        return self.crawler.settings

    @property
    def _cfg(self) -> dict:
        cfg = self._settings.getdict("HOBBIESVILLE_STOREPASS_CONFIG")
        return DEFAULT_CONFIG | cfg

    def _base_params(self) -> dict[str, str]:
        cfg = self._cfg
        return {
            "store_id": str(cfg["store_id"]),
            "mongo": "true",
            # Matches hobbiesville.com's StorePass widget: without this flag, StorePass suppresses in-stock cards
            # whose buylist price >= retail price (~2,034 of 3,649 singles on 2026-12-31).
            "override_buylist_gt_price": "true",
            "product_line": "All",
            "shopify_collection_id": str(cfg["collection_id"]),
            "location_id": str(cfg["location_id"]),
            "in_stock": "true",
            "convert_to_currency": "CAD",
            "round_price": "true",
            "limit": str(PAGE_SIZE),
            "no_track": "true",
            "fields": FIELDS,
        }

    async def start(self):
        if not self._settings.get("CONTACT_EMAIL"):
            raise CloseSpider("TCG_CONTACT_EMAIL is not set; the User-Agent must carry a contact address")
        yield self.count_request()

    def count_request(self) -> scrapy.Request:
        params = self._base_params() | {"with_count": "true"}
        return scrapy.Request(f"{API_URL}?{urlencode(params)}", callback=self.parse_count, errback=self.request_failed)

    def parse_count(self, response):
        try:
            data = response.json()
            self.total = int(data["count"])
            self.total_pages = int(data.get("pages") or 0)
        except (ValueError, KeyError, TypeError) as e:
            self._fail(f"could not read count from {response.url}: {e!r}")
        if self.total == 0:
            return
        yield self.page_request(1)

    def page_request(self, page: int, cursor: str | None = None) -> scrapy.Request:
        params = self._base_params() | {"sort": "Alphabetical: A-Z"}
        if cursor:
            params["cursor"] = cursor
        else:
            params["page"] = str(page)
        return scrapy.Request(f"{API_URL}?{urlencode(params)}", callback=self.parse_page, errback=self.request_failed,
                              cb_kwargs={"page": page})

    def parse_page(self, response, page: int):
        try:
            data = response.json()
            products = data["products"]
        except (ValueError, KeyError, TypeError) as e:
            self._fail(f"unexpected StorePass response on page {page}: {e!r}")
        self.pages += 1
        for p in products:
            pid = p.get("productId") or p.get("product_id") or p.get("id")
            if pid in self.seen_ids:
                self.crawler.stats.inc_value("hobbiesville/duplicate_ids")
                continue
            self.seen_ids.add(pid)
            yield {"raw": p}
        if not products:
            return
        next_cursor = data.get("next_cursor")
        if "next_cursor" in data:
            if not next_cursor:
                return
        elif self.total_pages and page >= self.total_pages:
            return
        if page >= self._settings.getint("HOBBIESVILLE_MAX_PAGES", 60):
            self._fail(f"more than {page} pages: the collection grew past what the spider expects")
        yield self.page_request(page + 1, cursor=next_cursor)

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
        tolerance = self._settings.getfloat("HOBBIESVILLE_COUNT_TOLERANCE", 0.01)
        return count_problem(len(self.seen_ids), self.total, tolerance)
