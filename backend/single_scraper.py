"""
Product Scraper — Amazon IN / Myntra / Tata Cliq
=================================================
Setup (run once):
    pip install playwright
    playwright install chromium

Run:
    python scraper.py
"""

import re
import sys
import time

try:
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
except ImportError:
    print("\n[!] playwright not installed.")
    print("    Run:  pip install playwright && playwright install chromium\n")
    sys.exit(1)


# ── helpers ──────────────────────────────────────────────────────────────────

def detect_store(url):
    if re.search(r"amazon\.(in|com)", url, re.I):
        return "amazon"
    if re.search(r"myntra\.com", url, re.I):
        return "myntra"
    if re.search(r"tatacliq\.com", url, re.I):
        return "tata"
    return None


def clean_price(raw):
    if not raw:
        return None
    raw = raw.replace("\u20b9", "").replace("INR", "").strip()
    m = re.search(r"[\d,]+(?:\.\d{1,2})?", raw)
    return f"\u20b9{m.group(0)}" if m else raw


def q_text(page, *selectors):
    for sel in selectors:
        try:
            el = page.query_selector(sel)
            if el:
                t = el.inner_text().strip()
                if t:
                    return t
        except Exception:
            pass
    return None


def q_attr(page, attr, *selectors):
    for sel in selectors:
        try:
            el = page.query_selector(sel)
            if el:
                v = el.get_attribute(attr)
                if v and v.startswith("http"):
                    return v
        except Exception:
            pass
    return None


def meta_og(page, prop):
    try:
        el = page.query_selector(f'meta[property="{prop}"]')
        return el.get_attribute("content") if el else None
    except Exception:
        return None


# ── Amazon ───────────────────────────────────────────────────────────────────

def scrape_amazon(page, url):
    page.goto(url, timeout=40000, wait_until="domcontentloaded")

    # wait up to 15s for title
    for _ in range(15):
        el = page.query_selector("#productTitle, #title")
        if el and el.inner_text().strip():
            break
        time.sleep(1)

    title = q_text(page,
        "#productTitle",
        "#title span",
        "h1#title",
    )

    price = q_text(page,
        ".a-price-whole",
        "#priceblock_ourprice",
        "#priceblock_dealprice",
        "#corePrice_feature_div .a-price-whole",
        "#apex_offerDisplay_desktop .a-price-whole",
        "[data-asin] .a-price-whole",
    )
    # fallback: grab first .a-offscreen (screen-reader price like ₹79,900)
    if not price:
        try:
            els = page.query_selector_all(".a-offscreen")
            for el in els:
                t = el.inner_text().strip()
                if t and re.search(r"\d", t):
                    price = t
                    break
        except Exception:
            pass

    # hi-res image from embedded JS
    image = None
    src = page.content()
    for pattern in [
        r'"hiRes"\s*:\s*"(https://[^"]+\.jpg[^"]*)"',
        r'"large"\s*:\s*"(https://m\.media-amazon\.com[^"]+)"',
        r'"dynamicImage"\s*:\s*"(https://[^"]+)"',
    ]:
        m = re.search(pattern, src)
        if m:
            image = m.group(1)
            break

    if not image:
        image = q_attr(page, "src",
            "#landingImage",
            "#imgTagWrapperId img",
            "#main-image",
        )
    if not image:
        image = meta_og(page, "og:image")

    return {"title": title, "price": clean_price(price), "image": image}


# ── Myntra ───────────────────────────────────────────────────────────────────

def scrape_myntra(page, url):
    # Myntra blocks HTTP/2 — force HTTP/1.1 via extra headers and retry
    # Also needs JS to fully render
    page.goto(url, timeout=40000, wait_until="networkidle")
    time.sleep(3)

    title = q_text(page,
        "h1.pdp-title",
        "h1.pdp-name",
        ".pdp-name",
        ".title-container h1",
        ".product-title",
        "h1",
    )
    if not title:
        title = meta_og(page, "og:title")
        # og:title on Myntra is like "Brand Name | Myntra" — clean it
        if title and "|" in title:
            title = title.split("|")[0].strip()

    price = q_text(page,
        ".pdp-price strong",
        "span.pdp-price",
        ".pdp-discount-container span.pdp-price",
        ".pdp-mrp strong",
        "[class*='pdpPrice']",
        "[class*='price'] strong",
    )

    image = meta_og(page, "og:image")
    if not image:
        image = (
            q_attr(page, "src", ".image-grid-image", "img.pdp-image", ".product-image img") or
            q_attr(page, "data-src", ".image-grid-image", "img.pdp-image")
        )

    return {"title": title, "price": clean_price(price), "image": image}


# ── Tata Cliq ────────────────────────────────────────────────────────────────

def scrape_tata(page, url):
    page.goto(url, timeout=40000, wait_until="networkidle")
    time.sleep(2)

    title = q_text(page,
        "h1.ProductDescription-title",
        "[class*='ProductName']",
        "[class*='product-title']",
        "[class*='ProductTitle']",
        "h1",
    )
    if not title:
        title = meta_og(page, "og:title")

    price = q_text(page,
        "[class*='SpecialPrice']",
        "[class*='FinalPrice']",
        "[class*='selling-price']",
        "[class*='Price'] span",
        "[class*='price']",
    )

    image = meta_og(page, "og:image")
    if not image:
        image = q_attr(page, "src",
            "[class*='ProductImage'] img",
            "[class*='product-image'] img",
            "[class*='ProductMedia'] img",
        )

    return {"title": title, "price": clean_price(price), "image": image}


# ── main fetch ───────────────────────────────────────────────────────────────

def fetch_product(url):
    store = detect_store(url)
    if not store:
        raise ValueError("URL not supported. Use amazon.in, myntra.com, or tatacliq.com")

    print(f"  → Opening {store.upper()} in Chrome (this takes ~10s)…")

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,          # change to False to watch the browser open
            args=[
                "--no-sandbox",
                "--disable-blink-features=AutomationControlled",
                "--disable-dev-shm-usage",
                "--disable-http2",  # fixes Myntra ERR_HTTP2_PROTOCOL_ERROR
            ],
        )
        ctx = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            locale="en-IN",
            viewport={"width": 1280, "height": 900},
            extra_http_headers={
                "Accept-Language": "en-IN,en;q=0.9",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            },
        )

        page = ctx.new_page()

        try:
            if store == "amazon":
                data = scrape_amazon(page, url)
            elif store == "myntra":
                data = scrape_myntra(page, url)
            else:
                data = scrape_tata(page, url)
        except PWTimeout:
            browser.close()
            raise TimeoutError("Page took too long to load. Check your internet connection.")
        except Exception as e:
            browser.close()
            raise

        browser.close()

    data["store"] = store.upper()
    data["url"] = url
    return data


# ── pretty print ─────────────────────────────────────────────────────────────

def print_result(d):
    W = 62
    bar = "─" * W

    RESET = "\033[0m"
    BOLD  = "\033[1m"
    GREEN = "\033[92m"
    store_col = {"AMAZON": "\033[33m", "MYNTRA": "\033[91m", "TATA": "\033[35m"}
    COL = store_col.get(d["store"], "")

    def row(left, right, color=""):
        label = f"  {left:<7}  "
        available = W - len(label) - 1
        right_str = str(right or "Not found")
        if len(right_str) > available:
            right_str = right_str[:available - 3] + "..."
        pad = available - len(right_str)
        print(f"  {BOLD}│{RESET}{label}{color}{BOLD}{right_str}{RESET}{' ' * pad}{BOLD}│{RESET}")

    print(f"\n  {BOLD}┌{bar}┐{RESET}")

    # store name header
    store_label = d["store"]
    pad = W - len(store_label) - 2
    print(f"  {BOLD}│{RESET}  {COL}{BOLD}{store_label}{RESET}{' ' * pad}{BOLD}│{RESET}")
    print(f"  {BOLD}├{bar}┤{RESET}")

    # title — wrap across multiple lines
    title = d.get("title") or "Not found"
    label = "  TITLE    "
    avail = W - len(label) - 1
    words, line, lines = title.split(), "", []
    for w in words:
        if len(line) + len(w) + 1 > avail:
            lines.append(line); line = w
        else:
            line = (line + " " + w).strip()
    if line: lines.append(line)
    for i, l in enumerate(lines[:3]):
        lbl = "  TITLE  " if i == 0 else "         "
        pad = W - len(lbl) - len(l) - 1
        print(f"  {BOLD}│{RESET}{lbl}{BOLD}{l}{RESET}{' ' * max(0,pad)}{BOLD}│{RESET}")

    print(f"  {BOLD}├{bar}┤{RESET}")
    row("PRICE", d.get("price"), GREEN)
    print(f"  {BOLD}├{bar}┤{RESET}")

    # image — show truncated URL in box, full URL below
    img = d.get("image") or "Not found"
    row("IMAGE", img)
    print(f"  {BOLD}└{bar}┘{RESET}")

    # print full image URL outside box for easy copy
    if d.get("image"):
        print(f"\n  Full image URL:\n  {d['image']}\n")


# ── entry point ───────────────────────────────────────────────────────────────

def main():
    print("\n╔══════════════════════════════════════╗")
    print("║   Product Scraper  —  v2.0           ║")
    print("║   Amazon IN · Myntra · Tata Cliq     ║")
    print("╚══════════════════════════════════════╝")
    print("  Type 'quit' to exit\n")

    while True:
        try:
            url = input("  Paste product URL: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n  Bye!")
            break

        if url.lower() in ("quit", "exit", "q"):
            print("  Bye!")
            break

        if not url:
            continue

        if not url.startswith("http"):
            print("  ⚠  Doesn't look like a URL. Make sure it starts with https://\n")
            continue

        try:
            print()
            result = fetch_product(url)
            print_result(result)
        except ValueError as e:
            print(f"\n  ✗ {e}\n")
        except TimeoutError as e:
            print(f"\n  ✗ {e}\n")
        except Exception as e:
            print(f"\n  ✗ Error: {e}\n")

        print("  " + "─" * 50 + "\n")


if __name__ == "__main__":
    main()