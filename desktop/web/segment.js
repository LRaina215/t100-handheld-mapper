// 0 unknown, 1 trajectory-supported footprint, 2 detached candidates, 3 inspect.
// Pass [originX,originY,metresPerPixel] as the last argument for another map.
function segmentMap(grid, w, h, track = [], frame) {
  const [ox, oy, res] = frame,
    N = w * h,
    labels = new Uint8Array(N),
    q = new Int32Array(N);
  const known = (i) => grid[i] === 0 || grid[i] === 254,
    cell = (m) => Math.max(1, Math.round(m / res));
  // Grow all observed components touched by the trajectory, including walls.
  const r = cell(0.45),
    seed = (i) => {
      if (!labels[i] && known(i)) {
        labels[i] = 1;
        q[tail++] = i;
      }
    };
  let tail = 0;
  for (const row of track) {
    const x = Math.floor((row[1] - ox) / res),
      y = h - 1 - Math.floor((row[2] - oy) / res);
    for (let a = Math.max(0, y - r); a <= Math.min(h - 1, y + r); a++)
      for (let b = Math.max(0, x - r); b <= Math.min(w - 1, x + r); b++)
        if ((b - x) ** 2 + (a - y) ** 2 <= r * r) seed(a * w + b);
  }
  // No usable poses: seed the largest observed region containing free ground.
  function grow() {
    for (let j = 0; j < tail; j++) {
      const i = q[j],
        x = i % w,
        y = (i / w) | 0;
      for (let a = Math.max(0, y - 1); a <= Math.min(h - 1, y + 1); a++)
        for (let b = Math.max(0, x - 1); b <= Math.min(w - 1, x + 1); b++) seed(a * w + b);
    }
  }
  if (!tail) {
    let best = -1,
      score = -1;
    for (let i = 0; i < N; i++)
      if (!labels[i] && known(i)) {
        tail = 0;
        seed(i);
        grow();
        let free = 0;
        for (let j = 0; j < tail; j++) free += grid[q[j]] === 254;
        if (free * (N + 1) + tail > score) {
          score = free * (N + 1) + tail;
          best = i;
        }
      }
    if (best < 0) return labels;
    labels.fill(0);
    tail = 0;
    seed(best);
  }
  grow();
  // Eight-neighbour clearance to the core. Unknown cells are measured, never selected.
  const d = new Uint16Array(N);
  d.fill(65535);
  for (let j = 0; j < tail; j++) d[q[j]] = 0;
  const steps = cell(3.5) + 1;
  for (let j = 0; j < tail; j++) {
    const i = q[j],
      x = i % w,
      y = (i / w) | 0,
      n = d[i] + 1;
    if (n > steps) break;
    for (let a = Math.max(0, y - 1); a <= Math.min(h - 1, y + 1); a++)
      for (let b = Math.max(0, x - 1); b <= Math.min(w - 1, x + 1); b++) {
        const k = a * w + b;
        if (d[k] === 65535) {
          d[k] = n;
          q[tail++] = k;
        }
      }
  }
  // Rejoin short breaks before judging detached evidence. Keep adjacent walls.
  const gap = cell(0.25);
  for (let start = 0; start < N; start++)
    if (!labels[start] && known(start)) {
      tail = 0;
      seed(start);
      let nearest = 65535,
        free = 0,
        sx = 0,
        sy = 0,
        xx = 0,
        yy = 0,
        xy = 0;
      for (let j = 0; j < tail; j++) {
        const i = q[j],
          x = i % w,
          y = (i / w) | 0;
        nearest = Math.min(nearest, d[i]);
        free += grid[i] === 254;
        sx += x;
        sy += y;
        xx += x * x;
        yy += y * y;
        xy += x * y;
        for (let a = Math.max(0, y - gap); a <= Math.min(h - 1, y + gap); a++)
          for (let b = Math.max(0, x - gap); b <= Math.min(w - 1, x + gap); b++) seed(a * w + b);
      }
      if (nearest <= cell(0.3)) continue;
      // A long, narrow group could be a wall or rail even without ground returns.
      const m = tail,
        A = xx / m - (sx / m) ** 2,
        B = yy / m - (sy / m) ** 2,
        C = xy / m - (sx * sy) / (m * m);
      const delta = Math.hypot(A - B, 2 * C);
      const line =
        (A + B + delta) * 0.5 * res * res >= 0.3 ** 2 &&
        (A + B - delta) * 0.5 * res * res <= 0.12 ** 2;
      const isolated = nearest > cell(3.5) || (nearest > cell(1) && m <= 5);
      const tag = isolated && !free && !line ? 2 : 3;
      for (let j = 0; j < tail; j++) labels[q[j]] = tag;
    }
  return labels;
}

// The occupancy image is only a thin height interval; identify whole disconnected
// objects from all unmasked XY columns as well. Outside columns have sparse IDs.
// frame = [bottom-left origin X,Y in metres, cell size]. No coordinate clipping.
function extendIslands(labels, pointNumbers, mask, w, h, track = [], extra = [], frame) {
  const N = w * h,
    M = pointNumbers.length,
    selected = new Uint8Array(M),
    ids = [],
    [ox, oy, res] = frame;
  const take = (i) => {
    if (!selected[i]) {
      selected[i] = 1;
      ids.push(i);
    }
  };
  // Aggregate into ~60 cm tiles. Eight-way connections bridge sparse sampling
  // within objects, so wall faces and their floor/ceiling fringes stay together.
  const size = Math.max(1, Math.round(0.6 / res)),
    groups = new Map(),
    tiles = [];
  const key = (u, v) => u + ',' + v;
  let visible = 0;
  for (let i = 0; i < M; i++) {
    if (labels[i] === 2) take(i);
    if (mask[i] || !pointNumbers[i]) continue;
    const x = i < N ? i % w : extra[i - N][0],
      y = i < N ? (i / w) | 0 : extra[i - N][1];
    const u = Math.floor(x / size),
      v = Math.floor(y / size),
      k = key(u, v);
    let t = groups.get(k);
    if (!t) {
      t = { u, v, ids: [], n: 0, anchor: false, comp: null };
      groups.set(k, t);
      tiles.push(t);
    }
    t.ids.push(i);
    t.n += pointNumbers[i];
    visible += pointNumbers[i];
  }
  if (!visible) return Uint32Array.from(ids);
  // Every independently traversed patch is protected, even if a gap in the
  // point cloud splits the path. Protect the largest component as a fallback.
  for (let row of track) {
    const x = (row[1] - ox) / res,
      y = h - 1 - (row[2] - oy) / res;
    const u = Math.floor(x / size),
      v = Math.floor(y / size);
    for (let a = u - 1; a <= u + 1; a++)
      for (let b = v - 1; b <= v + 1; b++) {
        const t = groups.get(key(a, b));
        if (t) t.anchor = true;
      }
  }
  const components = [];
  let largest = null;
  for (let tile of tiles)
    if (!tile.comp) {
      const c = { items: [tile], anchor: false, n: 0 };
      tile.comp = c;
      components.push(c);
      for (let q = 0; q < c.items.length; q++) {
        const t = c.items[q];
        c.anchor ||= t.anchor;
        c.n += t.n;
        for (let a = t.u - 1; a <= t.u + 1; a++)
          for (let b = t.v - 1; b <= t.v + 1; b++) {
            const other = groups.get(key(a, b));
            if (other && !other.comp) {
              other.comp = c;
              c.items.push(other);
            }
          }
      }
      if (!largest || largest.n < c.n) largest = c;
    }
  largest.anchor = true;
  // Do not merge adjacent ambiguous fragments into the selection automatically.
  for (const c of components) {
    if (c.anchor) continue;
    let nearby = false;
    for (let t of c.items) {
      for (let a = t.u - 2; a <= t.u + 2; a++)
        for (let b = t.v - 2; b <= t.v + 2; b++) if (groups.get(key(a, b))?.comp.anchor) nearby = true;
      if (nearby) break;
    }
    if (!nearby) for (const t of c.items) for (const i of t.ids) take(i);
  }
  // Add detached occupancy cells that have no representative point in the
  // downsampled PCD, only when every visible return in that fragment is selected.
  const seen = new Uint8Array(N),
    queue = new Int32Array(N),
    gap = Math.max(1, Math.round(0.25 / res));
  for (let i = 0; i < N; i++)
    if (!seen[i] && labels[i] >= 2) {
      let inside = 0,
        outside = 0,
        n = 1;
      queue[0] = i;
      seen[i] = 1;
      for (let q = 0; q < n; q++) {
        const j = queue[q],
          x = j % w,
          y = (j / w) | 0;
        if (pointNumbers[j] && !mask[j]) {
          if (selected[j]) inside++;
          else outside++;
        }
        for (let a = Math.max(y - gap, 0); a <= Math.min(h - 1, y + gap); a++)
          for (let b = Math.max(x - gap, 0); b <= Math.min(w - 1, x + gap); b++) {
            let k = a * w + b;
            if (!seen[k] && labels[k] >= 2) {
              queue[n++] = k;
              seen[k] = 1;
            }
          }
      }
      if (inside > 0 && !outside) for (let q = 0; q < n; q++) take(queue[q]);
    }
  return Uint32Array.from(ids);
}

// The operator remains near the back of the instrument in its own coordinates
// while walls and furniture recur at fixed coordinates in the world. Estimate
// a body-relative cluster only when several distinct positions support it.
// A candidate always requires an explicit delete action in the editor.
function operatorCandidates(points, trajectory, floor, heights) {
  if (floor === null) return [];
  if (trajectory.length < 12 || trajectory.some((row) => row.length < 8)) return [];
  const poses = trajectory.map(([t, x, y, z, qx, qy, qz, qw]) => {
    const q2 = qx * qx + qy * qy + qz * qz + qw * qw;
    if (!(q2 > 0.99 && q2 < 1.01)) return null;
    const k = 2 / q2;
    return {
      t,
      x,
      y,
      z,
      patch: Math.floor(x / 0.5) + ',' + Math.floor(y / 0.5),
      // World to body (transpose of the quaternion's rotation matrix).
      m: [
        1 - k * (qy * qy + qz * qz),
        k * (qx * qy + qz * qw),
        k * (qx * qz - qy * qw),
        k * (qx * qy - qz * qw),
        1 - k * (qx * qx + qz * qz),
        k * (qy * qz + qx * qw),
        k * (qx * qz + qy * qw),
        k * (qy * qz - qx * qw),
        1 - k * (qx * qx + qy * qy),
      ],
    };
  });
  if (poses.includes(null)) return [];
  function poseIndex(t) {
    let lo = 0,
      hi = poses.length - 1;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (t > (poses[mid].t + poses[mid + 1].t) / 2) lo = mid + 1;
      else hi = mid;
    }
    return lo;
  }
  const votes = new Map(),
    nearby = [];
  for (let j = 0; j < points.length; j += 5) {
    const time = points[j + 4];
    const above = heights ? heights[j / 5] / 1000 : points[j + 2] / 200 - floor;
    if (!Number.isFinite(time) || above < 0.1) continue;
    const f = poseIndex(time),
      pose = poses[f],
      m = pose.m;
    if (Math.abs(pose.t - time) > 0.005) continue;
    const x = points[j] / 200 - pose.x,
      y = points[j + 1] / 200 - pose.y,
      z = points[j + 2] / 200 - pose.z;
    if (x * x + y * y + z * z > 1) continue;
    // Calibrated T100 mount, same optical origin as tools/octomap/scan_input.py.
    const a = m[0] * x + m[1] * y + m[2] * z + 0.011;
    const b = m[3] * x + m[4] * y + m[5] * z + 0.02329;
    const c = m[6] * x + m[7] * y + m[8] * z - 0.04412;
    if (a >= -0.2 || a <= -0.72 || Math.abs(b) >= 0.28 || Math.abs(c) >= 0.35) continue;
    const u = Math.floor(a / 0.05),
      v = Math.floor(b / 0.05),
      w = Math.floor(c / 0.05);
    const key = (u * 32 + v) * 32 + w;
    let cell = votes.get(key);
    if (!cell) {
      cell = {
        a: (u + 0.5) * 0.05,
        b: (v + 0.5) * 0.05,
        c: (w + 0.5) * 0.05,
        patches: new Set(),
        frames: new Set(),
      };
      votes.set(key, cell);
    }
    cell.frames.add(f);
    cell.patches.add(pose.patch);
    nearby.push({ a, b, c, j, f });
  }
  const core = [...votes.values()].filter((o) => o.frames.size >= 10 && o.patches.size >= 6);
  if (!core.length) return [];
  const strength = (o) => o.patches.size * Math.sqrt(o.frames.size);
  const mode = core.reduce((l, r) => (strength(l) > strength(r) ? l : r));
  const distance2 = (l, r) => (l.a - r.a) ** 2 + (l.b - r.b) ** 2 + (l.c - r.c) ** 2;
  const centers = core.filter((o) => distance2(o, mode) < 0.22 ** 2);
  const selected = nearby.filter((p) => centers.some((o) => distance2(p, o) < 0.065 ** 2));
  // Sparse lookup of candidate points near a world location. More distant,
  // independent observations in two different frames indicate static geometry.
  const hash = new Map(),
    candidates = new Set();
  const radius = 13; // 6.5 cm in viewer units
  const key = (x, y, z) => (x * 65536 + y) * 65536 + z;
  let low = Infinity,
    high = -Infinity;
  for (const c of selected) {
    const j = c.j;
    candidates.add(j);
    low = Math.min(low, points[j + 2] - radius);
    high = Math.max(high, points[j + 2] + radius);
    const x = Math.floor(points[j] / radius),
      y = Math.floor(points[j + 1] / radius),
      z = Math.floor(points[j + 2] / radius);
    for (let a = x - 1; a <= x + 1; a++)
      for (let b = y - 1; b <= y + 1; b++)
        for (let h = z - 1; h <= z + 1; h++) {
          const k = key(a, b, h);
          if (!hash.has(k)) hash.set(k, []);
          hash.get(k).push(c);
        }
    c.support = new Set();
  }
  for (let j = 0; j < points.length; j += 5) {
    const z = points[j + 2];
    if (z < low || z > high || candidates.has(j)) continue;
    const x = points[j],
      y = points[j + 1];
    const close = hash.get(
      key(Math.floor(x / radius), Math.floor(y / radius), Math.floor(z / radius)),
    );
    if (!close) continue;
    const f = poseIndex(points[j + 4]),
      origin = poses[f];
    for (const c of close) {
      if (c.support.size >= 2 || c.f === f) continue;
      if (
        (points[c.j] - x) ** 2 + (points[c.j + 1] - y) ** 2 + (points[c.j + 2] - z) ** 2 >
        radius * radius
      )
        continue;
      const other = poses[c.f];
      if ((origin.x - other.x) ** 2 + (origin.y - other.y) ** 2 + (origin.z - other.z) ** 2 > 0.3 ** 2)
        c.support.add(f);
    }
  }
  return selected.filter((c) => c.support.size < 2).map((c) => c.j / 5);
}
