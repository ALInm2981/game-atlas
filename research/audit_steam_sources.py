"""Audit a pinned Steam snapshot and optionally probe a small set of live records."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import sleep
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen, urlretrieve


ROOT = Path(__file__).resolve().parents[1]
REVISION = "6acd6844251afcc943146b3c8d482c9e571062fd"
BASE = f"https://huggingface.co/datasets/FronkonGames/steam-games-dataset/resolve/{REVISION}/"
BULK_REVISION = "2026-12-17"
BULK_URL = f"https://github.com/leinstay/steamdb/releases/download/{BULK_REVISION}/steamdb.min.json.gz"
KNOWN_IDS = (1030300, 1145350, 2483190, 2868840, 3065800, 3681010, 3764200, 5246700)
SAMPLE_SIZE = 6
YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
NON_GAME_NAME = re.compile(r"(?:\bplaytest\b|\bdemo$|\bdedicated server$)", re.I)


def fetch_json(url):
    with urlopen(url, timeout=15) as response:
        return json.load(response)


def audit_csv(path):
    csv.field_size_limit(10_000_000)
    by_year = defaultdict(Counter)
    by_reviews = defaultdict(Counter)
    by_refresh = defaultdict(Counter)
    apps = {}
    with path.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            app_id = int(row["AppID"])
            if app_id in apps:
                raise ValueError(f"Duplicate app ID {app_id}")
            match = YEAR.search(row["Release date"])
            year = int(match.group()) if match else None
            tagged = bool(row["Tags"].strip())
            reviews = int(row["Positive"] or 0) + int(row["Negative"] or 0)
            flags = {
                "rows": 1,
                "tags": tagged,
                "genres": bool(row["Genres"]),
                "categories": bool(row["Categories"]),
                "descriptions": bool(row["About the game"]),
                "suspect_type_name": bool(NON_GAME_NAME.search(row["Name"])),
            }
            bucket = "0" if not reviews else "1-9" if reviews < 10 else "10-99" if reviews < 100 else "100+"
            by_year[str(year)].update(flags)
            by_reviews[bucket].update(flags)
            by_reviews[f"{year}/{bucket}"].update(flags)
            by_refresh[row["Last updated"][:7] or "blank"].update(flags)
            apps[app_id] = {"name": row["Name"], "year": year, "tagged": tagged, "snapshot_reviews": reviews}
    totals = Counter()
    for counts in by_year.values():
        totals.update(counts)
    return apps, {
        "totals": totals,
        "by_year": by_year,
        "by_snapshot_review_count": by_reviews,
        "by_row_last_updated": by_refresh,
    }


def audit_legacy(apps):
    sources = {}
    missing_tagged = {}
    for rel_path in ("OldFiles/GameFinder/info_dataset.json", "OldFiles/ML/games.json"):
        with (ROOT / rel_path).open(encoding="utf-8") as source:
            records = json.load(source)
        if isinstance(records, list):
            ids = {int(record["appid"]) for record in records}
            tagged = None
        else:
            ids = {int(app_id) for app_id in records}
            tagged = {int(app_id) for app_id, record in records.items() if record.get("tags")}
            missing_tagged = {app_id: records[str(app_id)]["name"] for app_id in tagged - apps.keys()}
        sources[rel_path] = {
            "rows": len(records),
            "distinct_appids": len(ids),
            "absent_from_snapshot": len(ids - apps.keys()),
            "separate_tags": None if tagged is None else len(tagged),
            "tagged_legacy_now_blank": None if tagged is None else sum(
                not apps[app_id]["tagged"] for app_id in tagged & apps.keys()
            ),
            "tagged_legacy_now_absent": None if tagged is None else len(tagged - apps.keys()),
        }
        del records
    return sources, missing_tagged


def select_sample(apps, missing_legacy):
    cohorts = defaultdict(list)
    for app_id, app in apps.items():
        if app_id in KNOWN_IDS or NON_GAME_NAME.search(app["name"]):
            continue
        if app["year"] in (2025, 2026) and not app["tagged"]:
            cohorts[f"{app['year']} blank"].append(app_id)
        if app["year"] == 2026 and app["tagged"]:
            cohorts["2026 tagged control"].append(app_id)
    cohorts["legacy tagged absent"] = list(missing_legacy)
    sample = {app_id: "named example" for app_id in KNOWN_IDS}
    for cohort, ids in cohorts.items():
        ranked = sorted(ids, key=lambda app_id: hashlib.sha256(f"steam-audit-v1/{app_id}".encode()).digest())
        sample.update(dict.fromkeys(ranked[:SAMPLE_SIZE], cohort))
    return sample


def iter_bulk_objects(path):
    """Read a compressed JSON array one object at a time."""
    chunk_size = 1 << 20
    decoder = json.JSONDecoder()
    with gzip.open(path, "rt", encoding="utf-8") as source:
        if source.read(1) != "[":
            raise ValueError("Expected a top-level JSON array")
        chunk = source.read(chunk_size)
        cursor = 0
        while True:
            while cursor < len(chunk) and chunk[cursor].isspace():
                cursor += 1
            if cursor == len(chunk):
                chunk = source.read(chunk_size)
                cursor = 0
                if not chunk:
                    raise ValueError("Missing closing bracket in JSON array")
                continue
            if chunk[cursor] == "]":
                return
            if chunk[cursor] == ",":
                cursor += 1
                continue
            try:
                record, cursor = decoder.raw_decode(chunk, cursor)
            except json.JSONDecodeError:
                remainder = source.read(chunk_size)
                if not remainder:
                    raise
                chunk = chunk[cursor:] + remainder
                cursor = 0
                continue
            yield record


def audit_bulk(path, apps):
    counts = Counter()
    by_snapshot_year = defaultdict(Counter)
    known = {}
    seen = set()
    for row in iter_bulk_objects(path):
        counts["rows"] += 1
        app_id = row.get("steam_appid")
        if not app_id or row.get("kind") != "steam":
            continue
        if app_id in seen:
            counts["duplicate_steam_appids"] += 1
            continue
        seen.add(app_id)
        tagged = bool(row.get("tags"))
        counts["distinct_steam_appids"] += 1
        counts["tagged_steam_appids"] += tagged
        if app_id in KNOWN_IDS:
            known[app_id] = {
                "name": row["name"],
                "tag_count": len(row.get("tags") or []),
                "store_release_date": row.get("store_release_date"),
            }
        if app_id not in apps:
            counts["extra_steam_appids"] += 1
            counts["extra_tagged_steam_appids"] += tagged
            continue
        source = apps[app_id]
        by_snapshot_year[str(source["year"])].update({
            "overlap": 1,
            "tagged_in_both": source["tagged"] and tagged,
            "fills_blank": not source["tagged"] and tagged,
            "blank_in_alternative": source["tagged"] and not tagged,
        })
    return {"release": BULK_REVISION, "totals": counts, "by_snapshot_year": by_snapshot_year, "named_examples": known}


def pics(app_id):
    data = fetch_json(f"https://api.steamcmd.net/v1/info/{app_id}")
    if data.get("status") != "success":
        return {"status": "upstream failure"}
    app = data["data"].get(str(app_id), {})
    common = app.get("common", {})
    if not common:
        return {"status": "no common metadata"}
    tags = common.get("store_tags", {})
    return {
        "status": "ok",
        "type": common.get("type"),
        "release_state": common.get("releasestate"),
        "tag_ids": [int(tags[rank]) for rank in sorted(tags, key=int)],
        "change_number": app.get("_change_number"),
    }


def spy(app_id):
    data = fetch_json(f"https://steamspy.com/api.php?request=appdetails&appid={app_id}")
    if not data.get("name") or data.get("name") == f"App {app_id}":
        return {"status": "no named record"}
    return {
        "status": "ok",
        "tag_count": len(data["tags"]),
        "reviews": int(data["positive"]) + int(data["negative"]),
    }


def steam_reviews(app_id):
    filters = {"appid": app_id, "languages": ["all"], "review_type": 0, "purchase_type": 0,
               "day_range": 0, "num_per_page": 1}
    query = urlencode({"input_json": json.dumps(filters)})
    data = fetch_json(f"https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/?{query}")
    summary = data.get("response", {}).get("query_summary", {})
    if "total_reviews" not in summary:
        return {"status": "no review summary"}
    return {"status": "ok", "reviews": summary["total_reviews"]}


def probe_source(probe, sample):
    results = {}
    for app_id in sample:
        if results:
            sleep(1.1)
        try:
            results[app_id] = probe(app_id)
        except (URLError, TimeoutError, KeyError, ValueError, TypeError) as exc:
            results[app_id] = {"status": "request or payload error", "error": str(exc)}
            if getattr(exc, "code", None) == 429:
                break
    return results


def audit_live(apps, missing_legacy):
    sample = select_sample(apps, missing_legacy)
    providers = {"steamcmd_pics": pics, "steamspy": spy, "steam_reviews": steam_reviews}
    with ThreadPoolExecutor(max_workers=len(providers)) as pool:
        jobs = {name: pool.submit(probe_source, probe, sample) for name, probe in providers.items()}
        responses = {name: job.result() for name, job in jobs.items()}
    return {
        "checked_utc": datetime.now(timezone.utc).isoformat(),
        "samples": [
            {
                "appid": app_id,
                "cohort": cohort,
                "snapshot": apps.get(app_id),
                "legacy_name": missing_legacy.get(app_id),
                **{name: result.get(app_id, {"status": "skipped after throttle"}) for name, result in responses.items()},
            }
            for app_id, cohort in sample.items()
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, help="Use a local copy of the pinned CSV")
    parser.add_argument("--live", action="store_true", help="Also probe a bounded app ID sample")
    parser.add_argument("--bulk", action="store_true", help="Also compare the pinned Game Gauntlets release")
    parser.add_argument("--bulk-file", type=Path, help="Use a local copy of the Game Gauntlets .json.gz")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="steam-dataset-audit-") as temporary:
        path = args.csv
        if path is None:
            path = Path(temporary) / "games.csv"
            urlretrieve(BASE + "games.csv", path)
        apps, static = audit_csv(path)
        if args.bulk or args.bulk_file is not None:
            path = args.bulk_file
            if path is None:
                path = Path(temporary) / "steamdb.min.json.gz"
                urlretrieve(BULK_URL, path)
            static["game_gauntlets"] = audit_bulk(path, apps)
    static["legacy"], missing_legacy = audit_legacy(apps)
    result = {"expected_snapshot_revision": REVISION, "snapshot": static}
    if args.live:
        result["live"] = audit_live(apps, missing_legacy)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
