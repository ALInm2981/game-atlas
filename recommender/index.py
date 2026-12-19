"""Write and load the versioned little-endian sparse index."""

from array import array
from dataclasses import astuple
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
import sys

from .engine import Catalog, Game, IDF_CAP, RANK_BITS, RANK_BOOST


def write_bytes(path, value):
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(value)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def write_json(path, value):
    write_bytes(path, json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def write_array(path, values):
    if sys.byteorder != "little":
        values = values[:]
        values.byteswap()
    write_bytes(path, values.tobytes())


def read_array(path):
    values = array("I")
    values.frombytes(path.read_bytes())
    if sys.byteorder != "little":
        values.byteswap()
    return values


def export_index(directory, ranker, fingerprint):
    directory.mkdir(parents=True, exist_ok=True)
    catalog = ranker.catalog
    offsets = array("I", [0])
    inverted = array("I")
    for column in ranker.postings:
        inverted.extend(column)
        offsets.append(len(inverted))
    files = {
        "games.json": [astuple(game) for game in catalog.games],
        "terms.json": catalog.terms,
        "aliases.json": {listing: value for listing, value in catalog.aliases.items()
                         if listing != catalog.games[value[0]].listing or value[1] != catalog.games[value[0]].title},
        "game-offsets.u32": catalog.offsets,
        "game-features.u32": catalog.forward,
        "term-offsets.u32": offsets,
        "term-postings.u32": inverted,
    }
    for name, value in files.items():
        if name.endswith(".json"):
            write_json(directory / name, value)
        else:
            write_array(directory / name, value)
    manifest = {
        "version": 1, "catalog_sha256": fingerprint, "games": len(catalog.games),
        "terms": len(catalog.terms), "edges": len(catalog.forward), "rank_bits": RANK_BITS,
        "idf_cap": IDF_CAP, "rank_boost": RANK_BOOST, "rank_audit": catalog.audit,
        "game_columns": list(Game.__dataclass_fields__),
        "bytes": {name: (directory / name).stat().st_size for name in files},
    }
    write_json(directory / "manifest.json", manifest)
    return manifest


def load_index(directory):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if manifest["version"] != 1 or manifest["rank_bits"] != RANK_BITS:
        raise ValueError("Unsupported recommender index format")
    for name, size in manifest["bytes"].items():
        if (directory / name).stat().st_size != size:
            raise ValueError(f"Index file length mismatch for {name}. Rebuild the index.")
    games = [Game(*row) for row in json.loads((directory / "games.json").read_text(encoding="utf-8"))]
    terms = json.loads((directory / "terms.json").read_text(encoding="utf-8"))
    aliases = {game.listing: (i, game.title) for i, game in enumerate(games)}
    aliases.update(json.loads((directory / "aliases.json").read_text(encoding="utf-8")))
    offsets = read_array(directory / "game-offsets.u32")
    forward = read_array(directory / "game-features.u32")
    term_offsets = read_array(directory / "term-offsets.u32")
    inverted = read_array(directory / "term-postings.u32")
    if len(offsets) != len(games) + 1 or len(term_offsets) != len(terms) + 1:
        raise ValueError("Index offsets do not match catalogue dimensions")
    if offsets[-1] != len(forward) or term_offsets[-1] != len(inverted):
        raise ValueError("Index offsets do not match sparse data lengths")
    postings = [inverted[start:end] for start, end in zip(term_offsets, term_offsets[1:])]
    return Catalog(games, terms, offsets, forward, aliases, manifest["rank_audit"]), postings, manifest
