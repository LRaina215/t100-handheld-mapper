// Point and column IDs are stable across height/algorithm changes. Grid edits
// and visibility are scoped to a single projection; deletions apply to all.
let tags, xyzIndex, pointNumbers, pointHeight, stepEdges;
let historyLog = [],
  redoLog = [],
  epoch = 0;
const reviewData = { people: [] },
  extra = [];
const bases = new Map();
let currentProject = null;

function slot() {
  return [state.gridAlgo, state.lo, state.cm].join('/');
}
function putGrid(base) {
  if (!(base instanceof Uint8Array) || base.length !== L) throw new Error('栅格大小与地图不一致');
  bases.set(slot(), base);
  currentProject = null;
}
function hasGrid() {
  return state.gridAlgo === 2 || bases.has(slot());
}
function labelData() {
  reviewData.people = operatorCandidates(pts, track, survey.source.floor, pointHeight);
  tags = new Uint8Array(N);
  for (const i of reviewData.people) tags[i] = 1;
}

function resetModel(base) {
  currentProject = null;
  bases.clear();
  historyLog = [];
  redoLog = [];
  epoch++;
  extra.length = 0;
  const [ox, oy, res] = survey.source.gridTransform;
  const bins = new Map();
  xyzIndex = new Uint32Array(N);
  for (let i = 0; i < N; i++) {
    const x = Math.floor((pts[5 * i] / 200 - ox) / res);
    const y = H - 1 - Math.floor((pts[5 * i + 1] / 200 - oy) / res);
    if (x < 0 || x >= W || y < 0 || y >= H) {
      const key = x + ',' + y;
      if (!bins.has(key)) {
        bins.set(key, L + extra.length);
        extra.push([x, y]);
      }
      xyzIndex[i] = bins.get(key);
    } else xyzIndex[i] = y * W + x;
  }
  pointNumbers = new Uint32Array(L + extra.length);
  for (const j of xyzIndex) pointNumbers[j]++;
  ({relative: pointHeight, edges: stepEdges} = floorModel(pts, survey.source.floor, survey.source.ground_model));
  labelData();
  if (base) putGrid(base);
}
function getProject() {
  const key = slot();
  if (currentProject?.key === key) return currentProject;
  if (!hasGrid()) throw new Error('当前高度的栅格尚未生成');
  const base = state.gridAlgo === 2 ? projectPCD(state.lo, state.cm) : bases.get(key);
  const pr = {
    key,
    base,
    alg: state.gridAlgo,
    lo: state.lo,
    hi: state.cm,
    surface: document.createElement('canvas'),
  };
  recalc(pr);
  currentProject = pr;
  return pr;
}

function analyze(pr) {
  if (pr.labels) return pr.labels;
  const frame = survey.source.gridTransform;
  const core = segmentMap(pr.data, W, H, track, frame);
  const labels = (pr.labels = new Uint8Array(pointNumbers.length));
  labels.set(core);
  for (const i of extendIslands(core, pr.points, pr.cleared, W, H, track, extra, frame)) labels[i] = 2;
  pr.islandGrid = 0;
  pr.islandExtra = 0;
  pr.groups = [[], [], [], []];
  for (let i = 0; i < labels.length; i++) {
    if (pr.cleared[i]) labels[i] = 0;
    if (labels[i] === 2) {
      if (i < L && pr.data[i] !== 205) pr.islandGrid++;
      if (i >= L) pr.islandExtra += pr.points[i];
    }
    if (labels[i] >= 2) pr.groups[labels[i]].push(i);
  }
  return labels;
}

// Used both by the editor's proposed change counter and an actual commit.
// Explicit raster annotations have priority over any auto cleanup or point crop.
function applyEdits(pr, flag = pr.flags) {
  const data = pr.base.slice();
  applyCropGrid(pr, data, flag);
  for (const op of pr.undo)
    if (op.kind === -2) {
      for (const j of op.ids) if (j < L) data[j] = 205;
    }
  for (const op of pr.undo)
    if (op.kind >= 0) {
      for (const j of op.ids) if (j < L) data[j] = op.kind;
    }
  return data;
}

function active(log, pr) {
  return log.filter((op) => !op.scope || op.scope === pr.key);
}
function record(pr, op) {
  if (!op.bit && op.kind !== -2 && op.kind !== -3) op.scope = pr.key;
  historyLog.push(op);
  redoLog = op.scope ? redoLog.filter((q) => q.scope && q.scope !== pr.key) : [];
  epoch++;
  recalc(pr);
}
function travel(pr, back) {
  const from = back ? historyLog : redoLog,
    to = back ? redoLog : historyLog;
  for (let i = from.length - 1; i >= 0; i--) {
    if (from[i].scope && from[i].scope !== pr.key) continue;
    to.push(...from.splice(i, 1));
    epoch++;
    recalc(pr);
    return;
  }
}

// Hidden points are not deleted on export.
function isRemoved(pr, i) {
  return Boolean(pr.deleted[i] || pr.cleared[xyzIndex[i]] || tags[i] & pr.flags);
}

function recalc(pr) {
  pr.undo = active(historyLog, pr);
  pr.redo = active(redoLog, pr);
  pr.epoch = epoch;
  pr.mask = new Uint8Array(pointNumbers.length);
  pr.cleared = new Uint8Array(pr.mask.length);
  pr.pointHidden = new Uint8Array(N);
  pr.deleted = new Uint8Array(N);
  pr.flags = 0;
  pr.cutTotal = 0;
  for (const op of pr.undo) {
    if (op.bit) pr.flags |= op.bit;
    else if (op.kind === -3) {
      for (const i of op.indices)
        if (!pr.deleted[i]) {
          pr.deleted[i] = 1;
          pr.cutTotal++;
        }
    } else if (op.kind === -4) {
      for (const i of op.indices) pr.pointHidden[i] = 1;
    } else if (op.kind === -5) {
      pr.mask.set(pr.cleared);
      pr.pointHidden.fill(0);
    } else if (op.kind === -1 || op.kind === -2) {
      for (const i of op.ids) {
        pr.mask[i] = 1;
        if (op.kind === -2) pr.cleared[i] = 1;
      }
    }
  }
  const data = (pr.data = applyEdits(pr));
  let occ = 0,
    free = 0,
    removed = 0,
    hidden = 0;
  pr.points = pointNumbers.slice();
  for (let i = 0; i < N; i++) {
    const cell = xyzIndex[i];
    if (isRemoved(pr, i)) {
      removed++;
      pr.points[cell]--;
    } else if (pr.mask[cell] || pr.pointHidden[i]) hidden++;
  }
  for (let i = 0; i < L; i++) {
    if (data[i] === 0) occ++;
    else if (data[i] === 254) free++;
  }
  pr.count = [occ, free, L - occ - free, removed + hidden];
  pr.outPoints = N - removed;
  pr.labels = null;
  pr.rev = (pr.rev || 0) + 1;
  renderCells(data, pr.surface);
}
