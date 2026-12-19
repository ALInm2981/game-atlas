// A damped height field. The pointer displaces a continuous strip of water,
// and the same surface slopes drive both highlights and the floating cards.
class WaterSurface {
  constructor(canvas) {
    this.ctx = canvas.getContext("2d");
  }
  resize(width, height, scale) {
    this.clear();
    this.scale = scale;
    const step = Math.max(2, Math.sqrt(width * height / 125000), scale * 3.2);
    this.w = Math.max(3, Math.ceil(width / step));
    this.h = Math.max(3, Math.ceil(height / step));
    this.cell = step;
    this.ctx.canvas.width = this.w;
    this.ctx.canvas.height = this.h;
    this.current = new Float32Array(this.w * this.h);
    this.previous = new Float32Array(this.w * this.h);
    this.light = Array.from({length: 6}, () => new Float32Array(this.w * this.h));
    this.nextLight = 0;
    this.image = this.ctx.createImageData(this.w, this.h);
    this.speed = Math.min(.46, (.46 * scale * 3.2 / step));
  }
  release() {
    this.until = 0;
    this.cursor = null;
    this.current = this.previous = this.image = this.light = null;
    this.ctx.canvas.width = this.ctx.canvas.height = 0;
  }
  clear() {
    this.until = 0;
    this.cursor = null;
    this.current?.fill(0);
    this.previous?.fill(0);
    this.ctx.clearRect(0, 0, this.ctx.canvas.width, this.ctx.canvas.height);
  }
  move(x, y, time) {
    if (!this.current) return;
    x /= this.cell;
    y /= this.cell;
    const last = this.cursor;
    this.cursor = {x, y, time};
    if (!last || time - last.time > 140) return;
    const dx = x - last.x, dy = y - last.y;
    const length = Math.hypot(dx, dy);
    if (!length) return;
    const radius = Math.max(1.7, 16 * this.scale / this.cell);
    const strength = Math.min(1, length / radius);
    const steps = Math.ceil(length / (radius * .45));
    const {current, w, h} = this;
    for (let k = 1; k <= steps; k++) {
      const cx = last.x + dx * k / steps, cy = last.y + dy * k / steps;
      for (let j = Math.max(1, Math.floor(cy - radius)); j <= Math.min(h - 2, cy + radius); j++) {
        for (let i = Math.max(1, Math.floor(cx - radius)); i <= Math.min(w - 2, cx + radius); i++) {
          const r = ((i - cx) ** 2 + (j - cy) ** 2) / radius ** 2;
          if (r >= 1) continue;
          const index = j * w + i;
          current[index] = Math.min(3, current[index] + strength * (1 - r) ** 2 * .52);
        }
      }
    }
    if (!this.until) this.last = time - 17;
    this.until = time + 1650;
  }
  // Accumulate a light direction per colour channel only inside each card's
  // falloff radius. Reuse the field between updates while the surface moves.
  illuminate(nodes, offset) {
    const {w, h, cell, light} = this;
    for (const channel of light) channel.fill(0);
    for (const node of nodes) {
      const x = (node.drawX * offset.scale + offset.x) / cell;
      const y = (node.drawY * offset.scale + offset.y) / cell;
      const radius = node.size * offset.scale / (2 * cell);
      const reach = Math.max(8, radius * 4.8);
      const hue = node.hue / 60;
      const channel = phase => {
        const k = (hue + phase) % 6;
        return .09 + .91 * Math.max(0, Math.min(1, Math.abs(k - 3) - 1));
      };
      const red = channel(0), green = channel(4), blue = channel(2);
      for (let row = Math.max(0, Math.floor(y - reach)); row < Math.min(h, y + reach); row++) {
        const dy = y - row;
        for (let col = Math.max(0, Math.floor(x - reach)); col < Math.min(w, x + reach); col++) {
          const dx = x - col, d2 = dx * dx + dy * dy;
          if (d2 >= reach * reach) continue;
          const i = row * w + col;
          const gain = 3.6 * Math.min(1, radius / 6) * (1 - d2 / (reach * reach)) ** 2 / Math.sqrt(d2 + 1);
          const u = gain * dx, v = gain * dy;
          light[0][i] += u * red;
          light[1][i] += v * red;
          light[2][i] += u * green;
          light[3][i] += v * green;
          light[4][i] += u * blue;
          light[5][i] += v * blue;
        }
      }
    }
  }
  advance(time, nodes, offset) {
    if (!this.until) return false;
    if (time > this.until) { this.clear(); return false; }
    if (time - this.last < 15) return true;
    this.last = time;
    if (time >= this.nextLight) {
      this.illuminate(nodes, offset);
      this.nextLight = time + 105;
    }
    const [rx, ry, gx, gy, bx, by] = this.light;
    const {w, h, current: a, previous: b, speed} = this;
    const pixels = this.image.data;
    for (let y = 1; y < h - 1; y++) {
      for (let i = y * w + 1, end = i + w - 2; i < end; i++) {
        const sx = a[i-1] - a[i+1], sy = a[i-w] - a[i+w];
        const laplace = a[i-1] + a[i+1] + a[i-w] + a[i+w] - 4 * a[i];
        b[i] = (a[i] + .934 * (a[i] - b[i]) + speed * laplace) * .996;
        const j = i * 4;
        const energy = Math.abs(sx) + Math.abs(sy);
        if (energy < .004) { pixels[j+3] = 0; continue; }
        const r = sx * rx[i] + sy * ry[i];
        const g = sx * gx[i] + sy * gy[i];
        const blue = sx * bx[i] + sy * by[i];
        const peak = Math.max(0, r, g, blue);
        const ambient = energy * .09;
        const gain = 255 / (peak + ambient);
        pixels[j] = gain * (r + .52 * ambient);
        pixels[j+1] = gain * (g + .77 * ambient);
        pixels[j+2] = gain * (blue + ambient);
        pixels[j+3] = Math.min(106, 82 * (ambient + Math.max(peak, -.16 * Math.min(r, g, blue))));
      }
    }
    this.previous = a;
    this.current = b;
    this.ctx.putImageData(this.image, 0, 0);
    return true;
  }
  push(node, offset, dt) {
    const x = Math.round((node.drawX * offset.scale + offset.x) / this.cell);
    const y = Math.round((node.drawY * offset.scale + offset.y) / this.cell);
    const {current, w, h} = this;
    const r = Math.max(1, Math.round(node.size * offset.scale * .28 / this.cell));
    if (x < r || x >= w-r || y < r || y >= h-r) return;
    const i = y * w + x;
    const force = 520 * dt * this.scale / offset.scale;
    const dx = (current[i-r] - current[i+r]) * force;
    const dy = (current[i-r*w] - current[i+r*w]) * force;
    if (Math.abs(dx) + Math.abs(dy) < .04) return;
    node.vx += dx;
    node.vy += dy;
    node.floating = true;
  }
}
