import assert from "node:assert/strict";
import {spawnSync} from "node:child_process";
import {readFile} from "node:fs/promises";
import {Script, createContext} from "node:vm";

const root = new URL("../", import.meta.url);
const script = await readFile(new URL("site/engine.js", root), "utf8");
let envelope;
const self = {location: new URL("site/engine.js", root), postMessage: data => { envelope = data; }};
new Script(script).runInContext(createContext({
  self, URL, TextDecoder, Blob, Response, DecompressionStream,
  fetch: async url => new Response(await readFile(url)),
}));
async function request(data) {
  await self.onmessage({data});
  assert.equal(envelope.type, data.type, envelope.message);
  return JSON.parse(JSON.stringify(envelope.result));
}

const compare = spawnSync("python", ["-c", `
import json
from pathlib import Path
from recommender.engine import MODELS, Ranker
from recommender.index import load_index
catalog, postings, manifest = load_index(Path("data/recommender/index"))
ranker = Ranker(catalog, postings=postings)
out = {}
for game_id in ("367520", "413150", "1145360", "620"):
    index = catalog.resolve(game_id)
    out[game_id] = {}
    for model in MODELS:
        entries, _ = ranker.top(index, model, minimum=0.45, limit=25)
        out[game_id][model] = [
            [catalog.games[i].id.removeprefix("game:"), similarity,
             [reason["label"] for reason in ranker.reasons(index, i, model)]]
            for i, similarity in entries
        ]
print(json.dumps({"count": manifest["games"], "games": out}))
`], {cwd: root, encoding: "utf8"});
assert.equal(compare.status, 0, compare.stderr);
const oracle = JSON.parse(compare.stdout);
assert.equal(await request({type: "init"}), oracle.count);

for (const [id, models] of Object.entries(oracle.games)) {
  for (const [model, expected] of Object.entries(models)) {
    const requestData = {type: "recommend", ids: [id], model, cap: 25, distance: .55};
    const actual = await request(requestData);
    assert.deepEqual(actual.matches.map(row => [row.game[0], row.score, row.reasons[0]]), expected, `${id}/${model}`);
    const narrower = await request({...requestData, distance: .11});
    assert.ok(narrower.total <= actual.total);
    assert.ok(narrower.matches.every(row => row.score >= .89));
  }
}

for (const query of ["367520", "steam:367520", "game:steam:367520", "Hollow Knight", "Hollwo Knigth"]) {
  assert.equal((await request({type: "search", query}))[0]?.[0], "steam:367520", query);
}
const blended = await request({type: "recommend", ids: ["367520", "413150"], model: "binary", distance: 1, cap: 20});
assert.equal(blended.anchors.length, 2);
assert.ok(blended.total > blended.matches.length);
for (const row of blended.matches) {
  assert.ok(Math.abs(row.score - (row.scores[0] + row.scores[1]) / 2) < 1e-11);
  assert.ok(!blended.anchors.some(game => game[0] === row.game[0]));
}
console.log("Worker parity, distance, search and blended scores passed.");

for (const ids of [["367520"], ["367520", "413150"]]) {
  const params = {type: "recommend", ids, model: "binary", cap: 12};
  const {stops} = await request({...params, step: 0});
  let previous = 0, total = 0, prior = [];
  assert.ok(stops.length > 1);
  for (const [step, distance] of stops.entries()) {
    const result = await request({...params, step});
    assert.ok(result.total > total);
    const keys = result.matches.map(row => row.game[0]);
    assert.equal(keys.length, result.total);
    assert.deepEqual(keys.slice(0, prior.length), prior);
    assert.equal(result.tree.length, keys.length - 1);
    assert.equal(new Set(result.order).size, keys.length);
    prior = keys;
    assert.ok(result.matches.every(row => 1 - row.score <= distance + 1e-12));
    assert.ok(1 - result.matches.at(-1).score > previous || !step);
    assert.equal(new Set(result.matches.map(row => row.game[0])).size, result.matches.length);
    previous = distance;
    total = result.total;
  }
}
console.log("All adaptive distance steps passed.");
