"""Score completed blind judgments against the saved ranking keys."""

import argparse
from collections import defaultdict
import csv
import json
import math
from pathlib import Path
import random
import statistics

from .engine import OUTPUT


K = 10


def load_grades(path):
    grades = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            key = row["pair_id"]
            value = row["grade"].strip().lower()
            if key in grades:
                raise ValueError(f"Duplicate judgment for {key}")
            if value not in {"", "na", "0", "1", "2", "3"}:
                raise ValueError(f"Invalid grade {value!r} for {key}")
            grades[key] = int(value) if value.isdecimal() else None
    if not any(value is not None for value in grades.values()):
        raise ValueError("The judgment file contains no numeric grades")
    return grades


def dcg(gains):
    return sum((2 ** grade - 1) / math.log2(position + 2)
               for position, grade in enumerate(gains[:K]))


def bootstrap(deltas, samples=2000):
    families = list(deltas.values())
    if len(families) < 2:
        return None
    rng = random.Random(42026)
    means = []
    for _ in range(samples):
        resample = (rng.choice(families) for _ in families)
        means.append(statistics.mean(value for family in resample for value in family))
    means.sort()
    return [means[int(samples * 0.025)], means[int(samples * 0.975) - 1]]


def score(rankings, grades):
    metrics = defaultdict(dict)
    for anchor, query in rankings.items():
        ideal = {
            scope: dcg(sorted((grades.get(pair) or 0 for pair in pooled), reverse=True))
            for scope, pooled in query["pool"].items()
        }
        reviewed = {
            scope: any(grades.get(pair) is not None for pair in pooled)
            for scope, pooled in query["pool"].items()
        }
        for model, pairs in query["rankings"].items():
            scope = model.split("/")[0]
            gains = [grades.get(pair) or 0 for pair in pairs[:K]]
            covered = sum(grades.get(pair) is not None for pair in pairs[:K])
            metrics[(query["fold"], model)][anchor] = {
                "ndcg": dcg(gains) / ideal[scope] if ideal[scope] else None,
                "precision": sum(grade >= 2 for grade in gains) / K if reviewed[scope] else None,
                "covered": covered / K,
                "has_relevant": any(grade >= 2 for grade in gains),
                "family": query["family"],
            }
    output = defaultdict(dict)
    for (fold, model), values in sorted(metrics.items()):
        summary = {"anchors": len(values)}
        for key in ("ndcg", "precision", "covered"):
            present = [row[key] for row in values.values() if row[key] is not None]
            summary[key] = statistics.mean(present) if present else None
            summary[f"{key}_queries"] = len(present)
        summary["queries_with_judged_relevant_result"] = sum(row["has_relevant"] for row in values.values())
        scope = model.split("/")[0]
        base = metrics.get((fold, f"{scope}/binary"))
        if base and model != f"{scope}/binary":
            for key in ("ndcg", "precision"):
                deltas = defaultdict(list)
                for anchor in values.keys() & base.keys():
                    left, right = values[anchor][key], base[anchor][key]
                    if left is not None and right is not None:
                        deltas[values[anchor]["family"]].append(left - right)
                delta = [value for family in deltas.values() for value in family]
                summary[f"{key}_difference_vs_binary"] = {
                    "average": statistics.mean(delta) if delta else None,
                    "paired_family_95pct_interval": bootstrap({family: deltas[family] for family in sorted(deltas)}),
                    "anchors": len(delta),
                }
        output[fold][model] = summary
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("judgments", type=Path)
    parser.add_argument("--rankings", type=Path, default=OUTPUT / "evaluation/private-rankings.json")
    args = parser.parse_args()
    try:
        rows = json.loads(args.rankings.read_text(encoding="utf-8"))
        grades = load_grades(args.judgments)
        known = {pair for query in rows.values() for pooled in query["pool"].values() for pair in pooled}
        if grades.keys() - known:
            raise ValueError("Judgments include pair IDs outside this ranking pool")
        print(json.dumps(score(rows, grades), indent=2))
    except (OSError, ValueError) as error:
        parser.exit(2, f"recommender: {error}\n")
