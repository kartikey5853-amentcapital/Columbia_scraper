import re
import sys
from pathlib import Path
from typing import Optional

import requests

from product_url_extractors import (
    extract_meta_content,
    extract_json_ld,
    extract_product_from_json_ld,
    normalize_price,
)

SCRAPER_DIR = Path(__file__).resolve().parent / "scraper"
if str(SCRAPER_DIR) not in sys.path:
    sys.path.insert(0, str(SCRAPER_DIR))


def _fetch_with_playwright(platform: str, url: str) -> Optional[dict]:
    if platform not in {"amazon", "myntra", "ajio", "tatacliq"}:
        return None

    try:
        import retailer_playwright
    except Exception:
        return None

    try:
        results = retailer_playwright.scrape_retailer_links_with_playwright([(platform, url)])
    except Exception:
        return None

    if not results:
        return None

    item = results[0] or {}
    return {
        "product_name": item.get("product_name", "") or "",
        "price": item.get("price", "") or "",
        "image_url": item.get("image_url", "") or "",
    }


def fetch_product_from_url(platform: str, url: str) -> Optional[dict]:
    if not url:
        return None

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept-Language": "en-IN,en;q=0.9",
    }

    html = ""
    title = None
    image_url = None
    price = None

    try:
        response = requests.get(url, timeout=12, headers=headers)
        response.raise_for_status()
        html = response.text
    except Exception:
        html = ""

    if html:
        json_ld = extract_json_ld(html)
        product = extract_product_from_json_ld(json_ld)

        title = product.get("name") or extract_meta_content(html, "og:title")
        if not title:
            title_match = re.search(r"<title>(.*?)</title>", html, flags=re.IGNORECASE | re.DOTALL)
            title = title_match.group(1).strip() if title_match else None

        image_url = product.get("image_url") or extract_meta_content(html, "og:image")
        price_value = product.get("price")
        price_currency = product.get("currency")

        if price_value is None:
            price_match = re.search(r"₹\s*[\d,]+(?:\.\d+)?", html)
            price_value = price_match.group(0).strip() if price_match else None

        price = normalize_price(price_value, price_currency)

    if not (title and image_url and price):
        fallback = _fetch_with_playwright(platform, url)
        if fallback:
            title = title or fallback.get("product_name")
            image_url = image_url or fallback.get("image_url")
            price = price or fallback.get("price")

    if not any([title, image_url, price]):
        return None

    return {
        "platform": platform,
        "product_name": title or "",
        "price": price or "",
        "url": url,
        "image_url": image_url or "",
        "similarity_score": None,
        "similarity_flag": False,
        "price_flag": False,
        "manual": True,
    }
