"""Fantasy Forged (fantasyforged.ca, Orangeville ON) Yu-Gi-Oh singles via BinderPOS's public API.

Same BinderPOS `products/forStore` flow and card format as Fusion Gaming (`FusionSpider` + `adapter_fusion`):
~5,174 in-stock singles in ~11 requests (~20 s) at `limit=500`, priced in CAD with real per-variant quantities.
"""
from __future__ import annotations

from tcg_tracker.spiders.fusion import FusionSpider

STORE = {"slug": "fantasyforged", "name": "Fantasy Forged", "base_url": "https://www.fantasyforged.ca"}
STORE_URL = "fantasy-forged.myshopify.com"


class FantasyForgedSpider(FusionSpider):
    name = "fantasyforged"
    store = STORE
    store_url = STORE_URL
    setting_prefix = "FANTASYFORGED"
