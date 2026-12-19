const by = id => document.getElementById(id);
const stage = by("stage");
const input = by("search");
const suggestionBox = by("suggestions");
const statusText = by("status");
const details = by("details");
const reduced = matchMedia("(prefers-reduced-motion: reduce)");
const formatter = new Intl.NumberFormat();
let selected = [];
try { input.value = sessionStorage.getItem("atlas-query")?.slice(0, 96) ?? ""; } catch {}
function rememberQuery() {
  try { sessionStorage.setItem("atlas-query", input.value); } catch {}
}
let busy = true, failed = false;
let suggestSerial = 0, graphSerial = 0;
let suggestions = [], active = -1, focusTimer;
let searchTimer;
let audio, reverb, output, lastNote = -1;

function createRoom(context) {
  output = context.createGain();
  output.connect(context.destination);
  const room = context.createConvolver();
  const impulse = context.createBuffer(2, Math.floor(context.sampleRate * 5.2), context.sampleRate);
  for (let channel = 0; channel < 2; channel++) {
    const samples = impulse.getChannelData(channel);
    let previous = 0;
    for (let i = Math.floor(.021 * context.sampleRate); i < samples.length; i++) {
      previous = previous * .76 + .24 * (Math.random() * 2 - 1);
      samples[i] = previous * Math.exp(-4.8 * i / samples.length);
    }
  }
  room.buffer = impulse;
  const wet = context.createGain();
  wet.gain.value = 1.28;
  room.connect(wet).connect(output);
  return room;
}
let count = 0;
let lastResults;

function readSettings() {
  try { return JSON.parse(localStorage.getItem("game-atlas-v1") || "{}") ?? {}; }
  catch { return {}; }
}
const settings = {theme: "charcoal", display: "thumbnail", model: "jaccard", step: 5, ripples: true, sound: false, paused: reduced.matches, volume: 60, ambient: true, waterSound: true, fireflies: true, ...readSettings()};
function persist() {
  try { localStorage.setItem("game-atlas-v1", JSON.stringify(settings)); } catch { /* Storage is optional. */ }
}
const graph = new AtlasGraph(stage, ({game}, add) => selectGame(game, add), displayDetails, tone);

graph.onRemove = game => {
  selected = selected.filter(row => row[0] !== game[0]);
  selectionChanged();
};

function chooseGroup(id, value) {
  for (const button of by(id).querySelectorAll("button")) button.setAttribute("aria-pressed", String(button.value === value));
}

function updateDistance() {
  const slider = by("distance");
  const stops = lastResults?.stops ?? [];
  slider.disabled = stops.length < 2;
  slider.max = Math.max(1, stops.length - 1);
  slider.value = stops.length ? settings.step : 0;
  slider.style.setProperty("--fill", `${100 * slider.value / slider.max}%`);
  const label = stops[slider.value]?.toFixed(3) ?? "\u2014";
  slider.setAttribute("aria-valuetext", label);
  by("distance-value").value = label;
}

function updateSettings() {
  document.documentElement.dataset.theme = settings.theme;
  by("graph").dataset.display = settings.display;
  chooseGroup("themes", settings.theme);
  chooseGroup("display", settings.display);
  by("model").value = settings.model;
  by("ripples").checked = settings.ripples;
  document.documentElement.classList.toggle("performance-mode", settings.paused);
  graph.setMode(settings.paused, settings.ripples && !settings.paused && !reduced.matches);
  by("fireflies").checked = settings.fireflies;
  graph.container.classList.toggle("no-fireflies", !settings.fireflies);
  for (const id of ["fireflies", "ripples"]) by(id).disabled = settings.paused || reduced.matches;
  by("pause").checked = settings.paused;
  by("volume").value = settings.volume;
  by("volume-value").value = settings.volume + "%";
  by("ambient").checked = settings.ambient;
  by("water-sound").checked = settings.waterSound;
  graph.reduced = reduced.matches;
  updateDistance();
  by("sound").setAttribute("aria-pressed", String(settings.sound));
  by("sound").title = settings.sound ? "Turn sound off" : "Turn sound on";
}
updateSettings();
reduced.addEventListener("change", () => {
  if (reduced.matches) setPaused(true);
  else updateSettings();
});

let ambientTimer, waterTimer, lastWake = -2;

// Synthesized by tools/sound_bank.py. Store offsets and lengths
// in seconds so decoding at the device sample rate preserves the edit points.
const waterClips = [[0, .89], [.99, .82], [1.91, 1.1]];
// Each synthesized hit has a 600 ms slot. Last value is the nominal card
// diameter for the recording's register, used for modest pitch adjustment.
const bowlClips = [55, 45, 105, 90, 118, 205, 175, 115, 130, 198, 148, 86, 98, 64, 78, 120, 100]
  .map((size, i) => ({range: [3.11 + .6 * i, .58], size}));
const recentStrikes = [];
let recordings, loadingAudio;
function loadRecordings() {
  if (!loadingAudio) {
    loadingAudio = fetch("ceramics.wav").then(response => {
      if (!response.ok) throw new Error("Audio clips unavailable");
      return response.arrayBuffer();
    }).then(data => audio.decodeAudioData(data)).then(buffer => {
      recordings = buffer;
    }).catch(() => { loadingAudio = null; });
  }
  return loadingAudio;
}

function playClip(clip, pan, volume, rate, delay, send) {
  if (!recordings || !settings.sound || audio?.state !== "running") return;
  const source = audio.createBufferSource();
  source.buffer = recordings;
  source.playbackRate.value = rate;
  const gain = audio.createGain();
  gain.gain.value = volume;
  const stereo = audio.createStereoPanner();
  stereo.pan.value = Math.max(-1, Math.min(1, pan));
  source.connect(gain).connect(stereo).connect(output);
  const room = audio.createGain();
  room.gain.value = send;
  stereo.connect(room).connect(reverb);
  source.start(audio.currentTime + delay, clip[0], clip[1]);
}

function waterPhrase(pan, level) {
  const clip = waterClips[Math.floor(Math.random() * waterClips.length)];
  playClip(clip, pan, level * .78, .88 + Math.random() * .18, 0, .34);
}

function strike(diameter, pan, strength, delay) {
  // Large bowls have a lower fundamental. Nearby sizes still have distinct
  // playback rates, with a short offset so simultaneous attacks are audible.
  const candidates = bowlClips.filter(clip => !recentStrikes.includes(clip))
    .sort((a,b) => Math.abs(Math.log(diameter / a.size)) - Math.abs(Math.log(diameter / b.size)));
  const clip = candidates[Math.floor(Math.random() * 4)];
  recentStrikes.push(clip);
  if (recentStrikes.length > 5) recentStrikes.shift();
  const rate = Math.min(1.32, Math.max(.74, (clip.size / diameter) ** .33));
  playClip(clip.range, pan, .245 * strength, rate, delay, 1);
}

function scheduleWater() {
  waterTimer = setTimeout(() => {
    if (!settings.sound || !settings.waterSound || document.hidden) return;
    if (audio.state === "running" && audio.currentTime - lastWake > 1.4) {
      waterPhrase(Math.random() - .5, .033 + .02 * Math.random());
    }
    scheduleWater();
  }, 1450 + Math.random() * 2900);
}

graph.onWake = (pan, speed) => {
  if (!settings.waterSound || !settings.sound || settings.paused || audio?.state !== "running") return;
  if (audio.currentTime - lastWake < 1.35 || speed < .25) return;
  lastWake = audio.currentTime;
  waterPhrase(pan, .052 + .04 * Math.min(1, speed));
};

// Short groups of distant taps interleave with long, quiet intervals.
// A real collision takes priority over any pending ambient response.
function scheduleAmbience(remaining = 0) {
  const delay = remaining ? 280 + Math.random() * 510 : 2900 + Math.random() * 3800;
  ambientTimer = setTimeout(() => {
    if (!settings.sound || !settings.ambient || document.hidden) return;
    const pool = graph.matches ?? [];
    let follow = 0;
    if (pool.length && audio.currentTime - lastNote > (remaining ? .26 : 1.65)) {
      const node = pool[Math.floor(Math.random() * pool.length)];
      const pan = (node.drawX * graph.offset.scale + graph.offset.x) / graph.width * 1.6 - .8;
      tone(false, pan, node.size / graph.mapScale, 0, .14 + .17 * Math.random());
      follow = remaining ? remaining - 1 : Math.floor(Math.random() * 3);
    }
    scheduleAmbience(follow);
  }, delay);
}
function syncAudio() {
  if (!output) return;
  const active = settings.sound && !document.hidden;
  if (!active && audio.state === "running") void audio.suspend().catch(() => {});
  if (active && audio.state === "suspended") void audio.resume().catch(() => {});
  output.gain.setTargetAtTime(active ? (settings.volume / 100) ** 1.5 : 0, audio.currentTime, .035);
  clearTimeout(ambientTimer);
  clearTimeout(waterTimer);
  if (active && settings.ambient) scheduleAmbience();
  if (active && settings.waterSound) scheduleWater();
}
document.addEventListener("visibilitychange", syncAudio);

function prepareAudio() {
  if (!settings.sound || document.hidden) return;
  try {
    const Context = window.AudioContext || window.webkitAudioContext;
    if (!Context) return;
    audio ??= new Context();
    if (!reverb) {
      reverb = createRoom(audio);
      void loadRecordings();
      syncAudio();
    }
    if (audio.state !== "running") void audio.resume().catch(() => {});
  } catch { /* The map is usable without audio. */ }
}
document.addEventListener("pointerdown", prepareAudio, {capture: true});
document.addEventListener("keydown", prepareAudio, {capture: true});

function tone(whoosh, pan = 0, diameter = 110, other = 0, strength = .7, separation = .12) {
  if (!settings.sound || audio?.state !== "running") return;
  const time = audio.currentTime;
  if (!whoosh) {
    if (!recordings) {
      void loadRecordings().then(() => {
        if (recordings && settings.sound && audio.currentTime - time < .5)
          tone(false, pan, diameter, other, strength, separation);
      });
      return;
    }
    lastNote = time;
    strike(diameter, other ? pan + separation : pan, strength, 0);
    if (other) strike(other, pan - separation, strength * .91, .026);
    return;
  }
  if (settings.paused) return;
  const level = audio.createGain();
  const duration = .47;
  level.gain.setValueAtTime(.0001, time);
  level.gain.exponentialRampToValueAtTime(.028, time + .11);
  level.gain.exponentialRampToValueAtTime(.0001, time + duration);
  const buffer = audio.createBuffer(1, Math.round(audio.sampleRate * duration), audio.sampleRate);
  const noise = buffer.getChannelData(0);
  for (let i = 0; i < noise.length; i++) noise[i] = Math.random() * 2 - 1;
  const source = audio.createBufferSource();
  source.buffer = buffer;
  const filter = audio.createBiquadFilter();
  filter.type = "bandpass";
  filter.frequency.setValueAtTime(360, time);
  filter.frequency.exponentialRampToValueAtTime(2400, time + duration);
  source.connect(filter).connect(level).connect(output);
  source.start(time);
}

function selectGame(game, add = true) {
  if (!add && selected.length === 1 && selected[0][0] === game[0]) return;
  if (add && selected.some(row => row[0] === game[0])) {
    closeSuggestions();
    input.value = "";
    rememberQuery();
    return;
  }
  if (add && selected.length >= 8) {
    setMessage("Remove a game before adding another. The map supports eight selected games.", true);
    closeSuggestions();
    return;
  }
  selected = add ? [...selected, game] : [game];
  input.value = "";
  closeSuggestions();
  selectionChanged();
}

function selectionChanged() {
  rememberQuery();
  settings.selection = selected.map(game => game[0]);
  persist();
  renderChips();
  by("distance").disabled = true;
  tone(true);
  recommend();
}

function renderChips() {
  input.placeholder = selected.length ? "Add another game" : "Search by game name or ID";
  const chips = by("chips");
  chips.replaceChildren(...selected.map(game => {
    const chip = document.createElement("span");
    chip.className = "chip";
    const name = document.createElement("span");
    name.textContent = game[1];
    name.title = game[1];
    const remove = document.createElement("button");
    remove.type = "button";
    remove.textContent = "×";
    remove.setAttribute("aria-label", `Remove ${game[1]}`);
    remove.addEventListener("click", () => {
      graph.onRemove(game);
      input.focus();
    });
    chip.append(name, remove);
    return chip;
  }));
  chips.scrollLeft = chips.scrollWidth;
}

function setMessage(value, overMap = false) {
  const message = by("message");
  message.textContent = value;
  message.hidden = !value;
  message.classList.toggle("no-match", overMap);
}

function recommend(ids = selected.map(game => game[0])) {
  if (busy || failed) return;
  graphSerial++;
  if (!ids.length) {
    graph.setData({anchors: [], matches: []});
    lastResults = undefined;
    updateDistance();
    statusText.textContent = `${formatter.format(count)} games to explore`;
    setMessage("Search for a game to start exploring.");
    return;
  }

  worker.postMessage({type: "recommend", ids, model: settings.model,
    step: settings.step, serial: graphSerial});
}

function applyResults(result) {
  lastResults = result;
  settings.step = result.step;
  updateDistance();
  displayDetails(null);
  if (selected.length !== result.anchors.length ||
      selected.some((game, i) => game[0] !== result.anchors[i][0])) {
    selected = result.anchors;
    settings.selection = selected.map(game => game[0]);
    persist();
    renderChips();
  }
  if (!result.anchors.length) return recommend([]);
  graph.setData(result);
  const noun = result.total === 1 ? "match" : "matches";
  by("distance-preview").textContent = `${formatter.format(result.total)} ${noun}`;
  statusText.textContent = result.total > result.matches.length
    ? `Showing ${result.matches.length} of ${formatter.format(result.total)} matches`
    : `${formatter.format(result.total)} ${noun}`;
  if (result.featureless.length) {
    setMessage(`No usable tags or genres for ${result.featureless.join(", ")}.`, true);
  } else {
    setMessage(result.total ? "" : "No matches at this distance. Move toward Broad to explore more.", true);
  }
}

function closeSuggestions() {
  clearTimeout(searchTimer);
  suggestSerial++;
  suggestions = [];
  active = -1;
  suggestionBox.hidden = true;
  input.setAttribute("aria-expanded", "false");
  input.removeAttribute("aria-activedescendant");
}

function renderSuggestions(games, note = "") {
  suggestions = games;
  active = games.length ? 0 : -1;
  suggestionBox.replaceChildren();
  games.forEach((game, i) => {
    const option = document.createElement("button");
    option.id = `suggestion-${i}`;
    option.tabIndex = -1;
    option.type = "button";
    option.className = "suggestion";
    option.setAttribute("role", "option");
    const title = document.createElement("span");
    title.textContent = game[1];
    const store = document.createElement("small");
    store.textContent = selected.some(row => row[0] === game[0]) ? "Selected" : storefront(game);
    option.append(title, store);
    option.addEventListener("pointerdown", event => event.preventDefault());
    option.addEventListener("click", () => selectGame(game));
    suggestionBox.append(option);
  });
  if (!games.length) {
    const paragraph = document.createElement("p");
    paragraph.className = "suggestion-note";
    paragraph.textContent = note || "No games found.";
    suggestionBox.append(paragraph);
  }
  suggestionBox.hidden = false;
  input.setAttribute("aria-expanded", "true");
  updateActive();
}

function updateActive() {
  [...suggestionBox.querySelectorAll("[role=option]")].forEach((node, i) => node.setAttribute("aria-selected", String(i === active)));
  if (active >= 0) input.setAttribute("aria-activedescendant", `suggestion-${active}`);
  else input.removeAttribute("aria-activedescendant");
}

function search() {
  closeSuggestions();
  const query = input.value.trim();
  if (!query || failed) return;
  const serial = suggestSerial;
  if (busy) renderSuggestions([], "Loading games…");
  else searchTimer = setTimeout(() => worker.postMessage({type: "search", serial, query}), 75);
}

function displayDetails(node) {
  clearTimeout(focusTimer);
  graph.highlight(node);
  if (!node) {
    details.hidden = true;
    return;
  }
  focusTimer = setTimeout(() => {
    const {entry, element} = node;
    details.style.setProperty("--tint", `hsl(${node.hue} 90% 74%)`);
    const [, title, reviews, positive] = entry.game;
    const heading = document.createElement("h2");
    heading.textContent = title;
    const [, , , , , , band, audience] = entry.game;
    const info = document.createElement("p");
    info.className = "review-count";
    info.textContent = [storefront(entry.game), reviews == null ? "Review count unavailable" :
      `${formatter.format(reviews)} reviews`].join(" \u00b7 ");
    details.replaceChildren(heading, info);
    if (positive != null) {
      const rating = document.createElement("div");
      rating.className = "rating";
      for (const isPositive of [true, false]) {
        const item = document.createElement("span");
        item.className = isPositive ? "positive" : "negative";
        item.append(reviewBadge(isPositive), isPositive ? `${positive}% positive` : `${100 - positive}% negative`);
        rating.append(item);
      }
      rating.style.setProperty("--positive", positive + "%");
      details.append(rating);
    }
    const players = document.createElement("p");
    const compact = new Intl.NumberFormat("en", {notation: "compact", maximumSignificantDigits: 2});
    players.textContent = band
      ? `${compact.format(band[0])}\u2013${compact.format(band[1])} estimated owners`
      : audience ? `About ${compact.format(audience)} players (from reviews)` : "Player estimate unavailable";
    details.append(players);
    const row = document.createElement("p");
    row.textContent = entry.anchor ? "Selected game" :
      [...new Set(entry.reasons.flat())].slice(0, 5).join(" \u00b7 ");
    details.append(row);
    const hint = document.createElement("p");
    hint.className = "detail-hint";
    hint.textContent = `Open store · Shift + click to replace · ${/Mac/i.test(navigator.platform) ? "⌘" : "Ctrl"} + click to add`;
    details.append(hint);
    details.hidden = false;
    const map = stage.getBoundingClientRect();
    const rect = element.getBoundingClientRect();
    const left = rect.left - map.left;
    const right = rect.right - map.left;
    const x = Math.max(8, Math.min(map.width - details.offsetWidth - 8,
      right + details.offsetWidth + 24 <= map.width ? right + 22 : left - details.offsetWidth - 22));
    const y = Math.max(8, Math.min(map.height - details.offsetHeight - 8,
      rect.top - map.top + rect.height / 2 - details.offsetHeight / 2));
    details.style.left = `${x}px`;
    details.style.top = `${y}px`;

  }, 150);
}

function toggleSettings(open) {
  by("settings-panel").hidden = !open;
  by("settings").setAttribute("aria-expanded", String(open));
}

input.addEventListener("input", () => { rememberQuery(); search(); });
input.addEventListener("focus", search);
input.addEventListener("blur", closeSuggestions);
input.addEventListener("keydown", event => {
  if (event.key === "Escape") closeSuggestions();
  else if (suggestions.length && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
    event.preventDefault();
    active = (active + suggestions.length + (event.key === "ArrowDown" ? 1 : -1)) % suggestions.length;
    updateActive();
  } else if (event.key === "Enter" && suggestions[active]) {
    event.preventDefault();
    selectGame(suggestions[active], !event.shiftKey);
  }
});

by("settings").addEventListener("click", () => toggleSettings(by("settings-panel").hidden));
document.addEventListener("pointerdown", event => {
  if (!event.target.closest("#settings, #settings-panel")) toggleSettings(false);
  if (!event.target.closest(".sound-wrap") && document.activeElement?.closest(".sound-wrap")) {
    document.activeElement.blur();
  }
});
document.addEventListener("keydown", event => { if (event.key === "Escape") toggleSettings(false); });

for (const [group, key] of [["themes", "theme"], ["display", "display"]]) {
  by(group).addEventListener("click", event => {
    const button = event.target.closest("button");
    if (!button) return;
    settings[key] = button.value;
    updateSettings();
    if (key === "display") graph.layout();
    persist();
  });
}
by("model").addEventListener("change", event => {
  settings.model = event.target.value;
  persist();
  recommend();
});
let previewTimer;
by("distance").addEventListener("input", event => {
  clearTimeout(previewTimer);
  by("distance-preview").classList.add("visible");
  previewTimer = setTimeout(() => by("distance-preview").classList.remove("visible"), 900);
  settings.step = Number(event.target.value);
  updateDistance();
  recommend();
});
by("distance").addEventListener("change", () => { persist(); tone(true); });
by("fireflies").addEventListener("change", event => {
  settings.fireflies = event.target.checked;
  updateSettings();
  persist();
});
by("ripples").addEventListener("change", event => {
  settings.ripples = event.target.checked;
  updateSettings();
  persist();
});
by("sound").addEventListener("click", () => {
  settings.sound = !settings.sound;
  if (settings.sound && !settings.volume) settings.volume = 60;
  updateSettings();
  prepareAudio();
  syncAudio();
  if (settings.sound && audio) audio.resume().then(() => tone(false));
  persist();
});

function setPaused(paused) {
  settings.paused = paused;
  updateSettings();
  // The ambient soundscape is independent of the physics loop.
  prepareAudio();
  worker.postMessage({type: "mode", light: paused});
  persist();
}
by("pause").addEventListener("change", event => setPaused(event.target.checked));
by("ambient").addEventListener("change", event => {
  settings.ambient = event.target.checked;
  syncAudio();
  persist();
});
by("water-sound").addEventListener("change", event => {
  settings.waterSound = event.target.checked;
  syncAudio();
  persist();
});
by("volume").addEventListener("input", event => {
  settings.volume = Number(event.target.value);
  settings.sound = settings.volume > 0;
  prepareAudio();
  updateSettings();
  syncAudio();
  persist();
});

function fail(message) {
  failed = true;
  setMessage("The catalogue could not load. Check the local export or reload to retry.");
  statusText.textContent = "Catalogue unavailable";
  console.error(message);
}

renderChips();
const worker = new Worker(new URL("engine.js", document.baseURI));
worker.addEventListener("error", event => fail(event.message));
worker.addEventListener("message", ({data}) => {
  const {type, result, serial} = data;
  if (type === "init") {
    count = result;
    busy = false;
    const ids = Array.isArray(settings.selection)
      ? [...new Set(settings.selection.filter(id => typeof id === "string"))].slice(0, 8) : [];
    recommend(ids);
    if (document.activeElement === input) search();
  } else if (type === "search" && serial === suggestSerial && document.activeElement === input) renderSuggestions(result);
  else if (type === "recommend" && serial === graphSerial) applyResults(result);
  else if (type === "error") fail(data.message);
});
worker.postMessage({type: "mode", light: settings.paused});
worker.postMessage({type: "init"});
