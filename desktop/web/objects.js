// A screen stroke is a search volume. Separate broad surfaces which
// continue outside it, then form XYZ components of the remaining returns.
// Distances are in units of 5 mm; coordinates retain source precision.
function splitStroke(pts, ids, front, accept, focus) {
  const n = ids.length,
    groupOf = new Int32Array(pts.length / 5).fill(-1);
  if (!n) return { ids, groups: [], groupOf, planes: [] };
  const at = (i, j) => pts[i * 5 + j],
    quant = (a, f) => a.sort((x, y) => x - y)[Math.floor((a.length - 1) * f)];
  const dist2 = (i, j) =>
    (at(i, 0) - at(j, 0)) ** 2 + (at(i, 1) - at(j, 1)) ** 2 + (at(i, 2) - at(j, 2)) ** 2;
  const samples = (list, max) =>
    list.length <= max
      ? list
      : Array.from({ length: max }, (_, i) => list[Math.floor(((i + 0.5) * list.length) / max)]);
  const bounds = [Infinity, Infinity, Infinity, -Infinity, -Infinity, -Infinity];
  for (const i of ids) {
    groupOf[i] = -2;
    for (let j = 0; j < 3; j++) {
      const f = at(i, j);
      if (f < bounds[j]) bounds[j] = f;
      if (f > bounds[j + 3]) bounds[j + 3] = f;
    }
  }
  // Estimate sampling distance using only this stroke. Ignore duplicates.
  const nn = [];
  for (const i of samples(ids, 72)) {
    let best = Infinity;
    for (let k = 0; k < n; k++) {
      const d = dist2(i, ids[k]);
      if (d > 0.0001 && d < best) best = d;
    }
    if (best < Infinity) nn.push(Math.sqrt(best));
  }
  const pitch = Math.min(14, Math.max(0.24, nn.length ? quant(nn, 0.5) : 4));
  const pad = Math.min(100, Math.max(37, pitch * 12)),
    side = 8192;
  const cell = (i, step) =>
    (Math.floor(at(i, 0) / step) * side + Math.floor(at(i, 1) / step)) * side + Math.floor(at(i, 2) / step);
  const near = new Set(),
    outside = [],
    planes = [];
  for (const i of ids) near.add(cell(i, pad));
  const nearBounds = new Set();
  for (const key of near)
    for (let j = -1; j <= 1; j++)
      for (let k = -1; k <= 1; k++)
        for (let h = -1; h <= 1; h++) nearBounds.add(key + (side * j + k) * side + h);
  if (n >= 6)
    for (let i = 0, j = 0; j < groupOf.length; i++, j += 5) {
      if (
        groupOf[i] === -2 ||
        pts[j] < bounds[0] - pad ||
        pts[j] > bounds[3] + pad ||
        pts[j + 1] < bounds[1] - pad ||
        pts[j + 1] > bounds[4] + pad ||
        pts[j + 2] < bounds[2] - pad ||
        pts[j + 2] > bounds[5] + pad
      )
        continue;
      if (nearBounds.has(cell(i, pad)) && accept(i)) outside.push(i);
    }
  const D = (p, i) => p[0] * at(i, 0) + p[1] * at(i, 1) + p[2] * at(i, 2) + p[3];
  const cut = Math.max(0.94, Math.min(4.3, pitch * 0.82));
  function plane(i, j, k) {
    const x = at(j, 0) - at(i, 0),
      y = at(j, 1) - at(i, 1),
      z = at(j, 2) - at(i, 2),
      u = at(k, 0) - at(i, 0),
      v = at(k, 1) - at(i, 1),
      w = at(k, 2) - at(i, 2);
    const a = y * w - z * v,
      b = z * u - x * w,
      c = x * v - y * u,
      r = Math.hypot(a, b, c);
    if (r < 3 * pitch * pitch) return null;
    const res = [a / r, b / r, c / r, 0];
    res[3] = -D(res, i);
    return res;
  }
  function improve(p, arr) {
    // Refit on the two best conditioned axes, centered at the local centroid.
    let k = 0;
    for (let j = 1; j < 3; j++) if (Math.abs(p[j]) > Math.abs(p[k])) k = j;
    const a = (k + 1) % 3,
      b = (k + 2) % 3;
    for (let pass = 0; pass < 4; pass++) {
      let x = 0,
        y = 0,
        z = 0,
        w = 0,
        xx = 0,
        yy = 0,
        xy = 0,
        xz = 0,
        yz = 0;
      for (const i of arr) {
        const q = D(p, i) / (cut * 1.8);
        if (Math.abs(q) >= 1) continue;
        const wt = (1 - q * q) ** 2,
          A = at(i, a),
          B = at(i, b),
          C = at(i, k);
        x += wt * A;
        y += wt * B;
        z += wt * C;
        w += wt;
        xx += wt * A * A;
        yy += wt * B * B;
        xy += wt * A * B;
        xz += wt * A * C;
        yz += wt * B * C;
      }
      if (w < 8) break;
      x /= w;
      y /= w;
      z /= w;
      xx = xx / w - x * x;
      yy = yy / w - y * y;
      xy = xy / w - x * y;
      xz = xz / w - x * z;
      yz = yz / w - y * z;
      const det = xx * yy - xy * xy;
      if (det < 0.00001) break;
      const m = (xy * yz - yy * xz) / det,
        l = (xy * xz - xx * yz) / det,
        s = Math.hypot(m, l, 1);
      p[k] = 1 / s;
      p[a] = m / s;
      p[b] = l / s;
      p[3] = -(m * x + l * y + z) / s;
    }
  }
  let seed = 371621;
  const pick = (arr) => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return arr[Math.floor((arr.length * seed) / 4294967296)];
  };
  let inside = ids,
    context = outside;
  const strength = (p, list) => {
    let total = 0;
    for (let j = 0; j < list.length; j++) {
      const d = D(p, list[j]) / cut;
      if (Math.abs(d) < 1) total += 1 - d * d;
    }
    return total / list.length;
  };
  for (let round = 0; round < 4 && inside.length >= 4 && context.length >= 18; round++) {
    const A = samples(inside, 1600),
      B = samples(context, 2400);
    let best = 0,
      p;
    for (let j = 0; j < 290; j++) {
      const ii = pick(j % 2 ? A : B);
      let q;
      if (j < 60) {
        const k = j % 3;
        q = [0, 0, 0, -at(ii, k)];
        q[k] = 1;
      } else q = plane(ii, pick(j % 5 === 0 ? A : B), pick(j % 3 === 0 ? A : B));
      if (!q) continue;
      const a = strength(q, A);
      if (a < 0.018) continue;
      const b = strength(q, B);
      if (b < 0.017) continue;
      const score =
        Math.sqrt(a * b) * Math.min(1, (b * context.length) / (Math.min(500, a * inside.length) * 0.18 + 1));
      if (score > best) {
        best = score;
        p = q;
      }
    }
    if (!p || best < (inside.length > 1000 ? 0.035 : 0.082)) break;
    improve(p, [...A, ...B]);
    const residual = [];
    for (const i of [...A, ...B]) {
      let v = Math.abs(D(p, i));
      if (v < cut * 1.5) residual.push(v);
    }
    if (!residual.length) break;
    const sigma = quant(residual, 0.5) * 1.483;
    let band = Math.min(10, Math.max(1.8, 4 * sigma, cut * 0.8));
    const outer = context.filter((i) => Math.abs(D(p, i)) < cut).length;
    const hits = inside.filter((i) => Math.abs(D(p, i)) < cut).length;
    if (hits === 0 || outer < Math.max(14, Math.min(hits * 0.14, 270))) break;
    // Do not accept a second plane on weak evidence in a sparse object.
    if (
      round &&
      (hits < Math.max(12, inside.length * 0.1) || (outer < context.length * 0.075 && outer < 500))
    )
      break;
    const horizontal = Math.abs(p[2]) > 0.94;
    // Test support at the actual stroke, not the fitted plane's intercept
    // at the map origin, which may be tens of metres away on a ramp.
    const onPlane = horizontal && A.filter((i) => Math.abs(D(p, i)) < cut);
    const base = survey.source.floor !== null && onPlane &&
      quant(onPlane.map((i) => Math.abs(pointHeight[i])), 0.5) < Math.max(190, band * 10);
    // A well separated layer below a local floor is never a foreground object.
    // Extend a noisy, dominant support layer only to an observed depth gap.
    // At contact (no gap), keep the original local noise estimate.
    if (hits >= inside.length * 0.4) {
      const tail = Array.from(inside, (i) => (base ? D(p, i) : Math.abs(D(p, i))))
        .filter((d) => d > band)
        .sort((a, b) => a - b);
      let end = band;
      for (const f of tail) {
        if (f - end > band * 0.65 || f > band * 2.7) break;
        end = f;
      }
      if (!tail.some((f) => f > end && f < end + band * 1.5)) band = end;
    }
    const backed = (i) => {
      const d = D(p, i);
      return Math.abs(d) <= band || (base && d < 0);
    };
    const remain = inside.filter((i) => !backed(i));
    if (remain.length === inside.length) break;
    planes.push({
      p,
      band,
      best,
      share: [hits / inside.length, outer / context.length],
      hits: inside.length - remain.length,
      outer,
      base,
    });
    inside = remain;
    context = context.filter((i) => !backed(i));
  }
  // Threshold scales with sampling density. A spatial hash and union-find
  // avoid an all-pairs comparison in dense, near-field scans.
  const reach = Math.max(1.7, Math.min(50, pitch * 7)),
    step = reach;
  const visible = new Uint8Array(groupOf.length);
  for (const i of front) visible[i] = 1;
  const cells = new Map(),
    groups = [],
    byRoot = new Map();
  const root = (j) => {
    while (j.parent !== j) {
      j.parent = j.parent.parent;
      j = j.parent;
    }
    return j;
  };
  for (const i of inside) {
    const key = cell(i, step);
    let cur = cells.get(key);
    if (!cur) {
      cur = { key, i, more: [] };
      cur.parent = cur;
      cells.set(key, cur);
    } else cur.more.push(i);
  }
  for (const cell of cells.values()) {
    for (let a = -1; a <= 1; a++)
      for (let b = -1; b <= 1; b++)
        for (let c = -1; c <= 1; c++) {
          const off = (a * side + b) * side + c;
          if (off >= 0) continue;
          const other = cells.get(cell.key + off);
          if (!other || root(other) === root(cell)) continue;
          if (
            dist2(cell.i, other.i) <= reach * reach ||
            cell.more.some((i) => dist2(i, other.i) <= reach * reach) ||
            other.more.some(
              (j) => dist2(cell.i, j) <= reach * reach || cell.more.some((i) => dist2(i, j) <= reach * reach),
            )
          )
            root(other).parent = root(cell);
        }
  }
  for (const cell of cells.values()) {
    const r = root(cell);
    let group = byRoot.get(r);
    if (!group) {
      group = { ids: [], seen: 0 };
      byRoot.set(r, group);
    }
    for (const i of [cell.i, ...cell.more]) {
      group.ids.push(i);
      group.seen += visible[i];
    }
  }
  for (const group of byRoot.values())
    if (group.seen) {
      // Favour clusters under the middle of the lasso over a large object
      // grazing the boundary. Occluded returns contribute only within a seen group.
      let weight = 1;
      if (focus) {
        let x = 0,
          y = 0,
          z = 0;
        for (const i of group.ids) {
          x += at(i, 0);
          y += at(i, 1);
          z += at(i, 2);
        }
        const t = 0.005 / group.ids.length;
        weight = focus(x * t, y * t, z * t);
      }
      group.score = Math.sqrt(group.seen * group.ids.length) * weight;
      groups.push(group);
    }
  groups.sort((a, b) => b.score - a.score);
  for (const [j, g] of groups.entries()) for (const i of g.ids) groupOf[i] = j;
  return { ids, groups, groupOf, planes, pitch, reach };
}
