"""Collect public Steam game metadata in paced, resumable regional batches."""

import argparse
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path
from time import sleep
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ENDPOINT = "https://api.steampowered.com/IStoreQueryService/Query/v1/"
ROOT = Path(__file__).resolve().parents[1]
BATCH_SIZE = 1000


def request_url(country, start, count=BATCH_SIZE, release_window=None):
    filters = {"type_filters": {"include_games": True}}
    if release_window:
        since, before = release_window
        timestamp = lambda value: int(datetime.fromisoformat(value).replace(tzinfo=timezone.utc).timestamp())
        filters.update(released_only=True,
                       release_date_filter={"release_date_type": 1, "start_date": timestamp(since),
                                            "end_date": timestamp(before)})
    request = {
        "query": {"start": start, "count": count, "sort": 2,
                  "filters": filters},
        "context": {"language": "english", "country_code": country},
        "data_request": {"include_tag_count": 20, "include_basic_info": True,
                         "include_platforms": True, "include_release": True, "include_reviews": True},
    }
    return ENDPOINT + "?" + urlencode({"input_json": json.dumps(request, separators=(",", ":"))})


def fetch_page(directory, country, start, release_window=None):
    path = directory / f"{start:06}.json.gz"
    url = request_url(country, start, release_window=release_window)
    if path.exists():
        with gzip.open(path, "rt", encoding="utf-8") as source:
            page = json.load(source)
        if page["url"] != url:
            raise ValueError("Cached page belongs to a different query")
        return page
    request = Request(url, headers={"User-Agent": "GameRecommendation/1.0 (public catalog metadata)"})
    with urlopen(request, timeout=35) as response:
        payload = json.load(response)["response"]
    metadata = payload["metadata"]
    items = payload.get("store_items", [])
    ids = payload.get("ids", [])
    if metadata["start"] != start or len(items) != len(ids) or len(ids) != metadata["count"]:
        raise ValueError(f"Response counts or offset disagree for offset {start}")
    if not items and start < metadata["total_matching_records"]:
        raise ValueError(f"Empty response before catalog end at offset {start}")
    envelope = {"retrieved_utc": datetime.now(timezone.utc).isoformat(), "country": country,
                "url": url, "metadata": metadata, "store_items": items, "ids": ids}
    temporary = path.with_suffix(".part")
    with gzip.open(temporary, "wt", encoding="utf-8") as target:
        json.dump(envelope, target, ensure_ascii=False, separators=(",", ":"))
    temporary.replace(path)
    sleep(1.1)
    return envelope


def collect(directory, country, max_pages, release_window=None):
    directory.mkdir(parents=True, exist_ok=True)
    totals = set()
    seen = set()
    games = set()
    duplicates = 0
    pending = 0
    for page_number in range(max_pages):
        try:
            page = fetch_page(directory, country, pending, release_window)
        except HTTPError as error:
            if error.code != 429:
                raise
            print(f"Steam throttled the request at offset {pending}. Checkpoints are available for a later run.", flush=True)
            raise SystemExit(2) from error
        if page["country"] != country or page["metadata"]["start"] != pending:
            raise ValueError("Cached page belongs to a different query")
        totals.add(page["metadata"]["total_matching_records"])
        for identity, item in zip(page["ids"], page["store_items"]):
            appid = identity.get("appid")
            if appid is None:
                continue
            if appid in seen:
                duplicates += 1
            seen.add(appid)
            if item.get("type") == 0 and item.get("success") == 1 and item.get("appid") == appid:
                games.add(appid)
        pending += page["metadata"]["count"]
        if page_number % 20 == 0:
            print(f"Steam {country}: {len(games):,} game records, offset {pending:,} of {max(totals):,}", flush=True)
        if pending >= max(totals):
            manifest = {"country": country, "release_window": release_window,
                        "pages": page_number + 1, "reported_totals": sorted(totals),
                        "unique_requested_appids": len(seen), "unique_exact_game_records": len(games),
                        "duplicate_appids_across_pages": duplicates}
            (directory / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
            print(json.dumps(manifest, indent=2), flush=True)
            return
        if page["metadata"]["count"] != BATCH_SIZE:
            raise ValueError(f"Short nonterminal page ending at {pending}")
    raise ValueError(f"Stopped at the requested limit of {max_pages} pages, with offset {pending} collected")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--country", default="US", choices=("US", "AU"))
    parser.add_argument("--max-pages", type=int, default=240)
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--recent-from")
    parser.add_argument("--recent-before")
    args = parser.parse_args()
    day = datetime.now(timezone.utc).date().isoformat()
    if bool(args.recent_from) != bool(args.recent_before):
        parser.error("Set both --recent-from and --recent-before")
    window = (args.recent_from, args.recent_before) if args.recent_from else None
    category = "recent" if window else "live"
    base = ROOT / "data" / "cache" / f"steam-{category}-{args.country.lower()}-{day}"
    collect(args.directory or base, args.country, args.max_pages, window)


if __name__ == "__main__":
    main()
