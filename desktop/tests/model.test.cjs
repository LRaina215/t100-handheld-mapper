// Run with node --test desktop/tests/model.test.cjs; no browser or test dependencies.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const code = ['segment', 'projection', 'model']
  .map((name) => fs.readFileSync(path.join(__dirname, '../web', name + '.js'), 'utf8'))
  .join('\n');
function createModel() {
  // Evaluate the same classic scripts in one isolated scope per test.
  return Function(`
  let N,W,H,L,pts,track,survey,state;
  const document={createElement(){return {}}};
  const renderCells=(data,canvas)=>canvas.pixels=data;
  ${code}
  return {
    load(points,poses,frame,floor,w,h,base,ground_model) {
      pts=points;track=poses;N=points.length/5;W=w;H=h;L=W*H;
      survey={source:{floor,res:frame[2],gridTransform:frame,ground_model}};
      state={gridAlgo:0,lo:4,cm:25};
      resetModel(base);
      return getProject();
    },
    configure(gridAlgo,lo,cm){Object.assign(state,{gridAlgo,lo,cm})},
    details(){return {xyzIndex,pointHeight,extra,reviewData,tags}},
    putGrid,hasGrid,getProject,analyze,record,travel,isRemoved,applyEdits,
    segmentMap,extendIslands,operatorCandidates
  };
  `)();
}

function loadSmall(m) {
  const frame = [4, -9, 0.1],
    floor = 3.8;
  const points = [
    [0, 0, 0],
    [0, 0, 4],
    [0, 0, 24],
    [0, 0, 160],
    [1, 0, 25],
    [2, 0, 0],
    [3, 1, 18],
    [-3, 0, 0],
    [-3, 0, 20],
    [5, 1, 30],
  ];
  const cloud = Float64Array.from(
    points.flatMap(([x, y, h]) => [
      (frame[0] + frame[2] * (x + 0.5)) * 200,
      (frame[1] + frame[2] * (y + 0.5)) * 200,
      (floor + h / 100) * 200,
      12,
      0,
    ]),
  );
  const grid = Uint8Array.from([205, 205, 205, 0, 0, 205, 254, 205]);
  return m.load(cloud, [], frame, floor, 4, 2, grid);
}

test('nonzero map origin, inverted Y, outside columns and [lo, hi) projection', () => {
  const m = createModel();
  loadSmall(m);
  assert.deepEqual([...m.details().xyzIndex], [4, 4, 4, 4, 5, 6, 3, 8, 8, 9]);
  assert.deepEqual(m.details().extra, [
    [-3, 1],
    [5, 0],
  ]);
  m.configure(2, 4, 25);
  assert.deepEqual([...m.getProject().data], [205, 205, 205, 0, 0, 205, 254, 205]);
  m.configure(2, 25, 50);
  assert.deepEqual([...m.getProject().data], [205, 205, 205, 205, 254, 0, 254, 205]);
});

test('preview equals commit; deleting one level does not remove other occupied levels', () => {
  const m = createModel(),
    pr = loadSmall(m);
  const base = pr.data.slice();
  m.record(pr, { kind: -3, indices: [3] });
  assert.deepEqual(pr.data, base);
  m.record(pr, { kind: -3, indices: [1] });
  assert.deepEqual(pr.data, base);
  const op = { kind: -3, indices: [2] };
  const preview = {
    ...pr,
    undo: [...pr.undo, op],
    deleted: pr.deleted.slice(),
    cutTotal: pr.cutTotal + 1,
  };
  preview.deleted[2] = 1;
  const proposed = m.applyEdits(preview, pr.flags);
  m.record(pr, op);
  assert.deepEqual(proposed, pr.data);
  assert.equal(pr.data[4], 254); // floor still present
  m.record(pr, { kind: -3, indices: [0, 6] });
  assert.equal(pr.data[3], 205);
  assert.equal(pr.data[4], 205);
  assert.deepEqual(pr.base, base);
  m.travel(pr, true);
  assert.deepEqual(proposed, pr.data);
  m.travel(pr, false);
  assert.equal(pr.outPoints, 5);
  assert.deepEqual(pr.surface.pixels, pr.data);
});

test('point edits cross projections, grid annotations and temporary hiding stay local', () => {
  const m = createModel(),
    pr = loadSmall(m);
  m.record(pr, { kind: 0, ids: [4] });
  m.record(pr, { kind: -4, indices: [2, 7] });
  assert.equal(pr.outPoints, 10);
  assert.equal(pr.count[3], 2);
  assert.equal(m.isRemoved(pr, 7), false);
  m.record(pr, { kind: -3, indices: [1, 2] });
  assert.equal(pr.data[4], 0);
  assert.equal(pr.outPoints, 8);
  assert.equal(pr.count[3], 3);
  m.configure(1, 4, 25);
  assert.ok(!m.hasGrid());
  assert.throws(() => m.getProject(), /尚未生成/);
  m.putGrid(pr.base);
  const ray = m.getProject();
  assert.equal(ray.data[4], 254);
  assert.equal(ray.outPoints, 8);
  assert.equal(ray.count[3], 2);
  m.travel(ray, true);
  assert.equal(ray.outPoints, 10);
  m.configure(0, 4, 25);
  const orig = m.getProject();
  assert.equal(orig.outPoints, 10);
  assert.equal(orig.count[3], 2);
  m.travel(orig, false);
  assert.equal(orig.outPoints, 8);
  m.record(orig, { kind: -2, ids: [4, 8] });
  m.record(orig, { kind: -5 });
  assert.equal(orig.data[4], 0);
  assert.equal(orig.outPoints, 4);
  assert.equal(orig.count[3], 6);
  assert.equal(m.isRemoved(orig, 7), true);
  assert.equal(m.isRemoved(orig, 8), true);
  assert.equal(m.isRemoved(orig, 9), false);
  m.configure(2, 4, 25);
  assert.equal(m.getProject().data[4], 205);
  assert.equal(m.getProject().outPoints, 4);
  const newMap = loadSmall(m);
  assert.equal(newMap.outPoints, 10);
  assert.equal(newMap.undo.length, 0);
  m.configure(1, 4, 25);
  assert.ok(!m.hasGrid());
});

test('island candidates include out-of-bounds points but exclude sampled rooms', () => {
  const m = createModel(),
    w = 200,
    h = 100,
    n = w * h,
    frame = [-8, 8, 0.05];
  const a = 10 * w + 15,
    b = 10 * w + 145,
    c = 80 * w + 146,
    grid = new Uint8Array(n).fill(205);
  grid[a] = 254;
  grid[a + 1] = 0;
  grid[b] = 0;
  grid[c] = 254;
  const track = [a, c].map((i) => [
    0,
    frame[0] + ((i % w) + 0.5) * 0.05,
    frame[1] + (h - ((i / w) | 0) - 0.5) * 0.05,
  ]);
  const labels = m.segmentMap(grid, w, h, track, frame);
  assert.equal(labels[a], 1);
  assert.equal(labels[c], 1);
  assert.equal(labels[b], 2);
  const counts = new Uint32Array(n + 1);
  counts[a] = 10;
  counts[b] = 2;
  counts[c] = 5;
  counts[n] = 1;
  const all = m.extendIslands(
    labels,
    counts,
    new Uint8Array(n + 1),
    w,
    h,
    track,
    [[w + 80, h + 80]],
    frame,
  );
  assert.deepEqual(new Set(all), new Set([b, n]));
  const fallback = m.segmentMap(grid, w, h, [], frame);
  assert.equal(fallback[a], 1);
  assert.equal(fallback[b], 2);
});

test('a moving operator needs spatial and temporal evidence; static apparatus is not flagged', () => {
  const m = createModel();
  const poses = [],
    observations = [],
    fixed = [];
  for (let k = 0; k < 18; k++) {
    poses.push([k * 0.1, k, 0, 1, 0, 0, 0, 1]);
    observations.push((k - 0.38) * 200, 0.04 * 200, 200, 0, k * 0.1); // rear of instrument
    observations.push((k + 0.38) * 200, 0.04 * 200, 200, 0, k * 0.1); // front
    fixed.push(-0.38 * 200, 0.04 * 200, 200, 0, k * 0.1);
  }
  const indices = m.operatorCandidates(observations, poses, 0);
  assert.deepEqual(
    indices,
    Array.from({ length: 18 }, (_, i) => 2 * i),
  );
  assert.deepEqual(m.operatorCandidates(fixed, poses, 0), []);
  assert.deepEqual(
    m.operatorCandidates(
      observations,
      poses.map((row) => row.slice(0, 4)),
      0,
    ),
    [],
  );
  const repeated = observations.concat([
    -0.38 * 200,
    0.04 * 200,
    200,
    0,
    0.2,
    -0.38 * 200,
    0.04 * 200,
    200,
    0,
    0.3,
  ]);
  assert.ok(!m.operatorCandidates(repeated, poses, 0).includes(0));
});

test('sloped ground, negative XY tiles and step protection survive crop and explicit grid edits', () => {
  const m = createModel(), frame = [-.25, -.25, .05];
  const model = {plane: [.08, 0, -.76], cell_m: .25, tiles: [[-1, -1, 140]]};
  const points = [[0, 0], [2, 0], [2, 5], [4, 0], [4, 6], [5, 0], [7, 25]];
  const cloud = Float64Array.from(points.flatMap(([col, cm]) => {
    const x = frame[0] + (col + .5) * frame[2];
    const z = .08 * x - .76 + (x < 0 ? .14 : 0) + cm / 100;
    return [x * 200, -.225 * 200, z * 200, 0, 0];
  }));
  m.load(cloud, [], frame, -.76, 8, 1, new Uint8Array(8), model);
  assert.deepEqual([...m.details().pointHeight], [0, 0, 50, 0, 60, 0, 250]);
  m.configure(2, 4, 25);
  const grid = m.getProject();
  assert.deepEqual([...grid.data], [254, 205, 0, 205, 0, 254, 205, 205]);
  m.record(grid, {kind: -3, indices: [2, 4]});
  assert.equal(grid.data[2], 254);
  assert.equal(grid.data[4], 0);
  m.record(grid, {kind: 254, ids: [4]});
  assert.equal(grid.data[4], 254);
  m.travel(grid, true);
  assert.equal(grid.data[4], 0);
});

test('without reliable ground, projection cannot turn the display origin into a floor', () => {
  const m = createModel();
  m.load([5,5,0,0,0, 15,5,25,0,0], [], [0,0,.05], null, 2, 1, Uint8Array.of(254,0));
  m.configure(2, 4, 25);
  assert.deepEqual([...m.getProject().data], [205,205]);
});
