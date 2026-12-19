# Exploratory analysis

The default playable analysis cohort contains **144,217 games**, including **438 non-Steam additions**. The unit is the canonical game, with store links retained separately. The default cohort requires a released or Early Access observation and a genre, tag or description. It withholds unresolved Steam matches and reviewed related editions.

## Availability and missing features

| Primary store | Availability | Games | Has tags | Has genres | Neither | No description | No date |
| --- | --- | --- | --- | --- | --- | --- | --- |
| epic | epic availability unverified | 5,355 | 33 | 61 | 5,294 | 5,287 | 5,301 |
| epic | released | 5 | 2 | 5 | 0 | 0 | 2 |
| gog | early access | 6 | 6 | 6 | 0 | 0 | 0 |
| gog | non standalone or video | 3 | 3 | 3 | 0 | 0 | 0 |
| gog | released | 636 | 636 | 636 | 0 | 0 | 3 |
| steam | early access | 13,616 | 13,616 | 13,613 | 0 | 0 | 2 |
| steam | historical visibility unknown | 252 | 17 | 60 | 192 | 210 | 209 |
| steam | released | 130,178 | 130,155 | 130,060 | 20 | 46 | 49 |
| steam | upcoming | 64,739 | 64,736 | 62,794 | 2 | 60 | 45,926 |

| Primary store | Ready games | Early Access | Has tag | Has genre | Description only |
| --- | --- | --- | --- | --- | --- |
| epic | 5 | 0 | 2 | 5 | 0 |
| gog | 433 | 4 | 433 | 433 | 0 |
| steam | 143,779 | 13,616 | 143,771 | 143,673 | 5 |

Steam’s upcoming rows often already have rich metadata. Using feature presence or date presence as a release filter would put unreleased games into the playable cohort. Keep Epic availability unknown where current store availability lacks evidence. Source differences also matter for popularity. Among eligible Steam games with a recorded review total, the median is **13** and the 90th percentile is **402**. The top 1% account for **78.1%** of the recorded reviews. A global threshold or a dominant popularity score would concentrate recommendations.

## How much the labels tell us

| Primary store | Distinct genre/tag terms | Terms in ≤4 games | Median terms per game | 90th percentile |
| --- | --- | --- | --- | --- |
| epic | 24 | 24 | 6 | 7 |
| gog | 207 | 59 | 10 | 16 |
| steam | 483 | 23 | 21 | 24 |

| Primary store | Common genres | Common tags |
| --- | --- | --- |
| epic | adventure (40.0%), gacha game (40.0%), rpg (40.0%), shooter (40.0%), action (20.0%) | multiplayer (40.0%), single player (40.0%), co op (20.0%) |
| gog | adventure (32.8%), action (31.9%), strategy (25.4%), role playing (16.4%), arcade (12.7%) | classic (69.5%), action (33.7%), adventure (32.1%), strategy (25.2%), fantasy (24.9%) |
| steam | indie (72.1%), casual (45.8%), action (38.9%), adventure (37.8%), simulation (23.0%) | singleplayer (69.2%), indie (58.3%), casual (48.7%), action (40.2%), adventure (39.1%) |

The strongest Steam–GOG prevalence contrasts below require at least 300 Steam and 20 GOG observations. They measure vocabulary and selection differences, including how each storefront assigns tags, genres and editions. The small eligible Epic cohort supports no stable prevalence comparison.

| Kind | Term | Steam prevalence | GOG prevalence | Log₂ GOG/Steam |
| --- | --- | --- | --- | --- |
| tag | classic | 1.0% | 69.5% | +6.07 |
| tag | real time | 0.4% | 11.1% | +4.84 |
| tag | science | 1.0% | 12.7% | +3.64 |
| tag | fighting | 1.0% | 7.9% | +3.00 |
| tag | turn based | 1.8% | 13.9% | +2.93 |
| tag | casual | 48.7% | 7.6% | -2.67 |
| tag | indie | 58.3% | 11.1% | -2.40 |
| tag | pixel graphics | 17.9% | 4.6% | -1.95 |

## Cross-store quality

| Comparison with Steam | Linked games with labels on both sides | Median Jaccard | Zero overlap |
| --- | --- | --- | --- |
| epic | 945 | 0.09 | 287 |
| gog | 5,533 | 0.47 | 3 |

The overlap score compares normalized genre and tag names from the original listings, ignoring label kind. The recommendation view uses Steam’s own labels for accepted Steam matches, so coverage from richer or different storefront vocabularies does not change the Steam representation.

| Steam relationship | Canonical games | Has labels | Has description | Other-store match candidate |
| --- | --- | --- | --- | --- |
| documented alternative | 5 | 5 | 5 | 0 |
| historical steam release | 1 | 1 | 1 | 0 |
| no known steam match | 1,795 | 477 | 484 | 27 |
| related steam edition | 6 | 6 | 6 | 0 |
| steam linked | 208,785 | 208,571 | 208,469 | 4,332 |
| unresolved steam candidate | 4,198 | 222 | 222 | 51 |

**1,265** linked games with at least two recorded store dates have dates at least a year apart. Store fields can describe an original release, a port, a relisting or a different edition. Examples need source review before dates are used as training features.

| Game | Earliest recorded date | Latest recorded date | Days apart |
| --- | --- | --- | --- |
| Ultima™ V: Warriors of Destiny | 1985-06-15 | 2026-11-05 | 15,118 |
| Ultima™ VI: The False Prophet | 1985-06-15 | 2026-11-05 | 15,118 |
| Solo Flight | 1983-01-17 | 2022-01-21 | 14,249 |
| Infiltrator | 1986-01-01 | 2023-03-23 | 13,595 |
| Wargame Construction Set | 1986-10-01 | 2023-12-19 | 13,593 |

A storefront game type also included a documentary and two installs of a mod that requires a separate base game. The audit keeps those records in the inventory and out of the default playable catalog. Unconfirmed title variants with recognized edition suffixes enter the review queue. [GOG documentary listing](https://www.gog.com/en/game/double_fine_adventure) · [GOG mod requirements](https://www.gog.com/en/game/fallout_london_oneclick_edition)

## Recommendations for modeling

- Start with the released and Early Access cohort. Evaluate Steam and non-Steam recommendations separately and keep the small Epic cohort visible in qualitative checks. Unknown Epic availability stays outside the default shortlist.

- Keep genre, descriptive tags and store capabilities as distinct feature groups. Downweight ubiquitous terms and audit terms seen only a handful of times. Use descriptions for sparse rows, with source-specific evaluation before combining different store vocabularies.

- Keep popularity optional and compare within Steam cohorts. Treat unknown reviews and date fields as missing. Use current release-status evidence to define eligibility and investigate large date disagreements first.

- Split evaluation by canonical identity. Hold out related editions and unresolved overlaps together where possible so one work cannot appear on opposite sides of the split. Inspect a separate non-Steam candidate queue before broadening the default playable list.

Rebuild this report with `python dataset/explore.py`. See the [dataset guide](dataset.md) for the canonical views and their source boundaries.
