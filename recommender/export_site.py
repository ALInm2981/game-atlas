"""Export the local catalogue subset and sparse index used by Game Atlas."""
from contextlib import closing
import csv
import gzip
import json
import math
from pathlib import Path
import shutil
from statistics import median
import tarfile

from recommender.engine import CACHE, DATABASE, OUTPUT, connect, sha256, source_pages
from recommender.index import write_bytes

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site" / "catalog"


def https(value):
    if isinstance(value, str):
        if value.startswith("//"):
            return "https:" + value
        if value.startswith("https://"):
            return value
    return None


def reception(db):
    sources = dict(db.execute(
        "SELECT name,sha256 FROM sources WHERE name LIKE 'steam_live:%' OR name LIKE 'steam_recent:%'"
    ))
    scores = {}
    for _, page in source_pages(CACHE, sources):
        for entry in page["store_items"]:
            review = entry.get("reviews", {}).get("summary_filtered", {})
            if review.get("review_count", 0) >= 10 and "percent_positive" in review:
                scores[entry["appid"]] = review["percent_positive"]
    return scores


def gog_art(wanted):
    archive = CACHE / "gog.tar.xz"
    if not wanted or not archive.is_file():
        return {}
    results = {}
    with tarfile.open(archive, "r|xz") as records:
        for member in records:
            parts = member.name.split("/")
            if len(parts) == 3 and parts[2] == "product.json" and parts[1] in wanted:
                row = json.load(records.extractfile(member))
                results[parts[1]] = https(row.get("image_background")) or https(row.get("image_boxart"))
    return results


def epic_art(slug):
    if not slug or not slug.replace("-", "").replace("_", "").isalnum():
        return None
    path = CACHE / f"epic-content-{slug}.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_bytes())
    for page in data.get("pages", []):
        for key in ("keyImages",):
            for image in page.get(key, []):
                if isinstance(image, dict) and https(image.get("url")):
                    return https(image["url"])
        for image in page.get("_images_", []):
            if "-s2-" in image and https(image):
                return https(image)
    return next((https(image) for page in data.get("pages", [])
                 for image in page.get("_images_", []) if https(image)), None)


def steam_activity():
    """Steam owner ranges from the cached snapshot, excluding zero placeholders."""
    path = CACHE / "fronkon.csv"
    if not path.exists():
        return {}
    csv.field_size_limit(16 * 1024 * 1024)
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source)
        header = next(reader)
        app, owners, art, positive, negative = map(
            header.index, ("AppID", "Estimated owners", "Header image", "Positive", "Negative")
        )
        result = {}
        for row in reader:
            if len(row) <= max(app, owners, art, positive, negative):
                continue
            bounds = row[owners].replace(",", "").split(" - ")
            interval = None
            if len(bounds) == 2 and all(n.isdigit() for n in bounds):
                low, high = map(int, bounds)
                if 0 <= low <= high and high > 0:
                    interval = [low, high]
            no_reviews = row[positive] == row[negative] == "0"
            result[row[app]] = (interval, https(row[art]) if len(row[art].split("/")) > 8 else None, no_reviews)
        return result


def estimate_audiences(rows):
    # Calibrate only on bounded, nonzero owner bands with substantial review counts.
    samples = [[] for _ in range(4)]
    for row in rows:
        band, count = row[6], row[2]
        if band and band[0] > 0 and (count or 0) >= 100:
            samples[min(3, int(math.log10(count)) - 2)].append(sum(band) / (2 * count))
    factors = [median(values) if values else None for values in samples]
    for row in rows:
        band, count = row[6], row[2]
        estimate = None
        if band:
            estimate = sum(band) / 2
        elif count:
            # Interpolate between the centres of review-count decades.
            position = min(3, max(0, math.log10(count) - 2.5))
            i = int(position)
            lo, hi = factors[i], factors[min(i + 1, 3)]
            if lo and hi:
                estimate = count * (lo + (hi - lo) * (position - i))
        row.append(round(estimate) if estimate else None)
    return factors


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def main():
    index = OUTPUT / "index"
    manifest = json.loads((index / "manifest.json").read_bytes())
    if manifest["version"] != 1 or manifest["catalog_sha256"] != sha256(DATABASE):
        raise SystemExit("Run python -m recommender build to regenerate the local index.")
    games = json.loads((index / "games.json").read_bytes())
    aliases = json.loads((index / "aliases.json").read_bytes())
    gog = gog_art({row[3].split(":", 1)[1] for row in games if row[2] == "gog"})
    with closing(connect(DATABASE)) as db:
        reviews = reception(db)
        slugs = dict(db.execute("SELECT listing_id, slug FROM listings WHERE store='epic'"))
    activity = steam_activity()
    compact_games = []
    for game_id, title, store, listing, count, _, _, _, _, url in games:
        store_id = listing.split(":", 1)[1]
        art = gog.get(store_id) if store == "gog" else epic_art(slugs.get(listing)) if store == "epic" else None
        percent = reviews.get(int(store_id)) if store == "steam" else None
        missing = (None, None, False)
        band, header, no_reviews = activity.get(store_id, missing) if store == "steam" else missing
        # Reject outdated bands contradicted by the newer review count.
        if band and count and (count > band[1] or no_reviews):
            band = None
        compact_games.append([game_id.removeprefix("game:"), title, count, percent, art or header, https(url), band])
        if listing != compact_games[-1][0]:
            aliases.setdefault(listing, [len(compact_games) - 1, title])
    manifest["owners_per_review"] = estimate_audiences(compact_games)
    manifest["site_version"] = 1
    SITE.mkdir(parents=True, exist_ok=True)
    payloads = {name: (index / name).read_bytes() for name in manifest["bytes"]
                if name not in ("games.json", "aliases.json")}
    payloads.update({"games.json": compact(compact_games), "aliases.json": compact(aliases)})
    for name, data in payloads.items():
        write_bytes(SITE / (name + ".gz"), gzip.compress(data, compresslevel=6, mtime=0))
    write_bytes(SITE / "manifest.json", compact(manifest))
    size = sum(path.stat().st_size for path in SITE.iterdir())
    print(f"{manifest['games']:,} games, {size / 1_000_000:.1f} MB in {SITE.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
