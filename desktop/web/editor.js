function openEditor(detect = true) {
  const floorZ = survey.source.floor;
  let lowest = Infinity,
    highest = -Infinity;
  for (let i = 2; i < pts.length; i += 5) {
    const cm = Math.floor(pts[i] * 0.5 - floorZ * 100);
    lowest = Math.min(lowest, cm);
    highest = Math.max(highest, cm + 1);
  }
  const pr = getProject(),
    modal = $('modal'),
    e = (editor = {
      pr,
      overlay: detect,
      original: false,
      mode: 'lasso',
      view: 'iso',
      surfaces: [],
      keepCm: 1.5,
      editPick: '',
      locked: null,
      source: 0,
      ids: [],
      count: 0,
      byObject: true,
      through: false,
      zoom: 1,
      focus: [W / 2, H / 2],
      lo: -50,
      hi: 200,
    });
  let formerTool = 'lasso',
    heightBefore = null,
    drag = null,
    preview = null,
    revision = 0,
    notice = '',
    op = null,
    chosen = null;
  modal.hidden = false;
  const b = (id, t, ico = '', tip = '') =>
    '<button id="' +
    id +
    '" ' +
    (tip ? 'title="' + tip + '"' : '') +
    '>' +
    (ico ? icon(ico) : '') +
    t +
    '</button>';
  modal.innerHTML = `<div class="ed v5">
 <div class="et"><div class="er">${icon('ScanSearch')}<b>检查与清理地图</b></div>
 <div class="er" id="modes">${b('lasso', '手绘圈选', 'LassoSelect') + b('rect', '框选', 'BoxSelect') + b('rotate', '旋转', 'Rotate3D') + b('pan', '平移', 'Hand') + b('fitEdit', '', 'Maximize2', '复位视角')}</div>
 <div class="er">${b('compare', '查看原图', 'Eye') + b('closeEdit', '返回工作台', 'X')}</div></div>
 <div class="segment er">${b('analysis', '隐藏标记', 'Eye') + b('people', '') + b('orphans', '') + b('ambig', '') + b('showHidden', '恢复显示', 'Eye')} <div class="surfaceTray" id="planeTray" hidden><span id="planeChips"></span><label>厚度 ± <input type="number" aria-label="表面两侧保留厚度" id="keepCm" min="0.1" max="20" step="0.1" value="1.5"> cm</label></div><span id="assist"></span></div>
 <div class="em">
 <div class="ep cloud5">
 <div class="panebar"><div class="er">${b('iso', '三维') + b('top', '俯视') + b('side', '侧视')}</div>
 <div class="er refine6">${b('protect', '保留表面', '', '先圈选，再点要保留的墙面、地面或斜面') + b('intersect', '取交集', '', '转到另一个角度，只保留第二圈以内的已选点') + b('subtract', '减选', '', '从已选点中排除这次圈到的点') + b('backPick', '↶', '', '还原上一次圈选调整')}</div>
 <div class="er depth5">${b('objectMode', '按物体', '', '手绘或框选后分离背景，默认选择一组相邻的点') + b('visible', '可见点', '', '按画面像素选择，可能包含缝隙中可见的背景点') + b('through', '穿透', '', '选择轮廓内所有深度的点')}</div></div>
 <div class="area5"><canvas id="ept"></canvas><div class="target5" id="selectionKind"></div>
</div>
 <div class="clip5">显示高度 <input id="clipLo" type="number" step="1" value="-50" aria-label="显示高度下限"> 至 <input id="clipHi" type="number" step="1" value="200" aria-label="显示高度上限"> cm ${b('clip', '应用') + b('allZ', '全部高度')}<span id="zmsg"></span></div>
 </div>
 <div class="ep grid5"><div class="panebar"><b>${icon('Grid3x3')} 二维栅格</b><span>${gridNames[pr.alg]}　${pr.lo}–${pr.hi} cm</span></div>
 <div class="area5"><canvas id="egm"></canvas></div>
 <section id="section7" hidden>
 <div class="head7"><b>圈内分组</b><span class="tiny7"><i></i>选中<i></i>其他<i></i>背景</span><div>${b('secSide', '侧视') + b('secTop', '俯视')}</div></div>
 <div class="sectionPlot"><canvas id="plot7" aria-label="圈内各组点，点击切换，拖动框选"></canvas></div>
 <div class="bar7"><div class="groups7">${b('prev7', '', 'ChevronLeft', '上一组')}<span id="index7"></span>${b('next7', '', 'ChevronRight', '下一组')}</div>${b('all7', '选中各组', '', '选中全部分组，包含可能误分的点') + b('tag7', '只选人影')}<label><input type="checkbox" id="bg7">框选含背景</label></div>
 </section>
 <div class="clip5 rlegend">${keyLegend()}<span id="diffLegend"></span></div>
 </div></div>
 <div class="ec"><div class="group">${b('both', '删除选中点', 'Trash2') + b('hidePoints', '仅隐藏点') + b('clearBox', '取消选择')}</div>
 <div class="er">${b('undo', '撤销', 'Undo2') + b('redo', '重做', 'Redo2')}</div><div class="group">设为　${b('setOcc', '占据') + b('setFree', '空闲') + b('setUnknown', '未知')}</div></div>
 <div class="ef"><b id="selinfo"></b><span id="opHint"></span></div></div>`;
  const left = $('ept'),
    right = $('egm'),
    v = (e.orbit = createOrbit(left)),
    orig = document.createElement('canvas');
  renderCells(pr.base, orig);
  const modes = ['rotate', 'pan', 'lasso', 'rect'],
    views = ['iso', 'side', 'top'];
  const tag = (id, on) => {
    $(id).classList.toggle('selected', on);
    $(id).setAttribute('aria-pressed', String(on));
  };
  const block = (ids, cond) => {
    for (const id of ids) $(id).disabled = !!cond;
  };
  const keep = (i) => !pr.cleared[xyzIndex[i]] && !pr.deleted[i] && !(tags[i] & pr.flags);
  $('undo').title = '撤销 (Ctrl+Z)';
  $('redo').title = '重做 (Ctrl+Y / Ctrl+Shift+Z)';
  const updated = () => {
    analyze(pr);
    e.people = pr.flags & 1 ? [] : reviewData.people.filter(keep);
    e.reveal = null;
    $('people').innerHTML = '<i></i>疑似人影　' + (pr.flags & 1 ? '已清理' : num(e.people.length) + ' 点');
    $('orphans').innerHTML = '<i></i>外围孤岛　' + num(pr.islandGrid) + ' 格';
    $('ambig').innerHTML = '<i></i>待复核　' + num(pr.groups[3].length) + ' 格';
  };
  let refinements = [],
    feedbackPick = '';
  function clear(same = false) {
    if (!same) {
      e.layers = null;
      sectionDrag = null;
      e.surfaces = [];
      e.locked = null;
      refinements = [];
      $('keepCm').value = e.keepCm;
    }
    e.editPick = '';
    feedbackPick = '';
    if (heightBefore) {
      [e.lo, e.hi] = heightBefore;
      heightBefore = null;
      $('clipLo').value = e.lo;
      $('clipHi').value = e.hi;
    }
    e.expanded = 0;
    e.protectedCount = 0;
    e.manual = null;
    e.outline = null;
    drag = null;
    op = null;
    preview = null;
    chosen = null;
    e.reveal = null;
    e.source = 0;
    e.ids = [];
    e.count = 0;
    e.changes = [];
    e.selected = null;
    e.changed = 0;
    e.hiddenCount = 0;
    notice = '';
    revision++;
  }
  function compareNext() {
    const q = { ...pr, undo: [...pr.undo, op] };
    if (op.kind === -3) {
      q.deleted = pr.deleted.slice();
      for (const j of op.indices) q.deleted[j] = 1;
      q.cutTotal = pr.cutTotal + op.indices.length;
    }
    const grid = applyEdits(q, op.bit ? pr.flags | 1 : pr.flags);
    const diff = [];
    for (let i = 0; i < L; i++) if (grid[i] !== pr.data[i]) diff.push(i);
    e.changes = diff;
    e.changed = diff.length;
    preview = grid;
  }
  function selectManual(shape, same = false) {
    clear(same);
    e.manual = shape;
    e.outline = shape.ring;
    const ids = shape.hits,
      points = [],
      columns = new Set();
    chosen = new Uint8Array(N);
    for (const i of ids) {
      if (e.locked?.[i]) {
        e.protectedCount++;
        continue;
      }
      points.push(i);
      chosen[i] = 1;
      columns.add(xyzIndex[i]);
    }
    e.source = shape.cells ? 5 : 4;
    e.count = points.length;
    e.selected = chosen;
    e.ids = shape.cells || Array.from(columns);
    op = { kind: -3, indices: Uint32Array.from(points) };
    if (e.count) compareNext();
    else if (e.protectedCount) notice = '仅圈到受保护的点，未选中可删点';
    else if (!e.ids.length) notice = '没有选中点';
    paint();
  }
  let sectionDrag = null;
  function findObject(ring, path) {
    const all = v.select(path, true),
      front = v.select(path, false);
    if (!all.length) {
      selectManual({ ring, hits: all });
      return;
    }
    let x0 = Infinity,
      x1 = -Infinity,
      y0 = Infinity,
      y1 = -Infinity;
    for (const [x, y] of path) {
      x0 = Math.min(x0, x);
      x1 = Math.max(x1, x);
      y0 = Math.min(y0, y);
      y1 = Math.max(y1, y);
    }
    const layers = splitStroke(pts, all, front, eligible, (x, y, z) => {
      const [u, vv] = v.project(x, y, z);
      const dx = (u - (x0 + x1) / 2) / (x1 - x0 || 1),
        dy = (vv - (y0 + y1) / 2) / (y1 - y0 || 1);
      return 1 / (1 + 14 * (dx * dx + dy * dy));
    });
    layers.ring = ring;
    layers.people = all.filter((i) => layers.groupOf[i] >= 0 && tags[i] & 1);
    // A room crossing the reference floor is ambiguous. Show its profile
    // without arming a bulk deletion. Explicit point and through modes stay available.
    const first = layers.groups[0]?.ids || [];
    let loX = Infinity,
      hiX = -Infinity,
      loY = Infinity,
      hiY = -Infinity,
      minZ = Infinity;
    for (const i of first) {
      loX = Math.min(loX, pts[i * 5]);
      hiX = Math.max(hiX, pts[i * 5]);
      loY = Math.min(loY, pts[i * 5 + 1]);
      hiY = Math.max(hiY, pts[i * 5 + 1]);
      minZ = Math.min(minZ, pts[i * 5 + 2]);
    }
    const spanM = Math.max(hiX - loX, hiY - loY) * 0.005;
    const nearFloor = minZ - survey.source.floor * 200 < Math.max(3 * layers.pitch, 12);
    const wide = first.length > 0 && nearFloor && (spanM > 1.5 || first.length > pr.outPoints * 0.25);
    layers.pick = wide ? 'wait' : 0;
    layers.yaw = v.plane().yaw;
    $('bg7').checked = false;
    e.layers = layers;
    selectManual({ ring, hits: Uint32Array.from(wide ? [] : first) }, true);
  }
  const plot = $('plot7');
  function switchGroup(pick, indices) {
    const a = e.layers;
    if (!a || e.editPick || e.original || drag) return;
    if (!indices)
      indices =
        pick === 'tag'
          ? a.people
          : pick === 'all'
            ? a.ids.filter((i) => a.groupOf[i] >= 0)
            : a.groups[pick]?.ids;
    if (!indices?.length) {
      feedbackPick = '框内没有可选物体，已保留原选区。';
      paint();
      return;
    }
    remember();
    a.pick = pick;
    e.manual = { ring: a.ring, hits: Uint32Array.from(indices) };
    reapply();
  }
  function stepGroup(step) {
    const a = e.layers;
    if (!a?.groups.length) return;
    const n = a.groups.length;
    switchGroup(typeof a.pick !== 'number' ? 0 : (a.pick + n + step) % n);
  }
  $('prev7').onclick = () => stepGroup(-1);
  $('next7').onclick = () => stepGroup(1);
  $('all7').onclick = () => switchGroup('all');
  $('tag7').onclick = () => switchGroup('tag');
  $('secSide').onclick = () => {
    if (e.layers) {
      e.layers.plan = false;
      paint();
    }
  };
  $('secTop').onclick = () => {
    if (e.layers) {
      e.layers.plan = true;
      paint();
    }
  };
  $('bg7').onchange = () => {
    feedbackPick = $('bg7').checked ? '仅右下图的新框选会包含背景，当前选区不变。' : '';
    paint();
  };
  function sectionPaint() {
    const a = e.layers;
    $('section7').hidden = !a;
    if (!a) return;
    const count = a.groups.length,
      idx = a.pick,
      plan = a.plan;
    const busy = !!(drag || sectionDrag || e.editPick);
    tag('secSide', !plan);
    tag('secTop', !!plan);
    tag('tag7', idx === 'tag');
    tag('all7', idx === 'all');
    $('index7').textContent = !count
      ? '无分组'
      : idx === 'wait'
        ? '待选择'
        : idx === 'all'
          ? '全部'
          : idx === 'tag'
            ? '人影'
            : idx === 'custom'
              ? '自选'
              : idx + 1 + ' / ' + count;
    $('tag7').hidden = !a.people.length;
    block(['all7', 'tag7'], busy || !count);
    block(['next7', 'prev7'], busy || !count || (count === 1 && idx === 0));
    block(['bg7', 'secSide', 'secTop'], busy);
    const r = plot.getBoundingClientRect(),
      w = r.width,
      h = r.height;
    if (w < 1 || h < 1) return;
    const dpr = Math.min(2, Math.max(1.5, window.devicePixelRatio || 1));
    const W = Math.round(w * dpr),
      H = Math.round(h * dpr);
    if (plot.width !== W || plot.height !== H) {
      plot.width = W;
      plot.height = H;
    }
    const g = plot.getContext('2d');
    if (!a.screen || a.width !== w || a.height !== h || a.view !== plan) {
      const c = Math.cos(a.yaw),
        s = Math.sin(a.yaw);
      const points = (a.screen = new Float64Array(a.ids.length * 2));
      let x1 = Infinity,
        y1 = Infinity,
        x2 = -Infinity,
        y2 = -Infinity;
      for (let j = 0; j < a.ids.length; j++) {
        const k = a.ids[j] * 5,
          across = c * pts[k] + s * pts[k + 1],
          along = c * pts[k + 1] - s * pts[k];
        const u = along * 0.005,
          v = plan ? across * 0.005 : pts[k + 2] * 0.005 - floorZ;
        points[j * 2] = u;
        points[j * 2 + 1] = v;
        x1 = Math.min(x1, u);
        y1 = Math.min(y1, v);
        x2 = Math.max(x2, u);
        y2 = Math.max(y2, v);
      }
      const rangeX = Math.max(0.04, x2 - x1),
        rangeY = Math.max(0.04, y2 - y1),
        mx = w * 0.1,
        my = h * 0.105;
      for (let k = 0; k < points.length; k += 2) {
        points[k] = w / 2 + ((points[k] - (x2 + x1) / 2) * (w - mx - 16)) / rangeX + (mx - 16) / 2;
        points[k + 1] = h / 2 - ((points[k + 1] - (y2 + y1) / 2) * (h - 2 * my)) / rangeY;
      }
      a.axes = { y1: (y1 + y2 - rangeY) / 2, y2: (y1 + y2 + rangeY) / 2, my, mx };
      a.width = w;
      a.height = h;
      a.view = plan;
    }
    if (a.rev === revision && a.prevScreen === a.screen && a.sectionDrag === sectionDrag && !sectionDrag)
      return;
    a.prevScreen = a.screen;
    a.rev = revision;
    a.sectionDrag = sectionDrag;
    g.setTransform(W / w, 0, 0, H / h, 0, 0);
    g.clearRect(0, 0, w, h);
    const { y1, y2, my, mx } = a.axes;
    g.font = Math.max(9, w * 0.021) + 'px system-ui';
    g.textAlign = 'right';
    g.textBaseline = 'middle';
    for (let j = 0; j < 3; j++) {
      const y = my + ((h - 2 * my) * j) / 2;
      g.fillStyle = '#213944';
      g.fillRect(mx - 2, y, w - mx - 6, 0.8);
      g.fillStyle = '#90abb9';
      const unit = plan ? ((1 - j) * (y2 - y1)) / 2 : y2 - (j * (y2 - y1)) / 2;
      g.fillText(unit.toFixed(y2 - y1 < 1 ? 2 : 1) + ' m', mx - 7, y);
    }
    for (let pass = 0; pass < 3; pass++) {
      const size = [1.65, 3.25, 3.85][pass] * (w / 510);
      g.fillStyle = ['#6d879a', '#64d9c1', '#ffda5e'][pass];
      for (let k = 0; k < a.ids.length; k++) {
        const i = a.ids[k],
          kind = chosen?.[i] ? 2 : a.groupOf[i] >= 0 && !e.locked?.[i] ? 1 : 0;
        if (kind === pass) g.fillRect(a.screen[k * 2] - size / 2, a.screen[k * 2 + 1] - size / 2, size, size);
      }
    }
    if (sectionDrag) {
      const { x, y, u, v } = sectionDrag;
      g.fillStyle = 'rgba(255,218,96,.14)';
      g.fillRect(x, y, u - x, v - y);
      g.strokeStyle = '#ffda5e';
      g.lineWidth = 1.4;
      g.strokeRect(x, y, u - x, v - y);
    }
  }
  function plotPoint(ev) {
    const r = plot.getBoundingClientRect();
    return [ev.clientX - r.left, ev.clientY - r.top];
  }
  plot.onpointerdown = (ev) => {
    if (!ev.isPrimary || ev.button !== 0 || !e.layers || e.editPick || drag || sectionDrag) return;
    const [x, y] = plotPoint(ev);
    plot.setPointerCapture(ev.pointerId);
    sectionDrag = { x, y, u: x, v: y, pid: ev.pointerId };
    controls();
  };
  plot.onpointermove = (ev) => {
    const d = sectionDrag;
    if (!d || d.pid !== ev.pointerId) return;
    [d.u, d.v] = plotPoint(ev);
    sectionPaint();
  };
  plot.onpointerup = (ev) => {
    const d = sectionDrag,
      a = e.layers;
    if (!d || !a || d.pid !== ev.pointerId) return;
    const [u, v] = plotPoint(ev);
    sectionDrag = null;
    const tap = Math.hypot(d.x - u, d.y - v) < 4,
      include = $('bg7').checked;
    let dist = 13 ** 2,
      best = null,
      ids = [];
    for (let j = 0; j < a.ids.length; j++) {
      const x = a.screen[2 * j],
        y = a.screen[2 * j + 1],
        i = a.ids[j],
        group = a.groupOf[i];
      if (e.locked?.[i]) continue;
      if (tap) {
        const q = (x - u) ** 2 + (y - v) ** 2;
        if (group >= 0 && q < dist) {
          dist = q;
          best = group;
        }
      } else if ((include || group >= 0) && (x - u) * (x - d.x) <= 0 && (y - v) * (y - d.y) <= 0) ids.push(i);
    }
    if (tap) {
      if (best === null) {
        feedbackPick = '点选青色点可以换组，拖动可以框选。';
        paint();
      } else switchGroup(best);
    } else {
      $('bg7').checked = false;
      switchGroup('custom', ids);
    }
  };
  plot.onlostpointercapture = plot.onpointercancel = () => {
    if (sectionDrag) {
      sectionDrag = null;
      paint();
    }
  };

  function remember() {
    refinements.push({ shape: e.manual, surfaces: e.surfaces.slice(), tol: e.keepCm, pick: e.layers?.pick });
  }
  function eligible(i) {
    return keep(i) && !pr.pointHidden[i] && !pr.mask[xyzIndex[i]];
  }
  function maskOf(q) {
    if (q.tol !== e.keepCm) {
      q.tol = e.keepCm;
      q.mask = connectedSurface(pts, q.plane, 10 * q.tol, { accept: eligible });
    }
    return q.mask;
  }
  function reapply() {
    e.locked = null;
    if (e.surfaces.length) {
      const m = (e.locked = new Uint8Array(N));
      for (const q of e.surfaces) {
        const mask = maskOf(q);
        for (const i of e.manual.hits) if (mask[i]) m[i] = 1;
      }
    }
    selectManual(e.manual, true);
  }
  e.addSurface = (index) => {
    if (!e.manual || e.original) return false;
    function fail(msg) {
      feedbackPick = msg;
      paint();
      return false;
    }
    if (index < 0) return fail('这里没有点。请放大后点在墙面或地面上。');
    const plane = estimateSurface(pts, index, { accept: eligible });
    if (!plane) return fail('这里没有清晰的平面，请在离边角稍远的位置再点一次。');
    const nz = Math.abs(plane.normal[2]);
    const q = { plane, index, label: nz > 0.95 ? '水平面' : nz < 0.16 ? '竖直面' : '斜面' };
    const mask = maskOf(q);
    if (!e.manual.hits.some((i) => mask[i] && !e.locked?.[i]))
      return fail('该面未覆盖新的选点，请点选区附近的连续表面。');
    remember();
    e.surfaces.push(q);
    reapply();
    return true;
  };

  function chooseHuman(ids) {
    clear();
    if (!ids.length) return paint();
    let lo = e.lo,
      hi = e.hi;
    chosen = new Uint8Array(N);
    const cols = new Set();
    for (const i of ids) {
      chosen[i] = 1;
      const j = xyzIndex[i];
      cols.add(j);
      if (pr.mask[j] || pr.pointHidden[i]) e.hiddenCount++;
      const h = pts[5 * i + 2] / 2 - floorZ * 100;
      if (h < e.lo || h >= e.hi) e.expanded++;
      lo = Math.min(lo, Math.floor(h));
      hi = Math.max(hi, Math.floor(h) + 1);
    }
    if (e.expanded) {
      heightBefore = [e.lo, e.hi];
      e.lo = lo;
      e.hi = hi;
      $('clipLo').value = lo;
      $('clipHi').value = hi;
    }
    v.fit();
    e.view = 'iso';
    e.ids = [...cols];
    e.source = 1;
    e.count = ids.length;
    e.selected = chosen;
    op = { bit: 1 };
    compareNext();
    paint();
  }
  function chooseArea(ids, source) {
    clear();
    if (!ids.length) {
      notice = '没有选中栅格';
      paint();
      return;
    }
    e.ids = Array.from(ids);
    e.source = source;
    const area = new Uint8Array(pr.points.length);
    for (const j of e.ids) area[j] = 1;
    chosen = new Uint8Array(N);
    for (let i = 0; i < N; i++)
      if (area[xyzIndex[i]] && keep(i)) {
        chosen[i] = 1;
        e.count++;
        if (pr.mask[xyzIndex[i]] || pr.pointHidden[i]) e.hiddenCount++;
      }
    for (let i = 0; i < N; i++)
      if (chosen[i]) {
        const h = pts[i * 5 + 2] / 2 - floorZ * 100;
        if (h < e.lo || h >= e.hi) e.expanded++;
      }
    e.selected = chosen;
    op = { kind: -2, ids: Uint32Array.from(e.ids) };
    compareNext();
    paint();
  }
  function geo() {
    const r = right.getBoundingClientRect(),
      k = Math.min(r.width / (W + 15), r.height / (H + 14)) * e.zoom;
    return { r, k, x: r.width / 2 - k * e.focus[0], y: r.height / 2 - k * e.focus[1] };
  }
  function drawGrid() {
    const g = geo(),
      a = right.getContext('2d'),
      [w, h] = fit(right);
    if (w === 0 || h === 0) return;
    a.resetTransform();
    a.fillStyle = gridBackground;
    a.fillRect(0, 0, w, h);
    a.setTransform(w / g.r.width, 0, 0, h / g.r.height, 0, 0);
    a.imageSmoothingEnabled = false;
    a.drawImage(e.original ? orig : pr.surface, g.x, g.y, W * g.k, H * g.k);
    if (e.original) return;
    function sq(i, col, m) {
      if (i < 0 || i >= L) return;
      const s = Math.max(m, g.k);
      a.fillStyle = col;
      a.fillRect(g.x + ((i % W) + 0.5) * g.k - s / 2, g.y + (((i / W) | 0) + 0.5) * g.k - s / 2, s, s);
    }
    if (e.overlay && !op && !(drag && drag.shape)) {
      for (const j of [2, 3])
        for (const i of pr.groups[j]) if (pr.data[i] !== 205) sq(i, j === 2 ? '#ff9656' : '#d995ff', 2.4);
    }
    if (op) {
      a.globalAlpha = 0.55;
      for (const i of e.ids) sq(i, '#ffe471', 1.5);
      a.globalAlpha = 1;
      for (const i of e.changes)
        sq(i, preview[i] === 254 ? '#3dedae' : preview[i] === 0 ? '#ff667c' : '#ff9c54', 2.6);
    }
  }
  // Save a closed stroke in orthographic plane coordinates. It follows
  // pan/zoom, but never fakes a projection into a different view.
  function captureRing(action) {
    const map = action.canvas === right,
      p = map ? geo() : v.plane();
    const line = action.path.map(([x, y]) => [(x - p.x) / p.k, (y - p.y) / p.k]);
    return { map, line, yaw: p.yaw, tilt: p.tilt, top: p.top };
  }
  function trace(c, line, closed) {
    if (!line?.length) return;
    const a = c.getContext('2d'),
      r = c.getBoundingClientRect();
    a.save();
    a.setTransform(c.width / r.width, 0, 0, c.height / r.height, 0, 0);
    a.lineJoin = 'round';
    a.lineCap = 'round';
    a.beginPath();
    line.forEach(([x, y], i) => (i ? a.lineTo(x, y) : a.moveTo(x, y)));
    if (closed) a.closePath();
    a.strokeStyle = '#0d222e';
    a.lineWidth = 4.2;
    a.stroke();
    a.strokeStyle = '#ffda70';
    a.lineWidth = 2;
    a.stroke();
    if (!closed) {
      a.beginPath();
      a.arc(line[0][0], line[0][1], 3.6, 0, 2 * Math.PI);
      a.fillStyle = '#ffe188';
      a.fill();
    }
    a.restore();
  }
  function drawOutline() {
    const inFlight = drag?.shape,
      ring = inFlight ? captureRing(drag) : e.outline;
    if (!ring || e.original || (e.editPick && !inFlight)) return;
    const p = v.plane(),
      g = geo(),
      closed = !inFlight || drag.mode === 'rect';
    const [ox, oy, res] = survey.source.gridTransform;
    if (ring.map || ring.top) {
      const grid = ring.map ? ring.line : ring.line.map(([x, y]) => [(x - ox) / res, H + (y + oy) / res]);
      trace(
        right,
        grid.map(([x, y]) => [x * g.k + g.x, y * g.k + g.y]),
        closed,
      );
    }
    if (ring.map ? p.top : ring.yaw === p.yaw && ring.tilt === p.tilt) {
      const coords = ring.map ? ring.line.map(([x, y]) => [x * res + ox, (y - H) * res - oy]) : ring.line;
      trace(
        left,
        coords.map(([x, y]) => [x * p.k + p.x, y * p.k + p.y]),
        closed,
      );
    }
  }
  function commitShape(action) {
    const ring = captureRing(action);
    if (e.editPick && e.manual) {
      const visible = v.select(action.path, true),
        cut = new Uint8Array(N);
      for (const i of visible) cut[i] = 1;
      const subtract = e.editPick === 'subtract',
        hits = e.manual.hits.filter((i) => (subtract ? !cut[i] : !!cut[i]));
      if (!hits.length || !hits.some((i) => !e.locked?.[i])) {
        feedbackPick = '这次调整会清空选区，请重新圈选或按 Esc 取消。';
        paint();
        return;
      }
      if (hits.length === e.manual.hits.length) {
        feedbackPick = '选区没有变化，请重新圈选或按 Esc 取消。';
        paint();
        return;
      }
      remember();
      if (e.layers) e.layers.pick = 'custom';
      e.manual = { ring: subtract ? null : ring, hits };
      reapply();
      return;
    }
    if (action.canvas === left) {
      if (e.byObject) {
        findObject(ring, action.path);
        return;
      }
      selectManual({ ring, hits: v.select(action.path, e.through) });
      return;
    }
    // Grid labels target the polygon. Point deletions target only eligible
    // points, even when the user drew the outline on the grid.
    const cells = pickCells(action.path),
      area = new Uint8Array(L),
      hits = [];
    for (const j of cells) area[j] = 1;
    for (let i = 0; i < N; i++) {
      const j = xyzIndex[i],
        h = pts[5 * i + 2] / 2 - floorZ * 100;
      if (area[j] && h >= e.lo && h < e.hi && keep(i) && !pr.pointHidden[i] && !pr.mask[j]) hits.push(i);
    }
    selectManual({ ring, cells, hits: Uint32Array.from(hits) });
  }
  function controls() {
    const ro = e.original,
      area = op?.kind === -2 || e.source === 5,
      any = !!op,
      active = drag != null;
    for (const k of modes) tag(k, k === e.mode);
    for (const k of views) tag(k, k === e.view);
    tag('objectMode', e.byObject);
    tag('visible', !e.through && !e.byObject);
    tag('through', e.through);
    for (const [k, id] of ['people', 'orphans', 'ambig'].entries())
      $(id).classList.toggle('picked', e.source === k + 1);
    tag('compare', ro);
    const auto = [1, 2, 3].includes(e.source),
      canAdjust = !!e.manual && !!e.manual.hits.length;
    for (const key of ['protect', 'intersect', 'subtract']) {
      tag(key, e.editPick === key);
      $(key).disabled = ro || !canAdjust || (!e.count && key !== 'protect');
    }
    $('backPick').disabled = !refinements.length || ro;
    $('planeTray').hidden = !e.surfaces.length;
    $('assist').hidden = !!e.surfaces.length;
    if (e.surfaces.length) {
      const html = e.surfaces
        .map(
          (q, i) =>
            '<button type="button" data-removeplane="' +
            i +
            '" title="取消保留这个表面"><i></i>' +
            q.label +
            ' ×</button>',
        )
        .join('');
      if ($('planeChips').innerHTML !== html) $('planeChips').innerHTML = html;
    }
    $('analysis').textContent = e.overlay ? '隐藏标记' : '显示标记';
    $('compare').textContent = ro ? '返回编辑' : '查看原图';
    $('both').innerHTML =
      icon('Trash2') + (op?.kind === -2 ? '整列清理' : e.source === 1 ? '删除疑似人影' : '删除选中点');
    $('selectionKind').textContent = ro
      ? '原始地图'
      : active && drag.shape
        ? '松手完成选择'
        : e.count
          ? '已选 ' + num(e.count) + ' 点'
          : '';
    $('diffLegend').innerHTML =
      any && e.changed ? '<i class="free5"></i>变空闲 <i class="unknown5"></i>变未知' : '';
    block(['orphans'], ro || !pr.groups[2].length);
    block(['ambig'], ro || !pr.groups[3].length);
    block(['people'], ro || !e.people.length);
    block(['analysis', 'rect', 'lasso', 'objectMode', 'visible', 'through'], ro);
    block(['both'], ro || !any || (!e.count && !e.changed));
    block(['hidePoints'], ro || !any || e.count === e.hiddenCount);
    $('showHidden').hidden = pr.count[3] === N - pr.outPoints;
    $('showHidden').disabled = ro;
    block(['clearBox'], ro || !any);
    block(['setFree', 'setUnknown', 'setOcc'], ro || !area || !e.ids.some((i) => i < L));
    block(['undo'], ro || !pr.undo.length);
    block(['redo'], ro || !pr.redo.length);
    $('selinfo').textContent = ro
      ? '原图对照'
      : notice ||
        (any
          ? '选中 ' +
            num(e.count) +
            ' 点' +
            (area ? '，' + num(e.ids.filter((j) => j < L).length) + ' 格' : '') +
            '　删除将更新 ' +
            num(e.changed) +
            ' 格'
          : '当前 ' + num(pr.outPoints) + ' 点　' + pr.undo.length + ' 步编辑');
    $('opHint').textContent = ro
      ? '返回编辑后可继续操作'
      : area
        ? '整列清理会删除各高度的点，保留手工栅格标注。'
        : e.source === 1
          ? '只删疑似人影，同列的其他点保留。'
          : any
            ? '金色标出选中点及其对应位置，旋转可复查选区。'
            : '在左图裁剪点云，在右图编辑栅格。';
    if (e.manual)
      $('opHint').textContent = e.surfaces.length
        ? '蓝色保留 ' + num(e.protectedCount) + ' 点，只删除黄色选点。'
        : e.source === 5
          ? '标注作用于圈内栅格，删点只作用于显示高度范围内。'
          : '可点选保留表面，或换个角度取交集、减选。';
    if (auto && e.source !== 1) $('opHint').textContent = '自动整列清理包含地面，保留手工栅格标注。';
    if (e.expanded)
      $('opHint').textContent =
        e.source === 1
          ? '临时展开显示高度，取消选择后恢复。'
          : '整列清理包含地面及高度范围外的 ' + num(e.expanded) + ' 个点。';
    if (e.hiddenCount)
      $('opHint').textContent = '选区含 ' + num(e.hiddenCount) + ' 个已隐藏点，删除会影响导出。';
    $('assist').textContent = ro
      ? '滚轮缩放，拖动查看'
      : e.mode === 'lasso' || e.mode === 'rect'
        ? (e.mode === 'lasso' ? '左键圈选' : '左键框选') + '，右键转动，中键平移'
        : '拖动查看，滚轮缩放';
    for (const c of [left, right])
      c.style.cursor = e.mode === 'pan' || e.mode === 'rotate' ? 'grab' : 'crosshair';
    if (e.manual && !e.byObject && e.source === 4 && !e.surfaces.length)
      $('opHint').textContent = e.through
        ? '穿透选择包含圈内各层的点。'
        : '可见点可能包含缝隙中的背景。按物体可自动分组。';
    if (e.layers && !e.surfaces.length) {
      if (e.layers.pick === 'wait') {
        $('selectionKind').textContent = '已分组，请在右下图选择';
        $('selinfo').textContent = '已分组，尚未选择删除对象';
      }
      $('opHint').textContent =
        feedbackPick ||
        (e.layers.pick === 'wait'
          ? '选区可能连着地面。点击右下图中的目标，或拖框选择局部。'
          : !e.count
            ? '这里主要是背景。勾选「框选含背景」后，可在右下图框选。'
            : '右下图可点击换组，拖框重选。灰色背景默认保留。');
      if (e.count)
        $('selectionKind').textContent =
          (e.layers.pick === 'all'
            ? '已选各组'
            : e.layers.pick === 'tag'
              ? '圈内人影'
              : typeof e.layers.pick === 'number'
                ? '第 ' + (1 + e.layers.pick) + ' 组'
                : '局部选区') +
          '　' +
          num(e.count) +
          ' 点';
    } else if (e.byObject && !any && !ro && !active && ['lasso', 'rect'].includes(e.mode))
      $('opHint').textContent = '在左图圈住目标，松手后自动分组。';
    const pending =
      $('clipLo').value === '' ||
      $('clipHi').value === '' ||
      +$('clipLo').value !== e.lo ||
      +$('clipHi').value !== e.hi;
    $('zmsg').textContent = pending
      ? '待应用'
      : heightBefore
        ? '临时范围'
        : e.lo <= lowest && e.hi >= highest
          ? '全部高度'
          : '';
    if (pending)
      block(['both', 'hidePoints', 'setOcc', 'setFree', 'setUnknown', 'people', 'ambig', 'orphans'], true);
    if (active || sectionDrag)
      block(['undo', 'redo', 'both', 'hidePoints', 'setOcc', 'setFree', 'setUnknown'], true);
    if (e.editPick) {
      block(['both', 'hidePoints', 'setOcc', 'setFree', 'setUnknown', 'undo', 'redo'], true);
      const protect = e.editPick === 'protect';
      $('selectionKind').textContent = protect
        ? '点一下要保留的表面'
        : '仅看选区，圈出要' + (e.editPick === 'intersect' ? '留下' : '排除') + '的点';
      $('opHint').textContent =
        feedbackPick ||
        (protect ? '在物体旁点一处平整表面。Esc 取消。' : '右键转动，左键圈选。仅对原选区生效。');
      $('assist').textContent = protect ? '左键指定表面，右键转动' : '二次圈选，Esc 取消';
      left.style.cursor = 'crosshair';
      right.style.cursor = 'default';
    }
    const invalid = e.surfaces.length && (!$('keepCm').value || !$('keepCm').checkValidity());
    if (invalid) {
      block(['both', 'hidePoints', 'protect', 'subtract', 'intersect'], true);
      $('opHint').textContent = '厚度可填 0.1 至 20 厘米。';
    }
    if (pending || invalid) block(['protect', 'subtract', 'intersect'], true);
  }
  function paint() {
    if (editor !== e || modal.hidden) return;
    v.draw(pr, chosen, {
      lo: e.lo,
      hi: e.hi,
      overlay: e.overlay,
      original: e.original,
      selectionRev: revision,
      locked: e.locked,
      onlySelection: e.editPick === 'intersect' || e.editPick === 'subtract',
    });
    sectionPaint();
    drawGrid();
    drawOutline();
    controls();
  }
  e.paint = paint;
  function pickCells(path) {
    const g = geo(),
      line = path.map(([x, y]) => [(x - g.x) / g.k, (y - g.y) / g.k]);
    const shape = document.createElement('canvas');
    shape.width = W;
    shape.height = H;
    const c = shape.getContext('2d', { willReadFrequently: true });
    c.beginPath();
    line.forEach(([x, y], i) => (i ? c.lineTo(x, y) : c.moveTo(x, y)));
    c.closePath();
    c.fill('evenodd');
    const img = c.getImageData(0, 0, W, H).data,
      ids = [];
    for (let i = 0; i < L; i++) if (img[4 * i + 3] >= 128) ids.push(i);
    if (
      ids.length === 0 &&
      path.length <= 5 &&
      line.every(([x, y]) => Math.hypot(x - line[0][0], y - line[0][1]) < 1)
    ) {
      const [x, y] = line[0];
      if (x >= 0 && x < W && y >= 0 && y < H) ids.push(Math.floor(y) * W + Math.floor(x));
    }
    return ids;
  }
  function cancelDrag() {
    if (!drag) return false;
    drag = null;
    paint();
    return true;
  }
  e.cancelDraft = () => {
    if (sectionDrag) {
      sectionDrag = null;
      paint();
      return true;
    }
    if (cancelDrag()) return true;
    if (e.editPick) {
      e.editPick = '';
      feedbackPick = '';
      paint();
      return true;
    }
    if (op) {
      clear();
      paint();
      return true;
    }
    return false;
  };
  for (const c of [left, right]) {
    function local(ev) {
      const r = c.getBoundingClientRect();
      return [ev.clientX - r.left, ev.clientY - r.top];
    }
    c.oncontextmenu = (ev) => ev.preventDefault();
    c.onpointerdown = (ev) => {
      if (sectionDrag || drag || !ev.isPrimary) return;
      if (e.editPick && ev.button === 0) {
        if (c !== left) return;
        if (e.editPick === 'protect') {
          const [x, y] = local(ev);
          e.addSurface(v.pointAt(x, y));
          return;
        }
        feedbackPick = '';
      }
      const mode =
        e.editPick && ev.button === 0
          ? e.mode === 'rect'
            ? 'rect'
            : 'lasso'
          : ev.button === 2
            ? c === left
              ? 'rotate'
              : 'pan'
            : ev.button === 1
              ? 'pan'
              : e.mode;
      const shape = (mode === 'lasso' || mode === 'rect') && !e.original;
      if (shape && !e.editPick && !(e.layers && c === right)) clear();
      c.setPointerCapture(ev.pointerId);
      const p = local(ev);
      drag = { canvas: c, pid: ev.pointerId, shape, mode, at: p, seed: p, path: [p] };
      if (shape) paint();
    };
    c.onpointermove = (ev) => {
      if (!drag || drag.canvas !== c || drag.pid !== ev.pointerId) return;
      const p = local(ev),
        dx = p[0] - drag.at[0],
        dy = p[1] - drag.at[1];
      drag.at = p;
      if (drag.shape) {
        const [x, y] = p,
          [a, b] = drag.seed;
        if (drag.mode === 'rect')
          drag.path = [
            [a, b],
            [x, b],
            [x, y],
            [a, y],
          ];
        else {
          for (const q of ev.getCoalescedEvents?.() || []) drag.path.push(local(q));
          drag.path.push(p);
        }
      } else if (c === left) {
        if (drag.mode === 'rotate') {
          if (dx || dy) {
            v.rotate(dx, dy);
            e.view = 'free';
          }
        } else v.pan(dx, dy);
      } else {
        const k = geo().k;
        e.focus[0] -= dx / k;
        e.focus[1] -= dy / k;
      }
      paint();
    };
    c.onpointerup = (ev) => {
      if (!drag || drag.canvas !== c || drag.pid !== ev.pointerId) return;
      c.onpointermove(ev);
      const action = drag;
      drag = null;
      if (!action.shape) {
        paint();
        return;
      }
      commitShape(action);
    };
    c.onlostpointercapture = c.onpointercancel = (ev) => {
      if (drag?.pid === ev.pointerId) cancelDrag();
    };
    c.onwheel = (ev) => {
      ev.preventDefault();
      if (drag) return;
      const [x, y] = local(ev),
        factor = Math.exp(-0.0016 * ev.deltaY);
      if (c === left) v.zoom(factor, x, y);
      else {
        const g = geo(),
          p = [(x - g.x) / g.k, (y - g.y) / g.k],
          f = e.zoom;
        e.zoom = Math.max(0.65, Math.min(36, f * factor));
        e.focus = p.map((a, j) => a + ((e.focus[j] - a) * f) / e.zoom);
      }
      paint();
    };
  }
  function changeHeight(l, h) {
    if (l === '' || h === '' || !Number.isFinite(+l) || !Number.isFinite(+h) || +l >= +h) {
      $('zmsg').textContent = '范围无效';
      return;
    }
    clear();
    e.lo = +l;
    e.hi = +h;
    $('clipLo').value = l;
    $('clipHi').value = h;
    paint();
  }
  for (const f of [$('clipLo'), $('clipHi')]) f.oninput = controls;
  $('clip').onclick = () => changeHeight($('clipLo').value, $('clipHi').value);
  for (const id of ['clipLo', 'clipHi'])
    $(id).onkeydown = (ev) => {
      if (ev.key === 'Enter') $('clip').click();
    };
  for (const key of ['protect', 'intersect', 'subtract'])
    $(key).onclick = () => {
      if (!e.manual) return;
      feedbackPick = '';
      e.editPick = e.editPick === key ? '' : key;
      paint();
    };
  $('planeChips').onclick = (ev) => {
    const chip = ev.target.closest('[data-removeplane]');
    if (!chip || !e.manual) return;
    remember();
    e.surfaces.splice(+chip.dataset.removeplane, 1);
    reapply();
  };
  $('keepCm').oninput = () => {
    const f = $('keepCm');
    if (!f.value || !f.checkValidity()) {
      controls();
      return;
    }
    if (!e.manual) return;
    e.keepCm = +f.value;
    reapply();
  };
  $('backPick').onclick = () => {
    if (!refinements.length) return;
    const prev = refinements.pop();
    e.surfaces = prev.surfaces;
    e.keepCm = prev.tol;
    $('keepCm').value = e.keepCm;
    e.manual = prev.shape;
    if (e.layers) e.layers.pick = prev.pick;
    reapply();
  };
  $('allZ').onclick = () => changeHeight(lowest, highest);
  for (const id of modes)
    $(id).onclick = () => {
      drag = null;
      if (!e.manual && (id === 'rect' || id === 'lasso') && e.mode !== id) clear();
      e.editPick = '';
      e.mode = id;
      paint();
    };
  for (const id of views)
    $(id).onclick = () => {
      drag = null;
      e.view = id;
      v.setView(id);
      paint();
    };
  for (const id of ['through', 'visible', 'objectMode'])
    $(id).onclick = () => {
      if (e.byObject !== (id === 'objectMode') || e.through !== (id === 'through')) {
        clear();
        e.byObject = id === 'objectMode';
        e.through = id === 'through';
        paint();
      }
    };
  $('fitEdit').onclick = () => {
    drag = null;
    v.fit();
    e.view = 'iso';
    e.zoom = 1;
    e.focus = [W * 0.5, H * 0.5];
    paint();
  };
  $('closeEdit').onclick = closeInfo;
  $('compare').onclick = () => {
    clear();
    if (!e.original) {
      formerTool = e.mode;
      e.mode = 'rotate';
    } else e.mode = formerTool;
    e.original = !e.original;
    paint();
  };
  $('analysis').onclick = () => {
    e.overlay = !e.overlay;
    if (!e.overlay && [1, 2, 3].includes(e.source)) clear();
    paint();
  };
  for (const [id, k] of [
    ['orphans', 2],
    ['ambig', 3],
    ['people', 1],
  ])
    $(id).onclick = () => {
      if (e.source === k) {
        clear();
        paint();
        return;
      }
      e.overlay = true;
      if (k === 1) chooseHuman(e.people);
      else chooseArea(pr.groups[k], k);
    };
  function finish(msg) {
    clear();
    updated();
    notice = msg;
    paint();
  }
  $('both').onclick = () => {
    if (!op || e.original) return;
    const out = pr.outPoints;
    record(pr, op);
    finish('已删除 ' + num(out - pr.outPoints) + ' 点，更新 ' + num(e.changed) + ' 格');
  };
  $('hidePoints').onclick = () => {
    if (!op || e.original) return;
    if (op.kind === -2) record(pr, { kind: -1, ids: op.ids });
    else record(pr, { kind: -4, indices: op.bit ? Uint32Array.from(e.people) : op.indices });
    finish('已隐藏选区点云，导出时仍保留');
  };
  $('showHidden').onclick = () => {
    record(pr, { kind: -5 });
    finish('已恢复隐藏点，已删除的点不变');
  };
  for (const [id, val] of [
    ['setOcc', 0],
    ['setFree', 254],
    ['setUnknown', 205],
  ])
    $(id).onclick = () => {
      if (!op || (op.kind !== -2 && e.source !== 5) || e.original) return;
      const ids = Uint32Array.from(e.ids.filter((i) => i < L));
      if (!ids.length) return;
      record(pr, { kind: val, ids });
      finish('已标注 ' + num(ids.length) + ' 格，点云未变');
    };
  $('clearBox').onclick = () => {
    clear();
    paint();
  };
  $('undo').onclick = () => {
    travel(pr, true);
    finish('已撤销');
  };
  $('redo').onclick = () => {
    travel(pr, false);
    finish('已重做');
  };
  if (!survey.source.leveled) {
    e.lo = lowest;
    e.hi = highest;
    $('clipLo').value = e.lo;
    $('clipHi').value = e.hi;
  }
  updated();
  clear();
  paint();
  modal.focus();
}
window.addEventListener('resize', () => editor?.paint?.());
