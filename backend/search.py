"""
search.py  —  Marqo FashionSigLIP + FAISS (URL version)
──────────────────────────────────────────────────────────
Usage:
    python search.py shirt.jpg
    python search.py img1.jpg img2.jpg img3.jpg

Install:
    pip install open_clip_torch faiss-cpu torch torchvision pillow requests numpy
"""

import sys
import pickle
import numpy as np
import torch
import faiss
from PIL import Image
from pathlib import Path
from datetime import datetime

# ─────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────

INDEX_FILE    = Path("columbia_data/embeddings_amazon.index")
METADATA_FILE = Path("columbia_data/metadata_amazon.pkl")
TOP_K         = 3
DEVICE        = "cuda" if torch.cuda.is_available() else "cpu"

# ─────────────────────────────────────────
# LOAD MODEL + INDEX  (once at startup)
# ─────────────────────────────────────────

def load_model():
    print(f"[→] Loading Marqo FashionSigLIP on {DEVICE}...")
    import open_clip
    model, _, preprocess = open_clip.create_model_and_transforms(
        "hf-hub:Marqo/marqo-fashionSigLIP"
    )
    model = model.to(DEVICE).eval()
    print("[✓] Model ready.")
    return model, preprocess


def load_index(index_path: Path = INDEX_FILE, metadata_path: Path = METADATA_FILE):
    if not index_path.exists() or not metadata_path.exists():
        print("[✗] Index not found — run build_index.py first!")
        sys.exit(1)
    index = faiss.read_index(str(index_path))
    with open(metadata_path, "rb") as f:
        meta = pickle.load(f)
    print(f"[✓] Index loaded — {index.ntotal} vectors  |  {len(meta)} products.\n")
    return index, meta

# ─────────────────────────────────────────
# EMBED + SEARCH
# ─────────────────────────────────────────

def embed_query(model, preprocess, img: Image.Image) -> np.ndarray:
    tensor = preprocess(img).unsqueeze(0).to(DEVICE)
    with torch.no_grad():
        features = model.encode_image(tensor)
        features = torch.nn.functional.normalize(features, dim=1)
    return features.cpu().numpy().astype("float32")


def search(image_path: str, model, preprocess, index, meta: list) -> list:
    print(f"\n{'─'*55}")
    print(f"  🔍  {Path(image_path).name}")

    try:
        img = Image.open(image_path).convert("RGB")
    except Exception as e:
        print(f"  [✗] Cannot open: {e}")
        return []

    t0        = datetime.now()
    query_emb = embed_query(model, preprocess, img)
    scores, indices = index.search(query_emb, TOP_K)
    elapsed   = (datetime.now() - t0).total_seconds()
    print(f"  ⏱  {elapsed:.2f}s\n")

    results = []
    for score, idx in zip(scores[0], indices[0]):
        if idx == -1:
            continue
        entry = meta[idx]
        results.append({
            "asin":      entry.get("asin", ""),
            "name":      entry.get("name", ""),
            "price":     entry.get("price", "N/A"),
            "url":       entry.get("url", ""),
            "image_url": entry.get("image_url", ""),
            "score":     round(float(score), 4),
        })
    return results


def print_results(results: list, image_path: str):
    print(f"  Top {TOP_K} matches for: {Path(image_path).name}\n")
    for i, r in enumerate(results, 1):
        pct = round(r["score"] * 100, 1)
        bar = "█" * int(pct / 5) + "░" * (20 - int(pct / 5))
        print(f"  #{i}  [{bar}] {pct}%")
        print(f"       {r['name'][:65]}")
        print(f"       {r['price']}  —  {r['url']}")
        print()

# ─────────────────────────────────────────
# ENTRY POINT
# ─────────────────────────────────────────

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python search.py image1.jpg [image2.jpg ...]")
        sys.exit(1)

    model, preprocess = load_model()
    index, meta       = load_index()
    overall_start     = datetime.now()

    for img_path in sys.argv[1:]:
        results = search(img_path, model, preprocess, index, meta)
        print_results(results, img_path)

    total = (datetime.now() - overall_start).total_seconds()
    print(f"{'='*55}")
    print(f"  [OK] {len(sys.argv)-1} image(s) in {total:.2f}s")
    print(f"{'='*55}")