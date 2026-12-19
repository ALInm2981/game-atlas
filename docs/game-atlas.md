# Game Atlas

The repository includes a ready-to-serve index. To regenerate it from a local database, run these commands with Python 3.10 or later.

```powershell
python -m recommender build
python -m recommender.export_site
python -m http.server 8123 --bind 127.0.0.1 --directory site
```

Open [Game Atlas](http://127.0.0.1:8123/) in a recent browser. If the recommender index already exists and matches the database, start with the export command. The export currently writes about 15 MB to the `site/catalog/` directory. Steam review reception and GOG and Epic artwork URLs are sourced from the local snapshot caches when available. The map loads remote artwork from the storefronts and uses a title if an image is missing. Names, scores, explanations and map controls work once the local catalog has loaded, even when the artwork hosts are unreachable.

Search by title, Steam AppID, listing ID, or canonical game ID. Enter adds the highlighted game, and Shift + Enter replaces the selection. Click a node to visit the store, Shift + click to replace the selection, or Ctrl/Cmd + click to add it. Use the minus, recenter and plus buttons for keyboard-accessible view controls. The first visit starts with an empty map. The browser saves settings and selected games. A refresh also restores the unfinished query in the current tab. Algorithm and card display are in Settings.

The slider applies an inclusive maximum distance of `1 − similarity`. For multiple selections, the map uses the mean similarity to the selected games under the chosen scoring model, treating zero overlap with an individual selection as zero similarity. Hover for review counts, reception, audience estimates and shared tags or genres. All four browser scorers use the same sparse index as the Python engine. The map supports up to eight selected games. The slider snaps to distinct match distances, with finer steps near the closest games. Each selection and scoring model has its own thresholds. The saved slider position selects the corresponding step on a new map. Each wider stop retains earlier games and fits the expanded set on screen. Stops end at a complete distance tier within the 180-recommendation budget. If the first tier alone exceeds that budget, the map reports the tie and displays the first 180. The worker computes pairwise similarities using the chosen scoring model and orders recommendations by average-link hierarchical clustering. Dashed lines connect the two groups at each merge.

Size uses the midpoint of the estimated owner range from the cached Fronkon snapshot. Missing, zero, or implausibly low ranges (fewer owners than reviews) and snapshots with zero reviews where newer reviews exist fall back to a rough review-based estimate. The exporter learns the median owners per review for four review-count bands starting at 100, 1,000, 10,000 and 100,000 reviews, using ranges with positive lower bounds. It interpolates the multipliers in log space and holds them constant beyond the band centres. Games without either source have minimum size. These figures approximate audience size, not concurrent players. Selected games use the same audience-based diameter as recommendations. Review sentiment never affects diameter. Low-audience games shrink further on dense maps.

Drag a recommendation through other cards to push them aside. Release it to let it drift home. The map has no screen-edge boundaries. Drag a selected game to pull its neighbours behind it. The anchor pushes cards in its path and the others ease toward their new resting positions. For multiple selections, shared games follow each anchor in proportion to their similarity. Drag empty space to pan to off-screen cards. Use Recenter to reset positions. Adding games keeps existing pins. Use the + on a recommendation to include it in a blend. Use the toolbar to switch between animation and Performance mode. Water wake can be toggled independently in Settings. The pointer disturbs a simulated water surface that scales with the cards. Gentle motion adds a slow shared current. Reduced motion disables these effects. With sound enabled, collisions mix two ceramic tones. Their pitches depend on each card’s size before zoom and their loudness depends on impact strength. Dense maps batch connections on a canvas. Zooming resizes the artwork and requests a higher resolution Steam capsule when available.

The `site/` directory is the static site root. All asset paths are relative, so it can also be served under a project path. A host needs no Python runtime. See [data sources and credits](dataset.md#inputs).

## Verify

With Node.js 22 or later and the exported catalogue available:

```powershell
node recommender/test_site.mjs
python -m unittest recommender.test_engine
```


## Atmosphere and controls

The Performance mode switch snaps cards to their calculated positions, stops animation and collision detection, releases the water simulation buffers, simplifies the rendering and trims the score cache. Search, scoring, zoom, drag and selection remain available. Your browser saves the switch setting. A new browser with reduced motion enabled starts in Performance mode.

Hover or focus the speaker for volume and click it to mute. Ambient chimes and Water sounds can play in both modes when sound is enabled. The app plays short groups of synthesized ceramic taps and water sounds. Pointer wakes add a little extra water sound in animated mode. A collision plays two size-dependent strikes 26 ms apart, with independent stereo positioning and a 5.2-second room impulse. A pair must move clear of the rebound zone and wait at least 650 ms before another impact can trigger a bounce or sound. Each strike skips the five most recently used recordings and chooses among the four closest remaining size matches. Freely drifting cards rebound, while the pointer holds a dragged or hovered card in place.

### Audio provenance

Run `python tools/sound_bank.py` to synthesize the 17 ceramic strikes and three water sounds in `site/ceramics.wav`. Each strike combines a short tap with decaying resonances. The water sounds use overlapping, rising tones.

Fireflies appear only around cards with at least 70% positive reviews. Mixed reviews (40–69%) have shallow dark notches and negative reviews (below 40%) have deeper ones. Cards without ratings have neither. Hover for the positive and negative percentages. The water picks up colour and direction from nearby artwork.
