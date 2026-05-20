import json
import re
from typing import Optional


def extract_meta_content(html: str, key: str) -> Optional[str]:
    pattern = rf"<meta[^>]+(?:property|name)=[\"']{re.escape(key)}[\"'][^>]+content=[\"'](.*?)[\"']"
    match = re.search(pattern, html, flags=re.IGNORECASE | re.DOTALL)
    if not match:
        return None
    return match.group(1).strip()


def extract_json_ld(html: str) -> list:
    blocks = re.findall(
        r"<script[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
        html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    parsed = []
    for block in blocks:
        try:
            parsed.append(json.loads(block))
        except Exception:
            continue
    return parsed


def iter_json_values(value):
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from iter_json_values(item)
    elif isinstance(value, list):
        for item in value:
            yield from iter_json_values(item)


def extract_product_from_json_ld(items: list) -> dict:
    for item in items:
        for node in iter_json_values(item):
            node_type = node.get("@type")
            if isinstance(node_type, list):
                if "Product" not in node_type:
                    continue
            elif node_type != "Product":
                continue

            name = node.get("name")
            image = node.get("image")
            offers = node.get("offers")
            price = None
            currency = None

            if isinstance(offers, list) and offers:
                offers = offers[0]
            if isinstance(offers, dict):
                price = offers.get("price") or offers.get("lowPrice") or offers.get("highPrice")
                currency = offers.get("priceCurrency")

            if isinstance(image, list):
                image = image[0] if image else None

            return {
                "name": name,
                "image_url": image,
                "price": price,
                "currency": currency,
            }

    return {}


def normalize_price(value: Optional[str], currency: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if "₹" in text or "Rs" in text:
        return text.replace("Rs.", "₹").replace("Rs", "₹").strip()
    if currency and currency.upper() == "INR":
        return f"₹{text}"
    return text
