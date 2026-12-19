"""Produce the Exploratory report from the finalized catalog."""

import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import sqlite3
from statistics import median


ROOT = Path(__file__).resolve().parents[1]


def dictionaries(db, query):
    return [dict(row) for row in db.execute(query)]


def quantile(values, fraction):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[math.ceil(len(ordered) * fraction) - 1]


def catalog_metrics(db):
    release = dictionaries(db, """
        SELECT primary_store AS store, release_stage AS stage, count(*) AS games,
               sum(tags>0) AS tags, sum(genres>0) AS genres,
               sum(tags>0 AND genres>0) AS both, sum(tags=0 AND genres=0) AS neither,
               sum(description IS NULL) AS no_description, sum(release_date IS NULL) AS no_date
        FROM analysis_games GROUP BY primary_store,release_stage ORDER BY primary_store,release_stage
    """)
    ready = dictionaries(db, """
        SELECT primary_store AS store, count(*) AS games, sum(tags>0) AS tagged, sum(genres>0) AS with_genre,
               sum(description IS NOT NULL) AS with_description, sum(release_stage='early_access') AS early_access,
               sum(tags=0 AND genres=0) AS text_only
        FROM ready GROUP BY primary_store ORDER BY primary_store
    """)
    steam = [r[0] for r in db.execute("SELECT steam_reviews FROM ready WHERE primary_store='steam' AND steam_reviews IS NOT NULL")]
    known = len(steam)
    steam.sort(reverse=True)
    popular = sum(steam[:math.ceil(known / 100)])
    review_stats = {"known": known, "zero": steam.count(0), "median": quantile(steam, 0.5),
                    "p90": quantile(steam, 0.9), "p99": quantile(steam, 0.99),
                    "top_1_percent_review_share": popular / sum(steam) if sum(steam) else None}
    return {"release": release, "ready": ready, "steam_reviews": review_stats}


def term_metrics(db, denominators):
    counts = defaultdict(Counter)
    for store, kind, term, n in db.execute("""
        SELECT r.primary_store, t.kind, t.term, count(*)
        FROM analysis_terms t JOIN ready r USING (game_id)
        WHERE t.kind IN ('genre', 'tag')
        GROUP BY r.primary_store, t.kind, t.term
    """):
        counts[store][(kind, term)] = n
    result = {"stores": {}, "prevalence_contrasts": []}
    for store in sorted(denominators):
        denom = denominators[store]
        terms = counts[store]
        common = {
            kind: [{"term": term, "games": n, "share": n / denom}
                   for (feature_kind, term), n in terms.most_common()
                   if feature_kind == kind][:8]
            for kind in ("genre", "tag")
        }
        result["stores"][store] = {
            "distinct_terms": len(terms),
            "terms_seen_in_at_most_four_games": sum(n <= 4 for n in terms.values()),
            "common": common,
        }
    for feature, gog_hits in counts["gog"].items():
        steam_hits = counts["steam"][feature]
        if gog_hits < 20 or steam_hits < 300:
            continue
        a, b = steam_hits / denominators["steam"], gog_hits / denominators["gog"]
        result["prevalence_contrasts"].append({
            "kind": feature[0], "term": feature[1], "steam_n": steam_hits, "gog_n": gog_hits,
            "steam_share": a, "gog_share": b, "log2_gog_steam_prevalence": math.log2(b / a),
        })
    result["prevalence_contrasts"].sort(key=lambda row: -abs(row["log2_gog_steam_prevalence"]))
    result["prevalence_contrasts"] = result["prevalence_contrasts"][:12]
    inventory = defaultdict(list)
    for store, tags, genres in db.execute("SELECT primary_store, tags, genres FROM ready"):
        inventory[store].append(tags + genres)
    for store, values in inventory.items():
        result["stores"][store]["terms_per_game_median"] = quantile(values, .5)
        result["stores"][store]["terms_per_game_p90"] = quantile(values, .9)
    return result


def cross_store_metrics(db):
    paired = defaultdict(lambda: defaultdict(set))
    for game_id, store, term in db.execute("""
        SELECT m.game_id,l.store,f.term FROM analysis_identity i
        JOIN analysis_membership m USING (game_id)
        JOIN listings l USING (listing_id)
        JOIN features f ON f.game_id=m.original_game_id AND f.listing_id=m.listing_id
        WHERE i.steam_listings>0 AND (i.gog_listings>0 OR i.epic_listings>0)
          AND f.kind IN ('genre','tag')
    """):
        paired[game_id][store].add(term)
    overlaps = defaultdict(list)
    for namespaces in paired.values():
        if not namespaces.get("steam"):
            continue
        for store in ("gog", "epic"):
            if namespaces.get(store):
                a, b = namespaces["steam"], namespaces[store]
                overlaps[store].append(len(a & b) / len(a | b))
    conflicts = dictionaries(db, """
        SELECT g.game_id,g.title,min(l.release_date) AS first_date,max(l.release_date) AS last_date,
          cast(julianday(max(l.release_date))-julianday(min(l.release_date)) AS integer) AS gap_days
        FROM analysis_games g JOIN analysis_membership m USING(game_id) JOIN listings l USING(listing_id)
        WHERE g.steam_listings+g.gog_listings+g.epic_listings>1 AND l.release_date IS NOT NULL
        GROUP BY g.game_id HAVING count(*)>1 AND gap_days>=365 ORDER BY gap_days DESC,g.game_id
    """)
    return {
        "matched_label_agreement": {store: {"pairs": len(values), "median_jaccard": median(values),
                                            "zero_overlap": values.count(0)}
                                    for store, values in sorted(overlaps.items())},
        "dated_overlap_at_least_one_year_apart": len(conflicts),
        "date_conflict_examples": conflicts[:5],
        "scope": dictionaries(db, """
            SELECT steam_scope,count(*) AS games,sum(tags>0 OR genres>0) AS labels,
                   sum(description IS NOT NULL) AS descriptions, sum(unresolved_other_store) AS other_store_candidates
            FROM analysis_games GROUP BY steam_scope ORDER BY steam_scope
        """),
    }


def n(value):
    return "—" if value is None else f"{value:,}"


def pct(value):
    return "—" if value is None else f"{value:.1%}"


def table(columns, rows):
    return "\n".join(["| " + " | ".join(columns) + " |",
                      "| " + " | ".join("---" for _ in columns) + " |",
                      *("| " + " | ".join(str(value).replace("|", "\\|") for value in row) + " |" for row in rows)])


def render(result):
    catalog, features, cross = (result[key] for key in ("catalog", "features", "cross_store"))
    readiness = {row["store"]: row for row in catalog["ready"]}
    reviews = catalog["steam_reviews"]
    ready_count = sum(row["games"] for row in readiness.values())
    nonsteam_count = sum(row["games"] for store, row in readiness.items() if store != "steam")
    blocks = [
        "# Exploratory analysis",
        f"The default playable analysis cohort contains **{n(ready_count)} games**, including "
        f"**{n(nonsteam_count)} non-Steam additions**. The unit is the canonical game, with store links "
        "retained separately. The default cohort requires a released or Early Access observation and "
        "a genre, tag or description. It withholds unresolved Steam matches and reviewed related editions.",
        "## Availability and missing features",
        table(["Primary store", "Availability", "Games", "Has tags", "Has genres", "Neither", "No description", "No date"],
              ([r["store"], r["stage"].replace("_", " "), *(n(r[k]) for k in
                ("games", "tags", "genres", "neither", "no_description", "no_date"))] for r in catalog["release"])),
        table(["Primary store", "Ready games", "Early Access", "Has tag", "Has genre", "Description only"],
              ([r["store"], *(n(r[k]) for k in ("games", "early_access", "tagged", "with_genre", "text_only"))]
               for r in catalog["ready"])),
        "Steam’s upcoming rows often already have rich metadata. Using feature presence or date presence as a release "
        "filter would put unreleased games into the playable cohort. Keep Epic availability unknown where current "
        "store availability lacks evidence. Source differences also matter for popularity. Among eligible Steam games "
        f"with a recorded review total, the median is **{n(reviews['median'])}** and the 90th percentile is "
        f"**{n(reviews['p90'])}**. The top 1% account for **{pct(reviews['top_1_percent_review_share'])}** of the recorded "
        "reviews. A global threshold or a dominant popularity score would concentrate recommendations.",
        "## How much the labels tell us",
        table(["Primary store", "Distinct genre/tag terms", "Terms in ≤4 games", "Median terms per game", "90th percentile"],
              ([store, *(n(row[k]) for k in ("distinct_terms", "terms_seen_in_at_most_four_games",
                                             "terms_per_game_median", "terms_per_game_p90"))]
               for store, row in features["stores"].items())),
        table(["Primary store", "Common genres", "Common tags"],
              ([store, *(", ".join(f"{r['term']} ({pct(r['share'])})"
                                   for r in row["common"][kind][:5]) or "—" for kind in ("genre", "tag"))]
               for store, row in features["stores"].items())),
        "The strongest Steam–GOG prevalence contrasts below require at least 300 Steam and 20 GOG observations. "
        "They measure vocabulary and selection differences, including how each storefront assigns tags, genres "
        "and editions. The small eligible Epic cohort supports no stable prevalence comparison.",
        table(["Kind", "Term", "Steam prevalence", "GOG prevalence", "Log₂ GOG/Steam"],
              ([r["kind"], r["term"], pct(r["steam_share"]), pct(r["gog_share"]),
                f"{r['log2_gog_steam_prevalence']:+.2f}"] for r in features["prevalence_contrasts"][:8])),
        "## Cross-store quality",
        table(["Comparison with Steam", "Linked games with labels on both sides", "Median Jaccard", "Zero overlap"],
              ([store, n(r["pairs"]), f"{r['median_jaccard']:.2f}", n(r["zero_overlap"])]
               for store, r in cross["matched_label_agreement"].items())),
        "The overlap score compares normalized genre and tag names from the original listings, ignoring label kind. "
        "The recommendation view uses Steam’s own labels for accepted Steam matches, so coverage from richer or "
        "different storefront vocabularies does not change the Steam representation.",
        table(["Steam relationship", "Canonical games", "Has labels", "Has description", "Other-store match candidate"],
              ([r["steam_scope"].replace("_", " "), *(n(r[k]) for k in
                ("games", "labels", "descriptions", "other_store_candidates"))] for r in cross["scope"])),
        f"**{n(cross['dated_overlap_at_least_one_year_apart'])}** linked games with at least two recorded store dates "
        "have dates at least a year apart. Store fields can describe an original release, a port, a relisting or a "
        "different edition. Examples need source review before dates are used as training features.",
        table(["Game", "Earliest recorded date", "Latest recorded date", "Days apart"],
              ([r["title"], r["first_date"], r["last_date"], n(r["gap_days"])] for r in cross["date_conflict_examples"])),
        "A storefront game type also included a documentary and two installs of a mod that requires a separate "
        "base game. The audit keeps those records in the inventory and out of the default playable catalog. "
        "Unconfirmed title variants with recognized edition suffixes enter the review queue. "
        "[GOG documentary listing](https://www.gog.com/en/game/double_fine_adventure) · "
        "[GOG mod requirements](https://www.gog.com/en/game/fallout_london_oneclick_edition)",
        "## Recommendations for modeling",
        "- Start with the released and Early Access cohort. Evaluate Steam and non-Steam recommendations separately and "
        "keep the small Epic cohort visible in qualitative checks. Unknown Epic availability stays outside the default shortlist.",
        "- Keep genre, descriptive tags and store capabilities as distinct feature groups. Downweight ubiquitous terms "
        "and audit terms seen only a handful of times. Use descriptions for sparse rows, with source-specific evaluation "
        "before combining different store vocabularies.",
        "- Keep popularity optional and compare within Steam cohorts. Treat unknown reviews and date fields as missing. "
        "Use current release-status evidence to define eligibility and investigate large date disagreements first.",
        "- Split evaluation by canonical identity. Hold out related editions and unresolved overlaps together where "
        "possible so one work cannot appear on opposite sides of the split. Inspect a separate non-Steam candidate "
        "queue before broadening the default playable list.",
        "Rebuild this report with `python dataset/explore.py`. See the [dataset guide](dataset.md) for the canonical "
        "views and their source boundaries.",
    ]
    return "\n\n".join(blocks) + "\n"


def explore(database):
    with sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        db.execute("CREATE TEMP TABLE ready AS SELECT * FROM recommendation_catalog")
        db.execute("CREATE UNIQUE INDEX ready_games ON ready(game_id)")
        catalog = catalog_metrics(db)
        totals = {row["store"]: row["games"] for row in catalog["ready"]}
        print("Read availability and feature coverage; measuring label frequencies.", flush=True)
        features = term_metrics(db, totals)
        print("Measured term frequencies; auditing cross-store label agreement.", flush=True)
        cross = cross_store_metrics(db)
    return {"catalog": catalog, "features": features, "cross_store": cross}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=ROOT / "data" / "games.sqlite")
    parser.add_argument("--report", type=Path, default=ROOT / "docs" / "exploratory-analysis.md")
    args = parser.parse_args()
    result = explore(args.database)
    args.database.with_suffix(".eda.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    args.report.write_text(render(result), encoding="utf-8")


if __name__ == "__main__":
    main()
