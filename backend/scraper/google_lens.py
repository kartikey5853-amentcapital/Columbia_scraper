import os
import tempfile
import time

import pyperclip
import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

import config
from utils import human_sleep, request_sleep, log_progress


def get_google_driver(profile_dir):
    options = uc.ChromeOptions()
    options.add_argument("--window-size=1920,1080")
    options.add_argument("--lang=en-US")
    options.add_argument(f"--user-data-dir={profile_dir}")

    if config.HEADLESS:
        options.add_argument("--headless=new")

    driver = uc.Chrome(options=options)
    driver.set_page_load_timeout(90)
    return driver


def wait_for_captcha_if_present(driver, progress_callback=None, image_name=None):
    captcha_signals = [
        "our systems have detected unusual traffic",
        "recaptcha",
        "i'm not a robot",
        "captcha",
    ]

    page_source = driver.page_source.lower()
    is_captcha = any(signal in page_source for signal in captcha_signals)

    if not is_captcha:
        log_progress(progress_callback, image_name, "No CAPTCHA detected.", "captcha")
        return

    print("\nCAPTCHA detected. Please solve it manually in the browser.\n")
    log_progress(progress_callback, image_name, "CAPTCHA detected. Please solve it.", "captcha")

    while True:
        time.sleep(2)
        current_source = driver.page_source.lower()
        still_captcha = any(signal in current_source for signal in captcha_signals)

        if not still_captcha:
            print("[OK] CAPTCHA solved. Resuming.\n")
            human_sleep(2, 3)
            return


def find_google_lens_button(driver):
    candidates = []

    for selector in ["div[role='button']", "button", "a"]:
        try:
            candidates.extend(driver.find_elements(By.CSS_SELECTOR, selector))
        except Exception:
            continue

    for element in candidates:
        try:
            aria = (element.get_attribute("aria-label") or "").lower()
            title = (element.get_attribute("title") or "").lower()
            text = (element.text or "").lower()
            combined = f"{aria} {title} {text}"

            if any(x in combined for x in [
                "search by image",
                "search with an image",
                "google lens",
                "lens",
                "image",
            ]):
                return element
        except Exception:
            continue

    return None


def upload_image_to_google(driver, image_path, progress_callback=None, image_name=None):
    abs_path = os.path.abspath(image_path)

    if not os.path.exists(abs_path):
        raise FileNotFoundError(f"Image not found: {abs_path}")

    driver.get("https://images.google.com/")
    wait = WebDriverWait(driver, 30)

    request_sleep()
    wait_for_captcha_if_present(driver, progress_callback, image_name)

    camera_btn = find_google_lens_button(driver)

    if not camera_btn:
        raise RuntimeError("Could not find Google Lens button.")

    human_sleep(1, 2)
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", camera_btn)
    human_sleep(0.5, 1)
    driver.execute_script("arguments[0].click();", camera_btn)

    log_progress(progress_callback, image_name, "Clicked Google Lens button.", "upload")
    human_sleep(2, 3)

    try:
        upload_tab = wait.until(
            EC.element_to_be_clickable((
                By.XPATH,
                "//span[contains("
                "translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'),"
                "'upload a file'"
                ")]",
            ))
        )
        human_sleep(1, 2)
        driver.execute_script("arguments[0].click();", upload_tab)
        log_progress(progress_callback, image_name, "Clicked upload tab.", "upload")
    except Exception:
        log_progress(progress_callback, image_name, "Upload tab not found or not needed.", "upload")

    try:
        file_input = wait.until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "input[type='file']"))
        )

        driver.execute_script(
            """
            arguments[0].removeAttribute('hidden');
            arguments[0].style.display = 'block';
            arguments[0].style.visibility = 'visible';
            arguments[0].style.opacity = 1;
            """,
            file_input,
        )

        human_sleep(1, 2)
        file_input.send_keys(abs_path)

        log_progress(progress_callback, image_name, "Sent file path to input.", "upload")

        WebDriverWait(driver, 90).until(
            lambda d:
                "lens.google" in d.current_url.lower()
                or "/search" in d.current_url.lower()
                or "uploaded" in d.page_source.lower()
        )

        log_progress(progress_callback, image_name, "Upload completed.", "upload")

    except Exception as direct_error:
        print(f"[upload] Direct file upload failed: {direct_error}")
        print("[upload] Trying Explorer popup fallback.")

        try:
            file_input.click()
            human_sleep(2, 3)

            pyperclip.copy(abs_path)

            import pyautogui

            pyautogui.hotkey("ctrl", "a")
            human_sleep(0.5, 1)
            pyautogui.hotkey("ctrl", "v")
            human_sleep(0.5, 1)
            pyautogui.press("enter")

            WebDriverWait(driver, 90).until(
                lambda d:
                    "lens.google" in d.current_url.lower()
                    or "/search" in d.current_url.lower()
                    or "uploaded" in d.page_source.lower()
            )

        except Exception as fallback_error:
            raise RuntimeError(
                f"File upload failed completely. Direct error: {direct_error}. "
                f"Fallback error: {fallback_error}"
            )

    request_sleep()
    wait_for_captcha_if_present(driver, progress_callback, image_name)

    print("[OK] Image uploaded successfully")
    print(f"Current URL: {driver.current_url}")


def scrape_result_links(driver, top_n=None):
    if top_n is None:
        top_n = config.TOP_N_RESULTS
    human_sleep(4, 6)

    collected = []
    seen = set()

    selectors = [
        "div[data-ved] a[href]",
        "div[jsname] a[href]",
        "g-inner-card a[href]",
        "div.srKDX a[href]",
        "a[jsname][href]",
        "a[href]",
    ]

    for selector in selectors:
        try:
            anchors = driver.find_elements(By.CSS_SELECTOR, selector)

            for anchor in anchors:
                href = (anchor.get_attribute("href") or "").strip()

                if not href:
                    continue

                lowered = href.lower()

                if any(skip in lowered for skip in [
                    "google.com",
                    "googleapis.com",
                    "gstatic.com",
                    "youtube.com",
                    "javascript:",
                    "#",
                ]):
                    continue

                if href in seen:
                    continue

                seen.add(href)
                collected.append(href)

                if len(collected) >= top_n:
                    break

        except Exception as e:
            print(f"[links] Selector failed: {selector} | {e}")
            continue

        if len(collected) >= top_n:
            break

    print(f"[OK] Scraped {len(collected)} links")
    return collected


def filter_links(links, filters=None):
    if filters is None:
        filters = config.FILTERS

    results = {retailer: [] for retailer in filters}
    results["other"] = []

    for link in links:
        matched = False
        lowered = link.lower()

        for retailer, keywords in filters.items():
            if any(keyword.lower() in lowered for keyword in keywords):
                results[retailer].append(link)
                matched = True
                break

        if not matched:
            results["other"].append(link)

    return results


def get_first_retailer_links(filtered):
    pairs = []

    for platform in config.FILTERS.keys():
        platform_links = filtered.get(platform, [])
        if platform_links:
            pairs.append((platform, platform_links[0]))

    return pairs


def create_google_browser():
    profile_dir = tempfile.mkdtemp(prefix="google_lens_main_")
    driver = get_google_driver(profile_dir)
    return driver, profile_dir