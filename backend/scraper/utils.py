import random
import re
import time
from urllib.parse import urljoin


BAD_IMAGE_KEYWORDS = [
    "logo",
    "icon",
    "sprite",
    "trust",
    "trustframe",
    "payment",
    "banner",
    "placeholder",
    "loader",
    "spinner",
    "favicon",
    "apple-touch",
    "google",
    "facebook",
]

PRICE_PATTERNS = [
    r"Offer Price\s*₹\s*[\d,]+(?:\.\d{1,2})?",
    r"MRP\s*₹\s*[\d,]+(?:\.\d{1,2})?",
    r"₹\s*[\d,]+(?:\.\d{1,2})?",
    r"Rs\.?\s*[\d,]+(?:\.\d{1,2})?",
]


def human_sleep(min_sec=1.5, max_sec=3.5):
    time.sleep(random.uniform(min_sec, max_sec))


def request_sleep(min_sec=2, max_sec=5):
    time.sleep(random.uniform(min_sec, max_sec))


def log_progress(progress_callback, image_name, message, stage):
    print(f"[{stage}] {image_name}: {message}")
    if progress_callback and image_name:
        progress_callback(image_name, message, stage)


def clean_price(text):
    if not text:
        return ""

    text = re.sub(r"\s+", " ", text).strip()

    match = re.search(r"(₹\s?[\d,]+(?:\.\d{1,2})?)", text)
    if match:
        return match.group(1).replace(" ", "")

    match = re.search(r"(\bRs\.?\s?[\d,]+(?:\.\d{1,2})?)", text, re.I)
    if match:
        return match.group(1)

    return text


def extract_price_from_text(text):
    if not text:
        return ""

    text = re.sub(r"\s+", " ", text)

    for pattern in PRICE_PATTERNS:
        match = re.search(pattern, text, re.I)
        if match:
            return clean_price(match.group(0))

    return ""


def absolute_url(base_url, maybe_url):
    if not maybe_url:
        return ""
    return urljoin(base_url, maybe_url)


def looks_bad_image_url(url):
    lowered = (url or "").lower()
    return any(keyword in lowered for keyword in BAD_IMAGE_KEYWORDS)