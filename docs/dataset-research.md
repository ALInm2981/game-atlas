# Steam recommender dataset research

18 December 2026

The subsequent dataset refresh verified batched Steam tags directly through Valve's StoreQuery service and used that source for the live catalog. See [the dataset guide](dataset.md) for the implemented sources and coverage.

Use the pinned **FronkonGames CSV** to bootstrap catalog metadata. Use **Valve's store catalog** to decide which app IDs are eligible and **SteamCMD/PICS** as the candidate source for missing or stale tags. Keep a genre, category and description fallback so released games can be recommended when no verified tag set is available.

## What the snapshots cover

| Fronkon cohort | App IDs | Nonempty tags |
| --- | ---: | ---: |
| All rows | 155,369 | 83,736 (53.9%) |
| 2023 release date | 14,580 | 9,779 (67.1%) |
| 2024 release date | 19,997 | 12,569 (62.9%) |
| 2025 release date | 24,832 | 5,961 (24.0%) |
| 2026 release date | 33,026 | 372 (1.1%) |

The 2026 rows have 32,918 nonempty genres, 32,911 nonempty categories and 32,840 descriptions. This is a viable content fallback even before recovering tags. These are snapshot counts grouped by the release-date field. For eligibility, verify app type independently. The dataset card describes published games, yet 8,208 names match the audit's playtest, demo or dedicated-server heuristic. The snapshot includes Black Dragon Mage Playtest (2539430). [Pinned dataset card](https://huggingface.co/datasets/FronkonGames/steam-games-dataset/blob/6acd6844251afcc943146b3c8d482c9e571062fd/README.md) · [Steam's app catalog](https://partner.steamgames.com/doc/webapi/IStoreService#GetAppList)

The December 13 revision followed frequent updates, including December 5 and 6. Only 21,581 rows have a `Last updated` timestamp and the revision date gives no field-level freshness guarantee. The CSV is about 534 MB and exposes comma-separated tag names. The JSON is about 1.09 GB and preserves SteamSpy vote counts where available, with both empty lists and count dictionaries present in the inspected prefix. Prefer CSV for this audit and a metadata bootstrap. The shared scraper and converter establish common provenance, and the JSON check was limited to the prefix. [Publication history](https://huggingface.co/datasets/FronkonGames/steam-games-dataset/commits/main) · [CSV converter](https://github.com/FronkonGames/Steam-Games-Scraper/blob/main/ConvertToCSV.py)

Of the existing GameFinder export's 73,746 distinct AppIDs, 4,377 are absent from Fronkon. Of the ML export's 111,452 IDs, 6,797 are absent, including 4,402 that had tags. Another 73 tagged ML IDs are present with blank Fronkon tags. GameFinder stores genres, tags and categories in a combined field, so its historical Steam-tag coverage is unknown. Preserve the ML tags as historical evidence, with eligibility checked against current listings before using legacy-only IDs.

## Why the tags go missing

In Fronkon, **71,625 of 71,633 blank-tag rows also have zero recorded reviews**. Across all releases, 540 of 72,165 zero-review rows have tags, versus 83,196 of 83,204 rows with recorded reviews. This relationship is confounded by the collector. The scraper obtains both fields from SteamSpy and can default `positive`, `negative` and `tags` together when enrichment is skipped or fails. On refresh it can reuse previous values. Valve requires at least five tags before launch, recommends up to 20, and lets developers and the community influence rank. Low player engagement can affect votes, but a blank snapshot row and its recorded zero cannot establish low engagement. [Fronkon collector](https://github.com/FronkonGames/Steam-Games-Scraper/blob/main/SteamGamesScraper.py) · [Valve's Steam Tags guide](https://partner.steamgames.com/doc/store/tags)

The live audit drew six AppIDs from each blank-tag year (2025 and 2026), six 2026 tagged controls, and six tagged legacy IDs absent from Fronkon. Each group used a fixed AppID hash to rank the sample. Named examples were separate. The small sample tests possible causes and source behavior. It gives no catalog-wide recovery estimate.

PICS returned tags for **12/12** sampled blank-tag rows, with 9–20 tags apiece. All 12 returned as released games. Current SteamSpy recovered only 2/12. PICS also returned tags for 6/6 tagged controls. Among six historically tagged IDs absent from Fronkon, PICS returned three with no common metadata, two with type `Application`, and one with type `Game`. That game, Shadow Arena, is retired from the store despite having a released state and 20 PICS tags. These findings show why metadata coverage and recommendation eligibility need independent checks. [Shadow Arena publisher announcement](https://store.steampowered.com/oldnews/?appgroupname=Shadow+Arena&appids=1226470&feed=steam_community_announcements) · [SteamDB retirement status](https://steamdb.info/app/1226470/info/)

Valve's review service returned **zero for 3/12** sampled blanks, **1–9 for 3/12**, and **10–99 for 6/12**. The three games with zero reviews still had 17–20 PICS tags. In the named checks, Slay the Spire 2, Resident Evil Requiem and Forza Horizon 6 each had blank Fronkon and live SteamSpy tags, 20 PICS tags and over 100,000 reviews from Valve. Reviews are an engagement proxy and totals depend on filters and time. For the freshness check, Defilade launched on 15 December after the Fronkon snapshot, had 18 PICS tags and 3,304 reviews, and had zero tags from SteamSpy and Game Gauntlets. [Valve review API](https://partner.steamgames.com/doc/webapi/IUserReviewsService) · [Slay the Spire 2](https://store.steampowered.com/app/2868840/) · [Forza Horizon 6](https://store.steampowered.com/app/2483190/) · [Defilade](https://store.steampowered.com/app/5246700/)

## Source decision

| Source | Finding and role |
| --- | --- |
| **Valve IStoreService/GetAppList** | Official game-filtered AppID inventory. Supports pagination and incremental queries via `if_modified_since`. Requires a key and returned HTTP 403 without one. Use it to establish catalog membership, with metadata and tags sourced separately. [Steamworks documentation](https://partner.steamgames.com/doc/webapi/IStoreService#GetAppList) |
| **SteamCMD API** | The public third-party service provides ranked numeric `common.store_tags`, app type, release state and a change number without a key. The operator reports change-driven updates. Use it for targeted gaps and recent releases if load and terms are acceptable. Preserve numeric IDs and ranks. Steam's English tag lookup returned 429 names in a spot check. Valve added, removed and merged tags in May 2026, so store the vocabulary version and retain unknown IDs. [SteamCMD API](https://www.steamcmd.net/) · [English tag lookup](https://store.steampowered.com/tagdata/populartags/english) · [Valve tag update](https://store.steampowered.com/news/posts/?enddate=1779488939&feed=steam_) |
| **SteamSpy** | Useful for named tags and vote counts where present. The sampled bulk `all` response provides review and ownership fields but omits tags, so tag extraction requires per-app requests. SteamSpy reports daily updates and warns that ownership estimates in June 2025–November 2026 may repeat older values during recovery. Fronkon inherits its enrichment gaps. [SteamSpy documentation and recovery notice](https://www.steamspy.com/about) · [API](https://steamspy.com/api.php) |
| **Game Gauntlets** | The tested nightly 17 December release is a working 60.8 MB gzip download. Of 206,020 unique Steam IDs, 68,025 have tags. It overlaps 141,507 Fronkon IDs and fills 393 of its blank tag rows, including just 43 of 32,654 in 2026. Of 64,513 extra IDs, 136 have tags, and extra IDs still need eligibility checks. Use it for comparison or as a limited backfill candidate after reviewing reuse rights. [Pinned release](https://github.com/leinstay/steamdb/releases/tag/2026-12-17) · [Schema and licensing](https://github.com/leinstay/steamdb#license-and-credits) |

Keep the last verified tag set on transient failure. If current tags cannot be retrieved, reuse historical tags when available and keep their source and age. Otherwise use official genres and categories plus description features. Track a successful empty response, absent app metadata and request failure separately. Current Steam Store visibility, region and age gates can differ from client metadata. SteamDB has no public API and asks projects to use alternative data sources. [SteamDB data access guidance](https://steamdb.info/faq/)

Before publishing or relying on hosted enrichment at scale, verify upstream rights and provider capacity. Fronkon's card declares MIT. Game Gauntlets identifies GPL-3.0 and flags third-party and publisher rights. Follow Steam Web API terms for official access and confirm any separate permissions that cover storefront automation or reusing descriptions, images and other creative material. [Fronkon license metadata](https://huggingface.co/datasets/FronkonGames/steam-games-dataset) · [Game Gauntlets credits](https://github.com/leinstay/steamdb#license-and-credits) · [Steam Web API Terms](https://steamcommunity.com/dev/apiterms) · [Steam Subscriber Agreement](https://store.steampowered.com/agreement/)

## Reproduce

From the repository root, run the standard-library audit to emit JSON summaries. The default checks the pinned Fronkon snapshot and both local legacy exports. `--bulk` adds the pinned Game Gauntlets comparison. `--live` checks the small named and deterministic samples against live providers, whose responses can change. The downloads are temporary. Reuse an existing copy with `--csv` or `--bulk-file`.

```powershell
python research/audit_steam_sources.py --bulk --live
```
