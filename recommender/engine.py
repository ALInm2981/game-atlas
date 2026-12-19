"""Sparse content similarity for the finalized recommendation catalogue."""

from array import array
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
import gzip
import hashlib
import heapq
import json
import math
from pathlib import Path
import re
import sqlite3
import sys
import unicodedata


ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "data/games.sqlite"
CACHE = ROOT / "data/cache"
OUTPUT = ROOT / "data/recommender"
MODELS = ("binary", "idf", "rank", "jaccard")
DEFAULT_MODEL = "jaccard"
IDF_CAP = 4.0
RANK_BOOST = (1.0, *(1 + 0.15 * (20 - rank) / 19 for rank in range(1, 21)))
RANK_BITS = 5
RANK_MASK = (1 << RANK_BITS) - 1


def normalize(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(re.findall(r"[^\W_]+", text))


def connect(path):
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(slots=True)
class Game:
    id: str
    title: str
    store: str
    listing: str
    reviews: int | None
    stage: str
    date: str | None
    tags: int
    genres: int
    url: str


def tied_ranks(record):
    """Validate the two upstream representations and retain competition ranks."""
    ids = record.get("tagids")
    entries = record.get("tags")
    if not ids or not isinstance(entries, list) or len(ids) > 20:
        return None
    if [entry.get("tagid") for entry in entries] != ids or len(set(ids)) != len(ids):
        return None
    weights = [entry.get("weight") for entry in entries]
    if any(not isinstance(weight, int) or weight <= 0 for weight in weights):
        return None
    if any(left < right for left, right in zip(weights, weights[1:])):
        return None
    ranks = {}
    previous = None
    for position, (tag, weight) in enumerate(zip(ids, weights), start=1):
        if previous != weight:
            rank = position
        ranks[tag] = rank
        previous = weight
    return ranks


def source_pages(cache, expected):
    """Select only page files whose hashes match a source in the SQLite snapshot."""
    for prefix, feed, country in (
        ("steam-live-us-", "steam_live", "US"),
        ("steam-recent-us-", "steam_recent", "US"),
        ("steam-recent-au-", "steam_recent", "AU"),
    ):
        for directory in sorted(cache.glob(f"{prefix}*"), reverse=True):
            for path in sorted(directory.glob("*.json.gz")):
                key = f"{feed}:{country}:{path.name.split('.')[0]}"
                if key in expected and sha256(path) == expected[key]:
                    with gzip.open(path, "rt", encoding="utf-8") as stream:
                        yield key, json.load(stream)
                    del expected[key]


def rank_projection(db, cache, eligible, vocabulary, audit):
    """Project explicit ranks from the exact source page used for each Steam tag."""
    if cache is None:
        return {}
    tags_file = cache / "steam-tag-ids.json"
    expected_tags = db.execute("SELECT sha256 FROM sources WHERE name='steam_tag_vocabulary'").fetchone()
    if expected_tags is None or not tags_file.exists() or sha256(tags_file) != expected_tags[0]:
        audit["vocabulary_unavailable_or_mismatch"] = 1
        return {}
    tag_ids = {}
    for row in json.loads(tags_file.read_text(encoding="utf-8")):
        key = ("tag", normalize(row["name"]))
        tag_ids[row["tagid"]] = vocabulary.setdefault(key, len(vocabulary))
    expected = dict(db.execute("""
        SELECT name, sha256 FROM sources WHERE name LIKE 'steam_live:%' OR name LIKE 'steam_recent:%'
    """))
    projected = {}
    for source, page in source_pages(cache, expected):
        audit["matched_pages"] += 1
        for requested, row in zip(page["ids"], page["store_items"]):
            appid = row.get("appid")
            game = eligible.get(appid)
            if game is None or appid != requested.get("appid") or row.get("success") != 1:
                continue
            if row.get("type") != 0 or not row.get("visible"):
                continue
            ranks = tied_ranks(row)
            if ranks is None:
                audit["invalid_or_missing_explicit_rows"] += 1
                continue
            encoded = {}
            for tag, rank in ranks.items():
                if tag in tag_ids:
                    term = tag_ids[tag]
                    encoded[term] = min(rank, encoded.get(term, rank))
                else:
                    audit["unknown_tag_occurrences"] += 1
            if encoded:
                projected[(game, source)] = array("I", sorted(
                    (term << RANK_BITS) | rank for term, rank in encoded.items()
                ))
    audit["missing_pages"] = len(expected)
    return projected


def load_catalog(path, cache=None):
    with closing(connect(path)) as db:
        games = [Game(*row) for row in db.execute("""
            SELECT c.game_id,c.title,c.primary_store,c.primary_listing_id,c.steam_reviews,
                   c.release_stage,c.release_date,c.tags,c.genres,l.url
            FROM recommendation_catalog c JOIN analysis_store_links l ON l.listing_id=c.primary_listing_id
            ORDER BY c.game_id
        """)]
        ids = {game.id: i for i, game in enumerate(games)}
        steam = {int(game.listing.split(":")[1]): i for i, game in enumerate(games) if game.store == "steam"}
        vocabulary = {}
        audit = Counter()
        projected = rank_projection(db, cache, steam, vocabulary, audit)
        features = db.execute("""
            SELECT p.game_id,p.kind,p.term,p.label,p.source
            FROM analysis_feature_provenance p JOIN recommendation_catalog c USING(game_id)
            WHERE p.kind IN ('tag','genre')
            ORDER BY p.game_id,p.kind,p.term,p.label,p.source
        """)
        offsets = array("I", [0])
        forward = array("I")
        labels = {i: term for (_, term), i in vocabulary.items()}
        pending = next(features, None)
        for i, game in enumerate(games):
            genres = {}
            tags = {}
            sources = set()
            while pending and pending[0] == game.id:
                _, kind, term, label, source = pending
                key = (kind, term)
                feature = vocabulary.setdefault(key, len(vocabulary))
                if feature not in labels or labels[feature] == term:
                    labels[feature] = label
                if kind == "genre":
                    genres[term] = feature
                else:
                    tags[term] = feature
                    sources.add(source)
                pending = next(features, None)
            ranks = {}
            if game.store == "steam" and tags:
                if len(sources) == 1:
                    projection = projected.pop((i, next(iter(sources))), ())
                    if projection:
                        ranks = {value >> RANK_BITS: value & RANK_MASK for value in projection}
                        if ranks.keys() != set(tags.values()):
                            ranks.clear()
                            audit["term_set_mismatches"] += 1
                audit["ranked_steam_games" if ranks else "neutral_steam_games_with_tags"] += 1
            encoded = [term << RANK_BITS for term in genres.values()]
            encoded.extend((feature << RANK_BITS) | ranks.get(feature, 0)
                           for term, feature in tags.items() if term not in genres)
            forward.extend(sorted(encoded))
            offsets.append(len(forward))
        aliases = {}
        for game_id, listing, title in db.execute("""
            SELECT s.game_id,s.listing_id,s.title FROM analysis_store_links s
            JOIN recommendation_catalog c USING(game_id)
        """):
            aliases[listing] = (ids[game_id], title)
        for alias, listing in db.execute("SELECT alias_listing_id, listing_id FROM listing_aliases"):
            if listing in aliases:
                aliases.setdefault(alias, aliases[listing])
        terms = [(kind, term, labels[i]) for (kind, term), i in vocabulary.items()]
        return Catalog(games, terms, offsets, forward, aliases, dict(audit))


@dataclass(slots=True)
class Catalog:
    games: list
    terms: list
    offsets: array
    forward: array
    aliases: dict
    audit: dict

    def row(self, index):
        return self.forward[self.offsets[index]:self.offsets[index + 1]]

    def resolve(self, query):
        query = query.strip()
        ids = [game.id for game in self.games]
        if query in ids:
            return ids.index(query)
        listing = f"steam:{query}" if query.isascii() and query.isdecimal() else query.removeprefix("game:")
        if listing in self.aliases:
            return self.aliases[listing][0]
        title = normalize(query)
        matches = sorted({i for i, name in self.aliases.values() if normalize(name) == title})
        if len(matches) == 1:
            return matches[0]
        if matches:
            values = ", ".join(f"{self.games[i].title} ({ids[i]})" for i in matches[:8])
            raise ValueError(f"Ambiguous title. Use a game ID: {values}")
        raise ValueError(f"No eligible game named {query!r}")


class Ranker:
    def __init__(self, catalog, models=MODELS, postings=None):
        self.catalog = catalog
        size = len(catalog.games)
        if postings is None:
            postings = [array("I") for _ in catalog.terms]
            for i in range(size):
                for value in catalog.row(i):
                    postings[value >> RANK_BITS].append((i << RANK_BITS) | (value & RANK_MASK))
        self.postings = postings
        self.models = models
        self.idf = [min(IDF_CAP, 1 + math.log((size + 1) / (len(column) + 1))) for column in postings]
        self.idf_squared = [value * value for value in self.idf]
        self.norms = {model: array("d") for model in models}
        for model, norms in self.norms.items():
            for i in range(size):
                features = catalog.row(i)
                if model == "binary":
                    mass = len(features)
                elif model == "jaccard":
                    mass = sum(self.idf[value >> RANK_BITS] for value in features)
                elif model == "rank":
                    mass = sum(self.idf_squared[value >> RANK_BITS] * RANK_BOOST[value & RANK_MASK] ** 2
                               for value in features)
                else:
                    mass = sum(self.idf_squared[value >> RANK_BITS] for value in features)
                norms.append(mass if model == "jaccard" else math.sqrt(mass))

    def top(self, query, model=DEFAULT_MODEL, *, minimum=0.0, limit=10, allowed=None, exclude=(), store=None):
        if not 0 <= minimum <= 1 or limit < 1:
            raise ValueError("minimum must be within [0, 1] and limit must be positive")
        dots = defaultdict(float)
        visits = 0
        for value in self.catalog.row(query):
            term = value >> RANK_BITS
            column = self.postings[term]
            visits += len(column)
            if model == "rank":
                weight = self.idf_squared[term] * RANK_BOOST[value & RANK_MASK]
                for candidate in column:
                    dots[candidate >> RANK_BITS] += weight * RANK_BOOST[candidate & RANK_MASK]
            else:
                weight = 1.0 if model == "binary" else (
                    self.idf[term] if model == "jaccard" else self.idf_squared[term]
                )
                for candidate in column:
                    dots[candidate >> RANK_BITS] += weight
        norms = self.norms[model]
        excluded = {query, *exclude}
        query_norm = norms[query]
        games = self.catalog.games

        def scored():
            for i, overlap in dots.items():
                if i in excluded or (allowed is not None and i not in allowed):
                    continue
                if store is not None and games[i].store != store:
                    continue
                denominator = (query_norm + norms[i] - overlap if model == "jaccard"
                               else query_norm * norms[i])
                # Preserve exact ties between equivalent feature profiles despite minor FP drift.
                score = round(min(1.0, overlap / denominator), 12)
                if score >= minimum:
                    yield score, -i

        return [(-i, score) for score, i in heapq.nlargest(limit, scored())], visits

    def reasons(self, query, candidate, model=DEFAULT_MODEL, limit=5):
        left = {value >> RANK_BITS: value & RANK_MASK for value in self.catalog.row(query)}
        right = {value >> RANK_BITS: value & RANK_MASK for value in self.catalog.row(candidate)}
        contributions = []
        for term in left.keys() & right.keys():
            kind, key, label = self.catalog.terms[term]
            weight = {"binary": 1.0, "idf": self.idf_squared[term], "rank": self.idf_squared[term],
                      "jaccard": self.idf[term]}[model]
            if model == "rank":
                weight *= RANK_BOOST[left[term]] * RANK_BOOST[right[term]]
            contributions.append((weight, kind, key, label))
        norms = self.norms[model]
        denominator = (norms[query] + norms[candidate] - sum(row[0] for row in contributions)
                       if model == "jaccard" else norms[query] * norms[candidate])
        contributions.sort(key=lambda row: (-row[0], row[1], row[2]))
        return [{"kind": kind, "label": label, "contribution": weight / denominator}
                for weight, kind, _, label in contributions[:limit]]
