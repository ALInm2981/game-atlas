const models = ["binary", "idf", "rank", "jaccard"];
const cache = new Map();
let cacheLimit = 14;
const byId = new Map();
let games, aliases, terms, offsets, forward, termOffsets, postings, weights, boosts, norms, titles;
let ready, lastRanking;

async function load(name, parse) {
  const response = await fetch(new URL(name, self.location));
  if (!response.ok) throw new Error(`Catalogue file unavailable (${response.status})`);
  if (!name.endsWith(".gz")) return response.json();
  // A static host may serve the stored gzip directly or decode it in transit.
  const bytes = new Uint8Array(await response.arrayBuffer());
  const body = bytes[0] === 31 && bytes[1] === 139
    ? await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"))).arrayBuffer()
    : bytes.buffer;
  return parse === "json" ? JSON.parse(new TextDecoder().decode(body)) : new Uint32Array(body);
}

function fold(title) {
  return title.normalize("NFKD").toLowerCase().replace(/\p{M}/gu, "")
    .replace(/ß/g, "ss").replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

async function initialize() {
  let manifest;
  [manifest, games, aliases, terms, offsets, forward, termOffsets, postings] = await Promise.all([
    load("catalog/manifest.json"), load("catalog/games.json.gz", "json"),
    load("catalog/aliases.json.gz", "json"), load("catalog/terms.json.gz", "json"),
    ...["game-offsets", "game-features", "term-offsets", "term-postings"]
      .map(name => load(`catalog/${name}.u32.gz`)),
  ]);
  if (manifest.site_version !== 1 || manifest.rank_bits !== 5 || games.length !== manifest.games
    || offsets.at(-1) !== forward.length || termOffsets.at(-1) !== postings.length
    || offsets.length !== games.length + 1 || termOffsets.length !== terms.length + 1) {
    throw new Error("Catalogue files are out of sync");
  }
  boosts = manifest.rank_boost;
  weights = terms.map((_, term) =>
    Math.min(manifest.idf_cap, 1 + Math.log((games.length + 1) / (termOffsets[term + 1] - termOffsets[term] + 1))));
  norms = Object.fromEntries(models.map(model => [model, new Float64Array(games.length)]));
  titles = games.map(([id, name], i) => {
    byId.set(id, i);
    let idf = 0, rank = 0, jaccard = 0;
    for (let position = offsets[i]; position < offsets[i + 1]; position++) {
      const feature = forward[position];
      const weight = weights[feature >>> 5];
      jaccard += weight;
      idf += weight ** 2;
      rank += weight ** 2 * boosts[feature & 31] ** 2;
    }
    norms.binary[i] = Math.sqrt(offsets[i + 1] - offsets[i]);
    norms.idf[i] = Math.sqrt(idf);
    norms.rank[i] = Math.sqrt(rank);
    norms.jaccard[i] = jaccard;
    return [i, fold(name)];
  });
  for (const [i, name] of Object.values(aliases)) {
    if (name !== games[i][1]) titles.push([i, fold(name)]);
  }
  return games.length;
}

function resolve(id) {
  const value = id.trim().toLowerCase().replace(/^game:/, "");
  const key = /^\d+$/.test(value) ? `steam:${value}` : value;
  return byId.get(key) ?? (Object.hasOwn(aliases, key) ? aliases[key][0] : undefined);
}

function editDistance(query, title) {
  let previous = Array.from({length: title.length + 1}, (_, i) => i);
  let beforePrevious;
  for (let q = 1; q <= query.length; q++) {
    const row = [q];
    for (let t = 1; t <= title.length; t++) {
      row[t] = Math.min(previous[t] + 1, row[t - 1] + 1,
        previous[t - 1] + Number(query[q - 1] !== title[t - 1]));
      if (q > 1 && t > 1 && query[q - 1] === title[t - 2] && query[q - 2] === title[t - 1]) {
        row[t] = Math.min(row[t], beforePrevious[t - 2] + 1);
      }
    }
    beforePrevious = previous;
    previous = row;
  }
  return previous[title.length];
}

function search(query) {
  const exactId = resolve(query);
  if (exactId !== undefined) return [games[exactId]];
  const text = fold(query).slice(0, 96);
  if (!text) return [];
  const tokens = text.split(" ");
  const prefix = [...new Set(text.slice(0, 4))];
  const hits = new Map();
  for (const [i, title] of titles) {
    let score = -1;
    if (title === text) score = 80;
    else if (title.startsWith(text)) score = 65;
    else if (title.includes(text)) score = 55;
    else if (tokens.length > 1 && tokens.every(token => title.includes(token))) score = 45;
    else if (text.length >= 4 && Math.abs(title.length - text.length) <= 2 + 22 * tokens.length) {
      let compare = title.split(" ").slice(0, tokens.length).join(" ");
      if (tokens.length === 1) compare = compare.slice(0, text.length + 1);
      if (Math.abs(compare.length - text.length) <= 2 && prefix.filter(letter => compare.includes(letter)).length >= Math.min(2, prefix.length)) {
        const edits = editDistance(text, compare);
        if (edits <= (text.length >= 8 ? 2 : 1)) score = 35 - edits;
      }
    }
    if (score < 0) continue;
    score += Math.min(7, Math.log10(1 + (games[i][2] || 0))) - Math.min(4, (title.length - text.length) * .045);
    if (!hits.has(i) || score > hits.get(i)) hits.set(i, score);
  }
  return [...hits].sort((a, b) => b[1] - a[1] || a[0] - b[0]).slice(0, 8).map(([i]) => games[i]);
}

function contribution(model, term, left, right) {
  const weight = weights[term];
  if (model === "binary") return 1;
  if (model === "jaccard") return weight;
  return weight ** 2 * (model === "rank" ? boosts[left & 31] * boosts[right & 31] : 1);
}

function scoreRow(index, model) {
  const key = `${index}/${model}`;
  if (cache.has(key)) {
    const scores = cache.get(key);
    cache.delete(key);
    cache.set(key, scores);
    return scores;
  }
  const scores = new Float64Array(games.length);
  for (let p = offsets[index]; p < offsets[index + 1]; p++) {
    const left = forward[p];
    const term = left >>> 5;
    for (let t = termOffsets[term]; t < termOffsets[term + 1]; t++) {
      const right = postings[t];
      scores[right >>> 5] += contribution(model, term, left, right);
    }
  }
  const masses = norms[model];
  for (let i = 0; i < scores.length; i++) {
    const overlap = scores[i];
    if (overlap <= 0) continue;
    const denominator = model === "jaccard" ? masses[index] + masses[i] - overlap : masses[index] * masses[i];
    scores[i] = Math.round(Math.min(1, overlap / denominator) * 1e12) / 1e12;
  }
  cache.set(key, scores);
  if (cache.size > cacheLimit) cache.delete(cache.keys().next().value);
  return scores;
}

function reasons(left, right, model) {
  const shared = [];
  let l = offsets[left], r = offsets[right];
  while (l < offsets[left + 1] && r < offsets[right + 1]) {
    const a = forward[l] >>> 5, b = forward[r] >>> 5;
    if (a === b) shared.push([contribution(model, a, forward[l], forward[r]), ...terms[a]]);
    if (a <= b) l++;
    if (b <= a) r++;
  }
  return shared.sort((a, b) => b[0] - a[0] || a[1].localeCompare(b[1]) || a[2].localeCompare(b[2]))
    .slice(0, 5).map(row => row[3]);
}

// Each stop includes a complete score tier. Keep the interactive map within
// a browser-sized neighbourhood instead of sampling the entire catalogue.
const mapBudget = 180;
function distanceStops(matches) {
  const stops = [];
  let next = 1;
  for (let i = 0; i < matches.length;) {
    const tick = Math.ceil((1 - matches[i][1]) * 1000 - 1e-9);
    do { i++; } while (i < matches.length && matches[i][1] >= 1 - tick / 1000 - 1e-12);
    if (i > mapBudget) {
      if (!stops.length) stops.push(tick / 1000);
      break;
    }
    if (i >= next || i === matches.length || i === mapBudget) {
      stops.push(tick / 1000);
      next = i + Math.max(1, Math.floor(i / 8));
    }
  }
  return stops;
}

function pairScore(a, b, model) {
  let l = offsets[a], r = offsets[b], overlap = 0;
  while (l < offsets[a+1] && r < offsets[b+1]) {
    const x = forward[l], y = forward[r];
    const i = x >>> 5, j = y >>> 5;
    if (i === j) overlap += contribution(model, i, x, y);
    if (i <= j) l++;
    if (j <= i) r++;
  }
  const mass = norms[model];
  return overlap / (model === "jaccard" ? mass[a] + mass[b] - overlap : mass[a] * mass[b]);
}

// Average-link clustering determines angular order. Each merge joins its
// most similar endpoints, keeping neighbouring leaves together on the map.
function hierarchy(entries, model) {
  const groups = entries.map((_, i) => [i]);
  const matrix = entries.map(([a], i) => entries.map(([b], j) => i === j ? 0 : pairScore(a, b, model)));
  const links = matrix.map(row => row.slice());
  const tree = [];
  while (groups.length > 1) {
    let best = -1, a, b;
    for (let i = 0; i < groups.length; i++) {
      for (let j = i + 1; j < groups.length; j++) {
        if (links[i][j] > best) { best = links[i][j]; a = i; b = j; }
      }
    }
    const left = groups[a], right = groups[b];
    const sides = [[left[0], right[0]], [left[0], right.at(-1)],
      [left.at(-1), right[0]], [left.at(-1), right.at(-1)]];
    const [u, v] = sides.sort(([i,j],[k,l]) => matrix[k][l] - matrix[i][j])[0];
    if (u === left[0]) left.reverse();
    if (v !== right[0]) right.reverse();
    tree.push([u, v, matrix[u][v]]);
    for (let k = 0; k < groups.length; k++) {
      links[a][k] = links[k][a] = (links[a][k] * left.length + links[b][k] * right.length)
        / (left.length + right.length);
    }
    left.push(...right);
    groups.splice(b, 1);
    links.splice(b, 1);
    for (const row of links) row.splice(b, 1);
  }
  return {order: groups[0] ?? [], tree};
}

function recommend(ids, model, distance, cap, step) {
  const anchors = ids.map(resolve).filter(index => index !== undefined);
  const anchorSet = new Set(anchors);
  const rows = anchors.map(index => scoreRow(index, model));
  const key = `${model}/${anchors.join(",")}`;
  if (lastRanking?.key !== key) {
    const matches = [];
    for (let i = 0; rows.length && i < games.length; i++) {
      if (anchorSet.has(i)) continue;
      let sum = 0;
      for (const row of rows) sum += row[i];
      const score = Math.round(sum / rows.length * 1e12) / 1e12;
      if (score > 0) matches.push([i, score]);
    }
    matches.sort((a, b) => b[1] - a[1] || a[0] - b[0]);
    lastRanking = {key, matches, stops: distanceStops(matches)};
  }
  const {matches, stops} = lastRanking;
  if (step != null) {
    step = Math.min(step, Math.max(0, stops.length - 1));
    distance = stops[step] ?? (matches.length ? 1 - matches[0][1] : 0);
  }
  const minimum = Math.round((1 - distance) * 1e12) / 1e12;
  let lo = 0, hi = matches.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (matches[mid][1] >= minimum) lo = mid + 1;
    else hi = mid;
  }
  const visible = matches.slice(0, step == null ? Math.min(lo, cap) : Math.min(lo, mapBudget));
  return {
    ...(step == null ? {} : hierarchy(visible, model)),
    anchors: anchors.map(index => games[index]),
    featureless: anchors.filter(index => offsets[index] === offsets[index + 1]).map(index => games[index][1]),
    total: lo, stops, step,
    matches: visible.map(([i, score]) => ({
      game: games[i], score, scores: rows.map(row => row[i]),
      reasons: anchors.map((index, j) => rows[j][i] ? reasons(index, i, model) : []),
    })),
  };
}

self.onmessage = async ({data}) => {
  const {type, serial} = data;
  if (type === "mode") {
    cacheLimit = data.light ? 8 : 14;
    if (data.light) cache.clear();
    return;
  }
  try {
    ready ??= initialize();
    const count = await ready;
    const result = type === "init" ? count : type === "search" ? search(data.query) :
      recommend(data.ids, data.model, data.distance, data.cap, data.step);
    self.postMessage({type, serial, result});
  } catch (error) {
    self.postMessage({type: "error", serial, message: error.message});
  }
};
