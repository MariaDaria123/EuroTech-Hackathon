#!/usr/bin/env python3
"""
Download historical Hong Kong Hospital Authority A&E waiting-time snapshots
from DATA.GOV.HK Historical Archive, English JSON only, and write them to CSV.

This version is restricted to dates from 2025-10-14 onward because older
historical snapshots may use the old simple schema with only hospName/topWait.

Example:
    python get_ae_english_after_oct14.py --start 20251014 --end 20251031 --output ae_history_detailed.csv
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any
from datetime import datetime, timedelta

import requests


LIST_VERSIONS_URL = "https://app.data.gov.hk/v1/historical-archive/list-file-versions"
GET_FILE_URL = "https://app.data.gov.hk/v1/historical-archive/get-file"

# English A&E wait-time JSON only.
ENGLISH_RESOURCE_URL = "https://www.ha.org.hk/opendata/aed/aedwtdata2-en.json"

# Historical detailed schema appears only after the dataset structure change.
MIN_DETAILED_DATE = "20251014"

CSV_FIELDS = [
    "archive_time",
    "source_update_time",
    "hospital",
    "t1wt_raw",
    "t1wt_minutes",
    "t2wt_raw",
    "t2wt_minutes",
    "t3p50_raw",
    "t3p50_minutes",
    "t3p95_raw",
    "t3p95_minutes",
    "t45p50_raw",
    "t45p50_minutes",
    "t45p95_raw",
    "t45p95_minutes",
    "manage_t1_case",
    "manage_t2_case",
]


def validate_yyyymmdd(value: str) -> str:
    if not re.fullmatch(r"\d{8}", value):
        raise argparse.ArgumentTypeError("Date must be YYYYMMDD, e.g. 20251014")
    return value


def today_yyyymmdd() -> str:
    return datetime.now().strftime("%Y%m%d")


def iter_date_chunks(start: str, end: str, days: int = 30):
    """Yield (chunk_start, chunk_end) YYYYMMDD windows of at most `days` days.

    The data.gov.hk list-file-versions endpoint returns HTTP 400 for very wide
    ranges, so we split the request window into safe monthly-ish chunks.
    """
    cur = datetime.strptime(start, "%Y%m%d")
    last = datetime.strptime(end, "%Y%m%d")
    while cur <= last:
        chunk_end = min(cur + timedelta(days=days - 1), last)
        yield cur.strftime("%Y%m%d"), chunk_end.strftime("%Y%m%d")
        cur = chunk_end + timedelta(days=1)


def clamp_start_date(start: str) -> str:
    if start < MIN_DETAILED_DATE:
        print(
            f"Start date {start} is before {MIN_DETAILED_DATE}. Using {MIN_DETAILED_DATE} instead.",
            file=sys.stderr,
        )
        return MIN_DETAILED_DATE
    return start


def parse_wait_minutes(value: Any) -> int | None:
    if value is None:
        return None

    text = str(value).strip().lower()
    if not text or text in {"n/a", "na", "-"}:
        return None

    # T1/T2 fields sometimes contain descriptive operational text rather than a wait duration.
    if "managing multiple" in text or "resuscitation" in text:
        return None

    match = re.search(r"(\d+(?:\.\d+)?)", text)
    if not match:
        return None

    number = float(match.group(1))
    if "hour" in text or "hr" in text:
        return int(round(number * 60))
    return int(round(number))


def extract_list(payload: Any, likely_keys: list[str]) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []

    for key in likely_keys:
        value = payload.get(key)
        if isinstance(value, list):
            return value

    for value in payload.values():
        if isinstance(value, list):
            return value

    return []


def list_versions(session: requests.Session, start: str, end: str, timeout: int) -> list[str]:
    params = {
        "url": ENGLISH_RESOURCE_URL,
        "start": start,
        "end": end,
    }

    response = session.get(LIST_VERSIONS_URL, params=params, timeout=timeout)
    response.raise_for_status()
    payload = response.json()

    records = extract_list(payload, ["timestamps", "versions", "results", "records", "data", "times"])

    times: list[str] = []
    for record in records:
        if isinstance(record, str):
            times.append(record)
        elif isinstance(record, dict):
            for key in ["time", "timestamp", "archive_time", "archiveTime", "date"]:
                value = record.get(key)
                if isinstance(value, str):
                    times.append(value)
                    break

    # Extra safety: keep only versions from 2025-10-14 onward.
    times = [t for t in times if t[:8] >= MIN_DETAILED_DATE]
    return sorted(set(times))


def _list_versions_with_shrink(session, chunk_start, chunk_end, timeout) -> list[str]:
    """List one chunk, retrying with a progressively earlier end date.

    The archive returns HTTP 400 when the requested end date runs past the most
    recent archived snapshot (e.g. asking for "today" before today is archived).
    We step the end back a few days at a time so the trailing chunk still yields
    all the recent data that IS available instead of being dropped entirely."""
    end_dt = datetime.strptime(chunk_end, "%Y%m%d")
    start_dt = datetime.strptime(chunk_start, "%Y%m%d")
    for back in (0, 1, 2, 3, 5, 7, 10):
        try_end = (end_dt - timedelta(days=back))
        if try_end < start_dt:
            break
        try:
            times = list_versions(session, chunk_start, try_end.strftime("%Y%m%d"), timeout)
            if back:
                print(f"    (retried end -{back}d)", file=sys.stderr)
            return times
        except Exception as e:
            last_err = e
    print(f"  listing {chunk_start}-{chunk_end} failed after retries: {last_err}", file=sys.stderr)
    return []


def list_versions_chunked(session: requests.Session, start: str, end: str, timeout: int) -> list[str]:
    """List archive versions across an arbitrarily wide range by chunking the
    request window so we never trip the endpoint's wide-range 400, with a
    shrinking-end retry for the trailing (most-recent) chunk."""
    all_times: set[str] = set()
    for chunk_start, chunk_end in iter_date_chunks(start, end, days=30):
        times = _list_versions_with_shrink(session, chunk_start, chunk_end, timeout)
        all_times.update(times)
        print(f"  listed {chunk_start}-{chunk_end}: {len(times)} versions", file=sys.stderr)
    return sorted(all_times)


def download_snapshot(session: requests.Session, archive_time: str, timeout: int) -> Any:
    params = {
        "url": ENGLISH_RESOURCE_URL,
        "time": archive_time,
    }

    response = session.get(GET_FILE_URL, params=params, timeout=timeout, allow_redirects=True)
    response.raise_for_status()

    text = response.text.strip()
    content_type = response.headers.get("content-type", "").lower()

    if "json" not in content_type and not text.startswith(("{", "[")):
        raise ValueError(f"Downloaded file does not look like JSON. content-type={content_type}")

    return response.json()


def flatten_snapshot(payload: Any, archive_time: str) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []

    wait_times = payload.get("waitTime")
    if not isinstance(wait_times, list):
        return []

    update_time = payload.get("updateTime")
    rows: list[dict[str, Any]] = []

    for item in wait_times:
        if not isinstance(item, dict):
            continue

        # Skip old-schema rows. They only have hospName/topWait and are not useful here.
        if "topWait" in item and "t3p50" not in item and "t45p50" not in item:
            continue

        rows.append({
            "archive_time": archive_time,
            "source_update_time": update_time,
            "hospital": item.get("hospName"),
            "t1wt_raw": item.get("t1wt"),
            "t1wt_minutes": parse_wait_minutes(item.get("t1wt")),
            "t2wt_raw": item.get("t2wt"),
            "t2wt_minutes": parse_wait_minutes(item.get("t2wt")),
            "t3p50_raw": item.get("t3p50"),
            "t3p50_minutes": parse_wait_minutes(item.get("t3p50")),
            "t3p95_raw": item.get("t3p95"),
            "t3p95_minutes": parse_wait_minutes(item.get("t3p95")),
            "t45p50_raw": item.get("t45p50"),
            "t45p50_minutes": parse_wait_minutes(item.get("t45p50")),
            "t45p95_raw": item.get("t45p95"),
            "t45p95_minutes": parse_wait_minutes(item.get("t45p95")),
            "manage_t1_case": item.get("manageT1case"),
            "manage_t2_case": item.get("manageT2case"),
        })

    return rows


def existing_keys(path: Path) -> set[tuple[str, str]]:
    keys: set[tuple[str, str]] = set()
    if not path.exists() or path.stat().st_size == 0:
        return keys
    with path.open("r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            update = row.get("source_update_time") or ""
            hospital = row.get("hospital") or ""
            if update and hospital:
                keys.add((update, hospital))
    return keys


def write_csv(rows: list[dict[str, Any]], output_path: Path, append: bool = False) -> int:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if append else "w"
    file_has_content = append and output_path.exists() and output_path.stat().st_size > 0

    if append:
        seen = existing_keys(output_path)
        rows = [r for r in rows
                if (str(r.get("source_update_time") or ""), str(r.get("hospital") or "")) not in seen]

    with output_path.open(mode, newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        if not file_has_content:
            writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="Download English HA A&E detailed historical wait-time data to CSV.")
    parser.add_argument("--start", default=MIN_DETAILED_DATE, type=validate_yyyymmdd, help="Start date, YYYYMMDD. Minimum is 20251014.")
    parser.add_argument("--end", default=None, type=validate_yyyymmdd, help="End date, YYYYMMDD. Defaults to today.")
    parser.add_argument("--output", default="ae_history_detailed.csv", help="Output CSV path")
    parser.add_argument("--append", action="store_true", help="Append to an existing CSV, de-duplicating on (source_update_time, hospital).")
    parser.add_argument("--dry-run", action="store_true", help="List versions only; do not download")
    parser.add_argument("--workers", type=int, default=16, help="Concurrent download workers. Default: 16")
    parser.add_argument("--timeout", type=int, default=30, help="HTTP timeout in seconds")
    args = parser.parse_args()

    end = args.end or today_yyyymmdd()
    start = clamp_start_date(args.start)
    if end < start:
        raise SystemExit(f"End date {end} is before start date {start}.")

    session = requests.Session()
    session.headers.update({"User-Agent": "hk-ae-english-detailed-history/1.0"})

    print(f"Using English source only: {ENGLISH_RESOURCE_URL}", file=sys.stderr)
    print(f"Date range: {start} to {end}", file=sys.stderr)
    print("Listing historical versions...", file=sys.stderr)

    versions = list_versions_chunked(session, start, end, args.timeout)
    print(f"Versions found: {len(versions)}", file=sys.stderr)

    output_path = Path(args.output)

    if args.append:
        already = {k[0] for k in existing_keys(output_path)}
        before = len(versions)
        versions = [v for v in versions if v not in already]
        print(f"Append mode: {before - len(versions)} archive times already present, {len(versions)} new to fetch.", file=sys.stderr)

    if args.dry_run:
        for version in versions[:30]:
            print(f"  {version}", file=sys.stderr)
        if len(versions) > 30:
            print(f"  ... {len(versions) - 30} more", file=sys.stderr)
        return 0

    if not versions:
        print("Nothing new to fetch.", file=sys.stderr)
        return 0

    # Concurrent download: the work is network-bound, so threads give a large speedup.
    all_rows: list[dict[str, Any]] = []
    skipped_old_schema = 0
    completed = 0
    total = len(versions)

    def fetch_one(archive_time: str) -> tuple[str, list[dict[str, Any]] | None, str | None]:
        try:
            payload = download_snapshot(session, archive_time, args.timeout)
            return archive_time, flatten_snapshot(payload, archive_time), None
        except Exception as e:  # noqa: BLE001 - report and continue
            return archive_time, None, str(e)

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {pool.submit(fetch_one, v): v for v in versions}
        for future in as_completed(futures):
            archive_time, rows, err = future.result()
            completed += 1
            if err is not None:
                print(f"[{completed}/{total}] {archive_time}: failed: {err}", file=sys.stderr)
                continue
            if not rows:
                skipped_old_schema += 1
            all_rows.extend(rows or [])
            if completed % 200 == 0 or completed == total:
                print(f"[{completed}/{total}] downloaded ({len(all_rows)} rows so far)", file=sys.stderr)

    # Stable chronological order regardless of completion order.
    all_rows.sort(key=lambda r: (str(r.get("archive_time") or ""), str(r.get("hospital") or "")))

    written = write_csv(all_rows, output_path, append=args.append)

    print(f"Wrote {written} rows to {output_path} (downloaded {len(all_rows)}).", file=sys.stderr)
    if skipped_old_schema:
        print(f"Skipped {skipped_old_schema} snapshots that did not contain detailed fields.", file=sys.stderr)

    if not all_rows:
        print("No detailed rows were downloaded. Try a later date range.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
