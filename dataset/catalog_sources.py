"""Pinned catalog inputs and their schema-specific readers."""

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
import csv
import gzip
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import shutil
import tarfile
from tempfile import mkstemp
import unicodedata
from urllib.parse import quote, urlencode, urlparse
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from time import sleep


STEAM_REVISION = "6acd6844251afcc943146b3c8d482c9e571062fd"
CATALOG_REVISION = "df4b04ea116489cc5fb6ed30b800bfbf717d298e"
EPIC_REVISION = "76bd3362a0514ba31c5b64c27cf4815d50c570f4"
GOG_DATE = "2026-12-18"
GAUNTLETS_DATE = "2026-12-17"
WIKIDATA = "https://query.wikidata.org/sparql?"
WD_GOG = "SELECT ?game ?gog ?steam WHERE { ?game wdt:P2725 ?gog . ?game wdt:P1733 ?steam . }"
WD_EPIC = """SELECT ?game ?epic ?steam ?gog ?genreLabel WHERE {
    ?game wdt:P6278 ?epic .
    OPTIONAL {?game wdt:P1733 ?steam}
    OPTIONAL {?game wdt:P2725 ?gog}
    OPTIONAL {?game wdt:P136 ?genre . ?genre rdfs:label ?genreLabel . FILTER(LANG(?genreLabel)="en")}
}"""
SOURCES = {
    "steam_catalog": ("steam-catalog.json",
                      f"https://raw.githubusercontent.com/jsnli/steamappidlist/{CATALOG_REVISION}/data/games_appid.json"),
    "fronkon": ("fronkon.csv",
                f"https://huggingface.co/datasets/FronkonGames/steam-games-dataset/resolve/{STEAM_REVISION}/games.csv"),
    "game_gauntlets": ("gauntlets.json.gz",
                       f"https://github.com/leinstay/steamdb/releases/download/{GAUNTLETS_DATE}/steamdb.min.json.gz"),
    "gogdb": ("gog.tar.xz", f"https://www.gogdb.org/backups_v3/products/{GOG_DATE[:7]}/gogdb_{GOG_DATE}.tar.xz"),
    "ephellon": ("epic.json",
                 f"https://raw.githubusercontent.com/Ephellon/game-store-catalog/{EPIC_REVISION}/epic/%21.json"),
    "epic_zenodo_2022": ("epic-zenodo-games.csv", "https://zenodo.org/records/7606569/files/games.csv?download=1"),
    "wikidata_gog": ("wikidata-gog.json", WIKIDATA + urlencode({"format": "json", "query": WD_GOG})),
    "wikidata_epic": ("wikidata-epic.json", WIKIDATA + urlencode({"format": "json", "query": WD_EPIC})),
}
RELEASES = {
    "steam_catalog": CATALOG_REVISION,
    "fronkon": STEAM_REVISION,
    "game_gauntlets": GAUNTLETS_DATE,
    "gogdb": GOG_DATE,
    "ephellon": EPIC_REVISION,
    "epic_zenodo_2022": "7606569 (v2)",
}
EPIC_CONTENT = "https://store-content.ak.epicgames.com/api/en-US/content/products/"
STEAM_PICS = "https://api.steamcmd.net/v1/info/"
STEAM_TAG_IDS = "https://store.steampowered.com/tagdata/populartags/english"
STEAM_CATEGORIES = "https://api.steampowered.com/IStoreBrowseService/GetStoreCategories/v1/?language=english"
STEAM_TAG_PROBE_IDS = (1030300, 2483190, 2868840, 3065800, 3681010, 3764200, 5246700)
# Bounded first-party checks for recognizable cross-store and Epic-focused examples.
EPIC_CONTENT_SLUGS = (
    "alan-wake-2", "alan-wake-remastered", "assassins-creed-mirage", "dead-island-2",
    "fortnite-free-audience", "genshin-impact", "hades-ii", "honkai-star-rail",
    "kingdom-hearts-hd-1-5-2-5-remix", "kingdom-hearts-iii", "rocket-league", "satisfactory",
    "the-wolf-among-us-2", "tony-hawks-pro-skater-1-and-2", "tchia", "witchfire",
    "wuthering-waves", "zenless-zone-zero",
)
COMPONENT_NAME = re.compile(
    r"(?:\bplaytest\b|\bdedicated server\b|\btest server\b|\bpublic test\b|"
    r"\bsoundtrack\b|\bartbook\b|\bdemo$|\bbenchmark$|\bcharacter creator$|"
    r"\bseason pass$|\bupgrade pack$|\bbundle$|\bdlc$)", re.I
)


@dataclass
class Listing:
    store: str
    store_id: str
    title: str
    url: str
    source: str
    status: str
    slug: str = ""
    canonical_slug: str = ""
    observed_at: str = ""
    release_date: str | None = None
    platforms: tuple = ()
    developers: tuple = ()
    publishers: tuple = ()
    description: str = ""
    description_source: str = ""
    metadata_source: str = ""
    namespace: str = ""
    aliases: tuple = ()
    review_count: int | None = None
    review_source: str = ""
    features: set = field(default_factory=set)

    @property
    def key(self):
        return f"{self.store}:{self.store_id}"

    def add_features(self, kind, labels, source):
        self.features.update((kind, name.strip(), source) for name in labels if isinstance(name, str) and name.strip())


def acquire(cache, name, offline=False, custom=None):
    filename, url = custom or SOURCES[name]
    target = cache / filename
    if not target.exists():
        if offline:
            raise FileNotFoundError(target)
        print(f"Downloading {name}", flush=True)
        request = Request(url, headers={"User-Agent": "GameRecommendation/1.0 (public catalog research)"})
        handle, suffix = mkstemp(prefix=target.name + ".", suffix=".part", dir=cache)
        os.close(handle)
        temporary = Path(suffix)
        try:
            for attempt in range(2):
                try:
                    with urlopen(request, timeout=60) as source, temporary.open("wb") as output:
                        shutil.copyfileobj(source, output, length=1 << 20)
                    break
                except HTTPError as error:
                    if not name.startswith("wikidata_") or error.code != 429 or attempt:
                        raise
                    retry = error.headers.get("Retry-After", "")
                    seconds = max(60, int(retry) if retry.isdecimal() else 60)
                    if seconds > 120:
                        raise
                    print(f"Wikidata requested a pause. Retrying in {seconds} seconds.", flush=True)
                    sleep(seconds)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    sha256 = hashlib.sha256()
    with target.open("rb") as source:
        for block in iter(lambda: source.read(1 << 20), b""):
            sha256.update(block)
    return target, (name, url, RELEASES.get(name), sha256.hexdigest(), target.stat().st_size)


def read_json(path):
    with path.open(encoding="utf-8") as source:
        return json.load(source)


def normalize(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(re.findall(r"[^\W_]+", text))


def read_json_array_gzip(path):
    """Stream one object at a time from Game Gauntlets' compact array."""
    decoder = json.JSONDecoder()
    with gzip.open(path, "rt", encoding="utf-8") as source:
        if source.read(1) != "[":
            raise ValueError(f"Expected JSON array in {path}")
        chunk = ""
        position = 0
        eof = False
        while True:
            if position == len(chunk) and not eof:
                chunk = source.read(1 << 20)
                eof = not chunk
                position = 0
            if position == len(chunk):
                raise ValueError(f"Truncated JSON array in {path}")
            char = chunk[position]
            if char == "]":
                return
            if char in " ,\n\r\t":
                position += 1
                continue
            try:
                record, position = decoder.raw_decode(chunk, position)
            except json.JSONDecodeError:
                more = source.read(1 << 20)
                if not more:
                    raise
                chunk = chunk[position:] + more
                position = 0
                continue
            yield record


class Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def summary(value):
    if not value:
        return ""
    parser = Text()
    parser.feed(value)
    words = " ".join(" ".join(parser.parts).split())
    return words if len(words) <= 800 else words[:801].rsplit(" ", 1)[0][:800]


def date_value(value):
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        try:
            return datetime.strptime(value, "%b %d, %Y").date().isoformat()
        except ValueError:
            return None


def csv_names(value):
    return tuple(name.strip() for name in value.split(",") if name.strip())


def load_steam(catalog_path, metadata_path, stats):
    listings = {}
    for row in read_json(catalog_path):
        appid, name = str(row["appid"]), (row.get("name") or "").strip()
        if not name or COMPONENT_NAME.search(name):
            stats["steam_mirror_excluded_empty_or_component_name"] += 1
            continue
        listings[appid] = Listing("steam", appid, name, f"https://store.steampowered.com/app/{appid}/",
                                  "steam_catalog", "catalog_game")
    csv.field_size_limit(10_000_000)
    with metadata_path.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            listing = listings.get(row["AppID"])
            if listing is None:
                stats["fronkon_appid_not_in_eligible_mirror"] += 1
                continue
            if COMPONENT_NAME.search(row["Name"]):
                del listings[row["AppID"]]
                stats["fronkon_component_name_removed_from_mirror"] += 1
                continue
            stats["fronkon_eligible_appids"] += 1
            listing.metadata_source = "fronkon"
            listing.release_date = date_value(row["Release date"])
            listing.platforms = tuple(label for field_name, label in
                                      (("Windows", "Windows"), ("Mac", "macOS"), ("Linux", "Linux"))
                                      if row[field_name].lower() == "true")
            listing.developers = csv_names(row["Developers"])
            listing.publishers = csv_names(row["Publishers"])
            listing.description = summary(row["About the game"])
            listing.description_source = "fronkon" if listing.description else ""
            reviews = int(row["Positive"] or "0") + int(row["Negative"] or "0")
            if reviews:
                listing.review_count = reviews
                listing.review_source = "fronkon"
            listing.add_features("genre", csv_names(row["Genres"]), "fronkon")
            listing.add_features("tag", csv_names(row["Tags"]), "fronkon")
            listing.add_features("category", csv_names(row["Categories"]), "fronkon")
    return listings


def enrichment(listing, row):
    source = "game_gauntlets"
    if not listing.metadata_source:
        listing.metadata_source = source
    if not listing.release_date:
        listing.release_date = date_value(row.get("store_release_date"))
    if not listing.developers:
        listing.developers = tuple(row.get("developers") or ())
    if not listing.publishers:
        listing.publishers = tuple(row.get("publishers") or ())
    if not listing.platforms:
        listing.platforms = tuple({"WIN": "Windows", "MAC": "macOS", "LNX": "Linux"}.get(p, p)
                                  for p in (row.get("platforms") or ()))
    if not listing.description:
        listing.description = summary(row.get("description"))
        listing.description_source = source if listing.description else ""
    if listing.review_count is None and isinstance(row.get("steam_reviews_count"), int):
        listing.review_count = row["steam_reviews_count"]
        listing.review_source = source
    existing_kinds = {kind for kind, _, _ in listing.features}
    for fields, kind in (("genres", "genre"), ("tags", "tag"), ("categories", "category")):
        if kind not in existing_kinds:
            listing.add_features(kind, row.get(fields) or (), source)


def load_gog(path, stats):
    listings = {}
    hidden = {}
    standalone_packs = []
    with tarfile.open(path, "r|xz") as archive:
        for member in archive:
            if not member.isfile() or not re.fullmatch(r"products/\d+/product\.json", member.name):
                continue
            with archive.extractfile(member) as source:
                row = json.load(source)
            kind, state = row.get("type"), row.get("store_state")
            stats[f"gogdb_{kind}_{state}"] += 1
            if not row.get("title") or not row.get("slug"):
                continue
            if kind == "pack" and state in ("default", "early-access") and len(row.get("includes_games") or ()) == 1:
                standalone_packs.append((str(row["id"]), row["title"], row["slug"], state, str(row["includes_games"][0])))
                continue
            if kind != "game" or state not in ("default", "early-access", None):
                continue
            if row.get("includes_games") or row.get("requires") or COMPONENT_NAME.search(row["title"]):
                stats["gog_components_or_bundles_excluded"] += 1
                continue
            product_id = str(row["id"])
            listing = Listing("gog", product_id, row["title"], f"https://www.gog.com/en/game/{quote(row['slug'])}",
                              "gogdb", state, slug=row["slug"],
                              release_date=date_value(row.get("global_date")) or date_value(row.get("store_date")),
                              platforms=tuple({"windows": "Windows", "osx": "macOS", "linux": "Linux"}.get(p, p)
                                              for p in (row.get("comp_systems") or ())),
                              developers=tuple(row.get("developers") or ()), publishers=tuple(row.get("publishers") or ()),
                              description=summary(row.get("description")))
            listing.description_source = "gogdb" if listing.description else ""
            listing.add_features("genre", (tag["name"] for tag in row.get("tags") or () if tag.get("level") in (1, 2)), "gogdb")
            listing.add_features("tag", (tag["name"] for tag in row.get("properties") or ()), "gogdb")
            listing.add_features("category", (tag["name"] for tag in row.get("features") or ()), "gogdb")
            if state is None:
                hidden[product_id] = listing
            else:
                listings[product_id] = listing
    pack_counts = {}
    for _, title, _, _, child in standalone_packs:
        if child in hidden and normalize(title) == normalize(hidden[child].title):
            pack_counts[child] = pack_counts.get(child, 0) + 1
    for product_id, title, slug, state, child in standalone_packs:
        if pack_counts.get(child) != 1 or normalize(title) != normalize(hidden[child].title):
            continue
        listings[product_id] = replace(hidden[child], store_id=product_id, title=title, slug=slug,
                                       url=f"https://www.gog.com/en/game/{quote(slug)}",
                                       status=f"single_game_{state}", aliases=(child,))
        stats["gog_standalone_packs_recovered"] += 1
    return listings


def load_epic(path, stats):
    listings = {}
    for _, row in read_json(path):
        stats[f"ephellon_{row.get('type')}"] += 1
        epic_id = row["uuid"]
        if row.get("type") != "game" or not re.fullmatch(r"[0-9a-f]{32}", epic_id):
            continue
        if COMPONENT_NAME.search(row["name"]) or not row["name"].strip():
            stats["epic_components_excluded"] += 1
            continue
        url = row["href"]
        parsed = urlparse(url)
        if parsed.hostname != "store.epicgames.com":
            stats["epic_invalid_url_excluded"] += 1
            continue
        segments = parsed.path.strip("/").split("/")
        slug = segments[-1] if len(segments) >= 2 and segments[-2] == "p" else ""
        if not slug:
            stats["epic_search_url_only"] += 1
        listing = Listing("epic", epic_id, row["name"], url, "ephellon", "snapshot_game", slug=slug,
                          platforms=tuple("macOS" if p == "Mac" else p for p in row["platforms"]))
        if epic_id in listings:
            stats["epic_duplicate_store_id"] += 1
            continue
        listings[epic_id] = listing
    return listings


def wikidata_rows(path):
    for row in read_json(path)["results"]["bindings"]:
        yield {name: data["value"] for name, data in row.items()}


def add_epic_content(listings, cache, offline, sources, stats, limit=60):
    by_slug = {listing.slug: listing for listing in listings.values() if listing.slug}
    remaining = (slug for slug, row in by_slug.items() if slug not in EPIC_CONTENT_SLUGS and not row.description)
    extra = sorted(remaining, key=lambda slug: hashlib.sha256(f"epic-local-v1:{slug}".encode()).digest())
    for slug in (*EPIC_CONTENT_SLUGS, *extra[:limit]):
        listing = by_slug.get(slug)
        if listing is None:
            continue
        content_slug = "fortnite" if slug == "fortnite-free-audience" else slug
        url = EPIC_CONTENT + quote(content_slug)
        source = f"epic_content:{content_slug}"
        filename = f"epic-content-{content_slug}.json"
        if not offline and not (cache / filename).exists():
            sleep(1.1)
        try:
            path, provenance = acquire(cache, source, offline, (filename, url))
        except (FileNotFoundError, URLError, TimeoutError) as error:
            stats["epic_content_unavailable"] += 1
            if isinstance(error, HTTPError) and error.code in (403, 429):
                print(f"Steam-independent Epic content requests stopped on HTTP {error.code}.", flush=True)
                break
            continue
        data = read_json(path)
        for page in data.get("pages", ()):
            offer = page.get("offer") or {}
            if page.get("type") != "productHome" or offer.get("id") != listing.store_id:
                continue
            about = page.get("data", {}).get("about", {})
            listing.canonical_slug = content_slug
            listing.namespace = offer.get("namespace", "")
            listing.developers = tuple(filter(None, (about.get("developerAttribution"),)))
            listing.publishers = tuple(filter(None, (about.get("publisherAttribution"),)))
            listing.description = summary(about.get("shortDescription") or about.get("description"))
            listing.description_source = source if listing.description else ""
            listing.metadata_source = source
            sources.append(provenance)
            stats["epic_offer_verified_first_party"] += 1
            break
        else:
            stats["epic_content_offer_mismatch"] += 1


def add_steam_pics(listings, cache, offline, sources, stats):
    try:
        vocabulary, provenance = acquire(cache, "steam_tag_vocabulary", offline, ("steam-tag-ids.json", STEAM_TAG_IDS))
    except (FileNotFoundError, URLError, TimeoutError):
        stats["steam_tag_vocabulary_unavailable"] += 1
        return
    sources.append(provenance)
    tag_ids = {int(row["tagid"]): row["name"] for row in read_json(vocabulary)}
    for value in STEAM_TAG_PROBE_IDS:
        appid = str(value)
        listing = listings.get(appid)
        if listing is None:
            continue
        source = f"steamcmd_pics:{appid}"
        filename = f"steam-pics-{appid}.json"
        if not offline and not (cache / filename).exists():
            sleep(1.1)
        try:
            path, provenance = acquire(cache, source, offline, (filename, STEAM_PICS + appid))
        except (FileNotFoundError, URLError, TimeoutError):
            stats["steam_pics_unavailable"] += 1
            continue
        payload = read_json(path)
        common = payload.get("data", {}).get(appid, {}).get("common", {})
        if common.get("type") != "Game" or common.get("releasestate") != "released":
            continue
        ids = set(map(int, (common.get("store_tags") or {}).values()))
        names = [tag_ids[value] for value in ids if value in tag_ids]
        if not names:
            continue
        sources.append(provenance)
        listing.add_features("tag", names, source)
        stats["steam_pics_games_enriched"] += 1
        stats["steam_pics_unknown_tag_ids"] += len(ids) - len(names)
        if listing.release_date is None and common.get("steam_release_date"):
            listing.release_date = datetime.fromtimestamp(int(common["steam_release_date"]), timezone.utc).date().isoformat()


def add_epic_historical(path, listings, stats):
    source = "epic_zenodo_2022"
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            listing = listings.get(row["id"])
            if not listing:
                continue
            if normalize(listing.title) != normalize(row["name"]):
                stats["epic_zenodo_title_conflicts"] += 1
                continue
            stats["epic_zenodo_exact_offer_title_matches"] += 1
            historical_slug = row.get("game_slug", "")
            if not listing.canonical_slug and re.fullmatch(r"[a-z0-9][a-z0-9_-]*", historical_slug):
                listing.canonical_slug = historical_slug
            listing.release_date = listing.release_date or date_value(row.get("release_date"))
            listing.developers = listing.developers or csv_names(row.get("developer", ""))
            listing.publishers = listing.publishers or csv_names(row.get("publisher", ""))
            if not listing.description:
                listing.description = summary(row.get("description"))
                listing.description_source = source if listing.description else ""
            if not listing.metadata_source:
                listing.metadata_source = source
            tags = tuple(value.replace("_", " ").title() for value in csv_names(row.get("genres") or ""))
            broad_genres = {"Action", "Adventure", "Rpg", "Strategy", "Simulation", "Puzzle", "Shooter",
                            "Platformer", "Horror", "Arcade", "Racing", "Fighting", "Sports", "Casual"}
            listing.add_features("genre", (label.upper() if label == "Rpg" else label
                                           for label in tags if label in broad_genres), source)
            listing.add_features("tag", (label for label in tags if label not in broad_genres), source)
            stats["epic_zenodo_with_genres_or_tags"] += bool(tags)


def steam_live_pages(directory):
    manifest = read_json(directory / "manifest.json")
    pages = sorted(directory.glob("*.json.gz"))
    if len(pages) != manifest["pages"]:
        raise ValueError("Steam snapshot page count differs from its completed manifest")
    for path in pages:
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            yield path, json.load(stream)


def add_steam_live(listings, directory, cache, offline, sources, stats, recent_directories=()):
    from refresh_steam import ENDPOINT

    path, tag_source = acquire(cache, "steam_tag_vocabulary", offline, ("steam-tag-ids.json", STEAM_TAG_IDS))
    tags = {int(row["tagid"]): row["name"] for row in read_json(path)}
    sources.append(tag_source)
    path, category_source = acquire(cache, "steam_category_vocabulary", offline,
                                    ("steam-category-ids.json", STEAM_CATEGORIES))
    categories = {int(row["categoryid"]): row["display_name"] for row in read_json(path)["response"]["categories"]}
    sources.append(category_source)
    stats["steam_mirror_before_live"] = len(listings)
    seen = set()
    by_country = {}
    all_pages = (item for folder in (directory, *recent_directories) for item in steam_live_pages(folder))
    for path, page in all_pages:
        recent = path.parent != directory
        country = page["country"].lower()
        feed = "steam_recent" if recent else "steam_live"
        source = f"{feed}:{page['country']}:{path.name.split('.')[0]}"
        if recent:
            by_country.setdefault(country, set()).update(row["appid"] for row in page["ids"] if "appid" in row)
        data = path.read_bytes()
        sources.append((source, page["url"] if page["url"].startswith(ENDPOINT) else ENDPOINT, page["retrieved_utc"],
                        hashlib.sha256(data).hexdigest(), len(data)))
        for requested, row in zip(page["ids"], page["store_items"]):
            appid = str(row.get("appid", ""))
            name = (row.get("name") or "").strip()
            if (row.get("success") != 1 or row.get("type") != 0 or not row.get("visible")
                    or str(requested.get("appid", "")) != appid or not name or COMPONENT_NAME.search(name)):
                stats["steam_live_excluded_or_redirected"] += 1
                continue
            listing = listings.get(appid)
            if appid in seen and not (recent and country == "us" and listing.status == "coming_soon_us"):
                stats[f"{feed}_duplicate_rows"] += 1
                continue
            if recent:
                stats[f"steam_recent_{country}_records_applied"] += 1
            seen.add(appid)
            if listing is None:
                listing = Listing("steam", appid, name, f"https://store.steampowered.com/app/{appid}/", source, "catalog_game")
                listings[appid] = listing
                stats["steam_live_added_appids"] += 1
            listing.title = name
            listing.observed_at = page["retrieved_utc"]
            release = row.get("release") or {}
            stage = ("coming_soon" if row.get("is_coming_soon") else
                     "early_access" if row.get("is_early_access") or release.get("is_early_access") else "released")
            listing.status = f"{stage}_{country}"
            stamp = release.get("steam_release_date")
            if stamp:
                listing.release_date = datetime.fromtimestamp(int(stamp), timezone.utc).date().isoformat()
            about = row.get("basic_info") or {}
            if about:
                listing.metadata_source = source
            listing.developers = tuple(item["name"] for item in about.get("developers", ()) if item.get("name")) or listing.developers
            listing.publishers = tuple(item["name"] for item in about.get("publishers", ()) if item.get("name")) or listing.publishers
            if about.get("short_description"):
                listing.description = summary(about["short_description"])
                listing.description_source = source
            platforms = row.get("platforms")
            if platforms:
                listing.platforms = tuple(label for field, label in
                                          (("windows", "Windows"), ("mac", "macOS"), ("steamos_linux", "Linux"))
                                          if platforms.get(field))
            reviews = (row.get("reviews") or {}).get("summary_filtered") or {}
            if isinstance(reviews.get("review_count"), int):
                listing.review_count = reviews["review_count"]
                listing.review_source = source
            labels = [tags[value] for value in row.get("tagids", ()) if value in tags]
            if labels:
                listing.features = {feature for feature in listing.features if feature[0] != "tag"}
                listing.add_features("tag", labels, source)
                stats["steam_live_with_decoded_tags"] += 1
            stats["steam_live_unknown_tag_occurrences"] += sum(value not in tags for value in row.get("tagids", ()))
            category_ids = {value for group in (row.get("categories") or {}).values()
                            if isinstance(group, list) for value in group if isinstance(value, int)}
            category_labels = [categories[value] for value in category_ids if value in categories]
            if category_labels:
                listing.features = {feature for feature in listing.features if feature[0] != "category"}
                listing.add_features("category", category_labels, source)
    stats["steam_live_observed_games"] = len(seen)
    stats["steam_mirror_only_games"] = len(listings) - len(seen)
    for country, appids in by_country.items():
        stats[f"steam_recent_{country}_appids"] = len(appids)
    if "us" in by_country and "au" in by_country:
        stats["steam_recent_au_only_appids"] = len(by_country["au"] - by_country["us"])
        stats["steam_recent_us_only_appids"] = len(by_country["us"] - by_country["au"])
    for appid in listings.keys() - seen:
        listings[appid].status = "mirror_only"
