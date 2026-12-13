// Orthographic point viewer. Every rendered fragment has an owner; occluded
// returns remain in the projection cache for explicit through-selection.
function createOrbit(canvas) {
  const floorZ = survey.source.floor;
  const ctx = canvas.getContext('2d', { alpha: false });
  const xy = new Int32Array(N),
    palette = new Uint32Array(1024 * 32);
  const encode = (r, g, b) => 0xff000000 | ((b | 0) << 16) | ((g | 0) << 8) | (r | 0);
  const gold = encode(255, 224, 90),
    pink = encode(255, 101, 138),
    purple = encode(213, 145, 255),
    orange = encode(255, 145, 81);
  const ramp = [
    [37, 79, 119],
    [53, 158, 229],
    [49, 211, 208],
    [108, 231, 173],
    [247, 207, 101],
  ];
  for (let i = 0; i < 1024; i++) {
    const h = Math.min(3.999, Math.max(0, ((i - 190) * 4) / 440)),
      j = h | 0;
    for (let d = 0; d < 32; d++) {
      let ton = (k) => (ramp[j][k] + (ramp[j + 1][k] - ramp[j][k]) * (h - j)) * (0.54 + (0.46 * d) / 31);
      palette[i * 32 + d] = encode(ton(0), ton(1), ton(2));
    }
  }
  let yaw, tilt, cx, cy, cz, span, zoomFactor, panX, panY;
  let width = 0,
    height = 0,
    cw = 0,
    ch = 0,
    depth,
    owners,
    frame,
    rgba,
    valid = false,
    last = null;
  const bounds = [];
  for (let j = 0; j < 3; j++) {
    const values = new Float64Array(N);
    for (let i = 0; i < N; i++) values[i] = pts[i * 5 + j] * 0.005;
    values.sort();
    const omit = N > 5000 ? Math.floor(N * (j === 2 ? 0.015 : 0.004)) : 0;
    bounds.push([values[omit], values[N - 1 - omit], values[0], values[N - 1]]);
  }
  function basis() {
    const snap = (v) => (Math.abs(v) < 1e-12 ? 0 : v);
    const a = snap(Math.cos(yaw)),
      b = snap(Math.sin(yaw)),
      t = snap(Math.cos(tilt)),
      s = snap(Math.sin(tilt));
    return [a, b, b * s, -a * s, -t, b * t, -a * t, s];
  }
  function pose(all = false) {
    const j = all ? 2 : 0;
    [cx, cy, cz] = bounds.map((row) => (row[j] + row[j + 1]) / 2);
    const [dx, dy, dz] = bounds.map((row) => row[j + 1] - row[j]);
    const [a, b, f, g, h] = basis();
    span = [
      Math.max(0.25, Math.abs(a) * dx + Math.abs(b) * dy),
      Math.max(0.25, Math.abs(f) * dx + Math.abs(g) * dy + Math.abs(h) * dz),
    ];
    zoomFactor = 1;
    panX = panY = 0;
  }
  function setView(which = 'iso') {
    yaw = which === 'iso' ? -0.495 : 0;
    tilt = which === 'top' ? Math.PI / 2 : which === 'side' ? 0 : 0.82;
    pose();
  }
  setView();
  function fit() {
    setView();
  }
  function fitAll() {
    pose(true);
  }
  function rotate(dx, dy) {
    yaw -= dx * 0.008;
    tilt = Math.max(-Math.PI / 2, Math.min(Math.PI / 2, tilt + dy * 0.008));
  }
  function pan(dx, dy) {
    panX += dx;
    panY += dy;
  }
  function zoom(factor, x = cw / 2, y = ch / 2) {
    if (!Number.isFinite(factor) || factor <= 0) return;
    const z = Math.max(0.1, Math.min(140, zoomFactor * factor)),
      ratio = z / zoomFactor;
    panX += (1 - ratio) * (x - cw / 2 - panX);
    panY += (1 - ratio) * (y - ch / 2 - panY);
    zoomFactor = z;
  }
  function scale() {
    return 0.94 * zoomFactor * Math.min(cw / span[0], ch / span[1]);
  }
  function project(x, y, z) {
    const [a, b, f, g, h, d, e, l] = basis(),
      k = scale();
    x -= cx;
    y -= cy;
    z -= cz;
    return [
      cw / 2 + panX + k * (a * x + b * y),
      ch / 2 + panY + k * (f * x + g * y + h * z),
      d * x + e * y + l * z,
    ];
  }
  function axis() {
    if (cw < 215 || ch < 180) return;
    const [a, b, f, g, h, d, e, l] = basis(),
      size = Math.min(24, Math.max(15, cw * 0.035));
    ctx.save();
    ctx.setTransform(width / cw, 0, 0, height / ch, 0, 0);
    ctx.translate(cw - size - 22, ch - size - 22);
    ctx.beginPath();
    ctx.arc(0, 0, size + 14, 0, 2 * Math.PI);
    ctx.fillStyle = 'rgba(10,25,34,.80)';
    ctx.fill();
    ctx.strokeStyle = '#abbfc835';
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.lineWidth = 1.8;
    ctx.lineCap = 'round';
    ctx.font = 'bold 10px sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    const labels = [];
    for (const [u, v, , col, label] of [
      [a, f, d, '#ff8f82', 'X'],
      [b, g, e, '#81ebb2', 'Y'],
      [0, h, l, '#79c9ff', 'Z'],
    ].sort((p, q) => p[2] - q[2])) {
      ctx.strokeStyle = ctx.fillStyle = col;
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.lineTo(size * u, size * v);
      ctx.stroke();
      if (u * u + v * v > 0.05) {
        const len = Math.hypot(u, v),
          lx = (u * (size + 6)) / len,
          ly = (v * (size + 6)) / len;
        const overlap = labels.find((p) => Math.hypot(p[0] - lx, p[1] - ly) < 11);
        if (overlap) {
          const t = lx * overlap[1] - ly * overlap[0] < 0 ? 1 : -1;
          labels.push([lx - (7 * t * v) / len, ly + (7 * t * u) / len, col, label]);
          overlap[0] += (7 * t * v) / len;
          overlap[1] -= (7 * t * u) / len;
        } else labels.push([lx, ly, col, label]);
      } else {
        ctx.beginPath();
        ctx.arc(0, 0, 2.6, 0, 2 * Math.PI);
        ctx.fill();
      }
    }
    for (const [x, y, col, label] of labels) {
      ctx.fillStyle = col;
      ctx.fillText(label, x, y);
    }
    ctx.restore();
  }
  function draw(pr, selected, options = {}) {
    const r = canvas.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) {
      valid = false;
      return;
    }
    cw = r.width;
    ch = r.height;
    const px = Math.min(Math.max(1.5, window.devicePixelRatio || 1), 2, Math.sqrt(2200000 / (cw * ch)));
    const w = Math.round(cw * px),
      hh = Math.round(ch * px);
    if (w !== width || hh !== height || canvas.width !== w || canvas.height !== hh) {
      canvas.width = width = w;
      canvas.height = height = hh;
      frame = ctx.createImageData(w, hh);
      rgba = new Uint32Array(frame.data.buffer);
      depth = new Float32Array(w * hh);
      owners = new Int32Array(w * hh);
      last = null;
    }
    const original = !!options.original,
      overlay = !original && !!options.overlay;
    const lo = (options.lo ?? -Infinity) * 2 + floorZ * 200,
      hi = (options.hi ?? Infinity) * 2 + floorZ * 200;
    const key = [
      options.onlySelection,
      options.locked,
      pr,
      pr.rev,
      pr.flags,
      pr.labels,
      pr.mask,
      pr.deleted,
      selected,
      options.selectionRev,
      original,
      overlay,
      lo,
      hi,
      cw,
      ch,
      yaw,
      tilt,
      cx,
      cy,
      cz,
      span,
      zoomFactor,
      panX,
      panY,
    ];
    if (valid && last && key.every((v, i) => v === last[i]) && (!selected || options.selectionRev != null)) {
      ctx.putImageData(frame, 0, 0);
      if (options.axis !== false) axis();
      return;
    }
    last = key;
    const [a, b, f, g, h, d, e, l] = basis(),
      k = scale() * 0.005;
    const sx = width / cw,
      sy = height / ch;
    const X0 = cx * 200,
      Y0 = cy * 200,
      Z0 = cz * 200;
    const ox = (cw * 0.5 + panX) * sx,
      oy = (ch * 0.5 + panY) * sy;
    const xx = a * k * sx,
      xyY = b * k * sx,
      yx = f * k * sy,
      yy = g * k * sy,
      yz = h * k * sy;
    const size = Math.max(2, Math.min(6, Math.round(0.04 * scale() * px)));
    const mask = pr.mask,
      drop = pr.deleted,
      flags = pr.flags,
      labels = pr.labels;
    xy.fill(-1);
    depth.fill(-Infinity);
    owners.fill(-1);
    rgba.fill(0xff21190b);
    for (let i = 0, j = 0; i < N; i++, j += 5) {
      if (options.onlySelection && !selected?.[i] && !options.locked?.[i]) continue;
      const zz = pts[j + 2];
      if ((zz < lo || zz >= hi) && !selected?.[i]) continue;
      const col = xyzIndex[i],
        tag = tags[i];
      if (
        !original &&
        ((!selected?.[i] && (mask[col] || pr.pointHidden?.[i])) || (drop && drop[i]) || flags & tag)
      )
        continue;
      const x = pts[j] - X0,
        y = pts[j + 1] - Y0,
        z = zz - Z0;
      const u = ox + xx * x + xyY * y,
        v = oy + yx * x + yy * y + yz * z;
      if (u < 0 || v < 0 || u >= w || v >= hh) continue;
      const dep = Math.fround(d * x + e * y + l * z);
      xy[i] = (v | 0) * w + (u | 0);
      const group = overlay && labels ? labels[col] : 0;
      const marked = !!(selected && selected[i]);
      const tint = marked
        ? gold
        : options.locked?.[i]
          ? encode(87, 204, 255)
          : overlay && tag & 1
            ? pink
            : group === 2
              ? orange
              : group === 3
                ? purple
                : 0;
      const c =
        tint ||
        palette[
          Math.max(0, Math.min(1023, Math.round(zz - floorZ * 200) + 190)) * 32 +
            Math.max(0, Math.min(31, (20 + dep * 0.005 * 1.35) | 0))
        ];
      const n = tint ? Math.max(size, Math.round(px * 2.5)) : size;
      const x0 = Math.round(u - n / 2),
        y0 = Math.round(v - n / 2);
      const x1 = Math.min(w, x0 + n),
        y1 = Math.min(hh, y0 + n);
      for (let ty = Math.max(0, y0); ty < y1; ty++) {
        const offset = ty * w;
        for (let tx = Math.max(0, x0); tx < x1; tx++) {
          if (n > 3 && (ty === y0 || ty === y0 + n - 1) && (tx === x0 || tx === x0 + n - 1)) continue;
          const jx = offset + tx;
          if (dep > depth[jx]) {
            depth[jx] = dep;
            owners[jx] = i;
            rgba[jx] = c;
          }
        }
      }
    }
    valid = true;
    ctx.putImageData(frame, 0, 0);
    if (options.axis !== false) axis();
  }
  function select(polygon, through = false) {
    if (!valid || !polygon || polygon.length < 3) return new Uint32Array(0);
    const cut = document.createElement('canvas');
    cut.width = width;
    cut.height = height;
    const g = cut.getContext('2d', { willReadFrequently: true });
    g.scale(width / cw, height / ch);
    g.beginPath();
    for (let i = 0; i < polygon.length; i++) {
      const [x, y] = polygon[i];
      if (!Number.isFinite(x) || !Number.isFinite(y)) return new Uint32Array(0);
      if (!i) g.moveTo(x, y);
      else g.lineTo(x, y);
    }
    g.closePath();
    g.fill('evenodd');
    const pixels = g.getImageData(0, 0, width, height).data;
    const visible = through ? null : new Uint8Array(N);
    if (!through)
      for (let j = 0; j < owners.length; j++) {
        const i = owners[j];
        if (i >= 0 && pixels[4 * j + 3] >= 128) visible[i] = 1;
      }
    const chosen = new Uint32Array(N);
    let len = 0;
    for (let i = 0; i < N; i++) {
      const j = xy[i];
      // A larger annotation halo behind a point at the exact same projected
      // center cannot make a return eligible for front-only selection.
      if (
        j >= 0 &&
        (through || (visible[i] && (owners[j] === i || xy[owners[j]] !== j))) &&
        pixels[4 * j + 3] >= 128
      )
        chosen[len++] = i;
    }
    return chosen.slice(0, len);
  }
  function plane() {
    const [x, y] = project(0, 0, 0);
    return { x, y, k: scale(), yaw, tilt, top: yaw === 0 && tilt === Math.PI / 2 };
  }
  function pointAt(x, y) {
    if (!valid) return -1;
    const u = Math.floor((x * width) / cw),
      v = Math.floor((y * height) / ch);
    let best = Math.pow((5 * width) / cw, 2),
      picked = -1;
    const limit = Math.ceil(Math.sqrt(best));
    for (let j = Math.max(0, v - limit); j < Math.min(height, v + limit + 1); j++)
      for (let i = Math.max(0, u - limit); i < Math.min(width, u + limit + 1); i++) {
        const idx = owners[j * width + i];
        if (idx < 0) continue;
        const d = (j - v) ** 2 + (i - u) ** 2;
        if (d < best) {
          best = d;
          picked = idx;
        }
      }
    return picked;
  }
  return { pointAt, plane, fit, fitAll, setView, draw, rotate, pan, zoom, select, project };
}
