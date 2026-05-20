"""
amazon_scraper.py  —  Multi-query scraper modeled after Myntra approach
────────────────────────────────────────────────────────────────────────
Each query gets its own fresh browser session and pages through Amazon's
7-page limit. Global ASIN dedup prevents duplicates across queries.
Empty-streak logic stops a query early if pages keep returning nothing new.
"""

import argparse
import asyncio
import json
import re
import sys
import time
import random
import logging
import subprocess
from datetime import datetime
from pathlib import Path
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeout

# ─────────────────────────────────────────
# SEARCH QUERIES
# Amazon caps browsable pages per search at ~7 (~420 products).
# Each query below gets its own fresh session and window of pages.
# Global ASIN dedup prevents duplicates across queries.
#
# Format: (keyword, department_param, display_label)
# URL built as: amazon.in/s?k=<keyword>&rh=p_123:232621<dept>&page=<n>
# ─────────────────────────────────────────

SEARCH_QUERIES = [
    # keyword                   department param            label
    ("columbia",                "",                         "Columbia All"),
    ("columbia jacket",         "&i=apparel-store",         "Columbia Jackets"),
    ("columbia jacket",         "&i=sporting-store",        "Columbia Jackets Sport"),
    ("columbia shoes",          "&i=shoes",                 "Columbia Shoes"),
    ("columbia shoes",          "&i=sporting-store",        "Columbia Shoes Sport"),
    ("columbia shirt",          "&i=apparel-store",         "Columbia Shirts"),
    ("columbia pants",          "&i=apparel-store",         "Columbia Pants"),
    ("columbia fleece",         "&i=apparel-store",         "Columbia Fleece"),
    ("columbia fleece",         "&i=sporting-store",        "Columbia Fleece Sport"),
    ("columbia shorts",         "&i=apparel-store",         "Columbia Shorts"),
    ("columbia cap",            "&i=apparel-store",         "Columbia Caps"),
    ("columbia cap",            "&i=sporting-store",        "Columbia Caps Sport"),
    ("columbia hoodie",         "&i=apparel-store",         "Columbia Hoodies"),
    ("columbia vest",           "&i=apparel-store",         "Columbia Vests"),
    ("columbia boots",          "&i=shoes",                 "Columbia Boots"),
    ("columbia gloves",         "&i=sporting-store",        "Columbia Gloves"),
    ("columbia socks",          "&i=apparel-store",         "Columbia Socks"),
    ("columbia rain jacket",    "&i=apparel-store",         "Columbia Rain Jackets"),
    ("columbia rain jacket",    "&i=sporting-store",        "Columbia Rain Jackets Sport"),
    ("columbia hiking",         "&i=sporting-store",        "Columbia Hiking"),
    ("columbia trekking",       "&i=sporting-store",        "Columbia Trekking"),
    ("columbia men",            "&i=apparel-store",         "Columbia Men Apparel"),
    ("columbia men",            "&i=shoes",                 "Columbia Men Shoes"),
    ("columbia women",          "&i=apparel-store",         "Columbia Women Apparel"),
    ("columbia women",          "&i=shoes",                 "Columbia Women Shoes"),
    ("columbia omni heat",      "",                         "Columbia Omni-Heat"),
    ("columbia omni shade",     "",                         "Columbia Omni-Shade"),
    ("columbia omni tech",      "",                         "Columbia Omni-Tech"),
    ("columbia outdry",         "",                         "Columbia OutDry"),
    ("columbia pfg",            "",                         "Columbia PFG"),
    ("columbia backpack",       "",                         "Columbia Backpacks"),
    ("columbia beanie",         "&i=apparel-store",         "Columbia Beanies"),
    ("columbia thermal",        "&i=apparel-store",         "Columbia Thermals"),
    ("columbia softshell",      "&i=sporting-store",        "Columbia Softshell"),
    ("columbia waterproof",     "&i=sporting-store",        "Columbia Waterproof"),
    ("columbia insulated",      "&i=apparel-store",         "Columbia Insulated"),
]

# ─────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────

BASE_DIR         = Path(__file__).resolve().parents[1]
DATA_DIR         = BASE_DIR / "columbia_data"
LOG_DIR          = BASE_DIR / "logs"

JSON_FILE        = DATA_DIR / "products.json"
LOG_FILE         = LOG_DIR / "amazon_scraper.log"
INDEX_LOG_FILE   = LOG_DIR / "amazon_indexer.log"
INDEX_FILE       = DATA_DIR / "embeddings_amazon.index"
METADATA_FILE    = DATA_DIR / "metadata_amazon.pkl"
CHECKPOINT_SIZE  = 25
HEADLESS         = False

BRAND_FILTER     = "&rh=p_123%3A232621"   # locks results to Columbia brand only
PAGES_PER_QUERY  = 7                      # Amazon's hard cap
MAX_EMPTY_PAGES  = 2                      # consecutive pages with 0 new → skip to next query
MAX_PAGE_RETRIES = 2                      # retries per page on timeout/block

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 11.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
]

# ─────────────────────────────────────────
# LOGGING
# ─────────────────────────────────────────

DATA_DIR.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
    ]
)
log = logging.getLogger("columbia")

# ─────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────

def load_existing() -> dict:
    if JSON_FILE.exists():
        with open(JSON_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return {p["asin"]: p for p in data if "asin" in p}
    return {}


def save_products(products: dict, pending_count: int, checkpoint_size: int, force: bool = False) -> int:
    if not force and pending_count < checkpoint_size:
        return pending_count

    with open(JSON_FILE, "w", encoding="utf-8") as f:
        json.dump(list(products.values()), f, indent=2, ensure_ascii=False)

    log.info("Saved %s total products to %s", len(products), JSON_FILE)
    return 0


def start_indexer(products_path: Path, batch_size: int) -> subprocess.Popen | None:
    script_path = BASE_DIR / "build_index.py"
    if not script_path.exists():
        log.warning("Indexer not found at %s", script_path)
        return None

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
        str(INDEX_LOG_FILE),
    ]

    log.info("Starting indexer: %s", " ".join(args))
    return subprocess.Popen(args, cwd=str(BASE_DIR))


def clean_price(raw: str) -> str | None:
    if not raw:
        return None
    m = re.search(r"₹[\d,]+(?:\.\d+)?", raw)
    return m.group(0) if m else raw.strip()


def build_url(keyword: str, dept_param: str, page: int) -> str:
    k = keyword.replace(" ", "+")
    return (
        f"https://www.amazon.in/s?k={k}"
        f"{BRAND_FILTER}"
        f"{dept_param}"
        f"&page={page}"
    )


async def full_scroll(page):
    for _ in range(12):
        await page.evaluate("window.scrollBy(0, window.innerHeight * 0.75)")
        await page.wait_for_timeout(200)
    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    await page.wait_for_timeout(600)

# ─────────────────────────────────────────
# EXTRACT TILES FROM CURRENT PAGE
# ─────────────────────────────────────────

async def extract_tiles(page, label: str, seen_asins: set, seen_lock: asyncio.Lock) -> list:
    tiles = await page.query_selector_all(
        "div[data-asin][data-component-type='s-search-result']"
    )

    products = []
    for tile in tiles:
        asin = await tile.get_attribute("data-asin")
        if not asin:
            continue
        async with seen_lock:
            if asin in seen_asins:
                continue
            seen_asins.add(asin)

        # ── Name ──
        name = None
        candidates = await tile.eval_on_selector_all(
            "h2 span, [data-cy='title-recipe'] span, h2 a span",
            "els => els.map(e => e.textContent.trim()).filter(t => t.length > 15)"
        )
        if candidates:
            name = candidates[0]
        if not name:
            continue

        # ── Price ──
        price = None
        for sel in [".a-price .a-offscreen", ".a-price-whole",
                    "span[data-a-color='price'] .a-offscreen"]:
            el = await tile.query_selector(sel)
            if el:
                price = clean_price((await el.inner_text()).strip())
                if price:
                    break

        # ── Image ──
        img_url = None
        img_el = await tile.query_selector("img.s-image")
        if img_el:
            img_url = (
                await img_el.get_attribute("src") or
                await img_el.get_attribute("data-src")
            )

        products.append({
            "asin":       asin,
            "name":       name,
            "price":      price,
            "url":        f"https://www.amazon.in/dp/{asin}",
            "image_url":  img_url,
            "scraped_at": datetime.now().isoformat(),
        })
        log.info(f"  [{label}] OK  {name[:60]:<60}  |  {price or 'N/A'}")

    return products

# ─────────────────────────────────────────
# SCRAPE ONE QUERY — pages through all 7 pages
# ─────────────────────────────────────────

async def scrape_query(
    browser,
    keyword: str,
    dept_param: str,
    label: str,
    all_products: dict,
    seen_asins: set,
    save_state: dict,
    seen_lock: asyncio.Lock,
    save_lock: asyncio.Lock,
) -> int:
    new_count   = 0
    empty_pages = 0   # consecutive pages with 0 new products

    # fresh context per query — new fingerprint, new session
    context = await browser.new_context(
        user_agent=random.choice(USER_AGENTS),
        viewport={"width": random.randint(1366, 1920), "height": random.randint(768, 1080)},
        locale="en-IN",
        extra_http_headers={"Accept-Language": "en-IN,en;q=0.9"},
    )
    page = await context.new_page()

    try:
        for pg in range(1, PAGES_PER_QUERY + 1):
            url = build_url(keyword, dept_param, pg)
            log.info(f"  [{label}] Page {pg}/{PAGES_PER_QUERY}")

            # retry loop per page
            page_success = False
            for attempt in range(1, MAX_PAGE_RETRIES + 1):
                try:
                    await page.goto(url, wait_until="domcontentloaded", timeout=30000)

                    # check if results exist
                    try:
                        await page.wait_for_selector(
                            "div[data-asin][data-component-type='s-search-result']",
                            timeout=8000
                        )
                    except PlaywrightTimeout:
                        log.info(f"  [{label}] No results on page {pg}.")
                        empty_pages += 1
                        page_success = True   # not a timeout, just no results
                        break

                    await page.wait_for_timeout(random.randint(800, 1500))
                    await full_scroll(page)

                    new_products = await extract_tiles(page, label, seen_asins, seen_lock)

                    if not new_products:
                        empty_pages += 1
                        log.info(f"  [{label}] Page {pg} - 0 new products (empty streak: {empty_pages}/{MAX_EMPTY_PAGES})")
                    else:
                        empty_pages = 0   # reset streak on success
                        async with save_lock:
                            for p in new_products:
                                all_products[p["asin"]] = p
                            new_count += len(new_products)
                            save_state["pending"] += len(new_products)
                            save_state["pending"] = save_products(
                                all_products,
                                save_state["pending"],
                                save_state["checkpoint"],
                            )
                            log.info(f"  [{label}] Page {pg} - +{len(new_products)} new  |  {len(all_products)} total unique")

                    page_success = True
                    break

                except PlaywrightTimeout:
                    log.warning(f"  [{label}] Page {pg} attempt {attempt} timed out")
                    if attempt < MAX_PAGE_RETRIES:
                        await asyncio.sleep(3)
                except Exception as e:
                    log.error(f"  [{label}] Page {pg} attempt {attempt} error: {e}")
                    if attempt < MAX_PAGE_RETRIES:
                        await asyncio.sleep(3)

            if not page_success:
                log.warning(f"  [{label}] Page {pg} failed all retries - stopping query.")
                break

            if empty_pages >= MAX_EMPTY_PAGES:
                log.info(f"  [{label}] {MAX_EMPTY_PAGES} consecutive empty pages - moving to next query.")
                break

            # human delay between pages
            await asyncio.sleep(random.uniform(1.5, 3.0))

    finally:
        await context.close()

    return new_count

# ─────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Scrape Columbia products from Amazon.")
    parser.add_argument("--headless", action="store_true", help="Run browser invisibly")
    parser.add_argument("--concurrency", type=int, default=1,
                        help="Number of queries to run in parallel")
    parser.add_argument("--checkpoint", type=int, default=CHECKPOINT_SIZE,
                        help="Save JSON after N new products")
    parser.add_argument("--no-indexer", action="store_true",
                        help="Disable parallel embedding indexer")
    return parser.parse_args()


async def main():
    args = parse_args()
    start        = time.time()
    all_products = load_existing()
    seen_asins   = set(all_products.keys())
    save_state   = {"pending": 0, "checkpoint": args.checkpoint}
    seen_lock    = asyncio.Lock()
    save_lock    = asyncio.Lock()

    indexer_proc = None
    if not args.no_indexer:
        indexer_proc = start_indexer(JSON_FILE, args.checkpoint)

    if all_products:
        log.info(f"Loaded {len(all_products)} existing products - skipping duplicates.")

    total_queries = len(SEARCH_QUERIES)
    log.info("=" * 62)
    log.info("  Columbia Amazon Scraper - Multi-query mode")
    log.info(f"  Queries       : {total_queries}")
    log.info(f"  Pages/query   : {PAGES_PER_QUERY}")
    log.info(f"  Max slots     : {total_queries * PAGES_PER_QUERY * 60} (before dedup)")
    log.info("=" * 62)

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=args.headless,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )

        semaphore = asyncio.Semaphore(max(1, args.concurrency))

        async def run_query(index, query):
            keyword, dept_param, label = query
            async with semaphore:
                log.info(f"\n{'='*62}")
                log.info(f"  Query {index}/{total_queries}: {label}")
                log.info(f"  Unique products so far: {len(all_products)}")
                log.info(f"{'='*62}")

                new = await scrape_query(
                    browser, keyword, dept_param, label,
                    all_products, seen_asins, save_state,
                    seen_lock, save_lock
                )

                log.info(f"  OK '{label}' done - {new} new products")
                await asyncio.sleep(random.uniform(2.0, 5.0))

        tasks = [
            asyncio.create_task(run_query(i, query))
            for i, query in enumerate(SEARCH_QUERIES, 1)
        ]
        await asyncio.gather(*tasks)

        await browser.close()

    save_products(all_products, save_state["pending"], save_state["checkpoint"], force=True)
    elapsed = time.time() - start
    log.info("\n" + "=" * 62)
    log.info("OK  All done!")
    log.info(f"   Unique products  : {len(all_products)}")
    log.info(f"   Time             : {elapsed:.1f}s  ({elapsed/60:.1f} min)")
    log.info(f"   JSON             : {JSON_FILE}")
    log.info("=" * 62)

    if indexer_proc and indexer_proc.poll() is None:
        log.info("Indexer still running in background (PID %s).", indexer_proc.pid)


if __name__ == "__main__":
    asyncio.run(main())