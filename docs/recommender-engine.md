# Recommender engine

## Frozen evaluation protocol

The query set in `recommender/queries.json` was frozen before measuring model results. It pins the SQLite file by SHA-256 and uses the full `recommendation_catalog` as the candidate population. The seed selects up to ten games in each Steam review band, cycling through release stage, recent versus earlier release, and label coverage. The remaining anchors include named gameplay cases, six deterministically selected GOG-only games and every eligible Epic-primary game. Development and held-out folds alternate within each review band. Named Portal and Hades families share a fold. Exact normalized title duplicates and named alternate editions are excluded in evaluation. Canonical IDs already collapse confirmed alternate store listings. Unverified title matches and unreviewed edition families may still occur.

All four variants use the same tag and genre projection. Features retain their tag or genre kind. If the exact normalized label occurs in both kinds on a game, its genre receives the single contribution. Binary cosine uses weight 1. IDF cosine uses `min(4, 1 + log((N+1)/(df+1)))` and L2 normalization. The rank variant multiplies that weight by a linear boost from 1.15 at rank 1 to 1 at rank 20. Equal upstream Steam weights share the first rank in their tied block. Unknown tag IDs preserve their original positions. GOG/Epic terms, genres and Steam tags without validated rank data have a neutral multiplier. Weighted Jaccard uses the same capped IDF and divides shared weight by the weight of the union. Similarity uses positive overlaps only, regardless of threshold.

Evaluate top 10 over every eligible candidate using description agreement as an independent-field proxy. The index never reads descriptions. Compare sparse binary word vectors from storefront descriptions, discarding stopwords and title tokens, excluding common terms, and applying capped corpus IDF. The average cosine over top results rewards shared gameplay wording, although setting, marketing language and store/language effects can also contribute. Descriptions and tags may have shared authorship or vocabulary and related releases can share text. This diagnostic measures neither hand-judged gameplay relevance nor user preference. Compare agreement to a deterministic random full-catalogue baseline per query. Report returned result coverage, aggregate distinct results, intra-list feature dissimilarity, Steam review bands, strict cross-primary-store outcomes, and no-result rates at thresholds 0, 0.35, 0.60, 0.85. Diversity and exposure are diagnostics. Favor a simple weight rule when development description agreement differs by less than 0.005 absolute. Otherwise favor the stronger development proxy while checking cross-store cases and other diagnostics. Report held-out and cross-store results as checks after choosing.

Archived Ward comparison uses the intersection of current eligible Steam-primary AppIDs and archived leaves. Each archived query follows its actual ancestor traversal, caps the new members before sorting by estimated owners, and only then filters to the shared cohort. Each modern scorer retrieves over the same restricted candidates. Historical metadata, store coverage and the original cap still differ, so use the results as a directional comparison.

## Run locally

Use Python 3.10 or later from the repository root. The recommender uses the standard library and reads the existing database and its cache. Running the build with `--no-tag-ranks` makes Steam tag weights neutral in the rank variant. Cache files missing from the pinned source hashes also yield neutral weights. Generated files live under the ignored `data/recommender/` directory.

```powershell
python -m recommender build
python -m recommender query 413150 --min-score 0.65 --limit 10
python -m recommender query "Stardew Valley" --store gog --min-score 0 --json
python -m recommender query game:steam:413150 --model jaccard --min-score 0
python -m recommender.evaluate
python -m unittest recommender.test_engine
python -m unittest discover -s dataset
```

Name matching is exact after Unicode normalization and case folding, and duplicate titles prompt for a canonical ID. The score is content similarity on a 0–1 scale. Lowering the inclusive minimum retains the previous result order up to the requested limit. Equal scores use canonical game-ID order. The list omits the anchor and contains only games with positive feature overlap. The explanation lists up to five shared features ordered by their additive contributions to that score. Game records identify the primary store. The five eligible games without tags or genres remain addressable and return an insufficient-feature status.

The evaluation writes `metrics.json`, `blind-judgments.csv` and `private-rankings.json`. Give reviewers the CSV with pair IDs, titles and storefront URLs. The CSV order is shuffled within anchor and omits rank, features, score and review counts. Reviewers can use descriptions, manuals or footage and grade pairs `0` unrelated, `1` broad genre or theme, `2` shared core gameplay, `3` close alternative, or `NA` for insufficient information. Save the edited CSV separately and keep the ranking key private until review is complete. Use more than one independent reviewer on a subset, and reconcile disagreements before scoring a single combined file. Run `python -m recommender.score path/to/completed.csv` for pooled nDCG@10, P@10 and paired family bootstrap intervals. It treats missing grades as zero gain within the scope, skips nDCG when the scope's ideal gain is zero, and skips P@10 for unreviewed scopes. P@10 counts grades 2–3 and always divides by ten. The scorer reports judged coverage and the number of queries with a judged relevant result.

## Static index format

The versioned index consists of a JSON manifest, game and term metadata, and two sparse relations encoded as little-endian unsigned 32-bit values. A later client can fetch the pieces as binary buffers and use typed arrays.

| File | Layout |
| --- | --- |
| `manifest.json` | Format version, database SHA-256, dimensions, file lengths, IDF cap, rank boost lookup table and game column order |
| `games.json` | Rows indexed by position in ascending canonical game-ID order, including the primary storefront URL |
| `terms.json` | Rows `[kind, normalized_text, label]` indexed by term ID |
| `aliases.json` | Nonprimary listing ID to `[game_index, title]` |
| `game-offsets.u32` | One offset per game followed by the total number of features |
| `game-features.u32` | Packed `(term_id << 5) | rank` values for each game's features |
| `term-offsets.u32` | One offset per term followed by the total number of postings |
| `term-postings.u32` | Packed `(game_index << 5) | rank` values for each term's postings |

Rank 0 is neutral. The posting count for each term is its document frequency. Use the forward relation for norms and explanations and the inverted relation for exact retrieval. Python rounds scores to 12 decimal places before the threshold and deterministic tie break. No precomputed neighbor lists or lossy score quantization are used. Store URLs and metadata carry the dataset's upstream publishing constraints. The benchmarks below cover the Python implementation.

## Results on the December 18 snapshot

The map and Python engine default to **weighted Jaccard**. The map uses distance = 1 minus similarity. All four development proxy means fell within the predeclared 0.005 band, so the evaluation used binary cosine as its baseline. Binary had the lowest held-out latency and the broadest coverage for forced cross-primary-store searches at 0.35. Capped IDF remains available as `--model idf` and gave slightly higher held-out description agreement and more varied lists. The rank boost added cost and yielded essentially the same held-out agreement as IDF. Jaccard scored best on the development proxy and had substantially fewer results at the same numeric threshold because its score distribution is lower.

| Model | Development agreement | Held-out agreement | Held-out diversity | Held-out no-result at 0 / .35 / .60 / .85 | Held-out median / p95 |
| --- | ---: | ---: | ---: | --- | --- |
| Binary cosine | .0552 | .0542 | .524 | 3 / 3 / 3 / 27 of 39 | 134 / 163 ms |
| Capped-IDF cosine | .0546 | .0574 | .546 | 3 / 3 / 6 / 29 of 39 | 137 / 173 ms |
| Rank-weighted cosine | .0561 | .0574 | .547 | 3 / 3 / 6 / 28 of 39 | 152 / 203 ms |
| Weighted Jaccard | .0570 | .0567 | .536 | 3 / 3 / 22 / 36 of 39 | 143 / 176 ms |
| Random full-catalogue | .0080 | .0076 | .903 | | |

The 34 development, 39 held-out and 11 cross-store anchors all use the same 144,217-game catalogue. Binary produced ten suggestions for all 34 development anchors and for 36 of 39 held-out anchors. Its held-out results covered 347 distinct games in 360 slots. Of those slots, 231 went to Steam games with fewer than 100 reviews, and 23 went to games with at least 10,000. The review-stratified anchors intentionally span head and tail games, so these counts describe this test mix. Diversity is the average pairwise binary-feature Jaccard distance inside a result list.

Binary returned cross-primary-store results at 0.35 for 10 of 13 named Steam anchors, all six GOG anchors and four of five Epic anchors. IDF returned results for seven, six and three, respectively. In unconstrained retrieval the 73 Steam anchors produced only Steam-primary results in their top ten. The 11 GOG/Epic anchors yielded 56 Steam, 53 GOG and one Epic result with binary. Primary-store labels distinguish the feature source and can omit stores that carry a linked release. The strict cross-store sample is small and the label vocabularies differ substantially.

| Shared Ward cohort | Ward | Binary | Capped IDF | Rank weighted | Weighted Jaccard |
| --- | ---: | ---: | ---: | ---: | ---: |
| Development description agreement, 17 anchors | .0326 | .0356 | .0365 | .0366 | .0384 |
| Held-out description agreement, 22 anchors | .0397 | .0446 | .0497 | .0477 | .0471 |

Ward shared-cohort replay matched 66,827 of 73,746 archived leaves and returned ten results for all 22 held-out shared anchors. Modern scoring returned ten for 21, with one poorly labeled anchor returning none. Description agreement is conditional on an anchor and at least one suggested candidate having usable text. The Ward held-out mean uses 21 anchors and the modern means use 20. Ward gave 37 of 220 held-out result slots to games with at least 10,000 Steam reviews, compared with 20 of 210 for binary. Its ancestor and owner-ordering strategy can still surface useful games.

- **Hades** returned Hades II, SWORN and Wraithbinder. Ward returned Wraithbinder, Hades II and Shadow of the Depth.
- **Stardew Valley** returned Clanfolk, Circadian City and Cornucopia. On its GOG-only list, the shared labels also surfaced survival and strategy titles with substantially different play. **Slay the Spire** surfaced Nadir and 2 Fights 2 Tight Spaces among GOG results but also found weak matches.
- **Portal 2** surfaced Solvimus and Portal alongside multiple Suicide Guy editions. Ward surfaced Portal, Q.U.B.E. and Quantum Conundrum. Edition crowding and incomplete duplicate resolution remain visible in the modern results. The GOG Warhammer 40,000: Dakka Squadron anchor surfaced its similarly named Steam Classic release, which the frozen identity data treats as a separate game.
- **Rocket League** surfaced Team Racing League and DESPOILER. **Alan Wake 2** had only broad overlap with titles such as GHOST PILOTS and Rainbow Six. Results like these illustrate how the source vocabulary can miss gameplay similarity.

The local build took 32.3 seconds and recovered ranks for 143,769 Steam games from 211 hash-verified pages. Two tagged Steam games used neutral rank weighting, and five catalogue games lacked tags and genres. The index contains 2,266,476 edges and occupies 40.05 MB raw or 14.04 MB when its seven payload files are individually compressed at gzip level 6. The local run took 70.9 seconds including loading, the database fingerprint check, model setup, comparison, description agreement and gzip measurement. Index load, fingerprint verification and all four normalization passes took 1.86 seconds combined with the files already present. Warm timings measure single-query sparse scoring and selection on this workstation without name lookup, explanations, rendering or downloading. A median held-out query visited about 389,000 postings, including repeat visits to games with multiple matching features.

The blind pool has 2,067 rows. Its grades are empty. The measured comparison is based on description agreement and qualitative inspection, with direct human gameplay relevance reserved for the judgment workflow.
