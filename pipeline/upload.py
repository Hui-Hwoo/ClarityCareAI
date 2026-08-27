"""Nightly guideline refresh.

1. Delete existing guidelines
2. Upload new ones
"""

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor

import requests

API_BASE = os.environ.get("API_BASE", "http://localhost:8000")
DATA_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data", "new_guidelines.json"
)

DELETE_BATCH_SIZE = 50
UPLOAD_BATCH_SIZE = 100
WORKERS = 10
TIMEOUT = 30


def chunks(items, size):
    for i in range(0, len(items), size):
        yield items[i : i + size]


def fetch_existing():
    resp = requests.get(f"{API_BASE}/guidelines/uuids", timeout=120)
    resp.raise_for_status()
    body = resp.json()
    return body["uuids"], body["archived"]


def delete_batch(batch):
    while True:
        try:
            resp = requests.delete(
                f"{API_BASE}/guidelines/batch", json={"uuids": batch}, timeout=TIMEOUT
            )
        except requests.Timeout:
            continue
        if resp.status_code != 200:
            return 0, [f"delete failed: {resp.status_code} {resp.text[:200]}"]
        return resp.json()["deleted"], []


def upload_batch(batch):
    try:
        resp = requests.post(
            f"{API_BASE}/guidelines/batch", json=batch, timeout=TIMEOUT
        )
    except requests.RequestException as exc:
        return 0, [f"{g['name']}: {exc}" for g in batch]

    if resp.status_code != 201:
        detail = f"{resp.status_code} {resp.text[:120]}"
        return 0, [f"{g['name']}: {detail}" for g in batch]

    return resp.json()["created"], []


def main():
    with open(DATA_FILE) as f:
        new_guidelines = json.load(f)

    existing, archived = fetch_existing()
    print(f"found {len(existing)} existing guidelines ({archived} archived)")

    deleted = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for n, errs in pool.map(delete_batch, chunks(existing, DELETE_BATCH_SIZE)):
            deleted += n
            for e in errs:
                print(f"  {e}")
    print(f"deleted {deleted}")

    print(f"uploading {len(new_guidelines)} guidelines")
    uploaded = 0
    errors = []
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for n, batch_errors in pool.map(
            upload_batch, chunks(new_guidelines, UPLOAD_BATCH_SIZE)
        ):
            uploaded += n
            errors.extend(batch_errors)
            if batch_errors and len(errors) <= 10:
                for e in errors[:3]:
                    print(f"  {e}")

    print()
    print(
        f"refresh complete: deleted {deleted}, uploaded {uploaded}, failed {len(errors)}"
    )
    print("First 10 errors shown above.")
    sys.exit(0)


if __name__ == "__main__":
    main()
