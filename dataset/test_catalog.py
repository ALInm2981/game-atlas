import json
from collections import Counter
import gzip
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from build import Identity, apply_wikidata, corroborate_creator_dates, title_review, write_dataset
from catalog_sources import Listing, add_steam_live


def record(store, store_id, title, slug=""):
    return Listing(store, store_id, title, "https://example.com", "fixture", "game",
                   slug=slug, metadata_source="fixture")


class CatalogTest(unittest.TestCase):
    def test_same_titles_and_editions_stay_separate(self):
        one = record("steam", "1", "Example")
        two = record("epic", "2", "Example")
        three = record("gog", "3", "Example Deluxe Edition")
        listings = {item.key: item for item in (one, two, three)}
        identity = Identity(listings)
        title_review(listings, identity)
        self.assertEqual(len(identity.candidates), 1)
        self.assertEqual(len(identity.members), 3)

    def test_conflicting_wikidata_mappings_stay_separate(self):
        one = record("steam", "1", "Example")
        another = record("steam", "2", "Example")
        other_store = record("gog", "3", "Example", "example")
        identity = Identity({item.key: item for item in (one, another, other_store)})
        rows = [
            {key: {"value": value} for key, value in
             {"game": "http://www.wikidata.org/entity/Q1", "steam": steam, "gog": "game/example"}.items()}
            for steam in ("1", "2")
        ]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "wikidata.json"
            path.write_text(json.dumps({"results": {"bindings": rows}}), encoding="utf-8")
            apply_wikidata(path, "fixture", {"1": one, "2": another}, {"example": other_store}, {}, identity)
        self.assertEqual(len(identity.members), 3)
        self.assertEqual(len(identity.candidates), 2)

    def test_explicit_wikidata_links_still_respect_edition_markers(self):
        steam = record("steam", "1", "Example Game")
        epic = record("epic", "2", "Example Game Ultimate Edition", "example-ultimate")
        gog = record("gog", "3", "Example Game", "example")
        identity = Identity({item.key: item for item in (steam, epic, gog)})
        row = {key: {"value": value} for key, value in
               {"game": "http://www.wikidata.org/entity/Q1", "steam": "1", "gog": "game/example",
                "epic": "example-ultimate"}.items()}
        with TemporaryDirectory() as folder:
            path = Path(folder) / "wikidata.json"
            path.write_text(json.dumps({"results": {"bindings": [row]}}), encoding="utf-8")
            apply_wikidata(path, "fixture", {"1": steam}, {"example": gog}, {"example-ultimate": epic}, identity)
        self.assertEqual(identity.game_id(steam.key), identity.game_id(gog.key))
        self.assertNotEqual(identity.game_id(steam.key), identity.game_id(epic.key))
        self.assertEqual(len(identity.candidates), 2)

    def test_output_integrity_and_features_on_linked_game(self):
        steam = record("steam", "1", "Example")
        epic = record("epic", "2", "Example")
        gog = record("gog", "3", "Example")
        second_epic = record("epic", "4", "Example")
        steam.add_features("genre", ["Role-Playing", "role playing"], "fixture")
        epic.add_features("genre", ["ROLE PLAYING"], "fixture")
        listings = {item.key: item for item in (steam, epic, gog, second_epic)}
        identity = Identity(listings)
        identity.connect(steam.key, epic.key, "fixture", "test link")
        identity.connect(epic.key, gog.key, "fixture", "test link")
        identity.connect(gog.key, second_epic.key, "fixture", "ambiguous link")
        with TemporaryDirectory() as folder:
            path = Path(folder) / "games.sqlite"
            metrics = write_dataset(path, listings, identity, [("fixture", "https://example.com", None, "x", 0)], {})
            db = sqlite3.connect(path)
            try:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
                self.assertEqual(db.execute("SELECT game_id FROM game_aliases WHERE alias_game_id = ?",
                                            ("game:epic:2",)).fetchone(), ("game:steam:1",))
            finally:
                db.close()
        self.assertEqual(metrics["games"], 2)
        self.assertEqual(metrics["features"], 1)
        self.assertEqual(metrics["match_candidates"], 1)

    def test_epic_title_inference_is_opt_in_and_keeps_identity(self):
        steam = record("steam", "1", "Example Game")
        epic = record("epic", "2", "Example Game")
        steam.add_features("genre", ["Adventure"], "fixture")
        listings = {item.key: item for item in (steam, epic)}
        identity = Identity(listings)
        title_review(listings, identity)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "games.sqlite"
            result = write_dataset(path, listings, identity, [("fixture", "https://example.com", None, "x", 0)], {})
            db = sqlite3.connect(path)
            try:
                self.assertEqual(db.execute("SELECT game_id, feature_status FROM games ORDER BY game_id").fetchall(),
                                 [("game:epic:2", "identity_only"), ("game:steam:1", "labeled")])
                self.assertEqual(db.execute("SELECT listing_id, term FROM inferred_recommendation_features").fetchall(),
                                 [("epic:2", "adventure")])
            finally:
                db.close()
        self.assertEqual(result["epic_unverified_feature_fallbacks"], 1)

    def test_creator_and_date_evidence_excludes_other_edition_and_publisher(self):
        steam = record("steam", "1", "Example Game")
        epic = record("epic", "2", "Example Game")
        gog = record("gog", "3", "Example Game")
        edition = record("gog", "4", "Example Game Deluxe Edition")
        for row in (steam, epic, gog, edition):
            row.release_date = "2026-01-01"
            row.developers, row.publishers = ("Studio Name",), ("Publisher Name",)
        gog.publishers = ("Another Publisher",)
        listings = {item.key: item for item in (steam, epic, gog, edition)}
        identity = Identity(listings)
        corroborate_creator_dates(listings, identity)
        self.assertEqual(identity.game_id(steam.key), identity.game_id(epic.key))
        self.assertEqual(len(identity.members), 3)

    def test_steam_overlay_retains_genre_and_prefers_current_tags(self):
        steam = record("steam", "1", "Example Game")
        prior = record("steam", "2", "Mirror Game")
        steam.add_features("genre", ["Adventure"], "fixture")
        steam.add_features("tag", ["Old Tag"], "fixture")
        listings = {"1": steam, "2": prior}
        with TemporaryDirectory() as folder:
            cache = Path(folder)
            current = cache / "steam"
            current.mkdir()
            (cache / "steam-tag-ids.json").write_text('[{"tagid":10,"name":"Current Tag"}]', encoding="utf-8")
            (cache / "steam-category-ids.json").write_text('{"response":{"categories":[]}}', encoding="utf-8")
            (current / "manifest.json").write_text('{"pages":1}', encoding="utf-8")
            payload = {"ids": [{"appid": 1}, {"appid": 3}],
                       "country": "US", "url": "https://api.steampowered.com/IStoreQueryService/Query/v1/",
                       "retrieved_utc": "2026-12-18T01:00:00+00:00",
                       "store_items": [
                           {"appid": 1, "type": 0, "success": 1, "visible": True, "name": "Example Game", "tagids": [10],
                            "reviews": {"summary_filtered": {"review_count": 0}}, "is_coming_soon": True},
                           {"appid": 4, "type": 0, "success": 1, "visible": True, "name": "Redirected"},
                       ]}
            with gzip.open(current / "000000.json.gz", "wt", encoding="utf-8") as output:
                json.dump(payload, output)
            stats = Counter()
            add_steam_live(listings, current, cache, True, [], stats)
        self.assertEqual(steam.status, "coming_soon_us")
        self.assertEqual(steam.review_count, 0)
        self.assertEqual({term for _, term, _ in steam.features}, {"Adventure", "Current Tag"})
        self.assertEqual(prior.status, "mirror_only")
        self.assertEqual(stats["steam_live_excluded_or_redirected"], 1)


if __name__ == "__main__":
    unittest.main()
