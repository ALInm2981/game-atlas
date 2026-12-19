"""Freeze the predeclared query set against a local catalogue snapshot."""

import argparse
from collections import defaultdict
from contextlib import closing
import hashlib
import json
from pathlib import Path

from .engine import DATABASE, connect, normalize, sha256


SEED = "phase4-2026-12-18-v1"
DEFAULT_QUERIES = Path(__file__).with_name("queries.json")
CURATED = {
    "development": ("570", "294100", "105600", "1086940"),
    "held_out": ("413150", "620", "1145350", "367520", "646570", "730", "548430", "400", "1145360"),
}
FAMILIES = {
    "portal": ("400", "620", "2012840", "104600"),
    "hades": ("1145360", "1145350"),
}
EDITION_EXCLUSIONS = {"400": ("2012840",), "620": ("104600",)}


def digest(value):
    return hashlib.sha256(f"{SEED}/{value}".encode()).hexdigest()


def review_band(reviews):
    if reviews is None:
        return "unknown"
    if reviews == 0:
        return "0"
    if reviews < 10:
        return "1–9"
    if reviews < 100:
        return "10–99"
    if reviews < 1000:
        return "100–999"
    if reviews < 10000:
        return "1,000–9,999"
    return "10,000+"


def freeze(database):
    with closing(connect(database)) as db:
        rows = db.execute("""
            SELECT game_id,title,primary_store,steam_reviews,release_stage,release_date,tags,genres
            FROM recommendation_catalog ORDER BY game_id
        """).fetchall()
    by_id = {row[0]: row for row in rows}
    family_members = {
        family: [f"game:steam:{appid}" for appid in appids if f"game:steam:{appid}" in by_id]
        for family, appids in FAMILIES.items()
    }
    families = {game_id: family for family, members in family_members.items() for game_id in members}
    title_families = defaultdict(list)
    for game_id, title, *_ in rows:
        title_families[normalize(title)].append(game_id)
    anchors = []
    seen_names = set()

    def add(row, fold, kind):
        game_id, title, store, reviews, stage, release, tags, genres = row
        name = normalize(title)
        family = families.get(game_id, game_id)
        exclusions = set(title_families[name])
        if store == "steam":
            exclusions.update(
                f"game:steam:{appid}" for appid in EDITION_EXCLUSIONS.get(game_id.rsplit(":", 1)[-1], ())
                if f"game:steam:{appid}" in by_id
            )
        anchors.append({
            "id": game_id, "title": title, "fold": fold, "kind": kind, "family": family,
            "store": store, "review_band": review_band(reviews), "stage": stage,
            "release_date": release, "tags": tags, "genres": genres,
            "exclude": sorted(exclusions - {game_id}),
        })
        seen_names.add(name)

    for fold, appids in CURATED.items():
        for appid in appids:
            add(by_id[f"game:steam:{appid}"], fold, "curated")
    for row in rows:
        if row[2] == "epic":
            add(row, "cross_store", "all_epic")
    for row in sorted((row for row in rows if row[2] == "gog"), key=lambda row: digest(row[0]))[:6]:
        add(row, "cross_store", "gog_sample")
    buckets = defaultdict(lambda: defaultdict(list))
    for row in rows:
        game_id, title, store, reviews, stage, release, tags, genres = row
        if store != "steam" or game_id in families:
            continue
        coverage = "none" if tags + genres == 0 else "sparse" if tags < 10 else "rich"
        age = "recent" if (release or "") >= "2025-01-01" else "earlier"
        buckets[review_band(reviews)][(stage, age, coverage)].append(row)
    for band, strata in sorted(buckets.items()):
        for rows_by_stratum in strata.values():
            rows_by_stratum.sort(key=lambda row: digest(row[0]), reverse=True)
        ordered = sorted(strata, key=lambda key: digest(f"{band}/{key}"))
        count = 0
        for key in ordered * 10:
            while strata[key]:
                row = strata[key].pop()
                if normalize(row[1]) not in seen_names:
                    add(row, "development" if count % 2 == 0 else "held_out", "steam_stratified")
                    count += 1
                    break
            if count == 10:
                break
    return {
        "seed": SEED, "catalog_sha256": sha256(database), "catalog_size": len(rows),
        "protocol": "docs/recommender-engine.md",
        "anchors": anchors,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DATABASE)
    parser.add_argument("--out", type=Path, default=DEFAULT_QUERIES)
    options = parser.parse_args()
    options.out.write_text(json.dumps(freeze(options.db), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
