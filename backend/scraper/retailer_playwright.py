import asyncio
import json
import re
import time

from playwright.async_api import async_playwright

import config
from utils import (
    absolute_url,
    clean_price,
    extract_price_from_text,
    log_progress,
    looks_bad_image_url,
)


async def playwright_first_text(page, selectors):
    for selector in selectors:
        try:
            locator = page.locator(selector)
            count = await locator.count()

            for i in range(count):
                item = locator.nth(i)

                try:
                    text = (await item.inner_text(timeout=1500)).strip()
                except Exception:
                    text = ""

                if text:
                    return text
        except Exception:
            continue

    return ""


async def playwright_meta_content(page, names):
    for name in names:
        selectors = [
            f"meta[property='{name}']",
            f"meta[name='{name}']",
            f"meta[itemprop='{name}']",
        ]

        for selector in selectors:
            try:
                content = await page.locator(selector).first.get_attribute("content", timeout=1000)
                if content:
                    return content.strip()
            except Exception:
                continue

    return ""


async def playwright_body_text(page):
    try:
        return await page.locator("body").inner_text(timeout=5000)
    except Exception:
        return ""


async def playwright_jsonld_product_data(page):
    data = {
        "title": "",
        "price": "",
        "image": "",
    }

    try:
        scripts = await page.locator("script[type='application/ld+json']").all_inner_texts(timeout=3000)
    except Exception:
        return data

    for raw in scripts:
        raw = raw.strip()
        if not raw:
            continue

        try:
            parsed = json.loads(raw)
        except Exception:
            continue

        items = parsed if isinstance(parsed, list) else [parsed]
        idx = 0

        while idx < len(items):
            item = items[idx]
            idx += 1

            if not isinstance(item, dict):
                continue

            graph = item.get("@graph")
            if isinstance(graph, list):
                items.extend(graph)

            item_type = item.get("@type")
            if isinstance(item_type, list):
                is_product = any(str(t).lower() == "product" for t in item_type)
            else:
                is_product = str(item_type).lower() == "product"

            if not is_product:
                continue

            if not data["title"]:
                data["title"] = str(item.get("name") or "").strip()

            image = item.get("image")
            if not data["image"]:
                if isinstance(image, list) and image:
                    data["image"] = str(image[0]).strip()
                elif isinstance(image, str):
                    data["image"] = image.strip()

            offers = item.get("offers")
            if isinstance(offers, list) and offers:
                offers = offers[0]

            if isinstance(offers, dict) and not data["price"]:
                price = offers.get("price") or offers.get("lowPrice")
                currency = offers.get("priceCurrency") or ""

                if price:
                    data["price"] = f"₹{price}" if str(currency).upper() == "INR" else str(price)

    return data


async def playwright_best_product_image(page, base_url):
    try:
        images = await page.evaluate(
            """
            () => Array.from(document.images).map((img) => {
                const rect = img.getBoundingClientRect();
                return {
                    src: img.currentSrc || img.src || img.getAttribute("data-src") || "",
                    dataSrc: img.getAttribute("data-src") || "",
                    dataOriginal: img.getAttribute("data-original") || "",
                    dataImage: img.getAttribute("data-image") || "",
                    alt: img.alt || "",
                    className: String(img.className || ""),
                    id: img.id || "",
                    width: img.naturalWidth || rect.width || 0,
                    height: img.naturalHeight || rect.height || 0,
                    x: rect.x || 0,
                    y: rect.y || 0,
                    visible: !!(rect.width && rect.height)
                };
            })
            """
        )
    except Exception:
        return ""

    best_url = ""
    best_score = -1

    for image in images:
        candidates = [
            image.get("src"),
            image.get("dataSrc"),
            image.get("dataOriginal"),
            image.get("dataImage"),
        ]

        url = next((candidate for candidate in candidates if candidate), "")
        if not url:
            continue

        url = absolute_url(base_url, url)

        if url.startswith("data:") or looks_bad_image_url(url):
            continue

        width = int(image.get("width") or 0)
        height = int(image.get("height") or 0)

        if width < 180 or height < 180:
            continue

        area = width * height
        score = area

        combined = " ".join([
            url,
            image.get("alt") or "",
            image.get("className") or "",
            image.get("id") or "",
        ]).lower()

        if any(word in combined for word in ["product", "pdp", "model", "zoom", "main"]):
            score += 500000

        if any(word in url.lower() for word in ["assets", "medias", "myntra", "ajio", "amazon", "tatacliq"]):
            score += 200000

        if 0 <= float(image.get("y") or 0) <= 1200:
            score += 100000

        if score > best_score:
            best_score = score
            best_url = url

    return best_url


async def wait_for_product_signal(page, platform, timeout_ms=25000):
    rules = config.PLATFORM_RULES.get(platform, {})

    selectors = (
        rules.get("price_selectors", [])
        + rules.get("title_selectors", [])
        + rules.get("image_selectors", [])
        + [
            "meta[property='og:image']",
            "meta[property='og:title']",
            "script[type='application/ld+json']",
            "img",
        ]
    )

    end_time = time.time() + timeout_ms / 1000

    while time.time() < end_time:
        for selector in selectors:
            try:
                if await page.locator(selector).count() > 0:
                    return True
            except Exception:
                pass

        await asyncio.sleep(0.5)

    return False


async def scrape_one_retailer_page(context, platform, url):
    page = await context.new_page()

    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=config.RETAILER_TIMEOUT_MS)

        try:
            await page.wait_for_load_state("networkidle", timeout=12000)
        except Exception:
            pass

        try:
            await wait_for_product_signal(page, platform, timeout_ms=25000)
        except Exception:
            pass

        try:
            await page.mouse.wheel(0, 700)
            await page.wait_for_timeout(800)
            await page.mouse.wheel(0, -700)
            await page.wait_for_timeout(1200)
        except Exception:
            pass

        rules = config.PLATFORM_RULES.get(platform, {})
        current_url = page.url

        jsonld = await playwright_jsonld_product_data(page)
        body_text = await playwright_body_text(page)

        title = await playwright_first_text(page, rules.get("title_selectors", []))
        price = await playwright_first_text(page, rules.get("price_selectors", []))
        image_url = await playwright_best_product_image(page, current_url)

        if not title:
            title = jsonld["title"]

        if not title:
            title = await playwright_meta_content(page, ["og:title", "twitter:title"])

        if not price:
            price = jsonld["price"]

        if not price:
            price = extract_price_from_text(body_text)

        if not price:
            price = await playwright_meta_content(page, [
                "product:price:amount",
                "og:price:amount",
                "twitter:data1",
                "price",
            ])

        if not image_url:
            image_url = jsonld["image"]

        if not image_url:
            meta_image = await playwright_meta_content(page, ["og:image", "twitter:image", "image"])
            if meta_image and not looks_bad_image_url(meta_image):
                image_url = meta_image

        price = clean_price(price)

        if not price:
            price = "Price unavailable"

        return {
            "source": "google_images",
            "platform": platform,
            "product_name": title or "",
            "price": price,
            "image_url": absolute_url(current_url, image_url),
            "url": url,
        }

    except Exception as e:
        print(f"[{platform}] Playwright scrape failed: {e}")

        return {
            "source": "google_images",
            "platform": platform,
            "product_name": "",
            "price": "Price unavailable",
            "image_url": "",
            "url": url,
        }

    finally:
        await page.close()


async def scrape_retailer_links_with_playwright_async(
    platform_url_pairs,
    image_name=None,
    progress_callback=None,
):
    if not platform_url_pairs:
        return []

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=config.HEADLESS,
            args=[
                "--window-size=1400,900",
                "--disable-notifications",
            ],
        )

        context = await browser.new_context(
            viewport={"width": 1400, "height": 900},
            locale="en-IN",
            timezone_id="Asia/Kolkata",
        )

        tasks = []

        for platform, url in platform_url_pairs:
            log_progress(
                progress_callback,
                image_name,
                f"Opening Playwright tab for {platform}.",
                f"scrape_{platform}",
            )

            tasks.append(scrape_one_retailer_page(context, platform, url))

        results = await asyncio.gather(*tasks)

        await context.close()
        await browser.close()

    platform_order = {platform: idx for idx, platform in enumerate(config.FILTERS.keys())}
    results.sort(key=lambda item: platform_order.get(item["platform"], 999))

    return results


def scrape_retailer_links_with_playwright(
    platform_url_pairs,
    image_name=None,
    progress_callback=None,
):
    return asyncio.run(
        scrape_retailer_links_with_playwright_async(
            platform_url_pairs,
            image_name=image_name,
            progress_callback=progress_callback,
        )
    )