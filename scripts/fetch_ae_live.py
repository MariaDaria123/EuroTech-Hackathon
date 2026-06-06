#!/usr/bin/env python3
"""
Fetch the newer detailed Hong Kong HA A&E waiting-time feed.

This script uses the live English endpoint:
https://www.ha.org.hk/opendata/aed/aedwtdata2-en.json

It saves one CSV row per hospital per feed update.
Run once for a single snapshot, or run continuously to build your own history.
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

API_URL = "https://www.ha.org.hk/opendata/aed/aedwtdata2-en.json"

CSV_FIELDS = [
    "pulled_at_utc",
    "source_update_time",
    "hospital",
    "t1wt_raw",
    "t1wt_minutes",
    "manage_t1_case",
    "t2wt_raw",
    "t2wt_minutes",
    "manage_t2_case",
    "t3p50_raw",
    "t3p50_minutes",
    "t3p95_raw",
    "t3p95_minutes",
    "t45p50_raw",
    "t45p50_minutes",
    "t45p95_raw",
    "t45p95_minutes",
]


def parse_wait_minutes(value: Any) -> int | None:
    if value is None:
        return None

    text = str(value).strip().lower()
    if not text or text in {"n/a", "na", "-"}:
        return None

    if "managing multiple" in text or "resuscitation" in text:
        return None

    # "less than 15 minutes" is best represented as 15 for a simple first pass.
    match = re.search(r"(\d+(?:\.\d+)?)", text)
    if not match:
        return None

    number = float(match.group(1))

    if "hour" in text or "hr" in text:
        return int(round(number * 60))

    return int(round(number))


def normalize_payload(payload: Any, pulled_at: str | None = None) -> list[dict[str, Any]]:
    """Normalize a raw `aedwtdata2-en.json` payload into one row per hospital,
    matching the training/inference schema. Shared by the live API fetch and the
    offline `--live-json-file` path so both go through identical parsing."""
    if not isinstance(payload, dict):
        raise ValueError("Live payload is not a JSON object")

    update_time = payload.get("updateTime")
    wait_times = payload.get("waitTime")

    if not isinstance(wait_times, list):
        raise ValueError("Payload did not contain waitTime[]")

    if pulled_at is None:
        pulled_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows: list[dict[str, Any]] = []

    for item in wait_times:
        if not isinstance(item, dict):
            continue

        rows.append({
            "pulled_at_utc": pulled_at,
            "source_update_time": update_time,
            "hospital": item.get("hospName"),
            "t1wt_raw": item.get("t1wt"),
            "t1wt_minutes": parse_wait_minutes(item.get("t1wt")),
            "manage_t1_case": item.get("manageT1case"),
            "t2wt_raw": item.get("t2wt"),
            "t2wt_minutes": parse_wait_minutes(item.get("t2wt")),
            "manage_t2_case": item.get("manageT2case"),
            "t3p50_raw": item.get("t3p50"),
            "t3p50_minutes": parse_wait_minutes(item.get("t3p50")),
            "t3p95_raw": item.get("t3p95"),
            "t3p95_minutes": parse_wait_minutes(item.get("t3p95")),
            "t45p50_raw": item.get("t45p50"),
            "t45p50_minutes": parse_wait_minutes(item.get("t45p50")),
            "t45p95_raw": item.get("t45p95"),
            "t45p95_minutes": parse_wait_minutes(item.get("t45p95")),
        })

    return rows


def fetch_snapshot(timeout: int, api_url: str = API_URL) -> list[dict[str, Any]]:
    """Fetch + normalize the live feed from `api_url` (defaults to the HA endpoint)."""
    response = requests.get(api_url, timeout=timeout)
    response.raise_for_status()
    return normalize_payload(response.json())


def load_snapshot_file(path: str | Path) -> list[dict[str, Any]]:
    """Read + normalize a saved `aedwtdata2-en.json` from disk (offline test mode).
    Goes through the identical normalization as the live API fetch."""
    import json as _json
    payload = _json.loads(Path(path).read_text(encoding="utf-8"))
    return normalize_payload(payload)


def existing_keys(path: Path) -> set[tuple[str, str]]:
    keys: set[tuple[str, str]] = set()
    if not path.exists():
        return keys

    with path.open("r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            update = row.get("source_update_time") or ""
            hospital = row.get("hospital") or ""
            if update and hospital:
                keys.add((update, hospital))
    return keys


def append_rows(path: Path, rows: list[dict[str, Any]], dedupe: bool = True) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    seen = existing_keys(path) if dedupe else set()

    new_rows = []
    for row in rows:
        key = (str(row.get("source_update_time") or ""), str(row.get("hospital") or ""))
        if dedupe and key in seen:
            continue
        new_rows.append(row)
        seen.add(key)

    file_exists = path.exists() and path.stat().st_size > 0

    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        if not file_exists:
            writer.writeheader()
        writer.writerows(new_rows)

    return len(new_rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch detailed live HA A&E wait-time data into CSV.")
    parser.add_argument("--output", default="ae_live_detailed.csv", help="CSV output path")
    parser.add_argument("--loop", action="store_true", help="Keep polling forever")
    parser.add_argument("--interval", type=int, default=900, help="Polling interval in seconds. Default: 900 = 15 minutes")
    parser.add_argument("--timeout", type=int, default=30, help="HTTP timeout in seconds")
    parser.add_argument("--no-dedupe", action="store_true", help="Allow duplicate source_update_time + hospital rows")
    args = parser.parse_args()

    output = Path(args.output)

    while True:
        try:
            rows = fetch_snapshot(timeout=args.timeout)
            written = append_rows(output, rows, dedupe=not args.no_dedupe)
            update_time = rows[0].get("source_update_time") if rows else None
            print(f"{datetime.now().isoformat(timespec='seconds')} update={update_time} fetched={len(rows)} written={written} output={output}", file=sys.stderr)
        except Exception as e:
            print(f"Fetch failed: {e}", file=sys.stderr)

        if not args.loop:
            break

        time.sleep(args.interval)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
