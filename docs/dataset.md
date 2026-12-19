# Steam, Epic and GOG dataset

The built catalogue is `data/games.sqlite`. It provides game identities, store listings, source-labelled recommendation features, and a review queue for possible duplicates. `data/games.metrics.json` records coverage and input exclusions.

The 18 December 2026 base refresh contains **214,792 game groups**, **221,280 listings** and **5,989 game groups linked across stores**. The reviewed Steam-first analysis layer below has **214,790 canonical games**.

| Store | Listings | Game has a sourced genre or tag | Game has description only | Identity only |
| --- | ---: | ---: | ---: | ---: |
| Steam | 208,785 | 208,571 | 6 | 208 |
| GOG | 6,182 | 6,182 | 0 | 0 |
| Epic | 6,313 | 1,017 | 7 | 5,289 |

Epic offers linked across stores increased from 571 to 951. Epic own descriptions increased from 11 to 808, and Epic games with sourced genres or tags increased from 585 to 1,017. The optional inference view supplies unverified feature candidates for 3,149 other Epic listings. Epic still has 996 direct product links and 5,317 store search links. The main feature view has 5,199,650 deduplicated terms, with 5,648 unresolved candidate pairs.

## Steam coverage and freshness

| Steam listing coverage | Before live refresh | After live refresh |
| --- | ---: | ---: |
| Listings | 207,462 | 208,785 |
| Has a tag | 81,273 | 208,524 |
| Has a genre | 203,655 | 206,527 |
| Has both | 81,227 | 206,480 |
| Has neither | 3,761 | 214 |
| Dated 2026 and has a tag | 418 of 32,780 | 37,686 of 37,687 |

Of the 208,533 eligible games directly observed in the live pass, 208,505 had decodable Steam tags. The live status split is 130,178 released, 13,616 early access and 64,739 upcoming. Another 252 historical mirror records had no live observation. All 12 records in a fixed-hash sample of those returned `visible=false` from Valve's GetItems endpoint. A further 46,186 Steam records have no release date, including upcoming and historical mirror entries. Twenty live released records have neither a genre nor a tag.

The previous dataset had 72 records dated 14–18 December UTC. The new database contains all 882 AppIDs from the separate US released-game query for those dates. An independent GetItems check matched the stored tag sets on all 18 sampled AppIDs, including ten recently dated releases. For a released-game shortlist, filter Steam statuses to `released_us` and `early_access_us`. [Valve StoreBrowse service reference](https://steamapi.xpaw.me/IStoreBrowseService)

## Use the dataset

Use `recommendation_catalog` for released and Early Access games with recommendation features, and `analysis_games` for the complete canonical universe. The default cohort has **144,217 games** (143,779 Steam, 433 GOG and 5 Epic). `analysis_store_links` retains all 221,280 original listings and both the original and resolved game IDs. `analysis_terms` deduplicates terms per canonical game. `analysis_feature_provenance` retains the observed listing and source for each feature. Both views take Steam features only from the Steam listing when a game has an accepted Steam match.

The canonical layer distinguishes documented non-Steam alternatives, historical Steam availability, no known Steam match, unresolved Steam candidates and reviewed related Steam editions. A candidate or a shared game family does not merge editions. The default cohort excludes unresolved Steam overlaps, related editions, unresolved non-Steam duplicates and reviewed non-standalone products. Epic product metadata and dates alone do not establish that a game is playable. Published Epic cases with independent availability evidence and useful features can enter the default cohort.

The targeted Epic pass checked 90 listings without observed descriptions or known Steam matches and verified 11 descriptions by exact offer ID. Five reviewed Epic store pages supplied native genres. Publisher evidence links The Last of Us Part II Remastered and The Falconeer: Revolution Remaster to their existing Steam rows in the analysis layer. Earlier Falconeer and Yooka-Laylee editions remain separate. [PlayStation PC storefront links](https://www.playstation.com/en-us/games/the-last-of-us-part-ii-remastered/the-last-of-us-part-ii-remastered-pc/) · [Wired Productions release note](https://wiredproductions.com/game-news/the-falconeer-revolution-remaster-takes-flight/) · [Playtonic Definitive Edition announcement](https://www.youtube.com/watch?v=b9_LPM4Enfs)

To reproduce this layer after rebuilding the base catalogue, run `python dataset/nonsteam.py` for the bounded Epic collection, `python dataset/finalize.py` for the Steam-first views, and `python dataset/explore.py` for the analysis. The finalizer can reuse the cached Epic responses without network access. `data/games.analysis-metrics.json` records these cohorts.

Open the SQLite database with Python or a SQLite browser. Use `recommendation_features` for normalized genre, tag and category terms. With `feature_status = 'description'`, use descriptive text from a listing as a fallback. `identity_only` records remain available for lookup. `game_aliases` resolves listing-based game handles to the current canonical ID.

```sql
SELECT g.game_id, g.title, l.store, l.url, f.term
FROM recommendation_catalog AS g
JOIN analysis_store_links AS l USING (game_id)
JOIN analysis_terms AS f USING (game_id)
WHERE l.store = 'gog' AND f.kind = 'genre' AND f.term = 'strategy'
ORDER BY g.title
LIMIT 10;
```

| Relation | Contents |
| --- | --- |
| `games` and `listings` | Canonical identities and storefront details. Listing IDs are `steam:<appid>`, `gog:<product-id>` and `epic:<offer-id>`. Canonical game handles prefer an attached Steam listing ID, then GOG, then Epic. Epic records without a direct product path use a store search link. Steam records checked against the live catalog have an `observed_at` timestamp and a region-specific release status. |
| `features` and `recommendation_features` | Observed labels with sources, normalized terms and a deduplicated game-level view. |
| `identity_matches`, `match_candidates` and `listing_aliases` | Applied source-backed links, unapplied possible matches and internal IDs retained for recovered GOG base-game listings. Title-only agreement stays in the review queue. A link is withheld when it would put two listings from the same store in one group. |
| `inferred_feature_sources` and `inferred_recommendation_features` | Optional low-confidence suggestions for Epic listings without enough metadata. They require a single other game group with the same normalized title and use that group's verified terms. These suggestions do not merge game identities or appear in the default feature view. |
| `sources` | Input URLs, pinned revisions where available and SHA-256 fingerprints. Descriptions, review counts, feature rows and applied identity links identify their source. |

Store membership reflects the dated inputs. Visibility, trading region, release stage and ability to purchase can vary. A single-store group records the available evidence and does not establish exclusivity. Null dates, descriptions and review counts indicate missing evidence. Steam's current counts come from its filtered store summary where supplied. Earlier sources use different counting rules.

## Inputs

The live Steam pass ran 10:33–10:45 UTC on 18 December 2026. Its 209 pages returned 208,645 distinct requested AppIDs and 208,643 exact game responses, with no duplicate IDs across the pages. Valve's reported count rose from 208,637 to 208,645 over the pass, so the snapshot spans a collection window. A separate release-date query for 14–18 December returned the same 882 game AppIDs in the US and Australian storefront contexts. That check covers this release window only.

- Steam uses the December 18 US game catalog returned by Valve's StoreQuery service. It includes listed upcoming games. A recent-release query cross-checks the US and AU stores and fills gaps found in the main pass. The December 15 game-only IStoreService mirror preserves older IDs absent from the live pass as `mirror_only`. Fronkon's December 13 CSV and the December 17 Game Gauntlets export supply genres and metadata fallbacks. Live English tags and categories take precedence when available. The collector reads metadata in batches of 1,000, checkpoints its work and stops on throttling. [Steam Web API overview](https://partner.steamgames.com/doc/webapi_overview) · [StoreQuery schema](https://github.com/SteamDatabase/Protobufs/blob/master/webui/service_storequery.proto) · [Steam mirror](https://github.com/jsnli/steamappidlist/tree/df4b04ea116489cc5fb6ed30b800bfbf717d298e) · [Fronkon revision](https://huggingface.co/datasets/FronkonGames/steam-games-dataset/tree/6acd6844251afcc943146b3c8d482c9e571062fd) · [Game Gauntlets snapshot](https://github.com/leinstay/steamdb/releases/tag/2026-12-17)
- GOG uses the December 18 GOGDB archive and reads only product records. The build includes game records marked default or early access and excludes coming-soon records, DLC, dependents and flagged components. A pack qualifies when it contains precisely one unlisted game with the same title and that game has only one qualifying pack. This preserves cases like Cyberpunk 2077's Base Edition. Native genres, tags and features come from the archive. [GOGDB data notes](https://www.gogdb.org/moreinfo) · [December 18 archive](https://www.gogdb.org/backups_v3/products/2026-12/gogdb_2026-12-18.tar.xz)
- Epic uses the December 13 Ephellon snapshot for offer IDs, titles, links and platform labels. The 2022 CC BY 4.0 research dataset by Samuel de Souza Gomes and Alexandre Magno Sousa adds historical fields where both the offer UUID and normalized title match. Current descriptions and creators take precedence where Epic's own product content returns the same offer ID. Some games also receive Wikidata genres or share features through matched Steam and GOG listings. Public egdata and the storefront GraphQL endpoint returned HTTP 403 during source selection. [Epic bulk snapshot](https://github.com/Ephellon/game-store-catalog/tree/76bd3362a0514ba31c5b64c27cf4815d50c570f4/epic) · [Epic Games Store Dataset](https://zenodo.org/records/7606569) · [First-party product content example](https://store-content.ak.epicgames.com/api/en-US/content/products/alan-wake-2)
- Wikidata links must state the relevant store IDs and resolve uniquely. Edition markers must also agree. Game Gauntlets links require exact normalized titles and extant Steam/GOG IDs. Additional matches require a unique exact normalized title per store, a shared developer, release dates within 31 days and compatible publishers where both records have one. The evidence field distinguishes these matches from explicit ID crosswalks. [Wikidata identifiers](https://www.wikidata.org/wiki/Wikidata:WikiProject_Video_games/Properties/identifiers) · [Game Gauntlets provenance](https://github.com/leinstay/steamdb#schema)

Raw source snapshots and the SQLite database stay local. The browser index contains normalized features, game identifiers, titles, store and artwork links, and numeric statistics. The Epic snapshot repository has no declared license, and upstream sources include publisher content with separate rights. [Epic snapshot repository](https://github.com/Ephellon/game-store-catalog) · [Game Gauntlets license and credits](https://github.com/leinstay/steamdb#license-and-credits)

## Rebuild and verify

```powershell
python dataset/build.py
python -m unittest discover -s dataset -v
```

The builder uses the Python 3.10+ standard library and needs no API key. A cold build downloads about 700 MB into `data/cache/`. Use `python dataset/build.py --offline` to rebuild using the cached bytes. Cold builds may retrieve newer Wikidata or storefront responses because those sources lack pinned releases. Compare fingerprints in `sources` for exact reproducibility. The built database replaces the previous file after integrity and foreign-key checks pass.

Run `python dataset/refresh_steam.py --country US` to collect a new live Steam snapshot. The builder uses the most recent completed US snapshot in the cache or a path supplied with `--steam-live`. To add a recent cross-check, run the collector with `--recent-from` and `--recent-before` in UTC date format for US and AU on the same day. The full refresh takes several minutes. It downloads metadata and does not fetch artwork or game files.
