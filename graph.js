const svgNS = "http://www.w3.org/2000/svg";
const palette = [192, 281, 21, 336, 172, 44, 223, 112, 304, 355, 256, 79, 199, 30];

function svgElement(tag, attributes) {
  const element = document.createElementNS(svgNS, tag);
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
  return element;
}

// Review badges are independent of the audience estimate used by the layout.
function reviewBadge(positive) {
  const badge = document.createElement("span");
  badge.className = positive ? "badge positive" : "badge negative";
  badge.setAttribute("aria-hidden", "true");
  const icon = svgElement("svg", {viewBox: "0 0 24 24", fill: "currentColor"});
  if (positive) {
    icon.append(svgElement("path", {d: "M10 3Q11.7 10.2 18 12Q11.7 13.8 10 21Q8.3 13.8 2 12Q8.3 10.2 10 3M18 1L19.2 4.8L23 6L19.2 7.2L18 11L16.8 7.2L13 6L16.8 4.8Z"}),
      svgElement("circle", {cx: 18, cy: 18, r: 1.6}));
  } else {
    icon.append(svgElement("path", {d: "M2 5L12 9L22 5L12 16Z M6 13L12 18L18 13L12 23Z M8 2L11 3L10 6Z M16 1L19 2L15 5Z"}));
  }
  badge.append(icon);
  return badge;
}

function storefront(game) {
  return {steam: "Steam", gog: "GOG", epic: "Epic Games"}[game[5]?.includes("steampowered.com") ? "steam"
    : game[5]?.includes("gog.com") ? "gog" : game[0].split(":")[0]];
}

function artwork(game) {
  const steam = game[5]?.match(/steampowered\.com\/app\/(\d+)/)?.[1];
  if (!steam) return game[4] ? [game[4]] : [];
  const base = `https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/${steam}`;
  return [`${base}/library_600x900.jpg`, `${base}/library_hero.jpg`, `${base}/header.jpg`,
    game[4], `https://cdn.cloudflare.steamstatic.com/steam/apps/${steam}/header.jpg`].filter(Boolean);
}

function connectArt(node, game, updateHue) {
  const sources = artwork(game);
  const {image, monogram} = node;
  function fallback() {
    monogram.classList.add("fallback");
    monogram.textContent = game[1];
  }
  if (!sources.length) return fallback();
  // Try CORS first to sample art, then retry that same URL as a normal image.
  let cors = true;
  function next() {
    if (!sources.length) return fallback();
    if (cors) image.crossOrigin = "anonymous";
    else image.removeAttribute("crossorigin");
    image.src = sources[0];
  }
  image.addEventListener("error", () => {
    if (!cors) sources.shift();
    cors = !cors;
    image.classList.remove("loaded");
    monogram.hidden = false;
    next();
  });
  function reveal() {
    if (image.src.endsWith("/library_600x900.jpg")) {
      node.upgrade = () => {
        const hd = new Image();
        hd.alt = "";
        hd.decoding = "async";
        hd.src = image.src.replace("600x900.jpg", "600x900_2x.jpg");
        hd.decode().then(() => {
          if (hd.naturalWidth <= image.naturalWidth || !image.isConnected) return;
          hd.className = "loaded";
          image.replaceWith(hd);
          node.image = hd;
        }).catch(() => {}); // Some stores only supply the smaller capsule.
      };
      if (node.lastSize * devicePixelRatio > image.naturalWidth) {
        node.upgrade();
        node.upgrade = null;
      }
    }
    image.classList.add("loaded");
    monogram.hidden = true;
  }
  image.addEventListener("load", () => {
    if (!cors) return reveal();
    const sample = document.createElement("canvas");
    sample.width = sample.height = 26;
    const context = sample.getContext("2d", {willReadFrequently: true});
    if (!context) return reveal();
    const side = Math.min(image.naturalWidth, image.naturalHeight);
    context.drawImage(image, (image.naturalWidth - side) / 2, (image.naturalHeight - side) * .43,
      side, side, 0, 0, 26, 26);
    const pixels = context.getImageData(0, 0, 26, 26).data;
    const bins = new Array(24).fill(0);
    for (let i = 0; i < pixels.length; i += 4) {
      const [r, g, b] = pixels.subarray(i, i + 3);
      const high = Math.max(r, g, b), low = Math.min(r, g, b), spread = high - low;
      if (spread < 22 || high < 46 || pixels[i + 3] < 200) continue;
      const hue = high === r ? (g - b) / spread + 6 : high === g ? (b - r) / spread + 2 : (r - g) / spread + 4;
      bins[Math.round(hue * 4) % 24] += spread * Math.min(high, 205);
    }
    // Some store capsules are nearly black trailers or empty placeholders.
    let lit = 0, low = 255, high = 0;
    for (let i = 0; i < pixels.length; i += 4) {
      if (pixels[i + 3] < 180) continue;
      const light = Math.max(pixels[i], pixels[i + 1], pixels[i + 2]);
      if (light > 65) lit++;
      low = Math.min(low, light);
      high = Math.max(high, light);
    }
    if (lit < 15 || high - low < 12) {
      sources.shift();
      next();
      return;
    }
    reveal();
    const peak = Math.max(...bins);
    if (peak > 90000) updateHue(bins.indexOf(peak) * 15);
  });
  next();
}

class AtlasGraph {
  constructor(stage, onActivate, onFocus, sound) {
    this.stage = stage;
    this.container = document.querySelector("#graph");
    this.nodeLayer = document.querySelector("#nodes");
    this.edgeLayer = document.querySelector("#edges");
    this.defs = this.edgeLayer.querySelector("defs");
    this.graphNodes = new Map();
    this.lines = [];
    this.offset = {x: 0, y: 0, scale: 1};
    this.onActivate = onActivate;
    this.onFocus = onFocus;
    this.drift = false;
    this.sound = sound;
    this.paused = false;
    this.water = new WaterSurface(document.querySelector("#water"));
    this.links = document.querySelector("#connections").getContext("2d");
    this.contacts = new Set();
    this.impacts = new Map();
    this.pins = new Map();
    this.bindPan();
    new ResizeObserver(() => this.layout()).observe(stage);
  }
  bindPan() {
    this.stage.addEventListener("wheel", event => {
      event.preventDefault();
      const point = this.stage.getBoundingClientRect();
      this.zoom(Math.exp(Math.max(-180, Math.min(180, -event.deltaY)) * .002), event.clientX - point.left, event.clientY - point.top);
    }, {passive: false});
    let pointer;
    this.stage.addEventListener("dragstart", event => event.preventDefault());
    this.stage.addEventListener("pointerdown", event => {
      if (pointer || event.button !== 0 || event.target.closest(".map-controls, .details, .blend")) return;
      const target = event.target.closest(".node") ?? this.stage;
      const node = this.graphNodes.get(target.dataset.id);
      this.blockClick = null;
      pointer = {id: event.pointerId, target, node, x: event.clientX, y: event.clientY,
        startX: node?.drawX ?? this.offset.x, startY: node?.drawY ?? this.offset.y};
      // Capture on the link itself so an undragged click still opens the store.
      (node ? target.querySelector(".face") : this.stage).setPointerCapture(event.pointerId);
    });
    this.stage.addEventListener("pointerleave", () => { this.water.cursor = null; });
    this.stage.addEventListener("pointermove", event => {
      if (!pointer) {
        if (this.ripples && !event.buttons && !event.target.closest(".map-controls")) this.ripple(event);
        return;
      }
      if (pointer.id !== event.pointerId) return;
      const dx = event.clientX - pointer.x, dy = event.clientY - pointer.y;
      if (!pointer.moved && Math.hypot(dx, dy) < 5) return;
      const {node, startX, startY} = pointer;
      if (!pointer.moved) {
        pointer.moved = true;
        this.stage.classList.add("dragging");
        this.onFocus(null);
        this.hovered = null;
        this.held = node;
        node?.element.classList.add("held");
      }
      if (!node) {
        this.offset.x = startX + dx;
        this.offset.y = startY + dy;
        this.transform();
        return;
      }
      const fromX = node.drawX, fromY = node.drawY;
      node.drawX = startX + dx / this.offset.scale;
      node.drawY = startY + dy / this.offset.scale;
      node.vx = node.vy = 0;
      if (node.entry.anchor) {
        for (const anchor of this.anchors) {
          if (anchor === node) continue;
          const x = node.drawX - anchor.x, y = node.drawY - anchor.y;
          const gap = (anchor.size + node.size) / 2 + 12;
          const d = Math.hypot(x, y);
          if (d < gap) {
            node.drawX = anchor.x + (d ? x / d : 1) * gap;
            node.drawY = anchor.y + (d ? y / d : 0) * gap;
          }
        }
        this.moveSelection(node, node.drawX - node.x, node.drawY - node.y);
      }
      if (!this.paused) {
        this.dragPath ??= [{x: fromX, y: fromY}];
        this.dragPath.push({x: node.drawX, y: node.drawY});
      }
      this.wake();
    });
    const release = event => {
      if (pointer?.id !== event.pointerId) return;
      const {node, moved} = pointer;
      pointer = null;
      this.stage.classList.remove("dragging");
      if (!node || !moved) return;
      if (!this.paused) this.sweep(performance.now());
      else this.dragPath = null;
      this.held = null;
      node.element.classList.remove("held");
      node.returning = !node.entry.anchor;
      this.blockClick = node;
      if ((node.entry.anchor && this.anchors.length > 1) || (this.paused && !node.entry.anchor)) this.layout();
      this.wake();
    };
    for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) {
      this.stage.addEventListener(type, release);
    }
    document.querySelector("#plus").addEventListener("click", () => this.zoom(1.22));
    document.querySelector("#minus").addEventListener("click", () => this.zoom(1 / 1.22));
    document.querySelector("#reset").addEventListener("click", () => this.reset());
  }
  moveSelection(node, dx, dy) {
    // Move the resting positions. The cards themselves follow through the
    // spring simulation, with the swept anchor pushing anything in its path.
    node.x = node.drawX;
    node.y = node.drawY;
    this.pins.set(node.entry.game[0], [node.x / this.width, node.y / this.height]);
    const index = this.anchors.indexOf(node);
    for (const match of this.matches) {
      const share = match.shares[index];
      match.x += dx * share;
      match.y += dy * share;
      if (this.paused || this.reduced) {
        match.drawX += dx * share;
        match.drawY += dy * share;
      } else {
        const distance = Math.hypot(match.x - node.x, match.y - node.y);
        const near = 1 / (1 + distance / (280 * this.mapScale));
        match.pull = 4 + 21 * near * (.42 + .58 * share) / (.78 + match.size / (350 * this.mapScale));
        match.floating = true;
      }
    }
    this.centerX += dx / this.anchors.length;
    this.centerY += dy / this.anchors.length;
  }
  ripple(event) {
    const rect = this.stage.getBoundingClientRect();
    const x = event.clientX - rect.left, y = event.clientY - rect.top;
    const last = this.water.cursor;
    const now = performance.now();
    this.water.move(x, y, now);
    if (last && now - last.time < 140) {
      const travel = Math.hypot(x - last.x * this.water.cell, y - last.y * this.water.cell);
      if (travel > 2) this.onWake?.(x / rect.width * 2 - 1, travel / Math.max(8, now - last.time));
    }
    this.wake();
  }
  sweep(time) {
    const held = this.held;
    if (!held || !this.dragPath) return;
    const path = this.dragPath;
    this.dragPath = null;
    // Sweep along the pointer path so a fast drag cannot skip small cards.
    for (let i = 1; i < path.length; i++) {
      const from = path[i - 1], to = path[i];
      const dx = to.x - from.x, dy = to.y - from.y;
      const steps = Math.max(1, Math.ceil(Math.hypot(dx, dy) / Math.max(3, held.size * .28)));
      for (let j = 1; j <= steps; j++) {
        held.drawX = from.x + dx * j / steps;
        held.drawY = from.y + dy * j / steps;
        for (const other of this.graphNodes.values()) {
          if (other !== held) this.resolveContact(held, other, time);
        }
      }
    }
  }
  zoom(factor, x = this.stage.clientWidth / 2, y = this.stage.clientHeight / 2) {
    const next = Math.max(.4, Math.min(8, this.offset.scale * factor));
    const ratio = next / this.offset.scale;
    this.offset.x = x - (x - this.offset.x) * ratio;
    this.offset.y = y - (y - this.offset.y) * ratio;
    this.offset.scale = next;
    this.transform();
  }
  reset(clearPins = true) {
    if (clearPins) {
      this.pins.clear();
      this.layout();
    }
    this.offset = {x: 0, y: 0, scale: 1};
    this.transform();
  }
  resizeCard(node, scale) {
    node.lastSize = node.size * scale;
    node.element.classList.toggle("minor", !node.entry.anchor && node.lastSize < 19);
    node.element.style.setProperty("--size", `${node.lastSize}px`);
    if (node.upgrade && node.lastSize * devicePixelRatio > node.image.naturalWidth) {
      node.upgrade();
      node.upgrade = null;
    }
  }
  transform() {
    const {x,y,scale} = this.offset;
    this.container.style.transform = `translate(${x}px,${y}px)`;
    this.edgeLayer.style.transform = `scale(${scale})`;
    // Give images real layout pixels at the requested zoom. Enlarging a
    // composited thumbnail layer can otherwise magnify its cached bitmap.
    if (this.lastScale !== scale) {
      this.container.classList.add("zooming");
      clearTimeout(this.zoomTimer);
      this.zoomTimer = setTimeout(() => this.container.classList.remove("zooming"), 180);
      this.lastScale = scale;
      for (const node of this.graphNodes.values()) {
        this.resizeCard(node, scale);
      }
      if (this.width && this.ripples) this.water.resize(this.width, this.height, this.mapScale * scale);
    }
    this.dirty = true;
    this.wake();
    this.onFocus(null);
  }
  createNode(entry, sequence) {
    const [id, title, , reception, , url] = entry.game;
    const element = document.createElement("div");
    const face = document.createElement(url ? "a" : "button");
    face.className = "face";
    const blend = document.createElement("button");
    blend.className = "blend";
    blend.type = "button";
    blend.title = "Add to selection";
    blend.setAttribute("aria-label", `Add ${title} to selection`);
    const icon = svgElement("svg", {viewBox: "0 0 20 20", "aria-hidden": "true"});
    icon.append(svgElement("path", {d: "M4 10H16M10 4V16"}));
    blend.append(icon);
    element.append(face, blend);
    element.className = "node";
    element.dataset.id = id;
    face.draggable = false;
    if (url) {
      face.href = url;
      face.target = "_blank";
      face.rel = "noopener noreferrer";
    } else {
      face.type = "button";
    }
    const orb = document.createElement("span");
    orb.className = "orb new";
    const monogram = document.createElement("span");
    monogram.className = "monogram";
    monogram.textContent = title.split(/[^\p{L}\p{N}]+/u).filter(Boolean).slice(0, 2)
      .map(word => [...word][0]).join("").toLocaleUpperCase() || "◆";
    monogram.setAttribute("aria-hidden", "true");
    const image = new Image();
    image.alt = "";
    image.decoding = "async";
    const caption = document.createElement("span");
    caption.className = "caption";
    caption.setAttribute("aria-hidden", "true");
    caption.textContent = title;
    orb.append(monogram, image);
    face.append(orb, caption);
    const hue = palette[sequence % palette.length];
    const node = {element, image, monogram, hue, entry, sequence, vx: 0, vy: 0};
    element.style.setProperty("--delay", `${Math.min(sequence * 35, 260)}ms`);
    face.setAttribute("aria-label", `${title}, ${storefront(entry.game)}`);
    blend.addEventListener("click", () => {
      this.onFocus(null);
      if (node.entry.anchor) this.onRemove(node.entry.game);
      else this.onActivate(node.entry, true);
    });
    if (reception != null) {
      if (reception >= 70) {
        const swarm = document.createElement("span");
        swarm.className = "fireflies";
        swarm.setAttribute("aria-hidden", "true");
        const count = reception >= 90 ? 7 : 4;
        for (let i = 0; i < count; i++) {
          const fly = document.createElement("i");
          const angle = 2 * Math.PI * (i / count + sequence * .118);
          const radius = .57 + .045 * Math.sin(3 * i + sequence);
          fly.style.left = `${50 + 100 * radius * Math.cos(angle)}%`;
          fly.style.top = `${50 + 100 * radius * Math.sin(angle)}%`;
          fly.style.animationDelay = `-${(sequence * 1.41 + i * 2.17) % 6}s`;
          fly.style.animationDuration = `${4.8 + (i * 1.23 + sequence * .57) % 3}s`;
          swarm.append(fly);
        }
        element.append(swarm);
      } else {
        const rim = document.createElement("span");
        rim.className = "spikes";
        rim.setAttribute("aria-hidden", "true");
        const negative = reception < 40;
        element.dataset.reception = negative ? "negative" : "mixed";
        // A dark, broken inner edge reads as damage, without enlarging the
        // silhouette or adding a second luminous outline.
        const points = negative ? 17 : 22;
        const vertices = Array.from({length: points * 2}, (_, i) => {
          const angle = Math.PI * i / points;
          const depth = (negative ? 10 : 6) * (.6 + .4 * Math.sin(i * 4.38) ** 2);
          const r = i % 2 ? 49 - depth : 50;
          return `${50 + r * Math.cos(angle)}% ${50 + r * Math.sin(angle)}%`;
        });
        rim.style.clipPath = `polygon(evenodd, 0 0,100% 0,100% 100%,0 100%,0 0,${vertices.join(",")},${vertices[0]})`;
        orb.append(rim);
      }
      face.setAttribute("aria-label", `${title}, ${storefront(entry.game)}, ${reception}% positive reviews`);
    }
    face.addEventListener("click", event => {
      if (this.blockClick === node && event.detail) {
        event.preventDefault();
        this.blockClick = null;
        return;
      }
      if (event.shiftKey || event.ctrlKey || event.metaKey || !url) {
        event.preventDefault();
        this.onActivate(node.entry, !event.shiftKey && (event.ctrlKey || event.metaKey));
      }
    });
    element.addEventListener("pointerenter", event => {
      if (this.held || event.buttons || event.pointerType === "touch") return;
      this.hovered = node;
      node.vx = node.vy = 0;
      this.onFocus(node);
    });
    element.addEventListener("pointerleave", () => {
      if (this.hovered !== node) return;
      this.hovered = null;
      this.onFocus(null);
      this.wake();
    });
    face.addEventListener("focus", () => this.onFocus(node));
    face.addEventListener("blur", () => this.onFocus(null));
    this.updateHue(node, hue);
    connectArt(node, entry.game, color => this.updateHue(node, color));
    this.nodeLayer.append(element);
    return node;
  }
  updateHue(node, hue) {
    node.hue = hue;
    node.element.style.setProperty("--hue", hue);
    for (const line of this.lines) {
      if (line.anchor === node) line.start?.setAttribute("stop-color", `hsl(${hue} 84% 77%)`);
      if (line.child === node) line.end?.setAttribute("stop-color", `hsl(${hue} 87% 71%)`);
    }
  }
  setData({anchors, matches, order = [], tree = []}) {
    this.hovered = null;
    this.order = order;
    this.tree = tree;
    if (!anchors.some(game => this.pins.has(game[0]))) this.reset(false);
    const data = [...anchors.map(game => ({game, anchor: true})), ...matches];
    const ids = new Set(data.map(({game}) => game[0]));
    for (const [id, node] of this.graphNodes) {
      if (ids.has(id)) continue;
      node.element.remove();
      this.graphNodes.delete(id);
    }
    const all = data.map((entry, i) => {
      const id = entry.game[0];
      const node = this.graphNodes.get(id) ?? this.createNode(entry, i);
      this.graphNodes.set(id, node);
      node.entry = entry;
      node.returning = node.floating = false;
      node.pull = 0;
      node.sequence = i;
      node.element.classList.toggle("seed", !!entry.anchor);
      const button = node.element.querySelector(".blend");
      button.hidden = !entry.anchor && anchors.length >= 8;
      button.title = entry.anchor ? "Remove from selection" : "Add to selection";
      button.setAttribute("aria-label", entry.anchor ? `Remove ${entry.game[1]} from selection` : `Add ${entry.game[1]} to selection`);
      return node;
    });
    for (const id of this.pins.keys()) {
      if (!anchors.some(game => game[0] === id)) this.pins.delete(id);
    }
    this.anchors = all.slice(0, anchors.length);
    this.matches = all.slice(anchors.length);
    this.lines = [];
    this.layout();
    this.buildEdges();
    this.dirty = true;
    this.draw();
  }
  layout() {
    if (!this.anchors) return;
    this.width = this.stage.clientWidth;
    this.height = this.stage.clientHeight;
    const short = Math.min(this.width, this.height);
    const {anchors, matches} = this;
    const n = anchors.length;
    const nodes = [...anchors, ...matches];
    const captions = this.container.dataset.display === "both";
    const room = Math.min(50, this.height * .1);
    const usable = this.height - room;
    const cx = this.width / 2, cy = usable / 2;
    const base = Math.min(245, short * .27);
    const density = Math.sqrt(13 / Math.max(13, matches.length + (n - 1) * 3));
    const size = base * density * (n > 1 ? .86 : 1);
    const angles = new Map(this.order.map((index, i) => [index, i]));
    for (const node of nodes) {
      const population = this.audienceScale(node.entry.game);
      const crowded = Math.min(1, matches.length / 90);
      const floor = .18 - .1 * crowded;
      node.size = Math.max(5, size * (floor + (1.2 + .23 * crowded) * population));
      node.element.style.setProperty("--visibility", 1);
    }
    anchors.forEach((node, i) => {
      const angle = n === 2 ? Math.PI + i * Math.PI : (2 * Math.PI * i / n) - Math.PI / 2;
      node.x = cx + (n === 1 ? 0 : Math.cos(angle) * cx * .73);
      node.y = cy + (n === 1 ? 0 : Math.sin(angle) * cy * .73);
    });
    const top = matches[0]?.entry.score ?? 0;
    const bottom = matches.at(-1)?.entry.score ?? 0;
    const start = angles.get(0) ?? 0;
    matches.forEach((node, i) => {
      const {scores, score} = node.entry;
      const total = scores.reduce((sum, v) => sum + v, 0);
      node.shares = scores.map(score => score / total);
      const distance = (top - score) / Math.max(top - bottom, .001);
      const rank = i / Math.max(1, matches.length - 1);
      const relative = matches.length > 24 ? .35 * distance + .65 * rank : distance;
      const angle = 2 * Math.PI * ((angles.get(i) ?? i) - start) / matches.length - .45;
      const radius = (.32 * density) + relative * (.91 - .32 * density);
      if (n === 1) {
        node.x = anchors[0].x + cx * radius * Math.cos(angle);
        node.y = anchors[0].y + cy * radius * Math.sin(angle);
      } else {
        const weight = 1 - Math.min(...scores) / Math.max(...scores);
        const centerX = anchors.reduce((v, a, j) => v + a.x * scores[j] / total, 0);
        const centerY = anchors.reduce((v, a, j) => v + a.y * scores[j] / total, 0);
        const strongest = anchors[scores.indexOf(Math.max(...scores))];
        const spread = (.1 + .72 * relative) * (1 - .55 * weight);
        node.x = centerX + Math.cos(angle) * cx * spread + (strongest.x - cx) * weight * .41;
        node.y = centerY + Math.sin(angle) * cy * spread + (strongest.y - cy) * weight * .41;
        node.element.style.setProperty("--visibility", 1 - weight * .45);
      }
      node.originX = node.x;
      node.originY = node.y;
    });
    // Separate circles before fitting the complete cloud, so boundary cards
    // never get crushed together against the viewport.
    const gap = (captions ? 36 : 15) * density;
    const passes = this.held ? 12 : 42;
    for (let pass = 0; pass < passes; pass++) {
      for (const node of matches) {
        if (pass < passes / 2) {
          node.x += (node.originX - node.x) * .035;
          node.y += (node.originY - node.y) * .035;
        }
        for (const other of nodes) {
          if (other === node) break;
          const dx = node.x - other.x, dy = node.y - other.y;
          const separation = (node.size + other.size) / 2 + gap;
          if (Math.abs(dx) >= separation || Math.abs(dy) >= separation) continue;
          const distance = Math.hypot(dx, dy) || .001;
          if (distance >= separation) continue;
          const push = (separation - distance) * (other.entry.anchor ? 1 : .5);
          const ux = dx || (dy ? 0 : .001);
          node.x += ux / distance * push;
          node.y += dy / distance * push;
          if (!other.entry.anchor) {
            other.x -= ux / distance * push;
            other.y -= dy / distance * push;
          }
        }
      }
    }
    let fit = 1;
    for (const node of nodes) {
      // Leave room for the current in the opening view, without adding
      // screen-space walls when the user moves a selection.
      const driftRoom = node.entry.anchor ? 0 : Math.min(68 * size / 220, node.size * .57);
      fit = Math.min(fit, (cx - 10) / (Math.abs(node.x - cx) + node.size / 2 + driftRoom),
        (cy - 9) / (Math.abs(node.y - cy) + node.size / 2 + driftRoom + (captions ? 40 : 0)));
    }
    fit = Math.max(.05, fit);
    for (const node of nodes) {
      node.x = cx + (node.x - cx) * fit;
      node.y = cy + (node.y - cy) * fit;
      node.size *= fit;
    }
    this.dense = matches.length > 32;
    this.container.classList.toggle("dense", this.dense);
    this.mapScale = size * fit / 220;
    this.resizeEffects();
    this.dirty = true;
    // Fit the default arrangement only. World-space pin translations must
    // never affect card size or pull the layout back toward the viewport.
    this.centerX = cx;
    this.centerY = cy;
    for (const [index, anchor] of anchors.entries()) {
      const pin = this.pins.get(anchor.entry.game[0]);
      if (!pin) continue;
      const dx = pin[0] * this.width - anchor.x, dy = pin[1] * this.height - anchor.y;
      anchor.x += dx;
      anchor.y += dy;
      this.centerX += dx / n;
      this.centerY += dy / n;
      for (const match of matches) {
        match.x += dx * match.shares[index];
        match.y += dy * match.shares[index];
      }
    }
    if (this.pins.size && n > 1) {
      for (let pass = 0; pass < 10; pass++) {
        for (const node of matches) {
          for (const other of nodes) {
            if (node === other) continue;
            const dx = node.x - other.x, dy = node.y - other.y;
            const min = (node.size + other.size) / 2 + gap * .6;
            if (Math.abs(dx) >= min || Math.abs(dy) >= min) continue;
            const d = Math.hypot(dx, dy) || .001;
            if (d >= min) continue;
            const amount = (min - d) * (other.entry.anchor ? 1 : .55);
            node.x += dx / d * amount;
            node.y += dy / d * amount;
          }
        }
      }
    }
    for (const node of nodes) {
      this.resizeCard(node, this.offset.scale);
      if (node.drawX == null || this.reduced || this.paused) {
        node.drawX = node.entry.anchor || this.reduced || this.paused ? node.x : anchors[0].x;
        node.drawY = node.entry.anchor || this.reduced || this.paused ? node.y : anchors[0].y;
        node.launch = performance.now() + Math.min(node.sequence * 24, 200);
      }
    }
    this.wake();
    this.draw();
  }
  audienceScale(game) {
    // Dense views reserve most of the area for games with large audiences.
    return game[7] ? Math.min(1, Math.pow(game[7] / 8e6, .32)) : 0;
  }
  buildEdges() {
    this.defs.replaceChildren();
    this.edgeLayer.querySelectorAll("path").forEach(path => path.remove());
    this.lines = [];
    this.contacts.clear();
    this.impacts.clear();
    this.settleUntil = performance.now() + 750;
    const link = (anchor, child, score, branch = false) => {
        if (!score) return;
        if (this.dense) {
          this.lines.push({anchor, child, branch});
          return;
        }
        const id = `line-${this.lines.length}`;
        const gradient = svgElement("linearGradient", {id, gradientUnits: "userSpaceOnUse"});
        const start = svgElement("stop", {offset: "0%", "stop-color": `hsl(${anchor.hue} 84% 77%)`});
        const end = svgElement("stop", {offset: "100%", "stop-color": `hsl(${child.hue} 87% 71%)`});
        const middle = svgElement("stop", {offset: "54%", "stop-color": "#c7def2", "stop-opacity": ".52"});
        gradient.append(start, middle, end);
        this.defs.append(gradient);
        const path = svgElement("path", {class: "edge", stroke: `url(#${id})`});
        path.style.setProperty("--opacity", Math.min(.96, .21 + score * .86) / (1 + .18 * (this.anchors.length - 1)));
        if (branch) path.classList.add("branch");
        this.edgeLayer.append(path);
        this.lines.push({path, gradient, anchor, child, start, end});
    };
    for (const [a,b,score] of this.tree) link(this.matches[a], this.matches[b], score, true);
    this.matches.forEach((child, i) => {
      const scores = child.entry.scores;
      this.anchors.forEach((anchor, j) => {
        if (i < 12 || scores[j] === Math.max(...scores)) link(anchor, child, scores[j]);
      });
    });
  }
  highlight(node) {
    if (this.focused === node) return;
    this.focused = node;
    if (this.dense) {
      this.dirty = true;
      this.wake();
      return;
    }
    for (const line of this.lines) {
      const active = node === line.anchor || node === line.child;
      line.path.classList.toggle("lit", active);
      line.path.classList.toggle("muted", !!node && !active);
    }
  }
  resizeEffects() {
    if (this.ripples) this.water.resize(this.width, this.height, this.mapScale * this.offset.scale);
    else if (this.water.current) this.water.release();
    this.pixelRatio = this.paused ? 1 : Math.min(2, window.devicePixelRatio || 1);
    const canvas = this.links.canvas;
    const width = this.dense ? Math.round(this.width * this.pixelRatio) : 0;
    const height = this.dense ? Math.round(this.height * this.pixelRatio) : 0;
    if (canvas.width !== width) canvas.width = width;
    if (canvas.height !== height) canvas.height = height;
  }
  setMode(paused, ripples) {
    this.drift = !paused;
    if (this.paused === paused && this.ripples === ripples) return;
    this.paused = paused;
    this.ripples = ripples;
    this.container.classList.toggle("paused", paused);
    if (this.width) this.resizeEffects();
    if (paused) {
      cancelAnimationFrame(this.frame);
      this.frame = null;
      this.dragPath = null;
      this.contacts.clear();
      for (const node of this.graphNodes.values()) {
        node.vx = node.vy = 0;
        node.floating = node.returning = false;
        node.pull = 0;
        node.drawX = node.x;
        node.drawY = node.y;
      }
    }
    this.dirty = true;
    this.wake();
  }
  wake() {
    if (!this.frame) this.frame = requestAnimationFrame(time => this.tick(time));
  }
  tick(time) {
    this.frame = null;
    const dt = Math.max(.001, Math.min(.032, (time - (this.previous ?? time - 16)) / 1000));
    this.previous = time;
    if (this.paused) {
      this.dragPath = null;
      this.draw();
      return;
    }
    let moving = false;
    if (!this.ripples && this.water.until) this.water.clear();
    const flowing = this.water.advance(time, this.graphNodes.values(), this.offset);
    this.sweep(time);
    const nodes = [...this.graphNodes.values()];
    for (const node of nodes) {
      if (node === this.held || node === this.hovered) continue;
      if (!this.reduced && time < node.launch) { moving = true; continue; }
      let x = node.x, y = node.y;
      const drifting = this.drift && !node.entry.anchor && time > this.settleUntil;
      if (drifting) {
        // A narrow stream splits into two slow recirculating flows.
        // Sample at the card position so nearby cards ride the same water.
        const u = (node.drawX - this.centerX) / this.width;
        const v = (node.drawY - this.centerY) / this.height;
        const t = time / 1000;
        const cross = 6 * v + .65 * Math.sin(4 * u + t * .46);
        const along = 4 * u - .36 * t;
        // A slowly changing current gathers neighbours, then lets them part.
        const current = .76 + .24 * Math.sin(t * .43 + 5 * u - 3 * v);
        const travel = Math.min(68 * this.mapScale, node.size * .57) * current;
        x += travel * (Math.cos(cross) * Math.cos(along) + .3 * Math.sin(t * .73 + v * 7));
        y += travel * (.86 * Math.sin(cross) * Math.sin(along) + .32 * Math.cos(u * 8 - t * .56));

      }
      if (flowing && !node.entry.anchor) this.water.push(node, this.offset, dt);
      const floating = node.returning || node.floating || drifting;
      const stiffness = node.pull || (floating ? 6.5 : 150);
      const damping = Math.exp(-(node.pull ? 1.43 * Math.sqrt(stiffness) : floating ? 4.2 : 17) * dt);
      if (node.pull && this.held == null && Math.hypot(node.x - node.drawX, node.y - node.drawY) < node.size * .4) {
        node.pull = 0;
      }
      node.vx = (node.vx + (x - node.drawX) * stiffness * dt) * damping;
      node.vy = (node.vy + (y - node.drawY) * stiffness * dt) * damping;
      if (this.reduced || Math.abs(x - node.drawX) + Math.abs(y - node.drawY)
          + Math.abs(node.vx) + Math.abs(node.vy) < .1) {
        node.returning = node.floating = false;
        node.drawX = x;
        node.drawY = y;
        node.vx = node.vy = 0;
      } else {
        node.drawX += node.vx * dt;
        node.drawY += node.vy * dt;
        moving = true;
      }
    }
    if ((!this.reduced || this.held) && (moving || this.held || flowing || this.drift) && (this.held || time > this.settleUntil)) {
      moving = this.collide(nodes, time) || moving;
    }
    this.draw();
    if (moving || flowing || (this.drift && nodes.length)) this.wake();
  }
  resolveContact(a, b, time, contacts = this.contacts) {
    const dx = a.drawX - b.drawX, dy = a.drawY - b.drawY;
    const radius = (a.size + b.size) * .5 + (a === this.held || b === this.held ? this.held.size * .04 : 0);
    const squared = dx * dx + dy * dy;
    if (squared >= radius * radius) return false;
    const d = Math.sqrt(squared);
    const nx = d ? dx / d : 1, ny = d ? dy / d : 0;
    const depth = radius - d;
    const ia = a === this.held || a === this.hovered ? 0 : (a.entry.anchor ? .52 : 1) / a.size;
    const ib = b === this.held || b === this.hovered ? 0 : (b.entry.anchor ? .52 : 1) / b.size;
    const mass = ia + ib;
    if (!mass) return false;
    const speed = (a.vx - b.vx) * nx + (a.vy - b.vy) * ny;
    const key = Math.min(a.sequence,b.sequence) * 256 + Math.max(a.sequence,b.sequence);
    const impact = !this.impacts.has(key) && !this.contacts.has(key) && !contacts.has(key)
      && time > this.settleUntil && (this.held || speed < -1 || depth > .25);
    // A single outward impulse separates the pair. Subsequent solver passes
    // remove penetration without repeatedly adding energy or ringing again.
    const rebound = impact ? Math.min(64 * this.mapScale, radius * .65) : 0;
    const impulse = Math.min(240 * this.mapScale,
      Math.max(0, -speed) + Math.max(rebound, -speed * .76, depth * 4));
    const shift = (node, weight) => {
      if (!weight) return;
      node.drawX += nx * depth * weight;
      node.drawY += ny * depth * weight;
      node.vx += nx * impulse * weight;
      node.vy += ny * impulse * weight;
      node.floating = true;
    };
    shift(a, ia / mass);
    shift(b, -ib / mass);
    // A head-on swap needs a tangential path back to the two home positions.
    // Otherwise the two restoring forces can balance at the contact point.
    const tx = a.x - b.x, ty = a.y - b.y;
    if (!this.held && tx * nx + ty * ny < 0) {
      const side = Math.sign(ty * nx - tx * ny) || 1;
      const slide = side * Math.min(radius * .035, Math.sqrt(depth * radius) * .46);
      a.drawX -= ny * slide * ia / mass;
      a.drawY += nx * slide * ia / mass;
      b.drawX += ny * slide * ib / mass;
      b.drawY -= nx * slide * ib / mass;
    }
    if (impact) {
      this.impacts.set(key, {a, b, time});
      const pan = ((a.drawX + b.drawX) * this.offset.scale + 2 * this.offset.x) / this.width - 1;
      const separation = (a.drawX - b.drawX) * this.offset.scale / this.width;
      this.sound(false, pan, a.size / this.mapScale, b.size / this.mapScale,
        Math.min(.95, .22 + impulse / (155 * this.mapScale)), separation);
    }
    contacts.add(key);
    return depth > .05;
  }
  collide(nodes, time) {
    // Sweep sorted intervals so separated cards never enter the narrow phase.
    const contacts = new Set();
    let moving = false;
    for (let pass = 0; pass < (this.held ? 4 : 2); pass++) {
      nodes.sort((a,b) => (a.drawX - a.size / 2) - (b.drawX - b.size / 2));
      for (let i = 0; i < nodes.length; i++) {
        const a = nodes[i];
        for (let j = i + 1; j < nodes.length; j++) {
          const b = nodes[j];
          if (b.drawX - b.size / 2 > a.drawX + a.size / 2 + (this.held?.size ?? 0) * .04) break;
          moving = this.resolveContact(a, b, time, contacts) || moving;
        }
      }
    }
    // A spring returning to the same contact is still the same impact.
    // Rearm only once the cards have genuinely moved apart.
    for (const [key, pair] of this.impacts) {
      const {a, b} = pair;
      const radius = (a.size + b.size) / 2;
      const released = Math.hypot(a.drawX - b.drawX, a.drawY - b.drawY) >
        radius + Math.max(22 * this.mapScale, radius * .32);
      if (released && time - pair.time > 650) this.impacts.delete(key);
    }
    this.contacts = contacts;
    return moving;
  }
  drawDense() {
    const ctx = this.links;
    const {x,y,scale} = this.offset;
    const ratio = this.pixelRatio;
    ctx.resetTransform();
    ctx.clearRect(0, 0, ctx.canvas.width, ctx.canvas.height);
    ctx.setTransform(ratio * scale, 0, 0, ratio * scale, ratio * x, ratio * y);
    for (const type of [0, 1, 2]) {
      if (type === 2 && !this.focused) continue;
      ctx.beginPath();
      for (const {anchor, child, branch} of this.lines) {
        const active = this.focused === anchor || this.focused === child;
        if ((active ? 2 : Number(branch)) !== type) continue;
        ctx.moveTo(anchor.drawX, anchor.drawY);
        ctx.lineTo(child.drawX, child.drawY);
      }
      ctx.strokeStyle = type === 2 ? "#c3f3ff" : type ? "#c6defa70" : "#9fc4e427";
      ctx.setLineDash(type === 1 ? [3,4] : []);
      ctx.lineWidth = (type === 2 ? 1.6 : 1) / Math.sqrt(scale);
      ctx.stroke();
    }
  }
  draw() {
    const scale = this.offset.scale;
    let changed = this.dirty;
    for (const node of this.graphNodes.values()) {
      const x = node.drawX * scale, y = node.drawY * scale;
      node.changed = this.dirty || Math.abs(x - node.lastX) > .06 || Math.abs(y - node.lastY) > .06
        || node.lastX == null;
      if (!node.changed) continue;
      changed = true;
      node.lastX = x;
      node.lastY = y;
      node.element.style.transform = `translate(${x}px,${y}px)`;
    }
    this.dirty = false;
    if (this.dense) {
      if (changed) this.drawDense();
      return;
    }
    for (const {path, gradient, anchor, child} of this.lines) {
      if (!anchor.changed && !child.changed) continue;
      const {drawX: ax, drawY: ay} = anchor;
      const {drawX: cx, drawY: cy} = child;
      const x = cx - ax, y = cy - ay;
      const bend = this.anchors.length === 1
        ? Math.sign(x * y) * (Math.abs(x) > this.width * .32 ? .17 : -.1)
        : ((child.sequence % 3) - 1) * .16;
      path.setAttribute("d", `M${ax} ${ay} C${ax + x * .36 - y * bend} ${ay + y * .24 + x * bend}, ${ax + x * .73 - y * bend} ${ay + y * .76 + x * bend}, ${cx} ${cy}`);
      gradient.setAttribute("x1", ax);
      gradient.setAttribute("x2", cx);
      gradient.setAttribute("y1", ay);
      gradient.setAttribute("y2", cy);
    }
  }
}
