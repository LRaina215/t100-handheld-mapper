// Same map-space plane and measured residuals as pi/ground.py. Freeze the
// model across grid changes and edits, and never move the displayed XYZ.
function floorModel(points, floor, model) {
  const [a, b, c] = model?.plane ?? [0, 0, floor ?? 0];
  const rows = new Map();
  for (const [ix, iy, mm] of model?.tiles ?? []) {
    if (!rows.has(ix)) rows.set(ix, new Map());
    rows.get(ix).set(iy, mm);
  }
  const cell = model?.cell_m ?? 0.25;
  const relative = new Int32Array(points.length / 5);
  for (let i = 0, k = 0; i < relative.length; i++, k += 5) {
    const x = points[k] / 200, y = points[k + 1] / 200;
    const mm = rows.size ? (rows.get(Math.floor(x / cell))?.get(Math.floor(y / cell)) ?? 0) : 0;
    const z = a * x + b * y + c + mm * 0.001;
    relative[i] = Math.round((points[k + 2] / 200 - z) * 1000);
  }
  // The higher side of a measured step remains blocked. Use cell centres
  // (PGM rows run downwards) and keep unobserved cells unknown.
  const edges = [];
  if (rows.size) {
    const [ox, oy, res] = survey.source.gridTransform;
    const x = Int32Array.from({length: W}, (_, i) => Math.floor((ox + (i + .5) * res) / cell));
    const y = Int32Array.from({length: H}, (_, i) => Math.floor((oy + (H - i - .5) * res) / cell));
    const delta = (i, j) => rows.get(x[i])?.get(y[j]) ?? 0;
    for (let i = 0; i < W; i++) {
      const col = rows.get(x[i]);
      if (!col && !rows.has(x[i - 1]) && !rows.has(x[i + 1])) continue;
      for (let j = 0; j < H; j++) {
        const mm = col?.get(y[j]) ?? 0;
        if ((i && mm - delta(i - 1, j) > 70) || (i + 1 < W && mm - delta(i + 1, j) > 70) ||
            (j && mm - delta(i, j - 1) > 70) || (j + 1 < H && mm - delta(i, j + 1) > 70))
          edges.push(j * W + i);
      }
    }
  }
  return {relative, edges};
}

// Keep image values identical to the Pi's trinary PGM. With only PCD points
// available, absence of an obstacle is insufficient evidence of free space.
function projectPCD(lo, hi) {
  const result = new Uint8Array(L).fill(205);
  if (survey.source.floor === null) return result;
  for (let i = 0; i < N; i++) {
    const cell = xyzIndex[i],
      mm = pointHeight[i];
    if (cell >= L || result[cell] === 0) continue;
    if (mm >= 10 * lo && mm < 10 * hi) result[cell] = 0;
    else if (mm >= -35 && mm < 35) result[cell] = 254;
  }
  for (const j of stepEdges) if (result[j] !== 205) result[j] = 0;
  return result;
}

// Raster edits apply to PCD representatives. Preserve the original recorded
// evidence outside affected columns and when only out-of-band points changed.
// A deleted obstacle can become free only with a retained ground observation.
function applyCropGrid(pr, grid, flag) {
  if (survey.source.floor === null || (!pr.cutTotal && !flag)) return;
  const IN_BAND = 1,
    FLOOR = 2,
    LOST_HIT = 4,
    LOST_FLOOR = 8;
  const status = new Uint8Array(L);
  const lo = pr.lo * 10,
    hi = pr.hi * 10;
  for (let i = 0; i < N; i++) {
    const cell = xyzIndex[i];
    if (cell >= L) continue;
    const mm = pointHeight[i];
    const removed = pr.deleted[i] || Boolean(tags[i] & flag);
    if (mm >= lo && mm < hi) status[cell] |= removed ? LOST_HIT : IN_BAND;
    if (mm >= -35 && mm < 35) status[cell] |= removed ? LOST_FLOOR : FLOOR;
  }
  for (let j = 0; j < L; j++) {
    const s = status[j];
    if (grid[j] === 0 && s & LOST_HIT && !(s & IN_BAND)) grid[j] = s & FLOOR ? 254 : 205;
    if (grid[j] === 254 && s & LOST_FLOOR && !(s & FLOOR)) grid[j] = 205;
  }
  for (const j of stepEdges) if (pr.base[j] === 0 && grid[j] === 254) grid[j] = 0;
}
