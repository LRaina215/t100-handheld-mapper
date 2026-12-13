'use strict';
const $ = (id) => document.getElementById(id),
  num = (n) => n.toLocaleString('zh-CN');
const methods = ['original', 'ray', 'projection'],
  gridNames = ['包内栅格', '射线净空', '点云高度投影'];
const engines = ['original', 'fusion'],
  cloudNames = ['原始点云', '多帧稳定融合'];
const colors = ['#d4e6e5', '#527681', '#0b1921'],
  labels = ['占据', '空闲', '未知'],
  gridBackground = colors[2];
let N,
  W,
  H,
  L,
  pts,
  track,
  survey,
  state,
  editor = null,
  orbit,
  session,
  baseGrid,
  busy = false,
  pristine = 0,
  dragMain;
const icon = (name, cl = '') =>
  '<svg aria-hidden="true" class="ico ' + cl + '" viewBox="0 0 24 24">' + (symbols[name] || '') + '</svg>';
const keyLegend = () =>
  labels.map((label, i) => '<span><i style="background:' + colors[i] + '"></i>' + label + '</span>').join('');
function fit(c) {
  const r = c.getBoundingClientRect(),
    d = Math.min(2, devicePixelRatio || 1);
  const w = Math.round(r.width * d),
    h = Math.round(r.height * d);
  if (c.width !== w || c.height !== h) {
    c.width = w;
    c.height = h;
  }
  return [w, h];
}
function renderCells(data, c) {
  c.width = W;
  c.height = H;
  const ctx = c.getContext('2d'),
    a = ctx.createImageData(W, H),
    out = new Uint32Array(a.data.buffer);
  for (let i = 0; i < L; i++) out[i] = data[i] === 0 ? 0xffe5e6d4 : data[i] === 254 ? 0xff817652 : 0xff21190b;
  ctx.putImageData(a, 0, 0);
}
async function request(path, body, filename) {
  const opts =
    body == null
      ? {}
      : {
          method: 'POST',
          body,
          headers: { 'X-T100': '1', ...(filename ? { 'X-Name': encodeURIComponent(filename) } : {}) },
        };
  const res = await fetch('/api/' + path, opts);
  if (!res.ok) throw Error((await res.json()).error || '处理失败');
  return res;
}
const bytes = async (path) => (await request(path)).arrayBuffer();
async function waitReady(id) {
  for (;;) {
    const o = await (await request(id + '/info')).json();
    if (o.phase === 'ready') return o.meta;
    if (o.phase === 'error') throw Error(o.message);
    $('processDetail').textContent = o.message;
    await new Promise((r) => setTimeout(r, 220));
  }
}
async function task(title, action) {
  if (busy) return;
  busy = true;
  $('loading').hidden = false;
  $('desktop').inert = true;
  $('processText').textContent = title;
  $('processDetail').textContent = '正在本机处理';
  try {
    await action();
  } catch (e) {
    console.error(e);
    alert(e.message);
  } finally {
    busy = false;
    $('loading').hidden = true;
    $('desktop').inert = false;
  }
}
function parseTrack(csv, t0) {
  const rows = [];
  for (const line of csv.trim().split(/\r?\n/)) {
    const row = line.split(',').map(Number);
    if (row.length >= 8 && row.every(Number.isFinite)) {
      row[0] -= t0;
      rows.push(row);
    }
  }
  return rows;
}
function setupPoints(data) {
  const f = new Float32Array(data);
  pts = Float64Array.from(f, (v, i) => (i % 5 < 3 ? v * 200 : v));
  N = pts.length / 5;
  resetModel();
  putGridForSource();
  orbit = createOrbit($('scene'));
  pristine = epoch;
}
function putGridForSource() {
  const m = survey.source;
  bases.set([methods.indexOf(m.grid_method), m.lo, m.hi].join('/'), baseGrid);
}
const closeScan = (id) => request(id + '/close', '').catch(() => {});
function defaults(m) {
  return {
    gridAlgo: methods.indexOf(m.grid_method),
    lo: m.lo,
    cm: m.hi,
    backend: 0,
    route: track.length > 0,
    candidates: false,
    roof: !m.leveled,
    showGrid: true,
    view: 'iso',
  };
}
function dirty() {
  return historyLog.length && epoch !== pristine;
}
async function loadFile(file) {
  if (!file || busy || !$('modal').hidden) return;
  if (dirty() && !confirm('打开新文件将清空当前编辑记录。继续打开？')) return;
  await task('正在读取地图', async () => {
    const { id } = await (await request('import', file, file.name)).json();
    try {
      const m = await waitReady(id);
      const [cloud, grid, csv] = await Promise.all([
        bytes(id + '/points'),
        bytes(id + '/grid'),
        request(id + '/track').then((r) => r.text()),
      ]);
      if (cloud.byteLength !== m.points * 20 || grid.byteLength !== m.width * m.height)
        throw Error('地图记录数量不一致');
      const old = session;
      session = id;
      W = m.width;
      H = m.height;
      L = W * H;
      survey = { source: { ...m, gridTransform: [...m.origin, m.res] } };
      track = parseTrack(csv, m.t0);
      baseGrid = new Uint8Array(grid);
      state = defaults(m);
      setupPoints(cloud);
      $('view').hidden = false;
      renderUI();
      if (old) closeScan(old);
    } catch (e) {
      closeScan(id);
      throw e;
    }
  });
}
const brand = '<div class="brand5">' + icon('ScanLine') + '<b class="mono">T100</b> 地图工作台</div>';
const choose = () => $('chooseFile').click();
function welcome() {
  $('desktop').innerHTML =
    '<header class="app5bar">' +
    brand +
    '<span class="version">v1.0.0</span></header>' +
    '<div class="welcome"><section>' +
    icon('FolderOpen') +
    '<h1>打开扫描地图</h1><p>将树莓派导出的完整 ZIP 或 PCD 文件拖到这里</p><button id="openFile">选择文件</button><small>自动识别点云、栅格、轨迹与录包</small></section></div>' +
    '<footer class="status5"><span>' +
    icon('HardDrive') +
    '数据仅在本机处理</span><span class="statusEnd">原文件只读</span></footer>';
  $('openFile').onclick = choose;
}
function drawMap(c) {
  if (!c || !c.offsetWidth) return;
  const [w, h] = fit(c),
    g = c.getContext('2d'),
    k = Math.min(w / W, h / H) * 0.96;
  g.imageSmoothingEnabled = false;
  g.fillStyle = gridBackground;
  g.fillRect(0, 0, w, h);
  g.drawImage(getProject().surface, (w - W * k) / 2, (h - H * k) / 2, W * k, H * k);
}
function draw() {
  if (!orbit || editor) return;
  const pr = getProject(),
    c = $('scene');
  if (state.candidates) analyze(pr);
  orbit.draw(pr, null, { overlay: state.candidates, axis: !state.showGrid, hi: state.roof ? Infinity : 200 });
  if (state.route && track.length) {
    const g = c.getContext('2d'),
      r = c.getBoundingClientRect();
    g.save();
    g.setTransform(c.width / r.width, 0, 0, c.height / r.height, 0, 0);
    g.beginPath();
    for (const [, x, y, z] of track) {
      const [u, v] = orbit.project(x, y, z);
      g.lineTo(u, v);
    }
    g.lineJoin = 'round';
    g.strokeStyle = '#042f3a';
    g.lineWidth = 4;
    g.stroke();
    g.lineWidth = 2;
    g.strokeStyle = '#8dfce1';
    g.stroke();
    g.restore();
  }
}
function closeInfo() {
  editor = null;
  $('modal').hidden = true;
  $('modal').replaceChildren();
  $('desktop').inert = false;
  if (orbit) renderUI();
}
function info(html, cl = '') {
  const modal = $('modal');
  modal.hidden = false;
  $('desktop').inert = true;
  modal.innerHTML = '<article class="' + cl + '">' + html + '</article>';
  $('dismiss').onclick = closeInfo;
  $('dismiss').focus();
}
function plan() {
  const m = survey.source,
    pr = getProject();
  info(
    '<div class="row spread"><h2>导出方案</h2><button id="dismiss" aria-label="关闭">' +
      icon('X') +
      '</button></div>' +
      '<p>map.pcd</p>' +
      cloudNames[state.backend] +
      '，将写入 ' +
      num(pr.outPoints) +
      ' 点。仅隐藏的点也会保留。' +
      '<p>map.pgm 和 map.yaml</p>' +
      gridNames[state.gridAlgo] +
      '，净空范围 ' +
      pr.lo +
      '–' +
      pr.hi +
      ' cm。每格 ' +
      +(m.res * 100).toFixed(3) +
      ' cm，原点 (' +
      m.origin.map((v) => v.toFixed(3)).join(', ') +
      ') m。' +
      '<p>处理记录</p>包含 processing.json' +
      (track.length ? ' 和 trajectory.csv' : '') +
      '。原始录包仍保存在输入 ZIP 中。',
    'summary',
  );
}
function notice() {
  const alg = +$('gridAlgo').value,
    b = +$('backend').value;
  $('cloudHelp').textContent = b
    ? '保留至少两帧观测到的 5 cm 体素。适合减少动态残影，可能损失细节。'
    : '保留输入点的精度与字段，适合定位地图精修。';
  $('gridHelp').textContent = [
    '沿用包内二维图和原点。调整净空后将重新建图。',
    '用录包逐帧追踪光束，区分空闲与未观测区域。',
    '按局部地面以上的高度筛选障碍。适合缺少录包的点云。',
  ][alg];
  const pending =
    alg !== state.gridAlgo ||
    b !== state.backend ||
    $('low').valueAsNumber !== state.lo ||
    $('high').valueAsNumber !== state.cm;
  $('apply').disabled = !pending;
  for (const id of ['checkMap', 'exportMap', 'plan']) $(id).disabled = pending;
  $('bandHelp').textContent = pending ? '参数有变化，请先应用。' : '含起点，不含上限。高度相对地面。';
}
async function apply() {
  const m = survey.source;
  const lo = $('low').valueAsNumber,
    cm = $('high').valueAsNumber,
    backend = +$('backend').value,
    gridAlgo = +$('gridAlgo').value;
  if (!Number.isInteger(lo) || !Number.isInteger(cm) || lo < 0 || lo >= cm || cm < 20 || cm > 300)
    return alert('请设置整数厘米。起点至少为 0 且低于净高，净高范围为 20–300 cm。');
  const switched = backend !== state.backend;
  if (switched && historyLog.length && !confirm('切换三维算法会重新生成点云并清除编辑记录。是否继续？')) {
    renderUI();
    return;
  }
  await task('正在生成地图', async () => {
    let cloud, grid;
    if (switched) {
      if (backend) {
        await request(session + '/fusion', '');
        await waitReady(session);
      }
      cloud = await bytes(session + '/points?backend=' + engines[backend]);
    }
    const key = [gridAlgo, lo, cm].join('/');
    if (gridAlgo === 1 && (switched || !bases.has(key))) {
      await request(session + '/rebuild?lo=' + lo + '&hi=' + cm, '');
      await waitReady(session);
      grid = new Uint8Array(await bytes(session + '/grid'));
    }
    Object.assign(state, { lo, cm, gridAlgo, backend });
    if (switched) {
      state.view = 'iso';
      setupPoints(cloud);
    }
    if (grid) putGrid(grid);
    renderUI();
  });
}
async function exportMap() {
  const pr = getProject();
  if (!pr.outPoints) return alert('当前点云为空，请撤销删除后再导出。');
  await task('正在打包地图', async () => {
    const payload = new Uint8Array(N + L);
    for (let i = 0; i < N; i++) payload[i] = +isRemoved(pr, i);
    payload.set(pr.data, N);
    const params = new URLSearchParams({
      backend: engines[state.backend],
      method: methods[state.gridAlgo],
      lo: pr.lo,
      hi: pr.hi,
    });
    const res = await request(session + '/export?' + params, payload);
    const a = document.createElement('a');
    a.href = URL.createObjectURL(await res.blob());
    a.download = survey.source.sourceName.replace(/\.(zip|pcd)$/i, '') + '-map.zip';
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    pristine = epoch;
    $('status').textContent = '已生成地图压缩包';
  });
}
function renderUI() {
  const pr = getProject(),
    m = survey.source;
  const layer = (key, ico, name) =>
    '<button class="layer5 ' +
    (state[key] ? 'enabled' : '') +
    '" id="' +
    key +
    '" aria-pressed="' +
    state[key] +
    '">' +
    icon(ico) +
    name +
    '<span>' +
    icon(state[key] ? 'Eye' : 'EyeOff') +
    '</span></button>';
  const row = (i, label) =>
    '<div class="packageRow">' + icon(i) + '<span>' + label + '</span>' + icon('Check') + '</div>';
  const options = (arr, selected, ok) =>
    arr
      .map((name, i) =>
        ok(i)
          ? '<option value="' + i + '" ' + (i === selected ? 'selected' : '') + '>' + name + '</option>'
          : '',
      )
      .join('');
  $('desktop').innerHTML = `
 <header class="app5bar">${brand}<div class="project5">${icon('FileArchive')}<strong id="name"></strong></div>
 <button id="openFile" class="import5">${icon('FolderOpen')} 导入扫描包</button></header>
 <aside class="explorer5"><h2>${icon('Files')} 输入文件</h2>
 ${row('Box', '三维点云')}${m.grid_method === 'original' ? row('Grid3x3', '二维栅格') : ''}
 ${track.length ? row('Route', '轨迹') : ''}${m.has_bag ? row('Database', '录包 ' + num(m.frames) + ' 帧') : ''}
 <div class="subsec"><h2>${icon('Layers')} 显示图层</h2>
 ${track.length ? layer('route', 'Route', '行走轨迹') : ''}${layer('roof', 'Layers', '两米以上点云')}${layer('candidates', 'ScanSearch', '清理标记')}${layer('showGrid', 'Map', '二维小地图')}</div>
 <div class="subsec"><h2>${icon('ChartNoAxesColumn')} 地图统计</h2>
 <div class="tally">导出点数<b>${num(pr.outPoints)}</b></div>
 <div class="tally">栅格尺寸<b>${W} × ${H}</b></div>
 ${labels.map((v, i) => '<div class="tally"><i style="background:' + colors[i] + '"></i>' + v + '<b>' + num(pr.count[i]) + '</b></div>').join('')}</div></aside>
 <div class="cam5"><button id="isoView" class="${state.view === 'iso' ? 'chosen' : ''}">${icon('Box')}三维</button><button id="topView" class="${state.view === 'top' ? 'chosen' : ''}">${icon('Grid2x2')}俯视</button><button id="all" title="适应全部点云" aria-label="适应全部点云">${icon('Maximize2')}</button></div>
 <div class="viewLegend">低<i></i>高</div>
 <button id="map5" class="inset5" ${state.showGrid ? '' : 'hidden'}><canvas id="mini"></canvas><span class="cap5">二维栅格</span><span class="grow5">${icon('Expand')}</span></button>
 <aside class="controls5">
 <section class="options5"><div class="sectop"><h2>${icon('SlidersHorizontal')} 处理设置</h2><button id="resetConfig">恢复默认</button></div>
 <div class="field5"><label for="backend">三维点云</label><select id="backend">${options(cloudNames, state.backend, (i) => i === 0 || m.can_rebuild)}</select><p id="cloudHelp"></p></div>
 <div class="field5"><label for="gridAlgo">二维栅格</label><select id="gridAlgo">${options(gridNames, state.gridAlgo, (i) => [m.grid_method === 'original', m.can_rebuild, true][i])}</select><p id="gridHelp"></p></div>
 <form class="field5" id="bandForm"><div class="fieldtitle">净空范围<small>厘米</small></div>
 <div class="band5"><label>起点<input type="number" min="0" max="299" id="low" value="${state.lo}" required></label><span>至</span><label>净高<input type="number" min="20" max="300" id="high" value="${state.cm}" required></label><button id="apply">应用</button></div><p id="bandHelp"></p></form></section>
 <div class="mainActions"><button class="clean" id="checkMap">${icon('ScanSearch')} 检查与清理地图</button><button class="download" id="exportMap">${icon('Download')} 导出地图</button><button id="plan">查看导出方案 ${icon('ChevronRight')}</button></div>
 </aside>
 <footer class="status5"><span>${icon('Axis3d')}${m.leveled ? '已调平' : '沿用点云坐标，未确认重力方向'}</span>
 ${m.duration ? '<span>' + icon('Clock') + m.duration.toFixed(1) + ' 秒</span>' : ''}
 <span>${+(m.res * 100).toFixed(3)} cm / 格</span>
 <span>${gridNames[state.gridAlgo]}　${pr.lo}–${pr.hi} cm</span>
 ${pr.count[0] + pr.count[1] >= 400 && pr.count[1] * 9 < pr.count[0] ? '<span class="sparse" title="已知栅格中，空闲不足 10%。检查地面覆盖和净空设置。">空闲格少，请检查地面覆盖</span>' : ''}
 <span class="statusEnd" id="status">${N - pr.outPoints ? '已删除 ' + num(N - pr.outPoints) + ' 点' : '原文件只读'}</span></footer>`;
  $('name').textContent = m.sourceName;
  $('openFile').onclick = choose;
  for (const id of ['route', 'roof', 'candidates', 'showGrid'])
    if ($(id))
      $(id).onclick = () => {
        state[id] = !state[id];
        $(id).classList.toggle('enabled', state[id]);
        $(id).setAttribute('aria-pressed', state[id]);
        $(id).querySelector('span').innerHTML = icon(state[id] ? 'Eye' : 'EyeOff');
        $('map5').hidden = !state.showGrid;
        draw();
        drawMap($('mini'));
      };
  for (const id of ['iso', 'top'])
    $(id + 'View').onclick = () => {
      state.view = id;
      orbit.setView(id);
      camButtons();
      draw();
    };
  $('all').onclick = () => {
    orbit.fitAll();
    draw();
  };
  $('map5').onclick = () => {
    info(
      '<div class="row"><h2>二维栅格</h2>' +
        W +
        ' × ' +
        H +
        '<button id="dismiss" aria-label="关闭">' +
        icon('X') +
        '</button></div><canvas id="fullGrid"></canvas><div class="row rlegend">' +
        keyLegend() +
        '</div>',
      'mapView',
    );
    drawMap($('fullGrid'));
  };
  $('bandForm').onsubmit = (e) => {
    e.preventDefault();
    apply();
  };
  for (const key of ['low', 'high'])
    $(key).oninput = () => {
      if (+$('gridAlgo').value === 0) $('gridAlgo').value = m.can_rebuild ? 1 : 2;
      notice();
    };
  $('gridAlgo').onchange = () => {
    if (+$('gridAlgo').value === 0) {
      $('low').value = m.lo;
      $('high').value = m.hi;
    }
    notice();
  };
  $('backend').onchange = () => {
    if (+$('backend').value === 1) $('gridAlgo').value = 2;
    notice();
  };
  $('resetConfig').onclick = () => {
    $('gridAlgo').value = methods.indexOf(m.grid_method);
    $('backend').value = 0;
    $('low').value = m.lo;
    $('high').value = m.hi;
    notice();
  };
  $('checkMap').onclick = () => {
    $('desktop').inert = true;
    openEditor(true);
  };
  $('exportMap').onclick = exportMap;
  $('plan').onclick = plan;
  notice();
  draw();
  drawMap($('mini'));
}
function camButtons() {
  for (const key of ['iso', 'top']) $(key + 'View').classList.toggle('chosen', state.view === key);
}
const scene = $('scene');
scene.oncontextmenu = (e) => e.preventDefault();
scene.onpointerdown = (e) => {
  if (!orbit || editor || busy) return;
  scene.setPointerCapture(e.pointerId);
  dragMain = { x: e.clientX, y: e.clientY, pan: e.button !== 0 || e.shiftKey };
};
scene.onpointermove = (e) => {
  if (!dragMain) return;
  const dx = e.clientX - dragMain.x,
    dy = e.clientY - dragMain.y;
  dragMain.x = e.clientX;
  dragMain.y = e.clientY;
  if (dragMain.pan) orbit.pan(dx, dy);
  else {
    orbit.rotate(dx, dy);
    state.view = 'free';
    camButtons();
  }
  draw();
};
scene.onlostpointercapture = scene.onpointerup = scene.onpointercancel = () => (dragMain = null);
scene.onwheel = (e) => {
  e.preventDefault();
  orbit.zoom(Math.exp(-0.0016 * e.deltaY), e.offsetX, e.offsetY);
  draw();
};
window.addEventListener('resize', () => {
  if (orbit && !editor) {
    draw();
    drawMap($('mini'));
    drawMap($('fullGrid'));
  }
});
window.addEventListener('keydown', (e) => {
  if (busy || $('modal').hidden) return;
  if (e.key === 'Escape') {
    if (!editor?.cancelDraft?.()) closeInfo();
    return;
  }
  if (editor && (e.ctrlKey || e.metaKey) && !e.target.matches('input') && /^[zy]$/i.test(e.key)) {
    e.preventDefault();
    $(e.shiftKey || e.key.toLowerCase() === 'y' ? 'redo' : 'undo').click();
  }
});
window.addEventListener('beforeunload', (e) => {
  if (dirty()) {
    e.preventDefault();
    e.returnValue = true;
  }
});
$('chooseFile').onchange = (e) => {
  loadFile(e.target.files[0]);
  e.target.value = '';
};
window.ondragover = (e) => {
  e.preventDefault();
  if (!busy && $('modal').hidden) $('drop').hidden = false;
};
window.ondragleave = (e) => {
  if (!e.relatedTarget) $('drop').hidden = true;
};
window.ondrop = (e) => {
  e.preventDefault();
  $('drop').hidden = true;
  loadFile(e.dataTransfer.files[0]);
};
setInterval(() => {
  if (session && !busy) request(session + '/info').catch(() => {});
}, 120000);
welcome();
