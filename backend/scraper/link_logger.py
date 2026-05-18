import os
from datetime import datetime

LOG_PATH = os.path.join(os.path.dirname(__file__), "..", "scrape_links.log")


def log_links(image_name, label, links):
    if not links:
        return

    timestamp = datetime.now().isoformat(timespec="seconds")
    safe_image = image_name or "unknown"

    with open(LOG_PATH, "a", encoding="utf-8") as handle:
        for link in links:
            handle.write(f"{timestamp}\t{safe_image}\t{label}\t{link}\n")
