"""Collect a bounded, offer-ID-verified subset of non-Steam Epic metadata."""

import argparse
import hashlib
from pathlib import Path
import re
import sqlite3
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import quote

from catalog_sources import acquire, EPIC_CONTENT, normalize, read_json, summary


ROOT = Path(__file__).resolve().parents[1]
OBSERVATION = "2026-12-18"
SNAPSHOT_FILE = "epic-frontier-2026-12-18.json"


def search_title(title):
    return normalize(title.translate(str.maketrans("", "", "™®©℠")))


def candidates(db, direct_limit, guessed_limit):
    rows = db.execute("""
        SELECT l.listing_id, l.title, l.slug
        FROM listings l WHERE l.store = 'epic' AND l.description IS NULL
          AND NOT EXISTS (SELECT 1 FROM listings s WHERE s.game_id = l.game_id AND s.store = 'steam')
          AND NOT EXISTS (
            SELECT 1 FROM listings a JOIN match_candidates c ON c.left_id = a.listing_id
            JOIN listings target ON target.listing_id = c.right_id
            JOIN listings s ON s.game_id = target.game_id AND s.store = 'steam'
            WHERE a.game_id = l.game_id
          )
    """)
    titles_on_steam = {search_title(row[0]) for row in db.execute("SELECT title FROM listings WHERE store = 'steam'")}
    direct, guessed = [], []
    for listing_id, title, slug in rows:
        normalized = search_title(title)
        if normalized in titles_on_steam:
            continue
        if slug:
            direct.append((listing_id, slug))
        else:
            guessed_slug = normalized.replace(" ", "-")
            if 6 <= len(guessed_slug) <= 80 and re.fullmatch("[a-z0-9]+(?:-[a-z0-9]+)+", guessed_slug):
                guessed.append((listing_id, guessed_slug))
    rank = lambda row: hashlib.sha256(f"nonsteam-epic-v1:{row[0]}".encode()).digest()
    return sorted(direct, key=rank)[:direct_limit] + sorted(guessed, key=rank)[:guessed_limit]


def verify(data, offer_id):
    for page in data.get("pages", ()):
        offer = page.get("offer") or {}
        if page.get("type") != "productHome" or offer.get("id") != offer_id:
            continue
        about = (page.get("data") or {}).get("about") or {}
        description = summary(about.get("shortDescription") or about.get("description"))
        if description:
            return description
    return None


def collect(database, cache, direct_limit, guessed_limit):
    import json

    with sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True) as db:
        sample = candidates(db, direct_limit, guessed_limit)
    entries = []
    for index, (listing_id, slug) in enumerate(sample, start=1):
        offer_id = listing_id.split(":", 1)[1]
        cache_file = "epic-frontier-" + offer_id + ".json"
        unavailable = cache / ("epic-frontier-" + offer_id + ".missing")
        if unavailable.exists():
            entries.append({"listing_id": listing_id, "outcome": "not found"})
            continue
        if not (cache / cache_file).exists():
            sleep(1.1)
        try:
            path, source = acquire(cache, f"epic_frontier:{offer_id}", False, (cache_file, EPIC_CONTENT + quote(slug)))
        except (URLError, TimeoutError) as error:
            code = getattr(error, "code", None)
            if code == 404:
                unavailable.touch()
            entries.append({"listing_id": listing_id, "outcome": "not found" if code == 404 else "request unavailable"})
            if isinstance(error, HTTPError) and code in (403, 429):
                print(f"Epic collection stopped at {index} on HTTP {code}.", flush=True)
                break
            continue
        description = verify(read_json(path), offer_id)
        entries.append({"listing_id": listing_id, "outcome": "verified description" if description else "offer or description unverified",
                        "slug": slug, "description": description, "source": source})
        if index % 15 == 0:
            print(f"Checked {index}/{len(sample)} Epic offers.", flush=True)
    manifest = {"date": OBSERVATION, "planned": len(sample), "entries": entries}
    output = cache / SNAPSHOT_FILE
    output.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Epic frontier checked {len(entries)}, verified {sum(bool(row.get('description')) for row in entries)}.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=ROOT / "data" / "games.sqlite")
    parser.add_argument("--cache", type=Path, default=ROOT / "data" / "cache")
    parser.add_argument("--direct-limit", type=int, default=45)
    parser.add_argument("--guessed-limit", type=int, default=45)
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    collect(args.database, args.cache, args.direct_limit, args.guessed_limit)


if __name__ == "__main__":
    main()
