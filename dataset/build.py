"""Build a local three-store recommendation catalog from published snapshots."""

import argparse
from collections import Counter, defaultdict
from datetime import date
from itertools import combinations
import json
import os
from pathlib import Path
import re
import sqlite3
from tempfile import mkstemp

from catalog_sources import (
    acquire, add_epic_content, add_epic_historical, add_steam_live, add_steam_pics, enrichment, load_epic, load_gog, load_steam,
    normalize, read_json, read_json_array_gzip, wikidata_rows,
)


ROOT = Path(__file__).resolve().parents[1]
STORE_ORDER = {"steam": 0, "gog": 1, "epic": 2}
EDITION_MARKERS = re.compile(
    r"\b(?:remaster(?:ed)?|remake|deluxe|ultimate|definitive|anniversary|"
    r"collector(?:s)? edition|game of the year|goty|director s cut|"
    r"complete edition|special edition|gold edition|enhanced edition|legacy edition)\b"
)
SCHEMA = """
CREATE TABLE sources (
    name TEXT PRIMARY KEY, url TEXT NOT NULL, revision TEXT, sha256 TEXT NOT NULL,
    bytes INTEGER NOT NULL
) WITHOUT ROWID;
CREATE TABLE games (
    game_id TEXT PRIMARY KEY, title TEXT NOT NULL, release_date TEXT,
    feature_status TEXT NOT NULL CHECK(feature_status IN ('labeled', 'description', 'identity_only'))
) WITHOUT ROWID;
CREATE TABLE listings (
    listing_id TEXT PRIMARY KEY, game_id TEXT NOT NULL REFERENCES games,
    store TEXT NOT NULL CHECK(store IN ('steam', 'epic', 'gog')),
    store_id TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL, slug TEXT,
    namespace TEXT, status TEXT NOT NULL, release_date TEXT, observed_at TEXT,
    platforms TEXT NOT NULL, developers TEXT NOT NULL, publishers TEXT NOT NULL,
    description TEXT, description_source TEXT REFERENCES sources,
    review_count INTEGER, review_source TEXT REFERENCES sources,
    source TEXT NOT NULL REFERENCES sources, metadata_source TEXT REFERENCES sources,
    UNIQUE (store, store_id)
) WITHOUT ROWID;
CREATE INDEX listings_game ON listings(game_id, store);
CREATE TABLE features (
    game_id TEXT NOT NULL REFERENCES games, kind TEXT NOT NULL, term TEXT NOT NULL,
    listing_id TEXT NOT NULL REFERENCES listings, source TEXT NOT NULL REFERENCES sources,
    label TEXT NOT NULL,
    PRIMARY KEY(game_id, kind, term, listing_id, source)
) WITHOUT ROWID;
CREATE TABLE identity_matches (
    left_id TEXT NOT NULL REFERENCES listings, right_id TEXT NOT NULL REFERENCES listings,
    source TEXT NOT NULL REFERENCES sources, evidence TEXT NOT NULL,
    PRIMARY KEY(left_id, right_id, source)
) WITHOUT ROWID;
CREATE TABLE match_candidates (
    left_id TEXT NOT NULL REFERENCES listings, right_id TEXT NOT NULL REFERENCES listings,
    reason TEXT NOT NULL, PRIMARY KEY(left_id, right_id, reason)
) WITHOUT ROWID;
CREATE TABLE listing_aliases (
    alias_listing_id TEXT PRIMARY KEY, listing_id TEXT NOT NULL REFERENCES listings
) WITHOUT ROWID;
CREATE VIEW recommendation_features AS
    SELECT game_id, kind, term FROM features WHERE kind IN ('genre', 'tag', 'category')
    GROUP BY game_id, kind, term;
CREATE VIEW game_aliases AS
    SELECT 'game:' || listing_id AS alias_game_id, game_id FROM listings
    UNION ALL
    SELECT 'game:' || alias_listing_id, game_id FROM listing_aliases JOIN listings USING (listing_id);

CREATE VIEW inferred_feature_sources AS
    WITH exact_title_matches AS (
        SELECT epic.listing_id, other.game_id AS related_game_id
        FROM match_candidates AS m
        JOIN listings AS epic ON epic.listing_id = m.left_id AND epic.store = 'epic'
        JOIN listings AS other ON other.listing_id = m.right_id
        JOIN games AS g ON g.game_id = epic.game_id
        WHERE m.reason LIKE 'normalized titles agree%'
          AND g.feature_status = 'identity_only'
          AND length(epic.title) >= 8 AND instr(epic.title, ' ') > 0
    ), unambiguous AS (
        SELECT listing_id, min(related_game_id) AS related_game_id FROM exact_title_matches
        GROUP BY listing_id HAVING count(DISTINCT related_game_id) = 1
    )
    SELECT u.listing_id, u.related_game_id,
           'unverified exact-title candidate' AS confidence
    FROM unambiguous AS u
    JOIN games AS g ON g.game_id = u.related_game_id AND g.feature_status = 'labeled'
    WHERE NOT EXISTS (SELECT 1 FROM listings AS l WHERE l.game_id = u.related_game_id AND l.store = 'epic');

CREATE VIEW inferred_recommendation_features AS
    SELECT c.listing_id, c.related_game_id, c.confidence, f.kind, f.term
    FROM inferred_feature_sources AS c
    JOIN recommendation_features AS f ON f.game_id = c.related_game_id;
PRAGMA user_version = 2;
"""


class Identity:
    def __init__(self, listings):
        self.members = {key: {item.store: key} for key, item in listings.items()}
        self.anchors = {item: item for item in listings}
        self.matches = set()
        self.candidates = set()

    def connect(self, first, second, source, evidence):
        left, right = sorted((first, second))
        one, other = self.anchors[left], self.anchors[right]
        if one != other:
            a, b = self.members[one], self.members[other]
            if a.keys() & b.keys():
                self.candidates.add((left, right, f"conflicting same-store evidence ({source})"))
                return
            preferred, replaced = sorted((one, other), key=lambda key: (STORE_ORDER[key.split(":")[0]], key))
            for member in self.members[replaced].values():
                self.anchors[member] = preferred
            self.members[preferred].update(self.members.pop(replaced))
        self.matches.add((left, right, source, evidence))

    def game_id(self, key):
        return f"game:{self.anchors[key]}"


def apply_gauntlets(path, steam, gog, identity, stats):
    matches = {}
    conflicts = set()
    gog_ids = dict(gog)
    for item in gog.values():
        gog_ids.update((value, item) for value in item.aliases)
    for row in read_json_array_gzip(path):
        steam_id = str(row.get("steam_appid"))
        item = steam.get(steam_id)
        if item is None:
            continue
        if normalize(row["name"]) != normalize(item.title):
            stats["gauntlets_steam_name_conflicts"] += 1
            continue
        before = any(kind == "tag" for kind, _, _ in item.features)
        enrichment(item, row)
        if not before and any(kind == "tag" for kind, _, _ in item.features):
            stats["gauntlets_steam_tag_gaps_filled"] += 1
        other = gog_ids.get(str(row.get("gog_id")))
        if other is None:
            continue
        if normalize(item.title) != normalize(other.title):
            stats["gauntlets_cross_store_name_conflicts"] += 1
            continue
        if item.key in matches and matches[item.key] != other.key:
            conflicts.add(item.key)
        matches[item.key] = other.key
    for first, second in sorted(matches.items()):
        if first not in conflicts:
            identity.connect(first, second, "game_gauntlets", "published Steam and GOG IDs and exact normalized title")


def apply_wikidata(path, provider, steam, gog_by_slug, epic_by_slug, identity):
    groups = defaultdict(lambda: defaultdict(set))
    labels = defaultdict(set)
    epic_by_key = {listing.key: listing for listing in epic_by_slug.values()}
    other_by_key = {**epic_by_key, **{listing.key: listing for listing in gog_by_slug.values()}}
    for row in wikidata_rows(path):
        qid = row["game"].rsplit("/", 1)[-1]
        if row.get("steam") in steam:
            groups[qid]["steam"].add(steam[row["steam"]].key)
        slug = row.get("gog", "").removeprefix("game/")
        if slug in gog_by_slug:
            groups[qid]["gog"].add(gog_by_slug[slug].key)
        slug = row.get("epic", "")
        if slug in epic_by_slug:
            groups[qid]["epic"].add(epic_by_slug[slug].key)
            if row.get("genreLabel"):
                labels[qid].add(row["genreLabel"])
    references = Counter(item for group in groups.values() for items in group.values() for item in items)
    for qid, by_store in sorted(groups.items()):
        resolved = {store: next(iter(items)) for store, items in by_store.items()
                    if len(items) == 1 and references[next(iter(items))] == 1}
        unique = sorted(resolved.values())
        if len(by_store) != len(resolved):
            for first, second in one_pair_per_store(by_store):
                identity.candidates.add((*sorted((first, second)), f"ambiguous Wikidata mapping ({qid})"))
            continue
        if "epic" in resolved and labels[qid]:
            item = epic_by_key[resolved["epic"]]
            item.add_features("genre", labels[qid], provider)
        for first, other in combinations(unique, 2):
            first_listing = steam[first.split(":", 1)[1]] if first.startswith("steam:") else other_by_key[first]
            other_listing = steam[other.split(":", 1)[1]] if other.startswith("steam:") else other_by_key[other]
            if edition_markers(first_listing.title) != edition_markers(other_listing.title):
                identity.candidates.add((first, other, f"edition markers differ ({qid})"))
                continue
            identity.connect(first, other, provider, f"explicit store identifiers on Wikidata {qid}")


def edition_markers(title):
    aliases = {"goty": "game of the year", "remastered": "remaster"}
    return {aliases.get(value, value) for value in EDITION_MARKERS.findall(normalize(title))}


def one_pair_per_store(by_store):
    stores = sorted(by_store)
    for index, store in enumerate(stores):
        for other in stores[index + 1:]:
            for left in by_store[store]:
                for right in by_store[other]:
                    yield left, right


def unique_slugs(rows):
    slugs = defaultdict(list)
    for item in rows:
        for slug in {item.slug, item.canonical_slug} - {""}:
            slugs[slug].append(item)
    return {slug: items[0] for slug, items in slugs.items() if len(items) == 1}


def title_review(listings, identity):
    groups = defaultdict(lambda: defaultdict(set))
    for item in listings.values():
        if item.store == "steam" and not item.metadata_source:
            continue
        title = normalize(item.title)
        if len(title) >= 4:
            groups[title][item.store].add(item.key)
    for by_store in groups.values():
        if len(by_store) < 2 or max(map(len, by_store.values())) > 8:
            continue
        for left, right in one_pair_per_store(by_store):
            if identity.anchors[left] != identity.anchors[right]:
                identity.candidates.add((*sorted((left, right)), "normalized titles agree; independent identity unverified"))


def corroborate_creator_dates(listings, identity):
    by_title = defaultdict(lambda: defaultdict(list))
    for item in listings.values():
        title = normalize(item.title)
        if len(title) >= 5:
            by_title[title][item.store].append(item.key)
    for by_store in by_title.values():
        if len(by_store) < 2 or any(len(rows) > 1 for rows in by_store.values()):
            continue
        for first, second in one_pair_per_store(by_store):
            if identity.anchors[first] == identity.anchors[second]:
                continue
            a, b = listings[first], listings[second]
            if not a.release_date or not b.release_date or not a.developers or not b.developers:
                continue
            developers_a = {normalize(name) for name in a.developers}
            developers_b = {normalize(name) for name in b.developers}
            shared = sorted((developers_a & developers_b) - {"indie", "independent", "none", "unknown", "n a"})
            shared = [name for name in shared if len(name) >= 4]
            if not shared:
                continue
            gap = abs((date.fromisoformat(a.release_date) - date.fromisoformat(b.release_date)).days)
            if gap > 31:
                continue
            publishers_a = {normalize(name) for name in a.publishers if name}
            publishers_b = {normalize(name) for name in b.publishers if name}
            if publishers_a and publishers_b and not (publishers_a & publishers_b):
                continue
            first_source = a.metadata_source or a.source
            second_source = b.metadata_source or b.source
            identity.connect(first, second, first_source,
                             f"same title, developer {shared[0]}, release dates {gap} days apart; "
                             f"sources {first_source} and {second_source}")


def listing_tuple(item, identity):
    return (
        item.key, identity.game_id(item.key), item.store, item.store_id, item.title,
        item.url, item.slug or None, item.namespace or None, item.status, item.release_date, item.observed_at or None,
        json.dumps(item.platforms), json.dumps(item.developers), json.dumps(item.publishers),
        item.description or None, item.description_source or None, item.review_count,
        item.review_source or None, item.source, item.metadata_source or None,
    )


def game_rows(listings, identity):
    for anchor, members in sorted(identity.members.items()):
        items = [listings[key] for key in members.values()]
        item = listings[anchor]
        when = item.release_date or next((row.release_date for row in items if row.release_date), None)
        has_labels = any(kind in ("genre", "tag") for row in items for kind, _, _ in row.features)
        status = "labeled" if has_labels else "description" if any(row.description for row in items) else "identity_only"
        yield identity.game_id(anchor), item.title, when, status


def feature_rows(listings, identity):
    for item in listings.values():
        labels = {}
        for kind, label, source in sorted(item.features):
            term = normalize(label)
            if term:
                labels.setdefault((kind, term, source), label)
        for (kind, term, source), label in labels.items():
            yield identity.game_id(item.key), kind, term, item.key, source, label


def write_dataset(target, listings, identity, sources, stats):
    handle, temporary_path = mkstemp(prefix=target.name + ".", suffix=".building", dir=target.parent)
    os.close(handle)
    temporary = Path(temporary_path)
    db = sqlite3.connect(temporary)
    try:
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(SCHEMA)
        with db:
            db.executemany("INSERT INTO sources VALUES (?, ?, ?, ?, ?)", sorted(set(sources)))
            db.executemany("INSERT INTO games VALUES (?, ?, ?, ?)", game_rows(listings, identity))
            db.executemany("INSERT INTO listings VALUES (" + ",".join("?" for _ in range(20)) + ")",
                           (listing_tuple(row, identity) for row in listings.values()))
            db.executemany("INSERT INTO listing_aliases VALUES (?, ?)",
                           ((f"{row.store}:{alias}", row.key) for row in listings.values() for alias in row.aliases))
            db.executemany("INSERT INTO features VALUES (?, ?, ?, ?, ?, ?)", feature_rows(listings, identity))
            db.executemany("INSERT INTO identity_matches VALUES (?, ?, ?, ?)", sorted(identity.matches))
            candidates = (pair for pair in sorted(identity.candidates)
                          if identity.anchors[pair[0]] != identity.anchors[pair[1]])
            db.executemany("INSERT INTO match_candidates VALUES (?, ?, ?)", candidates)
        integrity = db.execute("PRAGMA integrity_check").fetchone()
        foreign_key = db.execute("PRAGMA foreign_key_check").fetchone()
        if integrity != ("ok",) or foreign_key:
            raise ValueError(f"SQLite validation failed. Integrity: {integrity!r}. Foreign key: {foreign_key!r}")
        result = metrics(db, stats)
    except BaseException:
        db.close()
        temporary.unlink(missing_ok=True)
        raise
    else:
        db.close()
    temporary.replace(target)
    return result


def metrics(db, stats):
    by_store = {}
    for store, count, descriptions, direct, tagged in db.execute("""
        SELECT l.store, count(*), sum(l.description IS NOT NULL),
               sum(l.store <> 'epic' OR l.slug IS NOT NULL),
               sum(EXISTS(SELECT 1 FROM features AS f
                          WHERE f.game_id = l.game_id AND f.listing_id = l.listing_id
                          AND f.kind IN ('genre', 'tag')))
        FROM listings AS l GROUP BY l.store
    """):
        coverage = dict(db.execute("""
            SELECT g.feature_status, count(*) FROM games AS g
            JOIN listings AS l USING (game_id) WHERE l.store = ?
            GROUP BY g.feature_status
        """, (store,)))
        by_store[store] = {"listings": count, "own_description": descriptions,
                           "direct_links": direct, "own_genres_or_tags": tagged, "game_features": coverage}
    return {
        "stores": by_store,
        "games": db.execute("SELECT count(*) FROM games").fetchone()[0],
        "multistore_games": db.execute("SELECT count(*) FROM (SELECT game_id FROM listings GROUP BY game_id HAVING count(*) > 1)").fetchone()[0],
        "game_store_combinations": dict(db.execute("""
            SELECT stores, count(*) FROM (SELECT game_id, group_concat(store, '+') AS stores
                FROM (SELECT game_id, store FROM listings ORDER BY game_id, store) GROUP BY game_id)
            GROUP BY stores ORDER BY stores
        """)),
        "features": db.execute("SELECT count(*) FROM recommendation_features").fetchone()[0],
        "identity_matches": dict(db.execute("SELECT source, count(*) FROM identity_matches GROUP BY source")),
        "match_candidates": db.execute("SELECT count(*) FROM match_candidates").fetchone()[0],
        "epic_unverified_feature_fallbacks": db.execute("SELECT count(*) FROM inferred_feature_sources").fetchone()[0],
        "input_counts": dict(sorted(stats.items())),
    }


def steam_coverage(listings):
    result = defaultdict(Counter)
    for item in listings.values():
        kinds = {kind for kind, _, _ in item.features}
        both = {"genre", "tag"} <= kinds
        cohorts = ["all", item.release_date[:4] if item.release_date else "no_date", item.status]
        if item.release_date and "2026-12-14" <= item.release_date <= "2026-12-18":
            cohorts.append("2026-12-14_to_18")
        for cohort in cohorts:
            result[cohort].update({
                "rows": 1, "tag": "tag" in kinds, "genre": "genre" in kinds, "both": both,
                "tag_only": "tag" in kinds and "genre" not in kinds,
                "genre_only": "genre" in kinds and "tag" not in kinds,
                "neither": not ("tag" in kinds or "genre" in kinds), "description": bool(item.description),
                "live_observed": bool(item.observed_at),
            })
    return dict(sorted(result.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT / "data" / "cache")
    parser.add_argument("--output", type=Path, default=ROOT / "data" / "games.sqlite")
    parser.add_argument("--offline", action="store_true", help="Use existing downloads only")
    parser.add_argument("--steam-live", type=Path, help="Use this completed refresh_steam.py snapshot")
    parser.add_argument("--epic-extra", type=int, default=60, help="Maximum additional Epic product-content reads")
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    sources = []

    def local(name):
        path, info = acquire(args.cache, name, args.offline)
        sources.append(info)
        return path

    stats = Counter()
    steam = load_steam(local("steam_catalog"), local("fronkon"), stats)
    gog = load_gog(local("gogdb"), stats)
    epic = load_epic(local("ephellon"), stats)
    add_epic_historical(local("epic_zenodo_2022"), epic, stats)
    add_epic_content(epic, args.cache, args.offline, sources, stats, args.epic_extra)
    steam_live = args.steam_live
    if steam_live is None:
        recent = sorted(args.cache.glob("steam-live-us-*/manifest.json"))
        steam_live = recent[-1].parent if recent else None
    if steam_live is not None:
        day = steam_live.name.removeprefix("steam-live-us-")
        recent = tuple(path.parent for country in ("us", "au")
                       if (path := args.cache / f"steam-recent-{country}-{day}" / "manifest.json").is_file())
        add_steam_live(steam, steam_live, args.cache, args.offline, sources, stats, recent)
    print(f"Loaded {len(steam):,} Steam, {len(gog):,} GOG and {len(epic):,} Epic listings", flush=True)
    listings = {item.key: item for group in (steam, gog, epic) for item in group.values()}
    identity = Identity(listings)
    apply_gauntlets(local("game_gauntlets"), steam, gog, identity, stats)
    if steam_live is None:
        add_steam_pics(steam, args.cache, args.offline, sources, stats)
    gog_by_slug = unique_slugs(gog.values())
    epic_by_slug = unique_slugs(epic.values())
    for provider in ("wikidata_gog", "wikidata_epic"):
        apply_wikidata(local(provider), provider, steam, gog_by_slug, epic_by_slug, identity)
    corroborate_creator_dates(listings, identity)
    title_review(listings, identity)
    result = write_dataset(args.output, listings, identity, sources, stats)
    result["steam_coverage"] = steam_coverage(steam)
    if steam_live is not None:
        result["steam_live_snapshot"] = read_json(steam_live / "manifest.json")
    report_path = args.output.with_suffix(".metrics.json")
    report_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2), flush=True)


if __name__ == "__main__":
    main()
