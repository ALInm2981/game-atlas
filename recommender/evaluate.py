"""Run the frozen offline comparison and produce a blind judgment pool."""

import argparse
from collections import Counter
from contextlib import closing
import csv
import gzip
from itertools import combinations
import json
import math
from pathlib import Path
import random
import statistics
from time import perf_counter

from .engine import DATABASE, MODELS, OUTPUT, ROOT, RANK_BITS, Ranker, connect, normalize, sha256
from .freeze import DEFAULT_QUERIES, digest, review_band
from .index import load_index
from .ward import Ward


STOP = set("""
a an and are as at be been but by can each find for from game games get go has have how i in into is
it its make may more most new no not of on one only or other out over play player players playing
take than that the their them then there these they this through to too up use was way we what
when where which while who will with world would you your
""".split())
CUTS = (0.0, 0.35, 0.60, 0.85)
K = 10


def description_vectors(db, games, needed):
    by_id = {game.id: i for i, game in enumerate(games)}
    df = Counter()
    texts = {}
    count = 0
    with closing(connect(db)) as connection:
        for game_id, title, description in connection.execute(
            "SELECT game_id,title,description FROM recommendation_catalog WHERE description IS NOT NULL"
        ):
            game = by_id[game_id]
            title_words = set(normalize(title).split())
            words = {word for word in normalize(description).split()
                     if len(word) > 2 and word.isalpha() and word not in STOP and word not in title_words}
            if not words:
                continue
            count += 1
            df.update(words)
            if game in needed:
                texts[game] = words
    idf = {word: min(6, 1 + math.log((count + 1) / (freq + 1)))
           for word, freq in df.items() if 3 <= freq <= count * 0.10}
    vectors = {}
    for game, words in texts.items():
        scores = {word: idf[word] for word in sorted(words & idf.keys())}
        norm = math.sqrt(sum(value ** 2 for value in scores.values()))
        if norm:
            vectors[game] = {word: value / norm for word, value in scores.items()}
    return vectors


def agreement(vectors, anchor, candidates):
    left = vectors.get(anchor)
    if left is None:
        return None
    scores = [sum(value * vectors[i].get(word, 0) for word, value in left.items())
              for i in candidates if i in vectors]
    return statistics.mean(scores) if scores else None


def list_diversity(catalog, candidates):
    rows = [{value >> RANK_BITS for value in catalog.row(candidate)} for candidate in candidates]
    diversity = [1 - len(left & right) / len(left | right)
                 for left, right in combinations(rows, 2) if left or right]
    return statistics.mean(diversity) if diversity else None


def p95(values):
    return sorted(values)[math.ceil(0.95 * len(values)) - 1]


def summarize(catalog, anchors, runs, vectors, model):
    games = catalog.games
    lengths, similarities, diversity, timings, visits, scores = [], [], [], [], [], []
    distinct = set()
    coverage = Counter()
    primary_stores = Counter()
    review_bands = Counter()
    for anchor in anchors:
        query = anchor["index"]
        run = runs[query][model]
        result = run["items"]
        sim = agreement(vectors, query, result)
        if sim is not None:
            similarities.append(sim)
        variety = list_diversity(catalog, result)
        if variety is not None:
            diversity.append(variety)
        lengths.append(len(result))
        distinct.update(result)
        for i in result:
            primary_stores[games[i].store] += 1
            if games[i].store == "steam":
                review_bands[review_band(games[i].reviews)] += 1
        if "best" in run:
            for cutoff in CUTS:
                coverage[str(cutoff)] += run["best"] is None or run["best"] < cutoff
            timings.append(run["milliseconds"])
            visits.append(run["postings"])
            if run["best"] is not None:
                scores.append(run["best"])
    return {
        "queries": len(anchors), "any_result": sum(length > 0 for length in lengths),
        "ten_results": lengths.count(K), "distinct_results": len(distinct),
        "description_agreement": statistics.mean(similarities) if similarities else None,
        "queries_with_description_agreement": len(similarities),
        "intra_list_feature_dissimilarity": statistics.mean(diversity) if diversity else None,
        "primary_store_counts": dict(primary_stores), "steam_review_counts": dict(review_bands),
        **({"no_results_by_minimum": dict(coverage), "median_best_score": statistics.median(scores) if scores else None,
            "median_ms": statistics.median(timings), "p95_ms": p95(timings),
            "median_postings": statistics.median(visits)} if timings else {}),
    }


def measured(ranker, query, model, **kwargs):
    start = perf_counter()
    matches, visits = ranker.top(query, model, limit=K, **kwargs)
    return {"items": [i for i, _ in matches], "best": matches[0][1] if matches else None,
            "milliseconds": (perf_counter() - start) * 1000, "postings": visits}


def candidate_pool(directory, anchors, runs, ward_runs, cross_runs, games):
    count = 0
    with (directory / "blind-judgments.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        fields = ("pair_id", "anchor_title", "anchor_url", "candidate_title", "candidate_url", "grade", "notes")
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        rankings = {}
        for anchor in anchors:
            query = anchor["index"]
            rankings[anchor["id"]] = {
                "fold": anchor["fold"], "family": anchor["family"], "rankings": {}, "pool": {},
            }
            sets = {"full": runs, "shared_ward": ward_runs, "other_primary_store": cross_runs}
            pooled = set()

            def pair_id(i):
                return digest(f"pool/{games[query].id}/{games[i].id}")[:20]

            for scope, source in sets.items():
                if query not in source:
                    continue
                scoped = {model: [i for i in row["items"]] for model, row in source[query].items()
                          if model != "random"}
                eligible_pairs = {i for items in scoped.values() for i in items}
                if scope == "full":
                    eligible_pairs.update(source[query]["random"]["items"][:2])
                for model, items in scoped.items():
                    rankings[anchor["id"]]["rankings"][f"{scope}/{model}"] = list(map(pair_id, items))
                pooled.update(eligible_pairs)
                rankings[anchor["id"]]["pool"][scope] = sorted(map(pair_id, eligible_pairs))
            for candidate in sorted(pooled, key=lambda i: digest(f"order/{games[query].id}/{games[i].id}")):
                writer.writerow({
                    "pair_id": pair_id(candidate),
                    "anchor_title": games[query].title, "anchor_url": games[query].url,
                    "candidate_title": games[candidate].title, "candidate_url": games[candidate].url,
                })
                count += 1
    (directory / "private-rankings.json").write_text(json.dumps(rankings, indent=2), encoding="utf-8")
    return count


def evaluate(args):
    start = perf_counter()
    protocol = json.loads(args.queries.read_text(encoding="utf-8"))
    catalog, postings, manifest = load_index(args.index)
    if protocol["catalog_sha256"] != manifest["catalog_sha256"] or sha256(args.db) != manifest["catalog_sha256"]:
        raise ValueError("The database, frozen queries and index must refer to the same snapshot")
    if protocol["catalog_size"] != len(catalog.games):
        raise ValueError("Frozen cohort size differs from the sparse index")
    ranker = Ranker(catalog, postings=postings)
    cold_seconds = perf_counter() - start
    games = catalog.games
    ids = {game.id: i for i, game in enumerate(games)}
    anchors = [dict(anchor, index=ids[anchor["id"]]) for anchor in protocol["anchors"]]
    steam = {int(game.listing.split(":")[1]): i for i, game in enumerate(games) if game.store == "steam"}
    ward = Ward(args.archive, steam)
    intersection = set(ward.leaves)
    by_other_store = {
        store: {i for i, game in enumerate(games) if game.store != store}
        for store in {game.store for game in games}
    }
    runs = {}
    ward_runs = {}
    cross_runs = {}
    print(f"Ranking {len(anchors)} anchors over {len(games):,} eligible games", flush=True)
    examples = {}
    for number, anchor in enumerate(anchors, start=1):
        query = anchor["index"]
        exclude = {ids[key] for key in anchor["exclude"]}
        runs[query] = {}
        for model in MODELS:
            runs[query][model] = measured(ranker, query, model, exclude=exclude)
        randomizer = random.Random(digest(f"random/{anchor['id']}"))
        random_results = []
        while len(random_results) < K:
            sampled = randomizer.randrange(len(games))
            if sampled != query and sampled not in exclude and sampled not in random_results:
                random_results.append(sampled)
        runs[query]["random"] = {"items": random_results}
        if query in intersection:
            ward_runs[query] = {"ward": {"items": ward.top(query, exclude=exclude)}}
            for model in MODELS:
                ward_runs[query][model] = measured(ranker, query, model, allowed=intersection, exclude=exclude)
        if anchor["kind"] in {"curated", "all_epic", "gog_sample"}:
            cross_runs[query] = {
                model: measured(ranker, query, model, allowed=by_other_store[anchor["store"]], exclude=exclude)
                for model in MODELS
            }
            examples[anchor["id"]] = {
                "title": anchor["title"],
                "full": {model: [games[i].title for i in runs[query][model]["items"]] for model in MODELS},
                "ward": [games[i].title for i in ward_runs.get(query, {}).get("ward", {}).get("items", ())],
                "other_primary_store": {model: [
                    [games[i].title, games[i].store] for i in cross_runs[query][model]["items"]
                ] for model in MODELS},
            }
        if number % 20 == 0:
            print(f"Ranked {number}/{len(anchors)}", flush=True)
    needed = {anchor["index"] for anchor in anchors}
    for source in (runs, ward_runs, cross_runs):
        needed.update(i for rows in source.values() for row in rows.values() for i in row["items"])
    vectors = description_vectors(args.db, games, needed)
    folds = ("development", "held_out", "cross_store")
    full = {fold: {model: summarize(catalog, [a for a in anchors if a["fold"] == fold], runs, vectors, model)
                   for model in (*MODELS, "random")} for fold in folds}
    ward_summary = {fold: {
        model: summarize(catalog, [a for a in anchors if a["fold"] == fold and a["index"] in intersection],
                         ward_runs, vectors, model)
        for model in ("ward", *MODELS)
    } for fold in folds[:2]}
    cross_summary = {store: {
        model: summarize(catalog, [a for a in anchors if a["store"] == store and a["index"] in cross_runs],
                         cross_runs, vectors, model)
        for model in MODELS
    } for store in ("steam", "gog", "epic")}
    sizes = {name: {"raw": size, "gzip": len(gzip.compress((args.index / name).read_bytes(), compresslevel=6))}
             for name, size in manifest["bytes"].items()}
    args.out.mkdir(parents=True, exist_ok=True)
    pairs = candidate_pool(args.out, anchors, runs, ward_runs, cross_runs, games)
    metrics = {
        "catalog_sha256": manifest["catalog_sha256"], "query_count": len(anchors),
        "catalog_games": len(games), "rank_audit": manifest["rank_audit"],
        "archive_leaves": ward.size, "archive_intersection": len(intersection),
        "archive_sha256": {name: sha256(args.archive / name) for name in ("info_dataset.json", "linkage_matrix.npy")},
        "full_catalog": full, "shared_ward_cohort": ward_summary, "other_primary_store": cross_summary,
        "index_files_bytes": sizes, "cold_index_load_validation_and_all_norms_seconds": cold_seconds,
        "seconds": perf_counter() - start, "ranked_judgment_pairs": pairs,
        "examples": examples,
    }
    (args.out / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote metrics and blind pool to {args.out}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DATABASE)
    parser.add_argument("--index", type=Path, default=OUTPUT / "index")
    parser.add_argument("--queries", type=Path, default=DEFAULT_QUERIES)
    parser.add_argument("--archive", type=Path, default=ROOT / "OldFiles/GameFinder")
    parser.add_argument("--out", type=Path, default=OUTPUT / "evaluation")
    evaluate(parser.parse_args())
