// Run with Node and Playwright Chromium. PYTHON and CHROME_PATH override the executables.
// node desktop/tests/workbench.cjs [scan.zip]
'use strict';
const assert = require('node:assert/strict');
const { spawn, execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { createInterface } = require('node:readline');
const { chromium } = require('playwright');

const root = path.resolve(__dirname, '../..');
const python = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3');

// The foreground and ground have exactly overlapping XY returns. The top
// view must keep every floor return, including those seen through the gaps.
function fixture(filename) {
  const script = String.raw`
from pathlib import Path
import sys, zipfile
import numpy as np
from pi.bag_to_pcd import write_pcd
out = Path(sys.argv[1])
points = [(x*.05+.025, y*.05+.025, z, 1., 0.)
          for size, z in [(32, 0.), (4, .18)]
          for x in range(-size, size+1) for y in range(-size, size+1)]
pcd = out.with_suffix('.pcd')
write_pcd(pcd, np.array(points), 0., {'quaternion_xyzw': [0., 0., 0., 1.]})
with zipfile.ZipFile(out, 'w') as archive:
    archive.write(pcd, 'map.pcd')
`;
  execFileSync(python, ['-c', script, filename], { cwd: root });
}

async function serverUrl(server) {
  const lines = createInterface({ input: server.stdout });
  for await (const line of lines) {
    if (/^T100 http:\/\/127\.0\.0\.1:\d+\/$/.test(line)) return line.slice(5);
  }
  throw Error('Workbench exited before opening its local HTTP port');
}

// Use the actual pointer handlers, including pointer capture and freehand closure.
async function lasso(page, canvas, radius, center) {
  const r = await page.locator(canvas).boundingBox();
  const [cx, cy] = center || [r.width / 2, r.height / 2];
  const size = Math.min(r.width, r.height) * radius;
  for (let i = 0; i < 26; i++) {
    const angle = (i * Math.PI) / 13;
    const x = cx + size * (1.15 + 0.1 * Math.sin(3 * angle)) * Math.cos(angle);
    const y = cy + size * Math.sin(angle);
    await page.mouse.move(r.x + x, r.y + y);
    if (i === 0) await page.mouse.down();
  }
  await page.mouse.up();
}

// Read the displayed records, in source order, for exact before/after checks.
async function snapshot(page) {
  return page.evaluate(async () => {
    const pr = getProject();
    const cloud = new Float32Array(pr.outPoints * 5);
    let pos = 0;
    for (let i = 0; i < N; i++) {
      if (isRemoved(pr, i)) continue;
      for (let j = 0; j < 5; j++) cloud[pos++] = pts[i * 5 + j] / (j < 3 ? 200 : 1);
    }
    const hash = async (data) =>
      Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', data)));
    const { gridTransform, floor, leveled, alignment, t0, id } = survey.source;
    return {
      id,
      W,
      H,
      gridTransform,
      floor,
      leveled,
      alignment,
      t0,
      band: [pr.lo, pr.hi],
      points: pos / 5,
      cloud: await hash(cloud),
      grid: await hash(pr.data),
      path: await hash(new TextEncoder().encode(JSON.stringify(track))),
    };
  });
}

async function verify(page, url, input, output, synthetic) {
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('dialog', async (dialog) => {
    errors.push(dialog.message());
    await dialog.dismiss();
  });
  page.setDefaultTimeout(15000);
  const click = (id) => page.locator('#' + id).click();
  const ready = async () => {
    await page.locator('#loading').waitFor({ state: 'hidden', timeout: 240000 });
    assert.deepEqual(errors, []);
  };
  const load = async (file) => {
    await page.setInputFiles('#chooseFile', file);
    await ready();
    assert.equal(await page.locator('#name').textContent(), path.basename(file));
  };
  await page.goto(url);
  await load(input);
  for (const button of ['map5', 'plan']) {
    await click(button);
    await click('dismiss');
  }
  const original = await snapshot(page);
  if (await page.evaluate(() => survey.source.can_rebuild)) {
    const low = original.band[0] === 8 ? 6 : 8;
    await page.fill('#low', String(low));
    await page.fill('#high', '80');
    assert(await page.isDisabled('#exportMap'));
    await click('apply');
    await ready();
    assert.deepEqual((await snapshot(page)).band, [low, 80]);
    await click('resetConfig');
    await click('apply');
    await ready();
    assert.deepEqual(await snapshot(page), original);
  }
  await click('checkMap');
  if (synthetic) await click('top');
  assert.equal(await page.getAttribute('#lasso', 'aria-pressed'), 'true');
  assert.equal(await page.getAttribute('#objectMode', 'aria-pressed'), 'true');
  await lasso(page, '#ept', 0.19);
  if (synthetic) {
    assert.equal(await page.evaluate(() => editor.count), 81, 'Expected a single automatic selection');
  }
  if (await page.evaluate(() => editor.layers?.pick === 'wait')) {
    assert(await page.isDisabled('#both'));
    await click('next7');
    if (await page.evaluate(() => editor.count > N / 4 && editor.layers.groups.length > 1)) {
      await click('next7');
    }
  }
  if (await page.evaluate(() => !editor.count || editor.count === N)) {
    // Sparse or background-only maps may have no object at the screen centre.
    await click('allZ');
    const center = await page.evaluate(() => {
      const r = document.querySelector('#ept').getBoundingClientRect();
      for (let i = 0; i < N; i++) {
        const [x, y] = editor.orbit.project(...pts.slice(5 * i, 5 * i + 3).map((v) => v / 200));
        if (x > 5 && y > 5 && x < r.width - 5 && y < r.height - 5) return [x, y];
      }
    });
    assert(center, 'No point visible in the 3D pane');
    await lasso(page, '#ept', 0.045, center);
  }
  const picked = await page.evaluate(() => ({
    count: editor.count,
    changes: editor.changed,
    groups: editor.layers?.groups.length,
    selected: editor.selected?.reduce((total, value) => total + value, 0),
  }));
  assert(
    picked.groups > 0 && picked.count > 0 && picked.count < original.points,
    JSON.stringify(picked),
  );
  assert.equal(picked.count, picked.selected);
  if (synthetic) {
    assert.equal(picked.count, 9 * 9);
    assert.equal(
      await page.evaluate(() => editor.selected.some((on, i) => on && pts[5 * i + 2] === 0)),
      false,
    );
    assert.equal(picked.changes, 9 * 9);
  }
  assert(await page.isDisabled('#setFree'));
  await click('both');
  const deleted = await snapshot(page);
  assert.equal(deleted.points, original.points - picked.count);
  if (synthetic) {
    assert.equal(await page.evaluate(() => getProject().data.filter((v) => v === 0).length), 0);
  }
  assert.equal(
    await page.evaluate(() => {
      const pr = getProject();
      return pr.data.reduce((n, value, i) => n + (value !== pr.base[i]), 0);
    }),
    picked.changes,
  );
  await click('undo');
  assert.deepEqual(await snapshot(page), original);
  await click('redo');
  assert.deepEqual(await snapshot(page), deleted);
  await click('compare');
  assert(await page.isDisabled('#undo'));
  assert(await page.isDisabled('#both'));
  await click('compare');

  await lasso(page, '#egm', 0.085);
  const cells = await page.evaluate(() => editor.ids);
  assert(cells.length, 'The 2D stroke did not select any cells');
  const occupied = await page.evaluate(() => getProject().data[editor.ids[0]] === 0);
  await click(occupied ? 'setFree' : 'setOcc');
  assert(
    await page.evaluate(
      ([ids, value]) => ids.every((i) => getProject().data[i] === value),
      [cells, occupied ? 254 : 0],
    ),
  );
  const marked = await snapshot(page);
  assert.notDeepEqual(marked.grid, deleted.grid);
  assert.deepEqual({ ...marked, grid: deleted.grid }, deleted);
  await click('undo');
  assert.deepEqual(await snapshot(page), deleted);
  await click('redo');
  assert.deepEqual(await snapshot(page), marked);
  await click('closeEdit');
  const download = page.waitForEvent('download', { timeout: 60000 });
  await click('exportMap');
  await (await download).saveAs(output);
  await ready();
  await load(output);
  assert.deepEqual(await snapshot(page), marked);
  assert.equal(await page.evaluate(() => historyLog.length), 0);
  assert.deepEqual(errors, []);
  console.log(
    'PASS',
    original.points,
    'points,',
    picked.count,
    'removed,',
    cells.length,
    'cells marked',
  );
}

async function main() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 't100-ui-'));
  let server, browser;
  try {
    const input = process.argv[2] ? path.resolve(process.argv[2]) : path.join(tmp, 'sample.zip');
    if (!process.argv[2]) fixture(input);
    server = spawn(python, ['-m', 'desktop.server', '--no-browser'], {
      cwd: root,
      stdio: ['ignore', 'pipe', 'inherit'],
      env: { ...process.env, PYTHONUTF8: '1', TMP: tmp, TEMP: tmp, TMPDIR: tmp },
    });
    const url = await serverUrl(server);
    browser = await chromium.launch({ executablePath: process.env.CHROME_PATH, headless: true });
    const page = await browser.newPage({ viewport: { width: 1360, height: 800 } });
    await verify(page, url, input, path.join(tmp, 'edited.zip'), !process.argv[2]);
  } finally {
    if (browser) await browser.close();
    if (server && server.exitCode == null) {
      const stopped = new Promise((resolve) => server.once('exit', resolve));
      server.kill('SIGINT');
      await stopped;
    }
    fs.rmSync(tmp, { recursive: true, force: true });
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
