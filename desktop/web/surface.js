// xyz are stored in 5 mm ticks. Fit about the clicked point to avoid a large
// world offset in the covariance, and return a plane in world metres.
function estimateSurface(points, index, options = {}) {
  const count = points.length / 5,
    accept = options.accept;
  if (!Number.isInteger(index) || index < 0 || index >= count || (accept && !accept(index))) return null;
  const k = index * 5,
    ax = points[k],
    ay = points[k + 1],
    az = points[k + 2],
    anchor = [ax * 0.005, ay * 0.005, az * 0.005];
  const bins = new Map();
  for (let i = 0, j = 0; i < count; i++, j += 5) {
    let x = points[j] - ax,
      y = points[j + 1] - ay,
      z = points[j + 2] - az;
    const d = x * x + y * y + z * z;
    if (d > 320 * 320 || (accept && !accept(i))) continue;
    // One vote per 2 cm voxel, even if a close object has many more returns.
    const key = (Math.round(x / 4) * 256 + Math.round(y / 4)) * 256 + Math.round(z / 4);
    if (!bins.has(key) || d === 0) bins.set(key, { i, x: x * 5, y: y * 5, z: z * 5, d: d * 25 });
  }
  const all = Array.from(bins.values());
  let sample = all.filter((p) => p.d <= 850 * 850);
  if (sample.length < 12) return null;
  let radius = 850;
  for (const r of [240, 360, 510, 700]) {
    const group = sample.filter((p) => p.d <= r * r);
    if (group.length >= 90) {
      sample = group;
      radius = r;
      break;
    }
  }
  const n = sample.length;
  for (const p of sample) p.w = 1 / (1 + (3 * p.d) / (radius * radius));
  const cross = (a, b, c) => {
    const x = b.x - a.x,
      y = b.y - a.y,
      z = b.z - a.z,
      u = c.x - a.x,
      v = c.y - a.y,
      w = c.z - a.z;
    const l = y * w - z * v,
      m = z * u - x * w,
      h = x * v - y * u,
      s = Math.hypot(l, m, h);
    if (s < radius * radius * 0.015) return null;
    const d = -(a.x * l + a.y * m + a.z * h) / s;
    return Math.abs(d) <= 18 ? [l / s, m / s, h / s, d] : null;
  };
  const dist = (t, p) => t[0] * p.x + t[1] * p.y + t[2] * p.z + t[3];
  let seed = 0x2a134557 ^ index;
  const any = () => {
    seed = (1664525 * seed + 1013904223) >>> 0;
    return sample[Math.floor((seed * n) / 4294967296)];
  };
  let best = 0,
    t = null;
  const origin = { x: 0, y: 0, z: 0 };
  for (let i = -3; i < 224; i++) {
    const f =
      i < 0 ? [+(i === -3), +(i === -2), +(i === -1), 0] : cross(i % 3 === 0 ? origin : any(), any(), any());
    if (!f) continue;
    let score = 0,
      hits = 0;
    for (const p of sample) {
      const r = dist(f, p) / 16;
      if (r > -1 && r < 1) {
        score += p.w * (1 - r * r) ** 2;
        hits++;
      }
    }
    if (hits < n * 0.22) continue;
    score /= 1 + (f[3] / 20) ** 2;
    if (score > best) {
      best = score;
      t = f;
    }
  }
  if (!t) return null;
  // Tukey reweighting and symmetric eigensolve. Never fix a particular
  // axis as dependent; vertical and tilted walls get the same estimator.
  const local = sample;
  let spread, prev;
  // Improve angular accuracy on broad surfaces; admit only points which
  // agree with the previous scale. Revert if local support is lost.
  for (let round = 0; round < 12; round++) {
    if (round === 5 || round === 7 || round === 9) {
      const reach = Math.min(1600, radius * (round === 5 ? 2 : round === 7 ? 4 : 7));
      sample = all.filter((p) => p.d <= reach * reach && Math.abs(dist(t, p)) <= 22);
      for (const p of sample) p.w = 1 / (1 + (1.5 * p.d) / (reach * reach));
    }
    let total = 0,
      x = 0,
      y = 0,
      z = 0;
    for (const p of sample) {
      const r = dist(t, p) / (round < 2 ? 20 : round < 5 ? 15 : round < 10 ? 19 : 11);
      p.weight = Math.abs(r) < 1 ? p.w * (1 - r * r) ** 2 : 0;
      const w = p.weight;
      total += w;
      x += p.x * w;
      y += p.y * w;
      z += p.z * w;
    }
    if (total < 3) {
      if (prev) break;
      return null;
    }
    x /= total;
    y /= total;
    z /= total;
    const a = [
        [0, 0, 0],
        [0, 0, 0],
        [0, 0, 0],
      ],
      v = [
        [1, 0, 0],
        [0, 1, 0],
        [0, 0, 1],
      ];
    for (const p of sample) {
      if (!p.weight) continue;
      const d = [p.x - x, p.y - y, p.z - z];
      for (let i = 0; i < 3; i++)
        for (let j = i; j < 3; j++) a[i][j] = a[j][i] = a[i][j] + (d[i] * d[j] * p.weight) / total;
    }
    for (let it = 0; it < 8; it++)
      for (const [i, j] of [
        [0, 1],
        [0, 2],
        [1, 2],
      ]) {
        if (Math.abs(a[i][j]) < 1e-8) continue;
        const angle = 0.5 * Math.atan2(2 * a[i][j], a[j][j] - a[i][i]),
          c = Math.cos(angle),
          s = Math.sin(angle);
        const turn = (arr) => {
          const u = arr[i],
            w = arr[j];
          arr[i] = c * u - s * w;
          arr[j] = s * u + c * w;
        };
        for (let h = 0; h < 3; h++) {
          turn(a[h]);
          turn(v[h]);
        }
        for (let h = 0; h < 3; h++) {
          const u = a[i][h],
            w = a[j][h];
          a[i][h] = c * u - s * w;
          a[j][h] = s * u + c * w;
        }
      }
    const [l, m, h] = [0, 1, 2].sort((i, j) => a[i][i] - a[j][j]);
    if (round < 5) spread = [a[l][l], a[m][m], a[h][h]];
    const f = v.map((row) => row[l]);
    f.push(-(f[0] * x + f[1] * y + f[2] * z));
    if (prev) {
      const align = Math.abs(f[0] * prev[0] + f[1] * prev[1] + f[2] * prev[2]);
      if (align < 0.996 || Math.abs(f[3]) > 15) break;
      let d = 0;
      for (const p of local) if (Math.abs(dist(prev, p)) <= 15 && Math.abs(dist(f, p)) > 15) d++;
      if (d > n * 0.06) break;
    }
    t = f;
    if (round === 4) prev = t;
  }
  if (Math.abs(t[3]) > 15 || spread[1] < Math.max(225, spread[0] * 16, spread[2] * 0.015)) return null;
  let support = 0;
  for (const p of local) if (Math.abs(dist(t, p)) <= 15) support++;
  if (support < Math.max(12, n * 0.23)) return null;
  const ids = [];
  let sum = 0;
  for (let i = 0, j = 0; i < count; i++, j += 5) {
    const x = points[j] - ax,
      y = points[j + 1] - ay,
      z = points[j + 2] - az;
    if (25 * (x * x + y * y + z * z) > radius * radius || (accept && !accept(i))) continue;
    const r = 5 * (t[0] * x + t[1] * y + t[2] * z) + t[3];
    if (Math.abs(r) <= 15) {
      ids.push(i);
      sum += r * r;
    }
  }
  const normal = t.slice(0, 3);
  if (normal.reduce((x, y) => (Math.abs(y) > Math.abs(x) ? y : x)) < 0)
    for (let j = 0; j < 4; j++) t[j] *= -1;
  const offset = t[3] * 0.001 - t[0] * anchor[0] - t[1] * anchor[1] - t[2] * anchor[2];
  return {
    normal: t.slice(0, 3),
    offset,
    ids: Uint32Array.from(ids),
    rms: Math.sqrt(sum / ids.length) * 0.001,
    anchor,
  };
}

// Grow only along the chosen plane, using a hash of 2D surface samples.
// A plane is a thin slab, never a half-space or a full XYZ column.
function connectedSurface(points, plane, toleranceMm, options = {}) {
  const n = points.length / 5,
    result = new Uint8Array(n),
    accept = options.accept;
  if (!plane || !Number.isFinite(toleranceMm) || toleranceMm < 0) return result;
  const [a, b, c] = plane.normal,
    offset = plane.offset * 200;
  const [x, y, z] = plane.anchor.map((x) => x * 200);
  const l = Math.hypot(a, b),
    u = l > 1e-9 ? [-b / l, a / l, 0] : [1, 0, 0],
    v = [-c * u[1], c * u[0], a * u[1] - b * u[0]];
  const limit = toleranceMm / 5 + 1e-8;
  const tiles = new Map(),
    step = 10,
    stride = 65536;
  let start,
    best = 28 * 28;
  for (let i = 0, j = 0; i < n; i++, j += 5) {
    const X = points[j],
      Y = points[j + 1],
      Z = points[j + 2];
    if (Math.abs(a * X + b * Y + c * Z + offset) > limit || (accept && !accept(i))) continue;
    const dx = X - x,
      dy = Y - y,
      dz = Z - z,
      p = u[0] * dx + u[1] * dy,
      q = v[0] * dx + v[1] * dy + v[2] * dz;
    const key = Math.floor(p / step) * stride + Math.floor(q / step);
    let cell = tiles.get(key);
    if (!cell) {
      cell = { key, p: 0, q: 0, ids: [] };
      tiles.set(key, cell);
    }
    cell.p += p;
    cell.q += q;
    cell.ids.push(i);
    const d = p * p + q * q;
    if (d < best) {
      best = d;
      start = cell;
    }
  }
  if (!start) return result;
  for (const cell of tiles.values()) {
    cell.p /= cell.ids.length;
    cell.q /= cell.ids.length;
  }
  const queue = [start];
  tiles.delete(start.key);
  for (let j = 0; j < queue.length; j++) {
    const cell = queue[j];
    for (const i of cell.ids) result[i] = 1;
    for (let i = -2; i <= 2; i++)
      for (let k = -2; k <= 2; k++) {
        const id = cell.key + i * stride + k,
          next = tiles.get(id);
        if (!next || (next.p - cell.p) ** 2 + (next.q - cell.q) ** 2 > 24 * 24) continue;
        tiles.delete(id);
        queue.push(next);
      }
  }
  return result;
}
