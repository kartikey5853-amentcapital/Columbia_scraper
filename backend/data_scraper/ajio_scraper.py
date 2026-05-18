"""
AJIO Columbia Product Scraper
=============================
Scrapes products from an AJIO search/listing URL and saves them to JSON.

Install:
    pip install playwright
    playwright install chromium

Run:
    python ajio_scraper.py --limit 50
    python ajio_scraper.py --limit 50 --headless
"""

import argparse
import asyncio
import json
import re
import logging
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse, parse_qs, urlencode

from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeoutError


DEFAULT_SEARCH_URL = (
    "https://www.ajio.com/b/columbia"
    "?query=%3Arelevance%3Abrand%3AColumbia"
    "&classifier=intent"
    "&gridColumns=3"
    "&customerType=New"
    "&segmentIds="
    "&customertype=New"
    "&visualFiltersState=Jackets%20%26%20Coats%3AF%7CMen%20Tshirts%3AF%7CMen%20Shirts%3AF%7CTrouser%20%26%20Pants%3AF"
)

DEFAULT_LIMIT = 100
BASE_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BASE_DIR / "columbia_data"
LOG_DIR = BASE_DIR / "logs"
DEFAULT_OUTPUT = str(DATA_DIR / "ajio_products.json")
LOG_FILE = LOG_DIR / "ajio_scraper.log"
INDEX_FILE = DATA_DIR / "embeddings_ajio.index"
METADATA_FILE = DATA_DIR / "metadata_ajio.pkl"
CHECKPOINT_SIZE = 25
BASE_URL = "https://www.ajio.com"

DATA_DIR.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
    ],
)
log = logging.getLogger("ajio")


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text or None


def absolute_url(url: str | None) -> str | None:
    if not url:
        return None
    return urljoin(BASE_URL, url)


def extract_product_id(url: str | None) -> str | None:
    if not url:
        return None

    m = re.search(r"/p/([^/?#]+)", url, re.IGNORECASE)
    if m:
        return m.group(1)

    m = re.search(r"/p-([A-Z0-9]+)", url, re.IGNORECASE)
    if m:
        return m.group(1)

    return None


def first_value(obj: dict, keys: list[str]) -> Any:
    lowered = {str(k).lower(): v for k, v in obj.items()}
    for key in keys:
        if key.lower() in lowered:
            return lowered[key.lower()]
    return None


def product_key(product: dict) -> str | None:
    return product.get("product_id") or product.get("url") or product.get("name")


def load_existing_products(output_path: Path) -> list[dict]:
    if output_path.exists():
        with open(output_path, encoding="utf-8") as f:
            return json.load(f)
    return []


def merge_products(existing: list[dict], incoming: list[dict]) -> list[dict]:
    combined = []
    seen = set()

    for product in existing + incoming:
        key = product_key(product)
        if not key or key in seen:
            continue
        seen.add(key)
        combined.append(product)

    return combined


def checkpoint_save(output_path: Path, incoming: list[dict], pending: int, checkpoint_size: int, force: bool = False) -> int:
    if not force and pending < checkpoint_size:
        return pending

    existing = load_existing_products(output_path)
    merged = merge_products(existing, incoming)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("Saved %s products to %s", len(merged), output_path)
    return 0


def start_indexer(products_path: Path, batch_size: int) -> subprocess.Popen | None:
    script_path = BASE_DIR / "build_index.py"
    if not script_path.exists():
        log.warning("Indexer not found at %s", script_path)
        return None

    log_file = LOG_DIR / "ajio_indexer.log"
    args = [
        sys.executable,
        str(script_path),
        "--watch",
        "--products",
        str(products_path),
        "--index",
        str(INDEX_FILE),
        "--metadata",
        str(METADATA_FILE),
        "--batch-size",
        str(batch_size),
        "--log",
        str(log_file),
    ]

    log.info("Starting indexer: %s", " ".join(args))
    return subprocess.Popen(args, cwd=str(BASE_DIR))


def extract_price(value: Any) -> str | None:
    if value is None:
        return None

    if isinstance(value, (int, float)):
        return f"₹{value:g}"

    if isinstance(value, dict):
        for key in [
            "formattedValue",
            "formatted_value",
            "displayValue",
            "sellingPrice",
            "offerPrice",
            "price",
            "value",
            "mrp",
        ]:
            price = extract_price(first_value(value, [key]))
            if price:
                return price
        return None

    if isinstance(value, list):
        for item in value:
            price = extract_price(item)
            if price:
                return price
        return None

    text = clean_text(value)
    if not text:
        return None

    m = re.search(r"(?:₹|Rs\.?|INR)\s*[\d,]+(?:\.\d+)?", text, re.IGNORECASE)
    if m:
        return (
            m.group(0)
            .replace("Rs.", "₹")
            .replace("Rs", "₹")
            .replace("INR", "₹")
            .strip()
        )

    m = re.search(r"\b[\d,]{3,}(?:\.\d+)?\b", text)
    if m:
        return f"₹{m.group(0)}"

    return None


def extract_image(value: Any) -> str | None:
    if value is None:
        return None

    if isinstance(value, str):
        image = value.strip()
        if not image or image.startswith("data:") or image.endswith(".svg"):
            return None
        return absolute_url(image)

    if isinstance(value, dict):
        for key in [
            "url",
            "imageUrl",
            "imageURL",
            "image",
            "src",
            "thumbnail",
            "thumbnailUrl",
            "mediaUrl",
        ]:
            image = extract_image(first_value(value, [key]))
            if image:
                return image
        return None

    if isinstance(value, list):
        for item in value:
            image = extract_image(item)
            if image:
                return image
        return None

    return None


def normalize_product(raw: dict) -> dict | None:
    url = first_value(
        raw,
        [
            "url",
            "productUrl",
            "productURL",
            "product_url",
            "pdpUrl",
            "pdpURL",
            "webURL",
            "webUrl",
            "link",
            "href",
        ],
    )

    url = absolute_url(clean_text(url))

    product_id = (
        clean_text(
            first_value(
                raw,
                [
                    "code",
                    "productId",
                    "productID",
                    "product_id",
                    "skuId",
                    "skuID",
                    "styleCode",
                    "id",
                ],
            )
        )
        or extract_product_id(url)
    )

    brand = clean_text(first_value(raw, ["brandName", "brand", "brand_name"]))

    name = clean_text(
        first_value(
            raw,
            [
                "name",
                "productName",
                "product_name",
                "title",
                "displayName",
            ],
        )
    )

    if brand and name and brand.lower() not in name.lower():
        name = f"{brand} {name}"

    price = extract_price(
        first_value(
            raw,
            [
                "price",
                "sellingPrice",
                "selling_price",
                "offerPrice",
                "offer_price",
                "discountedPrice",
                "priceData",
                "wasPriceData",
            ],
        )
    )

    image_url = extract_image(
        first_value(
            raw,
            [
                "images",
                "image",
                "imageUrl",
                "imageURL",
                "galleryImages",
                "thumbnail",
                "thumbnailUrl",
            ],
        )
    )

    looks_like_product = bool(
        (url and "/p/" in url)
        or (product_id and name)
        or (name and price and image_url)
    )

    if not looks_like_product:
        return None

    return {
        "product_id": product_id,
        "name": name,
        "price": price,
        "url": url,
        "image_url": image_url,
        "scraped_at": now_iso(),
    }


def walk_json_for_products(data: Any) -> list[dict]:
    found: list[dict] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            product = normalize_product(node)
            if product:
                found.append(product)

            for value in node.values():
                walk(value)

        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(data)
    return found


def dedupe_products(products: list[dict], limit: int) -> list[dict]:
    out = []
    seen = set()

    for product in products:
        key = product.get("url") or product.get("product_id") or product.get("name")
        if not key or key in seen:
            continue

        seen.add(key)
        out.append(product)

        if len(out) >= limit:
            break

    return out


async def dismiss_overlays(page) -> None:
    selectors = [
        "button:has-text('Accept')",
        "button:has-text('OK')",
        "button:has-text('Got it')",
        "button:has-text('Allow')",
        "button:has-text('Not Now')",
        "button:has-text('Maybe Later')",
        "[aria-label='Close']",
        "[aria-label='close']",
        "button[class*='close']",
        "div[class*='close']",
        ".ic-close-quickview",
    ]

    for selector in selectors:
        try:
            element = page.locator(selector).first
            if await element.is_visible(timeout=700):
                await element.click(timeout=1500)
                await page.wait_for_timeout(400)
        except Exception:
            pass


async def count_product_links(page) -> int:
    return await page.evaluate(
        r"""() => {
            const links = [...document.querySelectorAll('a[href*="/p/"]')];
            return new Set(links.map(a => new URL(a.href, location.origin).href)).size;
        }"""
    )


async def click_load_more_if_real(page) -> bool:
    labels = ["Load More", "Show More", "View More", "MORE"]

    for label in labels:
        try:
            button = page.locator(
                f"button:has-text('{label}'), div[role='button']:has-text('{label}'), span:has-text('{label}')"
            ).last

            if not await button.is_visible(timeout=800):
                continue

            box = await button.bounding_box()
            if not box or box["y"] < 250:
                continue

            await button.scroll_into_view_if_needed()
            await button.click(timeout=2500)
            await page.wait_for_timeout(2500)
            print(f"\n  Clicked '{label}'")
            return True

        except Exception:
            continue

    return False


async def scroll_to_load(page, target: int) -> None:
    previous = -1
    stale_rounds = 0

    for _ in range(90):
        count = await count_product_links(page)
        print(f"  Product links in DOM: {count}", end="\r", flush=True)

        if count >= target:
            break

        if count > previous:
            previous = count
            stale_rounds = 0
        else:
            stale_rounds += 1

        if stale_rounds >= 3:
            clicked = await click_load_more_if_real(page)
            if clicked:
                stale_rounds = 0
                continue

        if stale_rounds >= 8:
            break

        await page.evaluate("window.scrollBy(0, Math.max(window.innerHeight * 0.9, 750))")
        await page.wait_for_timeout(1300)

    print()


async def extract_products_from_dom(page) -> list[dict]:
    items = await page.evaluate(
        r"""() => {
            const moneyRe = /(?:₹|Rs\.?|INR)\s*[\d,]+(?:\.\d+)?/i;

            function clean(s) {
                return (s || '').replace(/\s+/g, ' ').trim() || null;
            }

            function bestImage(root) {
                const imgs = [...root.querySelectorAll('img')];

                for (const img of imgs) {
                    const srcset = img.getAttribute('srcset') || '';
                    if (srcset) {
                        const best = srcset
                            .split(',')
                            .map(s => s.trim().split(/\s+/))
                            .filter(p => p[0])
                            .sort((a, b) => (parseInt(b[1]) || 0) - (parseInt(a[1]) || 0))[0];

                        if (best && best[0] && !best[0].startsWith('data:') && !best[0].endsWith('.svg')) {
                            return new URL(best[0], location.origin).href;
                        }
                    }

                    const src =
                        img.getAttribute('data-src') ||
                        img.getAttribute('data-original') ||
                        img.getAttribute('src');

                    if (src && !src.startsWith('data:') && !src.endsWith('.svg')) {
                        return new URL(src, location.origin).href;
                    }
                }

                return null;
            }

            function cardRoot(link) {
                let node = link;

                for (let i = 0; i < 10 && node && node !== document.body; i++) {
                    const text = clean(node.innerText) || '';
                    const hasPrice = moneyRe.test(text);
                    const hasImage = node.querySelector && node.querySelector('img');

                    if (hasPrice && hasImage) {
                        return node;
                    }

                    node = node.parentElement;
                }

                return link;
            }

            function inferName(root, link) {
                const aria = clean(link.getAttribute('aria-label') || link.getAttribute('title'));
                if (aria && !moneyRe.test(aria)) return aria;

                const imgAlt = clean(root.querySelector('img')?.getAttribute('alt'));
                if (imgAlt && !moneyRe.test(imgAlt)) return imgAlt;

                const preferred = root.querySelector(
                    '.brand, .nameCls, .prod-name, .product-name, .product-title, ' +
                    '[class*="brand"], [class*="Brand"], [class*="name"], [class*="Name"], ' +
                    'h2, h3, h4'
                );

                const preferredText = clean(preferred?.innerText);
                if (preferredText && !moneyRe.test(preferredText)) return preferredText;

                const lines = (root.innerText || '')
                    .split('\n')
                    .map(clean)
                    .filter(Boolean)
                    .filter(line => !moneyRe.test(line))
                    .filter(line => !/% off/i.test(line))
                    .filter(line => !/wishlist|rating|review|add to|quickview/i.test(line));

                return lines.slice(0, 2).join(' ') || null;
            }

            function inferPrice(root) {
                const priceNode = root.querySelector(
                    '.price, .prod-sp, .offer-pric, [class*="price"], [class*="Price"], [class*="offer"], [class*="Offer"]'
                );

                const direct = clean(priceNode?.innerText);
                const directMatch = direct && direct.match(moneyRe);
                if (directMatch) return directMatch[0];

                const text = clean(root.innerText);
                const match = text && text.match(moneyRe);
                return match ? match[0] : null;
            }

            const seen = new Set();
            const results = [];

            for (const link of document.querySelectorAll('a[href*="/p/"]')) {
                const url = new URL(link.href, location.origin).href;
                if (seen.has(url)) continue;
                seen.add(url);

                const root = cardRoot(link);

                results.push({
                    url,
                    name: inferName(root, link),
                    price: inferPrice(root),
                    image_url: bestImage(root)
                });
            }

            return results;
        }"""
    )

    products = []
    for item in items:
        url = item.get("url")
        products.append(
            {
                "product_id": extract_product_id(url),
                "name": clean_text(item.get("name")),
                "price": clean_text(item.get("price")),
                "url": url,
                "image_url": item.get("image_url"),
                "scraped_at": now_iso(),
            }
        )

    return products


async def extract_products_from_page_json(page) -> list[dict]:
    payloads = await page.evaluate(
        r"""() => {
            const out = [];

            for (const script of document.querySelectorAll('script[type="application/ld+json"]')) {
                try { out.push(JSON.parse(script.textContent)); } catch (e) {}
            }

            const next = document.querySelector('#__NEXT_DATA__');
            if (next && next.textContent) {
                try { out.push(JSON.parse(next.textContent)); } catch (e) {}
            }

            for (const script of document.querySelectorAll('script')) {
                const text = script.textContent || '';

                if (!text.includes('/p/') && !text.toLowerCase().includes('product')) {
                    continue;
                }

                const match = text.match(/\{[\s\S]{500,}\}/);
                if (match) {
                    try { out.push(JSON.parse(match[0])); } catch (e) {}
                }
            }

            return out;
        }"""
    )

    products = []
    for payload in payloads:
        products.extend(walk_json_for_products(payload))

    return products


def build_ajio_api_url(search_url: str, current_page: int, page_size: int) -> str:
    parsed = urlparse(search_url)
    qs = parse_qs(parsed.query)

    query = qs.get("query", [":relevance:brand:Columbia"])[0]
    grid_columns = qs.get("gridColumns", ["3"])[0]

    params = {
        "fields": "FULL",
        "query": query,
        "pageSize": str(page_size),
        "currentPage": str(current_page),
        "sortBy": "relevance",
        "gridColumns": grid_columns,
        "advfilter": "true",
        "platform": "Desktop",
    }

    if qs.get("classifier"):
        params["classifier"] = qs["classifier"][0]

    if qs.get("visualFiltersState"):
        params["visualFiltersState"] = qs["visualFiltersState"][0]

    return f"{BASE_URL}/api/search?{urlencode(params)}"


async def fetch_api_products(page, search_url: str, limit: int) -> list[dict]:
    products = []
    page_size = min(max(limit, 45), 100)
    max_pages = max(1, (limit // page_size) + 3)

    for current_page in range(max_pages):
        api_url = build_ajio_api_url(search_url, current_page, page_size)

        try:
            response = await page.request.get(
                api_url,
                headers={
                    "accept": "application/json, text/plain, */*",
                    "referer": search_url,
                    "user-agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/124.0.0.0 Safari/537.36"
                    ),
                },
                timeout=20_000,
            )

            if not response.ok:
                continue

            data = await response.json()
            found = walk_json_for_products(data)

            if not found:
                break

            products.extend(found)

            if len(dedupe_products(products, limit)) >= limit:
                break

        except Exception:
            break

    return products


async def scrape(
    search_url: str,
    limit: int,
    output: str,
    headless: bool,
    checkpoint_size: int,
    use_indexer: bool,
) -> list[dict]:
    captured_api_products: list[dict] = []
    pending_since_save = 0
    output_path = Path(output)

    indexer_proc = None
    if use_indexer:
        indexer_proc = start_indexer(output_path, checkpoint_size)

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=headless,
            args=[
                "--no-sandbox",
                "--disable-blink-features=AutomationControlled",
                "--disable-dev-shm-usage",
            ],
        )

        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1440, "height": 900},
            locale="en-IN",
            timezone_id="Asia/Kolkata",
            extra_http_headers={
                "Accept-Language": "en-IN,en;q=0.9",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
        )

        await context.add_init_script(
            """
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
            Object.defineProperty(navigator, 'languages', { get: () => ['en-IN', 'en'] });
            Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
            """
        )

        page = await context.new_page()

        async def capture_response(response) -> None:
            nonlocal pending_since_save
            try:
                url = response.url.lower()
                content_type = (response.headers.get("content-type") or "").lower()

                if "json" not in content_type:
                    return

                if not any(token in url for token in ["search", "products", "catalog", "plp"]):
                    return

                data = await response.json()
                found = walk_json_for_products(data)

                if found:
                    captured_api_products.extend(found)
                    pending_since_save += len(found)
                    pending_since_save = checkpoint_save(
                        output_path,
                        captured_api_products,
                        pending_since_save,
                        checkpoint_size,
                    )

            except Exception:
                pass

        page.on("response", lambda response: asyncio.create_task(capture_response(response)))

        print(f"[1/6] Opening: {search_url}")
        await page.goto(search_url, timeout=90_000, wait_until="domcontentloaded")

        print("[2/6] Waiting for initial render ...")
        try:
            await page.wait_for_load_state("networkidle", timeout=20_000)
        except PlaywrightTimeoutError:
            pass

        await page.wait_for_timeout(4000)

        print("[3/6] Dismissing overlays ...")
        await dismiss_overlays(page)

        print("[4/6] Trying AJIO search API ...")
        direct_api_products = await fetch_api_products(page, search_url, limit)
        print(f"      Direct API products: {len(direct_api_products)}")

        product_link_count = await count_product_links(page)
        print(f"[i] Initial product links found: {product_link_count}")

        print(f"[5/6] Scrolling to load up to {limit} products ...")
        await scroll_to_load(page, limit)

        print("[6/6] Extracting product data ...")
        dom_products = await extract_products_from_dom(page)
        page_json_products = await extract_products_from_page_json(page)

        print(f"      DOM products: {len(dom_products)}")
        print(f"      Page JSON products: {len(page_json_products)}")
        print(f"      Captured API products: {len(captured_api_products)}")

        products = dedupe_products(
            direct_api_products + captured_api_products + dom_products + page_json_products,
            limit,
        )

        if not products:
            Path("ajio_debug.html").write_text(await page.content(), encoding="utf-8")
            await page.screenshot(path="ajio_debug.png", full_page=True)
            print("      Saved debug files: ajio_debug.html, ajio_debug.png")

        await browser.close()

    pending_since_save = checkpoint_save(
        output_path,
        products,
        pending_since_save,
        checkpoint_size,
        force=True,
    )

    if indexer_proc and indexer_proc.poll() is None:
        log.info("Indexer still running in background (PID %s).", indexer_proc.pid)

    return products


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Scrape AJIO listing/search products.")
    parser.add_argument("--url", default=DEFAULT_SEARCH_URL, help="AJIO listing/search URL")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="Maximum products to scrape")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help="Output JSON path")
    parser.add_argument("--headless", action="store_true", help="Run browser invisibly")
    parser.add_argument("--checkpoint", type=int, default=CHECKPOINT_SIZE,
                        help="Save JSON after N new products")
    parser.add_argument("--no-indexer", action="store_true",
                        help="Disable parallel embedding indexer")
    return parser.parse_args()


async def main() -> None:
    args = parse_args()

    products = await scrape(
        search_url=args.url,
        limit=args.limit,
        output=args.output,
        headless=args.headless,
        checkpoint_size=args.checkpoint,
        use_indexer=not args.no_indexer,
    )

    print(f"\n✅ {len(products)} products → '{args.output}'")

    if products:
        print("\nSample:")
        print(json.dumps(products[0], ensure_ascii=False, indent=4))
    else:
        print("\n⚠ 0 products scraped.")
        print("  Open ajio_debug.png/html to check for CAPTCHA, blocked page, or changed markup.")
        print("  Try visible mode first: python ajio_scraper.py --limit 50")


if __name__ == "__main__":
    asyncio.run(main())