DROP VIEW IF EXISTS recommendation_catalog;
DROP VIEW IF EXISTS analysis_store_links;
DROP VIEW IF EXISTS analysis_games;
DROP VIEW IF EXISTS analysis_terms;
DROP VIEW IF EXISTS analysis_feature_provenance;
DROP TABLE IF EXISTS analysis_feature_counts;
DROP TABLE IF EXISTS analysis_identity;
DROP TABLE IF EXISTS analysis_membership;

CREATE TABLE analysis_membership (
    listing_id TEXT PRIMARY KEY REFERENCES listings,
    game_id TEXT NOT NULL REFERENCES games,
    original_game_id TEXT NOT NULL REFERENCES games
) WITHOUT ROWID;
INSERT INTO analysis_membership
SELECT l.listing_id, coalesce(s.game_id, l.game_id), l.game_id
FROM listings l
LEFT JOIN analysis_evidence e ON e.listing_id = l.listing_id AND e.relation = 'same_steam_release'
LEFT JOIN listings s ON s.store = 'steam' AND s.store_id = e.steam_appid;
CREATE INDEX analysis_membership_game ON analysis_membership(game_id, listing_id);

CREATE TABLE analysis_identity (
    game_id TEXT PRIMARY KEY REFERENCES games,
    primary_listing_id TEXT NOT NULL REFERENCES listings,
    steam_listings INTEGER NOT NULL,
    gog_listings INTEGER NOT NULL,
    epic_listings INTEGER NOT NULL,
    steam_scope TEXT NOT NULL,
    unresolved_other_store INTEGER NOT NULL
) WITHOUT ROWID;
INSERT INTO analysis_identity
WITH counts AS (
    SELECT m.game_id, sum(l.store = 'steam') steam, sum(l.store = 'gog') gog, sum(l.store = 'epic') epic,
           coalesce(max(CASE l.store WHEN 'steam' THEN l.listing_id END),
                    max(CASE l.store WHEN 'gog' THEN l.listing_id END),
                    max(CASE l.store WHEN 'epic' THEN l.listing_id END)) primary_id
    FROM analysis_membership m JOIN listings l USING (listing_id) GROUP BY m.game_id
), directed AS (
    SELECT left_id origin, right_id target FROM match_candidates
    UNION SELECT right_id, left_id FROM match_candidates
    UNION SELECT left_id, right_id FROM analysis_title_candidates
    UNION SELECT right_id, left_id FROM analysis_title_candidates
), candidates AS (
    SELECT origin.game_id, max(target_catalog.steam > 0) possible_steam,
           max(target_catalog.steam = 0) possible_other_store
    FROM directed d
    JOIN analysis_membership origin ON origin.listing_id = d.origin
    JOIN analysis_membership target ON target.listing_id = d.target
    JOIN counts target_catalog ON target_catalog.game_id = target.game_id
    WHERE origin.game_id <> target.game_id
    GROUP BY origin.game_id
), relations AS (
    SELECT m.game_id,
           max(e.relation = 'related_steam_edition') related_edition,
           max(e.relation = 'historical_steam_release') historical_release,
           max(e.relation = 'documented_alternative') documented_alternative
    FROM analysis_evidence e JOIN analysis_membership m USING (listing_id)
    GROUP BY m.game_id
)
SELECT c.game_id, c.primary_id, c.steam, c.gog, c.epic,
       CASE WHEN c.steam > 0 THEN 'steam_linked'
            WHEN r.related_edition THEN 'related_steam_edition'
            WHEN r.historical_release THEN 'historical_steam_release'
            WHEN p.possible_steam THEN 'unresolved_steam_candidate'
            WHEN r.documented_alternative THEN 'documented_alternative'
            ELSE 'no_known_steam_match' END,
       coalesce(p.possible_other_store, 0)
FROM counts c LEFT JOIN candidates p USING (game_id) LEFT JOIN relations r USING (game_id);

CREATE VIEW analysis_feature_provenance AS
SELECT m.game_id, f.kind, f.term, f.label, f.listing_id, f.source, s.url AS source_url
FROM features f JOIN analysis_membership m USING (listing_id)
JOIN analysis_identity i USING (game_id) JOIN sources s ON s.name = f.source
WHERE i.steam_listings = 0 OR i.primary_listing_id = f.listing_id
UNION ALL
SELECT m.game_id, f.kind, f.term, f.label, f.listing_id, 'reviewed Epic storefront', f.url
FROM analysis_reviewed_features f JOIN analysis_membership m USING (listing_id)
JOIN analysis_identity i USING (game_id) WHERE i.steam_listings = 0;

CREATE VIEW analysis_terms AS
SELECT game_id, kind, term FROM analysis_feature_provenance GROUP BY game_id, kind, term;

CREATE TABLE analysis_feature_counts (
    game_id TEXT PRIMARY KEY REFERENCES games,
    tags INTEGER NOT NULL, genres INTEGER NOT NULL, categories INTEGER NOT NULL
) WITHOUT ROWID;
INSERT INTO analysis_feature_counts
SELECT game_id, sum(kind = 'tag'), sum(kind = 'genre'), sum(kind = 'category')
FROM analysis_terms GROUP BY game_id;

CREATE VIEW analysis_games AS
SELECT i.game_id, l.title, l.store AS primary_store, l.listing_id AS primary_listing_id,
       i.steam_listings, i.gog_listings, i.epic_listings, i.steam_scope, i.unresolved_other_store,
       CASE WHEN e.relation = 'non_standalone_or_video' THEN 'non_standalone_or_video'
            WHEN l.store = 'steam' AND l.status IN ('released_us', 'released_au') THEN 'released'
            WHEN l.store = 'steam' AND l.status IN ('early_access_us', 'early_access_au') THEN 'early_access'
            WHEN l.store = 'steam' AND l.status LIKE 'coming_soon_%' THEN 'upcoming'
            WHEN l.store = 'steam' THEN 'historical_visibility_unknown'
            WHEN l.store = 'gog' AND l.status LIKE '%early-access' THEN 'early_access'
            WHEN l.store = 'gog' THEN 'released'
            WHEN e.relation IN ('documented_alternative', 'historical_steam_release') THEN 'released'
            ELSE 'epic_availability_unverified' END AS release_stage,
       l.release_date, coalesce(l.description, x.description) AS description,
       coalesce(s.url, x.source_url) AS description_source_url,
       CASE WHEN l.store = 'steam' THEN l.review_count END AS steam_reviews,
       CASE WHEN l.store = 'steam' THEN l.review_source END AS steam_review_source,
       coalesce(f.tags, 0) tags, coalesce(f.genres, 0) genres, coalesce(f.categories, 0) categories
FROM analysis_identity i JOIN listings l ON l.listing_id = i.primary_listing_id
LEFT JOIN analysis_feature_counts f USING (game_id)
LEFT JOIN analysis_epic_metadata x ON x.listing_id = l.listing_id
LEFT JOIN sources s ON s.name = l.description_source
LEFT JOIN analysis_evidence e ON e.listing_id = l.listing_id;

CREATE VIEW analysis_store_links AS
SELECT m.game_id, m.original_game_id, l.listing_id, l.store, l.store_id,
       l.title, coalesce(x.product_url, l.url) AS url, l.status, l.source, l.metadata_source, x.source_url
FROM analysis_membership m JOIN listings l USING (listing_id)
LEFT JOIN analysis_epic_metadata x USING (listing_id);

CREATE VIEW recommendation_catalog AS
SELECT * FROM analysis_games
WHERE release_stage IN ('released', 'early_access')
  AND (tags > 0 OR genres > 0 OR description IS NOT NULL)
  AND (steam_scope = 'steam_linked'
       OR (steam_scope IN ('documented_alternative', 'no_known_steam_match', 'historical_steam_release')
           AND unresolved_other_store = 0));
