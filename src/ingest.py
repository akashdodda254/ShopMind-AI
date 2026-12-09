"""Download raw Amazon Reviews 2023 files (McAuley Lab, UCSD).

Primary source: the UCSD data repo (jsonl.gz). If it is unreachable from your network, the same
raw files are fetched from the dataset's Hugging Face mirror (plain .jsonl). Either format is
read transparently by DuckDB.
"""

import sys
from pathlib import Path

import requests
from tqdm import tqdm

from src import config

MIRROR_URL = "https://huggingface.co/datasets/McAuley-Lab/Amazon-Reviews-2023/resolve/main/raw"


def raw_names(category: str) -> dict[str, str]:
    """Logical name -> path fragment on the server, for one category (reviews + metadata)."""
    return {
        f"{category}": f"review_categories/{category}",
        f"meta_{category}": f"meta_categories/meta_{category}",
    }


def find_raw(name: str) -> Path | None:
    """Path of an already-downloaded raw file for `name` (either .jsonl.gz or .jsonl)."""
    for suffix in (".jsonl.gz", ".jsonl"):
        path = config.RAW_DIR / f"{name}{suffix}"
        if path.exists():
            return path
    return None


def _stream(url: str, dest: Path, connect_timeout: int) -> None:
    """Stream `url` to `dest` with a progress bar. Only a complete download gets the final name."""
    tmp = dest.with_suffix(dest.suffix + ".part")
    have = tmp.stat().st_size if tmp.exists() else 0  # resume an interrupted download
    headers = {"Range": f"bytes={have}-"} if have else {}
    with requests.get(url, stream=True, timeout=(connect_timeout, 60), headers=headers) as resp:
        resp.raise_for_status()
        resumed = resp.status_code == 206
        total = int(resp.headers.get("content-length", 0)) + (have if resumed else 0)
        with open(tmp, "ab" if resumed else "wb") as fh, tqdm(
            total=total, initial=have if resumed else 0, unit="B", unit_scale=True, desc=dest.name
        ) as bar:
            for chunk in resp.iter_content(chunk_size=1 << 20):
                fh.write(chunk)
                bar.update(len(chunk))
    tmp.replace(dest)


def download(name: str, fragment: str) -> None:
    """Fetch one raw file (UCSD first, Hugging Face mirror as fallback). Skips existing files."""
    if (existing := find_raw(name)) is not None:
        print(f"skip   {existing.name} (already downloaded)")
        return
    try:
        _stream(f"{config.BASE_URL}/{fragment}.jsonl.gz", config.RAW_DIR / f"{name}.jsonl.gz", connect_timeout=15)
    except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as err:
        print(f"UCSD source failed ({type(err).__name__}); using the Hugging Face mirror for {name} ...")
        _stream(f"{MIRROR_URL}/{fragment}.jsonl", config.RAW_DIR / f"{name}.jsonl", connect_timeout=30)


def run(categories: list[str] | None = None) -> None:
    """Download reviews and metadata for every configured category."""
    config.ensure_dirs()
    for category in categories or config.CATEGORIES:
        for name, fragment in raw_names(category).items():
            download(name, fragment)


if __name__ == "__main__":
    run(sys.argv[1:] or None)
