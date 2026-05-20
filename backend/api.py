"""
FastAPI server for Columbia visual search workflow.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import pickle
from dataclasses import dataclass
from typing import List, Optional
from pathlib import Path

import numpy as np
import requests
import faiss
from fastapi import FastAPI, File, Form, UploadFile, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse, FileResponse
from PIL import Image
from product_url_models import ProductUrlRequest
from product_url_service import fetch_product_from_url

from search import load_index, load_model, embed_query

SCRAPER_DIR = os.path.join(os.path.dirname(__file__), "scraper")
if SCRAPER_DIR not in sys.path:
    sys.path.insert(0, SCRAPER_DIR)

import config as scraper_config
import google_lens
import main as scraper_main
from utils import request_sleep


SIMILARITY_THRESHOLD = 0.85
PRICE_FLAG_DELTA = 1000
PLATFORMS = ["amazon", "myntra", "ajio", "tatacliq"]

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "columbia_data"
LOG_DIR = BASE_DIR / "logs"

PLATFORM_FILES = {
    "amazon": {
        "products": DATA_DIR / "products.json",
        "index": DATA_DIR / "embeddings_amazon.index",
        "metadata": DATA_DIR / "metadata_amazon.pkl",
        "scraper_log": LOG_DIR / "amazon_scraper.log",
        "indexer_log": LOG_DIR / "amazon_indexer.log",
    },
    "myntra": {
        "products": DATA_DIR / "myntra_columbia_products.json",
        "index": DATA_DIR / "embeddings_myntra.index",
        "metadata": DATA_DIR / "metadata_myntra.pkl",
        "scraper_log": LOG_DIR / "myntra_scraper.log",
        "indexer_log": LOG_DIR / "myntra_indexer.log",
    },
    "ajio": {
        "products": DATA_DIR / "ajio_products.json",
        "index": DATA_DIR / "embeddings_ajio.index",
        "metadata": DATA_DIR / "metadata_ajio.pkl",
        "scraper_log": LOG_DIR / "ajio_scraper.log",
        "indexer_log": LOG_DIR / "ajio_indexer.log",
    },
    "tatacliq": {
        "products": DATA_DIR / "tatacliq_products.json",
        "index": DATA_DIR / "embeddings_tatacliq.index",
        "metadata": DATA_DIR / "metadata_tatacliq.pkl",
        "scraper_log": LOG_DIR / "tatacliq_scraper.log",
        "indexer_log": LOG_DIR / "tatacliq_indexer.log",
    },
}


@dataclass
class ModelState:
    model: object
    preprocess: object
    indexes: dict
    metas: dict


app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://localhost:5174",
        "http://localhost:3000",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_state: Optional[ModelState] = None
_profile_thread: Optional[threading.Thread] = None
SCRAPER_SCRIPT_DIR = os.path.join(os.path.dirname(__file__), "data_scraper")
SCRAPER_SCRIPTS = {
    "amazon": "amazon_scraper_v2.py",
    "myntra": "mynthra_scraper.py",
    "ajio": "ajio_scraper.py",
    "tatacliq": "tata_scraper.py",
}
_scraper_processes: dict[str, Optional[subprocess.Popen]] = {
    "amazon": None,
    "myntra": None,
    "ajio": None,
    "tatacliq": None,
}
_indexer_processes: dict[str, Optional[subprocess.Popen]] = {
    "amazon": None,
    "myntra": None,
    "ajio": None,
    "tatacliq": None,
}
_scraper_log_handles: dict[str, Optional[object]] = {
    "amazon": None,
    "myntra": None,
    "ajio": None,
    "tatacliq": None,
}
_progress_samples: dict[str, dict[str, Optional[float]]] = {
    platform: {"ts": None, "indexed": None} for platform in PLATFORMS
}
PROFILE_DIR = os.path.join(os.path.dirname(__file__), "columbia_data", "google_profile")
os.makedirs(PROFILE_DIR, exist_ok=True)


def load_index_for_platform(index_path: Path, metadata_path: Path):
    if not index_path.exists() or not metadata_path.exists():
        return None, []
    index = faiss.read_index(str(index_path))
    with open(metadata_path, "rb") as f:
        meta = pickle.load(f)
    return index, meta


@app.on_event("startup")
def startup() -> None:
    global _state
    model, preprocess = load_model()
    indexes = {}
    metas = {}

    for platform, files in PLATFORM_FILES.items():
        index, meta = load_index_for_platform(files["index"], files["metadata"])
        indexes[platform] = index
        metas[platform] = meta

    _state = ModelState(model=model, preprocess=preprocess, indexes=indexes, metas=metas)


def parse_price_rupees(price_text: str) -> Optional[int]:
    if not price_text:
        return None
    match = re.search(r"(\d[\d,]*)", price_text.replace("₹", ""))
    if not match:
        return None
    try:
        return int(match.group(1).replace(",", ""))
    except ValueError:
        return None


def fetch_image_from_url(url: str) -> Optional[Image.Image]:
    if not url:
        return None
    try:
        resp = requests.get(url, timeout=8, headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()
        return Image.open(io.BytesIO(resp.content)).convert("RGB")
    except Exception:
        return None


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    if a is None or b is None:
        return 0.0
    return float(np.dot(a, b.T).squeeze())


def compute_listing_similarities(
    input_embedding: np.ndarray,
    listings: list,
    model_state: ModelState,
) -> list:
    enriched = []

    for listing in listings:
        image_url = listing.get("image_url", "")
        similarity = None

        image = fetch_image_from_url(image_url)
        if image is not None:
            emb = embed_query(model_state.model, model_state.preprocess, image)
            similarity = cosine_similarity(input_embedding, emb)

        enriched.append({
            **listing,
            "similarity_score": similarity,
            "similarity_flag": similarity is not None and similarity < SIMILARITY_THRESHOLD,
        })

    return enriched


def compute_price_flags(listings: list) -> list:
    prices = [parse_price_rupees(item.get("price", "")) for item in listings]
    numeric_prices = [p for p in prices if p is not None]

    if not numeric_prices:
        return listings

    baseline = int(np.median(np.array(numeric_prices)))

    updated = []
    for listing in listings:
        price_value = parse_price_rupees(listing.get("price", ""))
        price_flag = False
        if price_value is not None:
            price_flag = abs(price_value - baseline) >= PRICE_FLAG_DELTA

        updated.append({
            **listing,
            "price_flag": price_flag,
            "baseline_price": baseline,
        })

    return updated


def read_json_count(path: Path) -> int:
    if not path.exists():
        return 0
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return len(data) if isinstance(data, list) else 0
    except Exception:
        return 0


def read_pickle_count(path: Path) -> int:
    if not path.exists():
        return 0
    try:
        with open(path, "rb") as f:
            data = pickle.load(f)
        return len(data) if isinstance(data, list) else 0
    except Exception:
        return 0


def tail_log(path: Path, max_lines: int = 120) -> list[str]:
    if not path.exists():
        return []
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return []
    lines = text.splitlines()
    return lines[-max_lines:]


def log_recently_updated(path: Path, window_seconds: int = 60) -> bool:
    if not path.exists():
        return False
    try:
        mtime = path.stat().st_mtime
    except Exception:
        return False
    return (time.time() - mtime) <= window_seconds


def run_columbia_search(query_emb: np.ndarray, index, meta: list) -> Optional[dict]:
    if index is None or not meta:
        return None

    scores, indices = index.search(query_emb, 1)
    if len(indices[0]) == 0 or indices[0][0] == -1:
        return None

    idx = int(indices[0][0])
    entry = meta[idx]
    score = float(scores[0][0])

    return {
        "asin": entry.get("asin", ""),
        "product_id": entry.get("product_id", ""),
        "name": entry.get("name", ""),
        "price": entry.get("price", ""),
        "url": entry.get("url", ""),
        "image_url": entry.get("image_url", ""),
        "score": score,
    }


def build_empty_listing(platform: str) -> dict:
    return {
        "platform": platform,
        "product_name": "Not Found",
        "price": "",
        "url": "",
        "image_url": "",
        "similarity_score": None,
        "similarity_flag": False,
        "price_flag": False,
    }


def build_result_for_job(job, raw_listings, disable_google, model_state: ModelState) -> dict:
    image_name = job["display_name"]
    image = Image.open(job["path"]).convert("RGB")
    input_emb = embed_query(model_state.model, model_state.preprocess, image)

    if disable_google:
        listings = [build_empty_listing(platform) for platform in PLATFORMS]
    else:
        enriched = compute_listing_similarities(input_emb, raw_listings, model_state)
        listings = compute_price_flags(enriched)

    best_google_score = None
    for listing in listings:
        score = listing.get("similarity_score")
        if score is None:
            continue
        best_google_score = score if best_google_score is None else max(best_google_score, score)

    columbia_matches = None
    columbia_match = None
    status = "ok"

    if disable_google or best_google_score is None or best_google_score < SIMILARITY_THRESHOLD:
        columbia_matches = {}
        best_score = None
        for platform in PLATFORMS:
            match = run_columbia_search(
                input_emb,
                model_state.indexes.get(platform),
                model_state.metas.get(platform, []),
            )
            columbia_matches[platform] = match

            if match is not None:
                score = match.get("score", 0.0)
                if best_score is None or score > best_score:
                    best_score = score
                    columbia_match = match

        if best_score is not None and best_score >= SIMILARITY_THRESHOLD:
            status = "medium"
        else:
            status = "flagged"
    else:
        status = "ok"

    return {
        "image": image_name,
        "status": status,
        "best_google_score": best_google_score,
        "listings": listings,
        "columbia_match": columbia_match,
        "columbia_matches": columbia_matches,
        "google_disabled": disable_google,
    }


@app.post("/scrape-products")
async def scrape_products(
    files: List[UploadFile] = File(...),
    show_process: bool = Form(False),
    disable_google: bool = Form(False),
):
    if _state is None:
        return JSONResponse({"error": "Model not ready"}, status_code=500)

    if not files:
        return JSONResponse({"error": "No files provided"}, status_code=400)

    scraper_config.HEADLESS = not show_process

    results = []

    with tempfile.TemporaryDirectory() as tmp_dir:
        saved_jobs = []
        for index, upload in enumerate(files, start=1):
            raw_name = os.path.basename(upload.filename or "upload.jpg")
            filename = f"{index:03d}_{raw_name}"
            save_path = os.path.join(tmp_dir, filename)
            content = await upload.read()
            with open(save_path, "wb") as handle:
                handle.write(content)
            saved_jobs.append({
                "path": save_path,
                "display_name": raw_name,
                "internal_name": filename,
            })

        google_results_by_image = {}
        if not disable_google:
            google_payload = await asyncio.to_thread(
                scraper_main.process_images_serially,
                [job["path"] for job in saved_jobs],
            )
            google_results_by_image = {
                item["image"]: item.get("results", []) for item in google_payload
            }

        for job in saved_jobs:
            internal_name = job["internal_name"]
            raw_listings = google_results_by_image.get(internal_name, [])
            results.append(build_result_for_job(job, raw_listings, disable_google, _state))

    return {"results": results}


def _sse_event(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


def _stream_scrape_results(saved_jobs, show_process: bool, disable_google: bool):
    if _state is None:
        yield _sse_event("error", {"error": "Model not ready"})
        return

    scraper_config.HEADLESS = not show_process

    driver = None
    profile_dir = None

    try:
        if not disable_google:
            driver, profile_dir = google_lens.create_google_browser()

        for index, job in enumerate(saved_jobs, start=1):
            raw_listings = []

            if not disable_google and driver:
                try:
                    raw_listings = scraper_main.process_single_image(
                        driver,
                        job["path"],
                        job["display_name"],
                    )
                except Exception as exc:
                    raw_listings = []
                    yield _sse_event(
                        "error",
                        {"image": job["display_name"], "error": str(exc)},
                    )

            result = build_result_for_job(job, raw_listings, disable_google, _state)
            yield _sse_event("result", result)

            if index < len(saved_jobs):
                request_sleep(2, 4)

        yield _sse_event("done", {"status": "complete"})

    finally:
        if driver:
            try:
                driver.quit()
            except Exception:
                pass

        if profile_dir:
            try:
                import shutil

                shutil.rmtree(profile_dir, ignore_errors=True)
            except Exception:
                pass


@app.post("/scrape-products-stream")
async def scrape_products_stream(
    files: List[UploadFile] = File(...),
    show_process: bool = Form(False),
    disable_google: bool = Form(False),
):
    if not files:
        return JSONResponse({"error": "No files provided"}, status_code=400)

    tmp_dir = tempfile.mkdtemp()
    saved_jobs = []
    for index, upload in enumerate(files, start=1):
        raw_name = os.path.basename(upload.filename or "upload.jpg")
        filename = f"{index:03d}_{raw_name}"
        save_path = os.path.join(tmp_dir, filename)
        content = await upload.read()
        with open(save_path, "wb") as handle:
            handle.write(content)
        saved_jobs.append({
            "path": save_path,
            "display_name": raw_name,
            "internal_name": filename,
        })

    def stream_with_cleanup():
        try:
            yield from _stream_scrape_results(saved_jobs, show_process, disable_google)
        finally:
            try:
                import shutil

                shutil.rmtree(tmp_dir, ignore_errors=True)
            except Exception:
                pass

    return StreamingResponse(stream_with_cleanup(), media_type="text/event-stream")


def _run_profile_browser() -> None:
    driver = None

    try:
        scraper_config.HEADLESS = False
        driver = google_lens.get_google_driver(PROFILE_DIR)
        driver.get("https://accounts.google.com/")

        while True:
            time.sleep(1.0)
            try:
                _ = driver.title
            except Exception:
                break
    finally:
        if driver:
            try:
                driver.quit()
            except Exception:
                pass


@app.post("/open-profile")
def open_profile():
    global _profile_thread

    if _profile_thread and _profile_thread.is_alive():
        return {"status": "already_open"}

    _profile_thread = threading.Thread(target=_run_profile_browser, daemon=True)
    _profile_thread.start()
    return {"status": "started"}


def _start_scraper(platform: str, headless: bool = False, concurrency: Optional[int] = None) -> dict:
    process = _scraper_processes.get(platform)
    if process and process.poll() is None:
        return {"status": "already_running"}

    script_name = SCRAPER_SCRIPTS.get(platform)
    if not script_name:
        return {"status": "unknown_platform"}

    script_path = os.path.join(SCRAPER_SCRIPT_DIR, script_name)
    if not os.path.exists(script_path):
        return {"status": "not_found"}

    python_exe = sys.executable
    venv_python = BASE_DIR / "env" / "Scripts" / "python.exe"
    if venv_python.exists():
        python_exe = str(venv_python)

    log_path = PLATFORM_FILES.get(platform, {}).get("scraper_log")
    log_handle = None
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_handle = open(log_path, "a", encoding="utf-8")
        _scraper_log_handles[platform] = log_handle

    args = [python_exe, script_path]
    if headless:
        args.append("--headless")
    if concurrency and platform in {"amazon", "myntra"}:
        args.extend(["--concurrency", str(concurrency)])

    _scraper_processes[platform] = subprocess.Popen(
        args,
        cwd=os.path.dirname(__file__),
        stdout=log_handle,
        stderr=log_handle,
    )

    return {"status": "started"}


@app.post("/start-amazon-scrape")
def start_amazon_scrape(
    headless: bool = Query(False),
    concurrency: int = Query(1, ge=1, le=10),
):
    return _start_scraper("amazon", headless=headless, concurrency=concurrency)


@app.post("/start-myntra-scrape")
def start_myntra_scrape(
    headless: bool = Query(False),
    concurrency: int = Query(4, ge=1, le=10),
):
    return _start_scraper("myntra", headless=headless, concurrency=concurrency)


@app.post("/start-ajio-scrape")
def start_ajio_scrape(
    headless: bool = Query(False),
):
    return _start_scraper("ajio", headless=headless)


@app.post("/start-tatacliq-scrape")
def start_tatacliq_scrape(
    headless: bool = Query(False),
):
    return _start_scraper("tatacliq", headless=headless)


@app.post("/build-index/{platform}")
def build_index(platform: str):
    platform = platform.lower()
    process = _indexer_processes.get(platform)
    if process and process.poll() is None:
        return {"status": "already_running"}

    files = PLATFORM_FILES.get(platform)
    if not files:
        return JSONResponse({"error": "Unknown platform"}, status_code=404)

    script_path = BASE_DIR / "build_index.py"
    if not script_path.exists():
        return JSONResponse({"error": "Indexer not found"}, status_code=404)

    python_exe = sys.executable
    venv_python = BASE_DIR / "env" / "Scripts" / "python.exe"
    if venv_python.exists():
        python_exe = str(venv_python)

    log_path = files.get("indexer_log")
    log_handle = None
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_handle = open(log_path, "a", encoding="utf-8")

    args = [
        python_exe,
        str(script_path),
        "--products",
        str(files["products"]),
        "--index",
        str(files["index"]),
        "--metadata",
        str(files["metadata"]),
    ]
    if log_path:
        args.extend(["--log", str(log_path)])

    _indexer_processes[platform] = subprocess.Popen(
        args,
        cwd=str(BASE_DIR),
        stdout=log_handle,
        stderr=log_handle,
    )

    return {"status": "started"}


def reload_platform_index(platform: str) -> None:
    if _state is None:
        return
    files = PLATFORM_FILES.get(platform)
    if not files:
        return
    index, meta = load_index_for_platform(files["index"], files["metadata"])
    _state.indexes[platform] = index
    _state.metas[platform] = meta


def estimate_eta(platform: str, indexed_count: int, total_count: int) -> Optional[int]:
    sample = _progress_samples.get(platform)
    if not sample:
        return None
    now = time.time()

    previous_ts = sample.get("ts")
    previous_indexed = sample.get("indexed")
    sample["ts"] = now
    sample["indexed"] = indexed_count

    if previous_ts is None or previous_indexed is None:
        return None

    elapsed = max(now - previous_ts, 1.0)
    delta = indexed_count - previous_indexed
    if delta <= 0:
        return None

    rate = delta / elapsed
    remaining = max(total_count - indexed_count, 0)
    if remaining <= 0:
        return 0
    return int(remaining / rate)


@app.get("/scraper-status")
def scraper_status(lines: int = Query(120, ge=20, le=400)):
    payload = {}

    for platform in PLATFORMS:
        files = PLATFORM_FILES[platform]
        products_count = read_json_count(files["products"])
        indexed_count = read_pickle_count(files["metadata"])
        eta_seconds = estimate_eta(platform, indexed_count, products_count)

        process = _scraper_processes.get(platform)
        scraper_running = bool(process and process.poll() is None)
        scraper_exit_code = None
        if process and process.poll() is not None:
            scraper_exit_code = process.poll()
        indexer_active = log_recently_updated(files["indexer_log"])

        payload[platform] = {
            "scraper_running": scraper_running,
            "scraper_exit_code": scraper_exit_code,
            "indexer_active": indexer_active,
            "products_count": products_count,
            "indexed_count": indexed_count,
            "backlog": max(products_count - indexed_count, 0),
            "eta_seconds": eta_seconds,
            "scraper_log": tail_log(files["scraper_log"], max_lines=lines),
            "indexer_log": tail_log(files["indexer_log"], max_lines=lines),
        }

    return {"platforms": payload}


@app.get("/index-files")
def index_files():
    payload = {}
    for platform, files in PLATFORM_FILES.items():
        payload[platform] = {
            "products": {
                "path": str(files["products"]),
                "exists": files["products"].exists(),
                "size": files["products"].stat().st_size if files["products"].exists() else 0,
            },
            "index": {
                "path": str(files["index"]),
                "exists": files["index"].exists(),
                "size": files["index"].stat().st_size if files["index"].exists() else 0,
            },
            "metadata": {
                "path": str(files["metadata"]),
                "exists": files["metadata"].exists(),
                "size": files["metadata"].stat().st_size if files["metadata"].exists() else 0,
            },
        }
    return {"files": payload}


@app.get("/index-file/{platform}")
def download_index_file(platform: str, file_type: str = Query("index")):
    files = PLATFORM_FILES.get(platform)
    if not files:
        return JSONResponse({"error": "Unknown platform"}, status_code=404)

    if file_type not in {"index", "metadata", "products"}:
        return JSONResponse({"error": "Unknown file type"}, status_code=400)

    path = files[file_type]
    if not path.exists():
        return JSONResponse({"error": "File not found"}, status_code=404)

    return FileResponse(path, filename=path.name)


@app.post("/index-file/{platform}")
async def upload_index_file(
    platform: str,
    file_type: str = Query("index"),
    file: UploadFile = File(...),
):
    files = PLATFORM_FILES.get(platform)
    if not files:
        return JSONResponse({"error": "Unknown platform"}, status_code=404)

    if file_type not in {"index", "metadata"}:
        return JSONResponse({"error": "Unknown file type"}, status_code=400)

    target = files[file_type]
    target.parent.mkdir(parents=True, exist_ok=True)
    content = await file.read()
    with open(target, "wb") as handle:
        handle.write(content)

    reload_platform_index(platform)

    return {"status": "uploaded", "path": str(target)}


@app.post("/product-from-url")
def product_from_url(payload: ProductUrlRequest):
    platform = payload.platform.lower()
    if platform not in PLATFORM_FILES:
        return JSONResponse({"error": "Unknown platform"}, status_code=404)

    product = fetch_product_from_url(platform, payload.url)
    if not product:
        return JSONResponse({"error": "Unable to fetch product"}, status_code=400)

    return product
