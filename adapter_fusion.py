"""Fusion Gaming adapter: one BinderPOS products/forStore item or Shopify products.json product -> CardRec.

Fusion's listings follow the same BinderPOS conventions as Trinity's ("Bottomless Trap Hole [GEIM-EN045] Rare",
option "Title" with values like "Near Mint 1st Edition", rarity and edition tags), so the product is reshaped into the
USF item form and parsed by parser.parse_item. Differences handled here:
  - BinderPOS (`portal.binderpos.com/external/shopify/products/forStore`) supplies real `quantity` per variant and
    `setName` per product, with Shopify IDs in `shopifyId` and tags as a comma-separated string.
  - Legacy Shopify `products.json` has no stock counts (only `available` -> quantity None) and no set name (`set_name`
    stays None and "no_set_name" is ignored).
"""
from __future__ import annotations

import parser
from parser import CardRec


def _extract_tags(product: dict) -> tuple[list[str], str | None]:
    raw_tags = product.get("tags") or []
    tags = [t.strip() for t in raw_tags.split(",") if t.strip()] if isinstance(raw_tags, str) else list(raw_tags)
    set_name = (product.get("setName") or "").strip() or None
    if set_name and not any(t.startswith("YGO_") for t in tags):
        tags.append(f"YGO_{set_name}")
    return tags, set_name


def _image_url(product: dict) -> str | None:
    images = product.get("images") or []
    if images:
        return parser.https_url(images[0].get("src"))
    img = product.get("img") or product.get("tcgImage")
    if not img or "NoPicAvailable" in img or "cardNoImage" in img:
        return None
    return parser.https_url(img)


def to_usf_shape(product: dict) -> tuple[dict, dict[int, tuple[int | None, bool]], str | None]:
    """(item in the shape parser.parse_item reads, variant id -> (quantity, in_stock), set_name)."""
    tags, set_name = _extract_tags(product)
    raw_variants = product.get("variants") or []
    values = list((product.get("options") or [{}])[0].get("values") or [])
    if not values:
        for v in raw_variants:
            lbl = v.get("option1") or v.get("title")
            if lbl and lbl not in values:
                values.append(lbl)

    variants, stock = [], {}
    for v in raw_variants:
        label = v.get("option1") or v.get("title")
        vid = int(v.get("shopifyId") or v["id"])
        try:
            price = float(v.get("price"))
        except (TypeError, ValueError):
            price = 0.0
        if "quantity" in v and v["quantity"] is not None:
            qty = int(v["quantity"])
            in_stock = qty > 0
            stock[vid] = (qty, in_stock)
            avail = qty
        else:
            in_stock = v.get("available") is True
            stock[vid] = (None, in_stock)
            avail = 1 if in_stock else 0
        variants.append({"id": vid, "sku": v.get("sku") or None, "price": price, "available": avail,
                         "options": [values.index(label)] if label in values else []})
    pid = int(product.get("shopifyId") or product["id"])
    item = {"id": pid, "title": product["title"], "tags": tags,
            "urlName": product.get("handle", ""), "options": [{"name": "Title", "values": values}] if values else [],
            "variants": variants}
    return item, stock, set_name


def parse_item(product: dict) -> CardRec:
    item, stock, set_name = to_usf_shape(product)
    rec = parser.parse_item(item)
    for v in rec.variants:
        qty, in_stock = stock.get(v.variant_id, (None, False))
        v.quantity = qty
        v.in_stock = in_stock
    if not set_name:
        rec.problems = [p for p in rec.problems if p != "no_set_name"]
    rec.image_url = _image_url(product)
    product_type = product.get("product_type") or product.get("productType")
    if product_type != "Yugioh Single":
        rec.problems.append(f"not_a_single:{product_type}")
        rec.card_key = None
    return rec
