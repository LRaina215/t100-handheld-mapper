// Estimate a fixed, slowly varying floor field once per survey. One vote per
// XY cell prevents dense furniture faces from overwhelming the floor estimate.
// Do not refit after a crop: changing unrelated elevations would move obstacles.
function floorModel(points, columns, width, height, resolution, floor) {
  const step = Math.max(1, Math.round(0.25 / resolution));
  const tw = Math.ceil(width / step),
    th = Math.ceil(height / step);
  const offsets = new Float32Array(tw * th);
  const tile = (i) => Math.floor(Math.floor(i / width) / step) * tw + Math.floor((i % width) / step);
  const low = new Int16Array(width * height).fill(32767);
  for (let i = 0; i < columns.length; i++) {
    const j = columns[i];
    if (j >= low.length) continue;
    const mm = Math.round(points[5 * i + 2] * 5 - floor * 1000);
    if (mm >= -150 && mm <= 150 && mm < low[j]) low[j] = mm;
  }
  const bins = 17,
    counts = new Uint32Array(tw * th * bins),
    sums = new Int32Array(tw * th * bins);
  for (let i = 0; i < low.length; i++) {
    if (low[i] === 32767) continue;
    const b = bins * tile(i) + Math.round(low[i] / 20) + 8;
    counts[b]++;
    sums[b] += low[i];
  }
  const hist = new Uint32Array(bins),
    heights = new Int32Array(bins);
  const required = Math.max(4, Math.round(step * step * 0.56));
  for (let t = 0; t < offsets.length; t++) {
    const x = t % tw,
      y = Math.floor(t / tw);
    hist.fill(0);
    heights.fill(0);
    for (let row = Math.max(0, y - 1); row <= Math.min(y + 1, th - 1); row++) {
      for (let col = Math.max(0, x - 1); col <= Math.min(x + 1, tw - 1); col++) {
        const b = (row * tw + col) * bins;
        for (let k = 0; k < bins; k++) {
          hist[k] += counts[b + k];
          heights[k] += sums[b + k];
        }
      }
    }
    let best = 0;
    for (let k = 1; k < bins - 1; k++) {
      const votes = hist[k - 1] + hist[k] + hist[k + 1];
      const score = votes / (1 + 0.1 * Math.abs(k - 8));
      if (votes < required || score <= best) continue;
      best = score;
      offsets[t] = (heights[k - 1] + heights[k] + heights[k + 1]) / votes;
    }
    // Do not reclassify the top of an isolated step as ground.
    if (Math.abs(offsets[t]) > 110) offsets[t] = 0;
  }
  const relative = new Int32Array(columns.length);
  for (let i = 0; i < columns.length; i++) {
    const j = columns[i];
    const correction = j < low.length ? offsets[tile(j)] : 0;
    relative[i] = Math.round(points[5 * i + 2] * 5 - floor * 1000 - correction);
  }
  return relative;
}

// Keep image values identical to the Pi's trinary PGM. With only PCD points
// available, absence of an obstacle is insufficient evidence of free space.
function projectPCD(lo, hi) {
  const result = new Uint8Array(L).fill(205);
  for (let i = 0; i < N; i++) {
    const cell = xyzIndex[i],
      mm = pointHeight[i];
    if (cell >= L || result[cell] === 0) continue;
    if (mm >= 10 * lo && mm < 10 * hi) result[cell] = 0;
    else if (mm >= -35 && mm < 35) result[cell] = 254;
  }
  return result;
}

// Raster edits apply to PCD representatives. Preserve the original recorded
// evidence outside affected columns and when only out-of-band points changed.
// A deleted obstacle can become free only with a retained ground observation.
function applyCropGrid(pr, grid, flag) {
  if (!pr.cutTotal && !flag) return;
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
}
