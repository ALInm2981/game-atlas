"""Focused checks for ranking, provenance validation and artifact parity."""

from array import array
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .engine import Catalog, Game, MODELS, Ranker, tied_ranks
from .index import export_index, load_index
from .score import score
from .ward import Ward, owners


def example():
    games = [
        Game(f"game:steam:{i}", title, store, f"steam:{i}", None, "released", None, 0, 0, "")
        for i, (title, store) in enumerate((
            ("Example", "steam"), ("Close", "steam"), ("Close", "gog"),
            ("Ranked", "steam"), ("Disjoint", "steam"), ("Blank", "epic"),
        ))
    ]
    terms = [("tag", "common", "Common"), ("genre", "other", "Other"), ("tag", "third", "Third")]
    # Packed features ((term << 5) | rank) in canonical order.
    forward = array("I", [1, 32, 20, 32, 20, 32, 1, 64, 64])
    offsets = array("I", [0, 2, 4, 6, 8, 9, 9])
    aliases = {game.listing: (i, game.title) for i, game in enumerate(games)}
    aliases["alternate"] = (0, "An Alternate Title")
    return Catalog(games, terms, offsets, forward, aliases, {})


class RecommenderTests(unittest.TestCase):
    def test_binary_selection_and_threshold(self):
        ranker = Ranker(example())
        rows, visits = ranker.top(0, "binary", limit=20)
        self.assertEqual([i for i, _ in rows], [1, 2, 3])
        self.assertEqual([score for _, score in rows], [1.0, 1.0, 0.5])
        self.assertEqual(visits, 7)
        restricted, _ = ranker.top(0, "binary", minimum=1, limit=20)
        self.assertEqual(restricted, rows[:2])
        self.assertEqual(ranker.top(0, "binary", store="gog")[0], [rows[1]])
        self.assertEqual(ranker.top(0, "binary", allowed={1, 2}, exclude=(1,))[0], [rows[1]])
        self.assertEqual(ranker.top(5, "binary"), ([], 0))
        with self.assertRaisesRegex(ValueError, "minimum"):
            ranker.top(0, "binary", minimum=math.nan)

    def test_default_is_weighted_jaccard(self):
        ranker = Ranker(example())
        self.assertEqual(ranker.top(0), ranker.top(0, "jaccard"))
        self.assertEqual(ranker.reasons(0, 3), ranker.reasons(0, 3, "jaccard"))

    def test_weighted_formulas_and_explanations(self):
        ranker = Ranker(example())
        common, other, third = ranker.idf
        expected = {
            "binary": 0.5,
            "idf": common ** 2 / math.sqrt((common ** 2 + other ** 2) * (common ** 2 + third ** 2)),
            "rank": (common * 1.15) ** 2 / math.sqrt(
                ((common * 1.15) ** 2 + other ** 2) * ((common * 1.15) ** 2 + third ** 2)
            ),
            "jaccard": common / (common + other + third),
        }
        for model, expected_score in expected.items():
            rows, _ = ranker.top(0, model)
            self.assertAlmostEqual(dict(rows)[3], expected_score)
            for candidate, similarity in rows:
                reasons = ranker.reasons(0, candidate, model)
                self.assertAlmostEqual(sum(item["contribution"] for item in reasons), similarity)

    def test_rank_validation_and_ties(self):
        row = {"tagids": [90, 12, 31], "tags": [
            {"tagid": 90, "weight": 8}, {"tagid": 12, "weight": 8}, {"tagid": 31, "weight": 2},
        ]}
        self.assertEqual(tied_ranks(row), {90: 1, 12: 1, 31: 3})
        row["tags"][2]["weight"] = 9
        self.assertIsNone(tied_ranks(row))
        row["tags"][2] = {"tagid": 30, "weight": 2}
        self.assertIsNone(tied_ranks(row))

    def test_resolution_and_export_roundtrip(self):
        original = example()
        self.assertEqual(original.resolve("0"), 0)
        self.assertEqual(original.resolve("GAME".lower() + ":steam:0"), 0)
        self.assertEqual(original.resolve("an alternate title"), 0)
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            original.resolve("close")
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            ranker = Ranker(original)
            export_index(directory, ranker, "abc")
            restored, stored_postings, manifest = load_index(directory)
            reloaded = Ranker(restored, postings=stored_postings)
            self.assertEqual(manifest["catalog_sha256"], "abc")
            self.assertEqual(restored.resolve("an alternate title"), 0)
            for model in MODELS:
                self.assertEqual(ranker.top(0, model), reloaded.top(0, model))

    def test_archived_limit_precedes_intersection(self):
        ward = Ward.__new__(Ward)
        ward.size = 102
        ward.matches = [None] * 102
        ward.matches[100] = 100
        ward.matches[101] = 101
        ward.leaves = {101: 101}
        ward.owner_keys = [0] * 102
        ward.owner_keys[100] = 10_000
        ward.children = [(0, 1)] + [(102 + leaf - 2, leaf) for leaf in range(2, 101)] + [(201, 101)]
        ward.parent = [None] * 203
        ward.parent[101] = 202
        self.assertEqual(ward.top(101), [])
        ward.matches[99] = 99
        self.assertEqual(ward.top(101), [99])
        self.assertEqual(owners("100,000..200,000"), 200_000)

    def test_scoring_incomplete_pool(self):
        rankings = {"q": {"fold": "held_out", "family": "q",
                          "pool": {"full": ["a", "b", "c"]},
                          "rankings": {"full/binary": ["a", "b"], "full/rank": ["c", "a"]}}}
        report = score(rankings, {"a": 3, "b": None, "c": 2})["held_out"]
        self.assertAlmostEqual(report["full/binary"]["precision"], 0.1)
        self.assertAlmostEqual(report["full/rank"]["precision"], 0.2)
        self.assertAlmostEqual(report["full/binary"]["covered"], 0.1)
        self.assertGreater(report["full/rank"]["ndcg"], report["full/binary"]["ndcg"])


if __name__ == "__main__":
    unittest.main()
