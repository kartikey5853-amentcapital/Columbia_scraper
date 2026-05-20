"""
Myntra Columbia Product Scraper
===============================
Scrapes Columbia products from a Myntra search/listing URL and saves them to JSON.

Install:
    pip install playwright
    playwright install chromium

Run:
    python myntra_scraper.py --limit 2900
    python myntra_scraper.py --limit 2900 --headless
"""

import argparse
import asyncio
import contextlib
import json
import re
import logging
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from playwright.async_api import (
    Error as PlaywrightError,
    TimeoutError as PlaywrightTimeoutError,
    async_playwright,
)


DEFAULT_SEARCH_URL = "https://www.myntra.com/columbia?rawQuery=columbia"
DEFAULT_LIMIT = 2900
BASE_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BASE_DIR / "columbia_data"
LOG_DIR = BASE_DIR / "logs"
DEFAULT_OUTPUT = str(DATA_DIR / "myntra_columbia_products.json")
LOG_FILE = LOG_DIR / "myntra_scraper.log"
INDEX_FILE = DATA_DIR / "embeddings_myntra.index"
METADATA_FILE = DATA_DIR / "metadata_myntra.pkl"
CHECKPOINT_SIZE = 25
BASE_URL = "https://www.myntra.com"
TARGET_BRAND = "columbia"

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
log = logging.getLogger("myntra")

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass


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


def is_columbia_text(*values: Any) -> bool:
    text = " ".join(clean_text(v) or "" for v in values).lower()
    return bool(re.search(r"\bcolumbia\b", text))


def extract_product_id(url: str | None) -> str | None:
    if not url:
        return None

    m = re.search(r"/(\d+)(?:/buy|$|\?)", url)
    if m:
        return m.group(1)

    m = re.search(r"/([0-9]{5,})/", url)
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
    product_id = clean_text(product.get("product_id"))
    if product_id and product_id.lower() not in {"none", "null", "undefined"}:
        return f"id:{product_id}"

    url = clean_text(product.get("url"))
    if url:
        url = re.sub(r"[?#].*$", "", url).rstrip("/").lower()
        return f"url:{url}"

    name = clean_text(product.get("name"))
    if name:
        return f"name:{name.lower()}"

    return None


def is_real_product(product: dict) -> bool:
    if not is_columbia_text(product.get("brand"), product.get("name")):
        return False

    url = clean_text(product.get("url"))
    image_url = clean_text(product.get("image_url"))
    product_id = clean_text(product.get("product_id")) or extract_product_id(url)

    if not product_id or not url or not image_url:
        return False

    return "/buy" in url.lower()


def load_existing_products(output_path: Path) -> list[dict]:
    if output_path.exists():
        with open(output_path, encoding="utf-8") as f:
            return json.load(f)
    return []


def merge_products(existing: list[dict], incoming: list[dict]) -> list[dict]:
    combined = []
    seen = set()

    for product in incoming + existing:
        if not is_real_product(product):
            continue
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

    log_file = LOG_DIR / "myntra_indexer.log"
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
            "discountedPrice",
            "sellingPrice",
            "price",
            "mrp",
            "value",
            "formattedValue",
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
            "src",
            "url",
            "image",
            "imageUrl",
            "searchImage",
            "landingPageUrl",
            "thumbnail",
            "thumbnailUrl",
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
    brand = clean_text(
        first_value(raw, ["brand", "brandName", "brand_name", "manufacturer"])
    )

    name = clean_text(
        first_value(
            raw,
            [
                "product",
                "productName",
                "product_name",
                "name",
                "title",
                "productTitle",
                "styleName",
            ],
        )
    )

    product_text = clean_text(
        first_value(raw, ["productDisplayName", "displayName", "description"])
    )

    if not is_columbia_text(brand, name, product_text):
        return None

    url = first_value(
        raw,
        [
            "landingPageUrl",
            "productUrl",
            "productURL",
            "url",
            "pdpUrl",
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
                    "productId",
                    "productID",
                    "product_id",
                    "styleId",
                    "skuId",
                    "id",
                ],
            )
        )
        or extract_product_id(url)
    )

    final_name = name or product_text
    if brand and final_name and brand.lower() not in final_name.lower():
        final_name = f"{brand} {final_name}"

    price = extract_price(
        first_value(
            raw,
            [
                "discountedPrice",
                "sellingPrice",
                "price",
                "mrp",
                "priceInfo",
                "sizes",
            ],
        )
    )

    image_url = extract_image(
        first_value(
            raw,
            [
                "searchImage",
                "image",
                "images",
                "imageUrl",
                "productImages",
                "thumbnail",
                "src",
            ],
        )
    )

    if not final_name and not url:
        return None

    return {
        "product_id": product_id,
        "brand": brand or "Columbia",
        "name": final_name,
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
        if not is_real_product(product):
            continue

        key = product_key(product)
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
        "[aria-label='Close']",
        "[aria-label='close']",
        "button[class*='close']",
        "span[class*='close']",
        "div[class*='close']",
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
            const links = [...document.querySelectorAll('a[href*="/buy"], a[href*="/products/"]')];
            const productLinks = links
                .map(a => new URL(a.href, location.origin).href)
                .filter(href => /\/\d+\/buy|\/buy/.test(href));
            return new Set(productLinks).size;
        }"""
    )


async def goto_with_retries(page, url: str, attempts: int = 3) -> None:
    last_error: Exception | None = None

    for attempt in range(1, attempts + 1):
        try:
            await page.goto(url, timeout=90_000, wait_until="domcontentloaded")
            return
        except PlaywrightError as exc:
            last_error = exc
            log.warning("Navigation attempt %d/%d failed: %s", attempt, attempts, exc)
            if attempt == attempts:
                break
            await page.wait_for_timeout(3_000 * attempt)

    assert last_error is not None
    raise last_error


# ── REPLACED: scroll_to_load → paginate_to_load ─────────────────────────────

async def _read_pagination_info(page) -> tuple[int, int]:
    """
    Read current page number and total pages from Myntra's pagination bar.
    Uses JS to scan ALL text nodes so we are not selector-dependent.
    Returns (current_page, total_pages). Falls back to (1, 999) if unreadable
    so the loop just runs until Next button disappears.
    """
    try:
        result = await page.evaluate(r"""
        () => {
            // Walk every visible text node looking for "Page X of Y"
            const walker = document.createTreeWalker(
                document.body, NodeFilter.SHOW_TEXT, null, false
            );
            const re = /[Pp]age\s+(\d+)\s+of\s+(\d+)/;
            let node;
            while ((node = walker.nextNode())) {
                const m = re.exec(node.textContent);
                if (m) return { current: parseInt(m[1]), total: parseInt(m[2]) };
            }
            // Fallback: look for the pagination container
            const bar = document.querySelector(
                '[class*="pagination"] [class*="Meta"], ' +
                '[class*="pagination"] [class*="meta"], ' +
                '[class*="Pagination"] span, ' +
                '.pagination-paginationMeta'
            );
            if (bar) {
                const m2 = re.exec(bar.innerText || '');
                if (m2) return { current: parseInt(m2[1]), total: parseInt(m2[2]) };
            }
            return null;
        }
        """)
        if result:
            log.info("Pagination detected: page %d of %d", result["current"], result["total"])
            return result["current"], result["total"]
    except Exception as e:
        log.debug("Could not read pagination info: %s", e)
    return 1, 999   # unknown → run until Next disappears


async def _click_next_page(page) -> bool:
    """
    Click Myntra's Next > button via JS evaluation so it works regardless
    of class-name hashing.  Returns True on success, False if last page.
    """
    clicked = await page.evaluate(r"""
    () => {
        // Strategy 1: li.pagination-next > a
        const li = document.querySelector(
            'li.pagination-next, [class*="pagination-next"]'
        );
        if (li) {
            if (li.classList.toString().includes('disable') ||
                li.getAttribute('aria-disabled') === 'true') {
                return 'disabled';
            }
            const a = li.querySelector('a') || li;
            a.click();
            return 'clicked';
        }

        // Strategy 2: any <a> or <button> whose visible text is "Next"
        const all = [...document.querySelectorAll('a, button')];
        for (const el of all) {
            const txt = (el.innerText || el.textContent || '').trim().toLowerCase();
            if (txt === 'next' || txt === 'next >') {
                const cls = el.className || '';
                if (cls.includes('disable')) return 'disabled';
                el.click();
                return 'clicked';
            }
        }

        // Strategy 3: aria-label="Next page"
        const aria = document.querySelector('[aria-label*="Next"], [aria-label*="next"]');
        if (aria) {
            aria.click();
            return 'clicked';
        }

        return 'not_found';
    }
    """)

    if clicked == "clicked":
        log.info("Next button clicked via JS.")
        return True
    if clicked == "disabled":
        log.info("Next button is disabled — last page reached.")
        return False
    log.info("Next button not found in DOM.")
    return False


async def _wait_for_cards(page, timeout_ms: int = 20_000) -> bool:
    """
    Wait until real product cards exist in the DOM.
    Returns True as soon as any selector matches, False on timeout.
    """
    selectors = [
        "li.product-base",
        "ul.results-base > li",
        "div.product-base",
        "a[href*='/buy']",
    ]
    deadline = timeout_ms
    step = 1_000
    for _ in range(deadline // step):
        for sel in selectors:
            try:
                count = await page.locator(sel).count()
                if count >= 5:          # at least 5 cards = real grid
                    log.info("Cards ready (%s, count=%d)", sel, count)
                    return True
            except Exception:
                pass
        await page.wait_for_timeout(step)
    log.warning("Timed out waiting for product cards after %dms", timeout_ms)
    return False


async def _scroll_full_page(page) -> None:
    """Scroll through the page slowly so lazy images render."""
    for _ in range(10):
        await page.evaluate("window.scrollBy(0, window.innerHeight * 0.75)")
        await page.wait_for_timeout(400)
    await page.evaluate("window.scrollTo(0, 0)")
    await page.wait_for_timeout(500)


async def paginate_to_load(
    page,
    target: int,
    captured_api_products: list[dict],
    output_path: Path,
    checkpoint_size: int,
    pending_since_save: int,
) -> tuple[list[dict], list[dict], int]:
    """
    Drive Myntra pagination page-by-page via the Next button.
    Does NOT rely on reading total-page count; stops when:
      - Next button disappears/is disabled, or
      - collected unique products >= target.
    """
    all_dom: list[dict] = []
    all_json: list[dict] = []
    page_num = 0
    MAX_PAGES = 100       # hard safety cap (100 * 48 = 4800 products)

    while page_num < MAX_PAGES:
        page_num += 1
        _, total_pages = await _read_pagination_info(page)
        print(f"  [Page {page_num}] Waiting for cards ...", flush=True)

        # Wait for the product grid to be populated
        cards_ok = await _wait_for_cards(page, timeout_ms=25_000)
        if not cards_ok:
            log.warning("No cards on page %d — stopping.", page_num)
            break

        # Scroll so lazy images load
        await _scroll_full_page(page)

        # Extract products from this page
        dom_products  = await extract_products_from_dom(page)
        json_products = await extract_products_from_page_json(page)

        print(f"  [Page {page_num}] "
              f"DOM={len(dom_products)}  JSON={len(json_products)}  "
              f"API={len(captured_api_products)}  "
              f"Total~{len(all_dom) + len(all_json) + len(captured_api_products)}")

        all_dom.extend(dom_products)
        all_json.extend(json_products)

        # Save checkpoint after every page
        combined = captured_api_products + all_dom + all_json
        pending_since_save += len(dom_products) + len(json_products)
        pending_since_save = checkpoint_save(
            output_path, combined, pending_since_save, checkpoint_size
        )

        # Early-exit if target reached
        if len(dedupe_products(combined, target)) >= target:
            log.info("Target %d reached after page %d.", target, page_num)
            break

        # Try to go to the next page
        clicked = await _click_next_page(page)
        if not clicked:
            log.info("Stopping after page %d (no Next button).", page_num)
            break

        # Brief pause then wait for new cards to load
        await page.wait_for_timeout(2_000)
        try:
            await page.wait_for_load_state("networkidle", timeout=12_000)
        except PlaywrightTimeoutError:
            pass
        await dismiss_overlays(page)

    print(f"  Pagination complete. Pages scraped: {page_num}")
    return all_dom, all_json, pending_since_save


# ── END REPLACEMENT ───────────────────────────────────────────────────────────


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

            function inferBrand(root) {
                const el = root.querySelector(
                    '.product-brand, [class*="brand"], [class*="Brand"]'
                );

                const text = clean(el?.innerText);
                if (text) return text;

                const lines = (root.innerText || '').split('\n').map(clean).filter(Boolean);
                return lines[0] || null;
            }

            function inferName(root, link) {
                const aria = clean(link.getAttribute('aria-label') || link.getAttribute('title'));
                if (aria && !moneyRe.test(aria)) return aria;

                const imgAlt = clean(root.querySelector('img')?.getAttribute('alt'));
                if (imgAlt && !moneyRe.test(imgAlt)) return imgAlt;

                const preferred = root.querySelector(
                    '.product-product, .product-brand, .product-name, .product-title, ' +
                    '[class*="product"], [class*="Product"], h2, h3, h4'
                );

                const preferredText = clean(preferred?.innerText);
                if (preferredText && !moneyRe.test(preferredText)) return preferredText;

                const lines = (root.innerText || '')
                    .split('\n')
                    .map(clean)
                    .filter(Boolean)
                    .filter(line => !moneyRe.test(line))
                    .filter(line => !/% off/i.test(line))
                    .filter(line => !/wishlist|rating|review|add to|view similar/i.test(line));

                return lines.slice(0, 2).join(' ') || null;
            }

            function inferPrice(root) {
                const priceNode = root.querySelector(
                    '.product-discountedPrice, .product-price, [class*="price"], [class*="Price"]'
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

            for (const link of document.querySelectorAll('a[href*="/buy"], a[href*="/products/"]')) {
                const url = new URL(link.href, location.origin).href;

                if (seen.has(url)) continue;
                if (!/\/buy|\/\d+/.test(url)) continue;

                seen.add(url);

                const root = cardRoot(link);
                const brand = inferBrand(root);
                const name = inferName(root, link);

                if (!/\bcolumbia\b/i.test([brand, name, root.innerText].filter(Boolean).join(' '))) {
                    continue;
                }

                results.push({
                    brand,
                    name,
                    price: inferPrice(root),
                    url,
                    image_url: bestImage(root)
                });
            }

            return results;
        }"""
    )

    products = []
    for item in items:
        url = item.get("url")
        brand = clean_text(item.get("brand")) or "Columbia"
        name = clean_text(item.get("name"))

        if not is_columbia_text(brand, name):
            continue

        products.append(
            {
                "product_id": extract_product_id(url),
                "brand": brand,
                "name": name,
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

                if (!text.toLowerCase().includes('columbia') && !text.toLowerCase().includes('product')) {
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


async def scrape(
    search_url: str,
    limit: int,
    output: str,
    headless: bool,
    checkpoint_size: int,
    use_indexer: bool,
) -> list[dict]:
    # ── signature unchanged — all callers / other files are unaffected ─────────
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
        response_tasks: set[asyncio.Task] = set()

        async def capture_response(response) -> None:
            nonlocal pending_since_save
            try:
                url = response.url.lower()
                content_type = (response.headers.get("content-type") or "").lower()

                if "json" not in content_type:
                    return

                if not any(token in url for token in ["search", "products", "product", "myntra"]):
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

        def schedule_capture(response) -> None:
            task = asyncio.create_task(capture_response(response))
            response_tasks.add(task)
            task.add_done_callback(response_tasks.discard)

        page.on("response", schedule_capture)

        print(f"[1/5] Opening: {search_url}")
        await goto_with_retries(page, search_url)

        print("[2/5] Waiting for initial render ...")
        try:
            await page.wait_for_load_state("networkidle", timeout=20_000)
        except PlaywrightTimeoutError:
            pass

        await page.wait_for_timeout(4000)

        print("[3/5] Dismissing overlays ...")
        await dismiss_overlays(page)

        # Wait for the product grid before starting pagination
        print("[i] Waiting for initial product cards ...")
        cards_ready = await _wait_for_cards(page, timeout_ms=30_000)
        if not cards_ready:
            log.warning("No product cards on initial load -- CAPTCHA or login wall?")

        product_link_count = await count_product_links(page)
        print(f"[i] Initial product links found: {product_link_count}")

        # ── CHANGED: pagination instead of infinite scroll ─────────────────────
        print(f"[4/5] Paginating through pages to collect up to {limit} products ...")
        dom_products, page_json_products, pending_since_save = await paginate_to_load(
            page=page,
            target=limit,
            captured_api_products=captured_api_products,
            output_path=output_path,
            checkpoint_size=checkpoint_size,
            pending_since_save=pending_since_save,
        )
        # ── END CHANGE ─────────────────────────────────────────────────────────

        print("[5/5] Deduplicating and finalising Columbia product data ...")
        print(f"      DOM Columbia products: {len(dom_products)}")
        print(f"      Page JSON Columbia products: {len(page_json_products)}")
        print(f"      Captured API Columbia products: {len(captured_api_products)}")

        products = dedupe_products(
            captured_api_products + dom_products + page_json_products,
            limit,
        )

        if not products:
            Path("myntra_debug.html").write_text(await page.content(), encoding="utf-8")
            await page.screenshot(path="myntra_debug.png", full_page=True)
            print("      Saved debug files: myntra_debug.html, myntra_debug.png")

        page.remove_listener("response", schedule_capture)
        if response_tasks:
            done, pending = await asyncio.wait(response_tasks, timeout=10)
            for task in pending:
                task.cancel()
            if pending:
                with contextlib.suppress(Exception):
                    await asyncio.gather(*pending, return_exceptions=True)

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
    parser = argparse.ArgumentParser(description="Scrape Columbia products from Myntra.")
    parser.add_argument("--url", default=DEFAULT_SEARCH_URL, help="Myntra listing/search URL")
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

    print(f"\n[OK] {len(products)} Columbia products -> '{args.output}'")

    if products:
        print("\nSample:")
        print(json.dumps(products[0], ensure_ascii=False, indent=4))
    else:
        print("\n[WARN] 0 Columbia products scraped.")
        print("  Open myntra_debug.png/html to check for CAPTCHA, blocked page, or changed markup.")
        print("  Try visible mode first: python myntra_scraper.py --limit 50")


if __name__ == "__main__":
    asyncio.run(main())
