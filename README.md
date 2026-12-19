# Game Atlas

**[Explore the live map](https://alinm2981.github.io/game-atlas/)** · [How the ranking works](docs/recommender-engine.md) · [Data sources](docs/dataset.md#inputs)

What sits between *Hollow Knight* and *Hades*? Pick up to eight games and explore recommendations on an interactive map. Widen the distance slider to include more distant matches, or switch scoring models in Settings to see how rare tags change the results.

[![Game Atlas showing eleven recommendations between Hollow Knight and Hades](docs/map.jpg)](https://alinm2981.github.io/game-atlas/)

## How it works

1. **Build the catalogue.** Python and SQLite reconcile listings across Steam, GOG and Epic, separate editions and flag uncertain matches. The December 2026 snapshot includes 143,779 Steam games, 433 GOG games and five Epic games after eligibility checks and deduplication.
2. **Index the features.** The pipeline converts 2,266,476 game–feature associations into two sparse indexes. One finds games by tag or genre. The other retrieves the features of a game to explain a match.
3. **Rank in the browser.** A Web Worker scores candidates and caches results. The map defaults to weighted Jaccard distance. Settings also offers binary, IDF and rank-weighted cosine similarity. Multi-game searches average the similarity to each selection.
4. **Draw the map.** Average-link clustering groups similar recommendations. Card size estimates audience, while fireflies and edge details show review sentiment. Performance mode pauses the simulation.

The browser downloads about 15 MB of compressed index data. Searches run locally. Artwork loads from storefronts on demand.

## Evaluation

Weighted Jaccard took **143 ms median and 176 ms p95** for warm Python ranking on 39 held-out queries on the development machine. These timings exclude downloads and rendering. The [evaluation report](docs/recommender-engine.md) compares four models using description overlap as a proxy for relevance and explains the limits of that measure.

## Run locally

With Python 3.10 or newer, run this from the repository root and open [localhost](http://127.0.0.1:8123/).

```sh
python -m http.server 8123 --bind 127.0.0.1 --directory site
```

The static site includes the prebuilt index. No API key, package installation or database is needed to explore the map.

## Development

```sh
python -m unittest discover -s dataset
python -m unittest recommender.test_engine
```

To update the data, follow the [catalogue build guide](docs/dataset.md), then [build and export the index](docs/game-atlas.md). The browser parity test requires the matching local Python index and Node.js 22 or newer. The historical Ward comparison additionally requires the original GameFinder archive.

See the [coverage analysis](docs/exploratory-analysis.md) for missing data and store bias. Game names and artwork belong to their respective owners. [Source credits](docs/dataset.md#inputs) cover the upstream datasets. The [audio generator](tools/sound_bank.py) synthesizes the ceramic and water sounds with the Python standard library.
