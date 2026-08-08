import requests
from loguru import logger as log


def fetch_icon_bytes(url: str) -> bytes | None:
    """Download an image URL to raw bytes."""
    try:
        resp = requests.get(url, timeout=5)
        resp.raise_for_status()
        return resp.content
    except Exception as ex:
        log.warning(f"Failed to fetch icon {url}: {ex}")
        return None
