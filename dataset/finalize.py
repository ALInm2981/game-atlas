"""Build the Steam-first analysis layer and curated non-Steam evidence."""

import argparse
import json
from pathlib import Path
import re
import sqlite3

from catalog_sources import normalize, read_json
from nonsteam import search_title, SNAPSHOT_FILE


ROOT = Path(__file__).resolve().parents[1]
EDITION_SUFFIX = re.compile(
    r" (?:complete|definitive|ultimate|deluxe|legendary|gold|platinum|"
    r"anniversary|galaxy|game of the year|special|collectors) edition$"
)
EVIDENCE = (
    ("gog:1472128402", "related_steam_edition", "1016800",
     "https://store.steampowered.com/app/1016800/Chernobylite_Complete_Edition/", "Steam Complete Edition of the same work"),
    ("gog:1701063787", "related_steam_edition", "205100",
     "https://bethesda.net/game/dishonored-de", "Publisher lists its Definitive Edition compilation on Steam"),
    ("gog:2147483137", "related_steam_edition", "1135260",
     "https://wiredproductions.com/game-news/the-falconer-revolution-remaster/", "Publisher confirms Steam owners receive the remaster"),
    ("gog:1314750105", "related_steam_edition", "846870",
     "https://www.playtonicgames.com/game/yooka-laylee-impossible-lair/", "Publisher lists Steam; the Steam listing is Definitive Edition"),
    ("gog:1151372239", "related_steam_edition", "1016800",
     "https://www.gog.com/en/game/chernobylite_charity_pack", "Separate charity-branded Chernobylite listing"),
    ("gog:1691391100", "non_standalone_or_video", None,
     "https://www.gog.com/en/game/double_fine_adventure", "Store describes an MP4 documentary series"),
    ("gog:1491728574", "non_standalone_or_video", "377160",
     "https://www.gog.com/en/game/fallout_london", "Store documents dependency on Fallout 4 GOTY"),
    ("gog:1897848199", "non_standalone_or_video", "377160",
     "https://www.gog.com/en/game/fallout_london_oneclick_edition", "One-click installer still requires Fallout 4 GOTY"),
    ("epic:cc3fa77907664348ad81612aafcf5cce", "same_steam_release", "1135260",
     "https://wiredproductions.com/game-news/the-falconer-revolution-remaster-takes-flight/", "Same Revolution Remaster confirmed on both stores"),
    ("epic:b9c120e2910a4130a6e79faf2986434b", "same_steam_release", "2531310",
     "https://www.playstation.com/en-us/games/the-last-of-us-part-ii-remastered/the-last-of-us-part-ii-remastered-pc/", "Publisher links the same PC remaster on both stores"),
    ("epic:02d44be4c21c4ce094c6151133c91482", "historical_steam_release", "252950",
     "https://www.epicgames.com/help/c-37599050/c-42869540/a18772413", "Epic confirms Steam delisting and current Epic access"),
    ("epic:a7364ebfa54147f1b90f78a81c8093f7", "documented_alternative", None,
     "https://www.alanwake.com/story/alan-wake-2-faq/", "Publisher specifies Epic as the PC store"),
    ("epic:31feea84568f46e9a2fe6289250f2343", "related_steam_edition", "108710",
     "https://www.alanwake.com/story/faq/", "Remedy identifies this as a remaster of the original PC game"),
    ("epic:09176f4ff7564bbbb499bbe20bd6348f", "documented_alternative", None,
     "https://store.epicgames.com/p/fortnite", "Epic distributes the current PC release; no linked Steam counterpart in the catalog"),
    ("epic:acc319019e974ec9a4af28530141d888", "documented_alternative", None,
     "https://store.epicgames.com/p/genshin-impact", "Epic documents current availability and no Steam counterpart is known"),
    ("epic:0728f2df169d4abca07e83a452b1ef6c", "documented_alternative", None,
     "https://store.epicgames.com/p/honkai-star-rail", "Epic documents current availability and no Steam counterpart is known"),
    ("gog:1412601690", "documented_alternative", None,
     "https://www.gog.com/en/game/diablo", "GOG documents current availability of the original Diablo plus Hellfire"),
)
REVIEWED_GENRES = {
    "epic:a7364ebfa54147f1b90f78a81c8093f7": ("alan-wake-2", ("Action-Adventure", "Horror", "Shooter")),
    "epic:09176f4ff7564bbbb499bbe20bd6348f": ("fortnite", ("Action", "Shooter")),
    "epic:acc319019e974ec9a4af28530141d888": ("genshin-impact", ("Adventure", "Open World", "RPG")),
    "epic:0728f2df169d4abca07e83a452b1ef6c": ("honkai-star-rail", ("Adventure", "RPG")),
    "epic:02d44be4c21c4ce094c6151133c91482": ("rocket-league", ("Racing",)),
}
OVERLAY_SCHEMA = """
CREATE TABLE IF NOT EXISTS analysis_evidence (
    listing_id TEXT PRIMARY KEY REFERENCES listings, relation TEXT NOT NULL,
    steam_appid TEXT, url TEXT NOT NULL, rationale TEXT NOT NULL
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS analysis_epic_metadata (
    listing_id TEXT PRIMARY KEY REFERENCES listings, description TEXT NOT NULL,
    product_url TEXT NOT NULL, source_url TEXT NOT NULL, sha256 TEXT NOT NULL, observed_on TEXT NOT NULL
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS analysis_reviewed_features (
    listing_id TEXT REFERENCES listings, kind TEXT, term TEXT, label TEXT NOT NULL, url TEXT NOT NULL,
    PRIMARY KEY(listing_id, kind, term)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS analysis_title_candidates (
    left_id TEXT REFERENCES listings, right_id TEXT REFERENCES listings,
    PRIMARY KEY(left_id, right_id)
) WITHOUT ROWID;
"""


def title_candidates(rows):
    by_title = {}
    by_family = {}
    for listing_id, store, game_id, title in rows:
        cleaned = search_title(title)
        if len(cleaned) >= 5:
            by_title.setdefault(cleaned, []).append((listing_id, store, game_id, normalize(title)))
        family = EDITION_SUFFIX.sub("", cleaned)
        if len(family) >= 8 and " " in family:
            by_family.setdefault(family, []).append((listing_id, store, game_id, family != cleaned))
    for group in by_title.values():
        if not (2 <= len(group) <= 8):
            continue
        for index, (first, store, game, original) in enumerate(group):
            for other, other_store, other_game, other_original in group[index + 1:]:
                if store != other_store and game != other_game and original != other_original:
                    yield tuple(sorted((first, other)))
    for group in by_family.values():
        if not (2 <= len(group) <= 8):
            continue
        steam = [(item, game, edition) for item, store, game, edition in group if store == "steam"]
        for first, store, game, edition in group:
            if store == "steam":
                continue
            for other, other_game, other_edition in steam:
                if game != other_game and (edition or other_edition):
                    yield tuple(sorted((first, other)))


def finalize(database, cache, metrics_file):
    db = sqlite3.connect(database.resolve().as_uri() + "?mode=rw", uri=True)
    try:
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(OVERLAY_SCHEMA)
        sql = (Path(__file__).with_name("analysis_views.sql")).read_text(encoding="utf-8")
        frontier = cache / SNAPSHOT_FILE
        snapshot = read_json(frontier) if frontier.exists() else {"date": "", "planned": 0, "entries": []}
        with db:
            db.execute("BEGIN IMMEDIATE")
            for table in ("analysis_evidence", "analysis_epic_metadata", "analysis_reviewed_features",
                          "analysis_title_candidates"):
                db.execute("DELETE FROM " + table)
            existing = set(row[0] for row in db.execute("SELECT listing_id FROM listings"))
            evidence = [row for row in EVIDENCE if row[0] in existing
                        and (row[1] != "same_steam_release" or "steam:" + row[2] in existing)]
            db.executemany("INSERT INTO analysis_evidence VALUES(?,?,?,?,?)", evidence)
            for listing_id, (slug, labels) in REVIEWED_GENRES.items():
                if listing_id in existing:
                    db.executemany("INSERT INTO analysis_reviewed_features VALUES(?,?,?,?,?)",
                                   ((listing_id, "genre", normalize(label), label, "https://store.epicgames.com/p/" + slug)
                                    for label in labels))
            verified = [row for row in snapshot["entries"]
                        if row.get("description") and row["listing_id"] in existing]
            db.executemany("INSERT INTO analysis_epic_metadata VALUES(?,?,?,?,?,?)",
                           ((row["listing_id"], row["description"],
                             "https://store.epicgames.com/p/" + row["slug"], row["source"][1],
                             row["source"][3], snapshot["date"]) for row in verified))
            rows = db.execute("SELECT listing_id, store, game_id, title FROM listings").fetchall()
            db.executemany("INSERT OR IGNORE INTO analysis_title_candidates VALUES(?,?)", title_candidates(rows))
            for statement in sql.split(";"):
                if statement.strip():
                    db.execute(statement)
            if db.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("Invalid canonical foreign key")
            if db.execute("""
                SELECT 1 FROM analysis_membership m JOIN listings l USING(listing_id)
                GROUP BY m.game_id,l.store HAVING count(*)>1 LIMIT 1
            """).fetchone():
                raise ValueError("Canonical game has more than one listing from one store")
        counts = dict(db.execute("SELECT steam_scope, count(*) FROM analysis_games GROUP BY steam_scope"))
        ready = dict(db.execute("SELECT primary_store, count(*) FROM recommendation_catalog GROUP BY primary_store"))
        coverage = [
            dict(zip(("store", "steam_scope", "listings", "with_tags", "with_genres", "with_labels", "with_description"), row))
            for row in db.execute("""
                SELECT l.store,g.steam_scope,count(*),sum(g.tags>0),sum(g.genres>0),sum(g.tags>0 OR g.genres>0),
                       sum(g.description IS NOT NULL)
                FROM analysis_games g JOIN analysis_store_links l USING (game_id)
                WHERE l.store IN ('epic','gog') GROUP BY l.store,g.steam_scope ORDER BY l.store,g.steam_scope
            """)
        ]
        result = {"canonical_games": counts, "released_feature_ready": ready, "nonsteam_scope_by_store": coverage,
                  "epic_frontier_attempted": len(snapshot["entries"]), "epic_frontier_verified": len(verified),
                  "reviewed_identity_evidence": len(evidence)}
        metrics_file.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result, indent=2), flush=True)
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=ROOT / "data" / "games.sqlite")
    parser.add_argument("--cache", type=Path, default=ROOT / "data" / "cache")
    args = parser.parse_args()
    finalize(args.database, args.cache, args.database.with_suffix(".analysis-metrics.json"))


if __name__ == "__main__":
    main()
