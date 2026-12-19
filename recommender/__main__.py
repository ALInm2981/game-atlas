"""Build the sparse index or query for games with shared content features."""

import argparse
import json
from pathlib import Path
import sys
from time import perf_counter

from .engine import CACHE, DATABASE, DEFAULT_MODEL, MODELS, OUTPUT, Ranker, load_catalog, sha256
from .index import export_index, load_index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="Export a versioned sparse index from SQLite")
    build.add_argument("--db", type=Path, default=DATABASE)
    build.add_argument("--cache", type=Path, default=CACHE)
    build.add_argument("--out", type=Path, default=OUTPUT / "index")
    build.add_argument("--no-tag-ranks", action="store_true")
    query = commands.add_parser("query", help="Rank similar games")
    query.add_argument("game", help="Exact title, game ID, store listing ID or Steam AppID")
    query.add_argument("--index", type=Path, default=OUTPUT / "index")
    query.add_argument("--model", choices=MODELS, default=DEFAULT_MODEL)
    query.add_argument("--min-score", type=float, default=0.35, help="Minimum content similarity from 0 to 1")
    query.add_argument("--limit", type=int, default=10)
    query.add_argument("--reasons", type=int, default=5)
    query.add_argument("--store", choices=("steam", "gog", "epic"), help="Filter by primary store")
    query.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        if args.command == "build":
            start = perf_counter()
            catalog = load_catalog(args.db, None if args.no_tag_ranks else args.cache)
            print(f"Loaded {len(catalog.games):,} games in {perf_counter() - start:.1f}s", file=sys.stderr, flush=True)
            ranker = Ranker(catalog, models=())
            manifest = export_index(args.out, ranker, sha256(args.db))
            print(json.dumps({**manifest, "seconds": round(perf_counter() - start, 2)}, indent=2))
            return
        if args.reasons < 0:
            parser.error("--reasons must be nonnegative")
        catalog, postings, _ = load_index(args.index)
        anchor = catalog.resolve(args.game)
        ranker = Ranker(catalog, models=(args.model,), postings=postings)
        rows, visits = ranker.top(anchor, args.model, minimum=args.min_score, limit=args.limit, store=args.store)
        game = catalog.games[anchor]
        results = []
        for candidate, score in rows:
            match = catalog.games[candidate]
            results.append({
                "id": match.id, "title": match.title, "primary_store": match.store, "url": match.url,
                "similarity": score, "shared_features": ranker.reasons(anchor, candidate, args.model, args.reasons),
            })
        status = ("ok" if results else "insufficient_features" if not catalog.row(anchor) else "no_matches")
        if args.json:
            print(json.dumps({
                "anchor": {"id": game.id, "title": game.title}, "model": args.model, "status": status,
                "minimum_similarity": args.min_score, "limit": args.limit,
                "postings_visited": visits, "results": results,
            }, indent=2, ensure_ascii=False))
        else:
            print(f"{game.title} ({game.id})   {args.model} content similarity ≥ {args.min_score:g}")
            if not results:
                print("This game has insufficient tag or genre data." if status == "insufficient_features"
                      else "No matches at this threshold.")
            for row in results:
                reasons = ", ".join(f"{reason['label']} [{reason['kind']}]" for reason in row["shared_features"])
                print(f"{row['similarity']:.4f}  {row['title']} ({row['id']})   {reasons}")
    except (OSError, ValueError) as error:
        parser.exit(2, f"recommender: {error}\n")


if __name__ == "__main__":
    main()
