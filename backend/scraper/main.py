import os
import shutil
import sys
from typing import Callable, Optional

from config import TOP_N_RESULTS
from google_lens import (
    create_google_browser,
    upload_image_to_google,
    scrape_result_links,
    filter_links,
    get_first_retailer_links,
)
from retailer_playwright import scrape_retailer_links_with_playwright
from link_logger import log_links
from utils import log_progress, request_sleep


def normalize_image_jobs(image_jobs):
    normalized_jobs = []

    for job in image_jobs:
        if isinstance(job, dict):
            image_path = job.get("image_path")
            image_name = job.get("image_name") or os.path.basename(image_path or "")
        else:
            image_path = job
            image_name = os.path.basename(image_path)

        if image_path:
            normalized_jobs.append({
                "image_path": image_path,
                "image_name": image_name,
            })

    return normalized_jobs


def process_single_image(driver, image_path, image_name, progress_callback=None):
    log_progress(progress_callback, image_name, "Uploading image to Google Images.", "upload")

    upload_image_to_google(
        driver,
        image_path,
        progress_callback=progress_callback,
        image_name=image_name,
    )

    log_progress(progress_callback, image_name, "Collecting result links.", "scrape_links")

    raw_links = scrape_result_links(driver, top_n=TOP_N_RESULTS)
    log_links(image_name, "google_raw", raw_links)
    filtered = filter_links(raw_links)
    platform_url_pairs = get_first_retailer_links(filtered)

    log_links(
        image_name,
        "retailer_links",
        [f"{platform}\t{url}" for platform, url in platform_url_pairs],
    )

    if not platform_url_pairs:
        return []

    log_progress(
        progress_callback,
        image_name,
        f"Scraping {len(platform_url_pairs)} retailer links in one Playwright browser.",
        "retailers_parallel",
    )

    return scrape_retailer_links_with_playwright(
        platform_url_pairs,
        image_name=image_name,
        progress_callback=progress_callback,
    )


def process_images_serially(
    image_jobs,
    progress_callback: Optional[Callable[[str, str, str], None]] = None,
):
    normalized_jobs = normalize_image_jobs(image_jobs)

    if not normalized_jobs:
        return []

    results = []
    driver = None
    profile_dir = None

    try:
        driver, profile_dir = create_google_browser()

        for index, job in enumerate(normalized_jobs, start=1):
            image_path = job["image_path"]
            image_name = job["image_name"]

            print("\n" + "=" * 60)
            print(f"Processing image {index}/{len(normalized_jobs)}: {image_name}")
            print("=" * 60)

            try:
                image_results = process_single_image(
                    driver,
                    image_path,
                    image_name,
                    progress_callback,
                )
            except Exception as e:
                print(f"[main] Failed processing {image_name}: {e}")
                image_results = []

            results.append({
                "image": image_name,
                "results": image_results,
            })

            if index < len(normalized_jobs):
                request_sleep(5, 9)

    finally:
        if driver:
            try:
                driver.quit()
            except Exception:
                pass

        if profile_dir:
            shutil.rmtree(profile_dir, ignore_errors=True)

    return results


def process_images_with_pool(
    image_jobs,
    max_browsers=1,
    progress_callback: Optional[Callable[[str, str, str], None]] = None,
):
    return process_images_serially(image_jobs, progress_callback=progress_callback)


def main():
    if len(sys.argv) <= 1:
        print("Usage: python main.py <image_path> [image_path_2 ...]")
        print("Example: python main.py shoe1.jpg shoe2.jpg shoe3.jpg")
        sys.exit(1)

    image_paths = sys.argv[1:]

    for image_path in image_paths:
        if not os.path.exists(image_path):
            print(f"[ERROR] Image not found: {image_path}")
            sys.exit(1)

    results = process_images_serially(image_paths)

    print("\n========== RESULTS ==========")

    for item in results:
        print(f"\nImage: {item['image']}")

        if not item["results"]:
            print("  No retailer matches found.")
            continue

        for result in item["results"]:
            print(
                f"  {result['platform']}: "
                f"{result['product_name']} | "
                f"{result['price']} | "
                f"{result['image_url']} | "
                f"{result['url']}"
            )


if __name__ == "__main__":
    main()