// Optional real-body test. Only use inside the disposable desktop test project.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const timeout = 60000;
const slab = '#dePartList input[data-part="slab"]';
const card = id => '.sb-model[data-model-id="' + id + '"] .mc-edit';

// Read state separately: Chromium can evict an HTTP response from its inspector
// cache when the next request fetches a sixty-megabyte model.
async function change(page, action, trigger) {
  const [response] = await Promise.all([
    page.waitForResponse(r => r.request().method() === 'POST' &&
      new URL(r.url()).pathname === '/api/models/' + action, {timeout}),
    trigger()
  ]);
  assert.ok(response.ok(), action + ' HTTP ' + response.status());
  if (action !== 'preview') {
    return page.evaluate(async () => (await (await fetch('/api/state')).json()).models.at(-1));
  }
}

async function ready(page) {
  await page.waitForFunction(() => document.querySelector('#designDialog[open] #deSave:enabled') &&
    document.querySelector('#deLoading').hidden && document.querySelector('#deView canvas')?.width > 1 &&
    document.querySelector('#deMeasure').textContent, null, {timeout});
}

async function pixels(page) {
  return page.locator('#deView canvas').evaluate(async canvas => {
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    const data = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data;
    let count = 0;
    for (let i = 3; i < data.length; i += 4) if (data[i]) count++;
    return count;
  });
}

// Intercept only the editor's export, avoiding the native Save dialog. Read the
// actual binary blob in the renderer, returning only a digest and a few values.
async function exportedSTL(page, bodyFaces) {
  await page.click('#deExport');
  await page.waitForSelector('#deSTL:enabled');
  return page.evaluate(async faces => {
    const original = HTMLAnchorElement.prototype.click;
    let response, name;
    try {
      HTMLAnchorElement.prototype.click = function () {
        name = this.download;
        response = fetch(this.href);
      };
      document.getElementById('deSTL').click();
    } finally {
      HTMLAnchorElement.prototype.click = original;
    }
    const bytes = await (await response).arrayBuffer();
    const data = new DataView(bytes);
    const hash = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
    return {name, size: bytes.byteLength, triangles: data.getUint32(80, true),
      bodyX: data.getFloat32(96, true), cassetteX: data.getFloat32(96 + 50 * faces, true),
      fileId: Array.from(hash, n => n.toString(16).padStart(2, '0')).join('')};
  }, bodyFaces);
}

async function exerciseAssembly(page, tmp, bodyPath) {
  if (!bodyPath) return;
  const header = Buffer.alloc(134);
  const fd = fs.openSync(bodyPath, 'r');
  try { assert.equal(fs.readSync(fd, header), header.length); }
  finally { fs.closeSync(fd); }
  const faces = header.readUInt32LE(80);
  assert.equal(fs.statSync(bodyPath).size, 84 + 50 * faces);

  const body = await change(page, 'upload', () =>
    page.setInputFiles('#uploadModelInput', path.resolve(bodyPath), {timeout}));
  assert.equal(body.name, path.basename(bodyPath));
  await page.click(card(body.id), {timeout});
  await ready(page);
  assert.equal(await page.inputValue('#deBody'), body.id);
  assert.equal(await page.locator('#dePartList input:checked').count(), 3);
  await page.fill('#deName', '幽灵展示架 · 装配核对');
  await page.mouse.move(5, 90);
  assert.ok(await pixels(page) > 1000);
  const measure = await page.innerText('#deMeasure');
  await page.screenshot({path: path.join(tmp, 'assembly.png'), scale: 'css'});

  await page.click('#deViews [data-angle="front"]');
  await page.locator('#deExplode').evaluate(input => {
    input.value = '135';
    input.dispatchEvent(new Event('input', {bubbles: true}));
  });
  await page.mouse.move(5, 90);
  assert.match(await page.innerText('#deSpread'), /135/);
  const all = await pixels(page);
  await page.screenshot({path: path.join(tmp, 'assembly-exploded.png'), scale: 'css'});
  await page.uncheck(slab);
  const withoutSlab = await pixels(page);
  assert.ok(withoutSlab > 0 && withoutSlab < all, 'Hiding the slab must remove its silhouette');
  assert.equal(await page.innerText('#deMeasure'), measure);
  await change(page, 'preview', () => page.fill('#de-body_x', '2.5'));
  await ready(page);
  assert.equal(await page.isChecked(slab), false);
  assert.equal(await page.inputValue('#deExplode'), '135');
  const exported = await exportedSTL(page, faces);
  assert.match(exported.name, /\.stl$/i);
  assert.equal(exported.size, 84 + 50 * exported.triangles);
  assert.ok(Math.abs(exported.bodyX - header.readFloatLE(96) - 2.5) < .001);
  assert.ok(Math.abs(exported.cassetteX) < 50, 'Exploded offsets leaked into STL export');

  const saved = await change(page, 'create', () => page.click('#deSave'));
  assert.equal(saved.design.kind, 'assembly');
  assert.equal(saved.design.bodyModelId, body.id);
  assert.equal(saved.design.params.body_x, 2.5);
  assert.deepEqual(saved.parts.map(p => p.id), ['body', 'cassette', 'slab']);
  assert.equal(saved.parts[0].count, faces);
  assert.equal(saved.parts.reduce((n, p) => n + p.count, 0), exported.triangles);
  assert.equal(saved.fileId, exported.fileId);
  await page.waitForSelector('#designDialog[open]', {state: 'hidden', timeout});
  await page.click(card(saved.id), {timeout});
  await ready(page);
  assert.equal(await page.inputValue('#deBody'), body.id);
  assert.equal(await page.inputValue('#de-body_x'), '2.5');
  assert.ok(await page.isEditable('#de-body_x'));
  assert.ok(await page.isChecked(slab));
  assert.equal(await page.inputValue('#deExplode'), '0');
  await page.click('#deClose');
  await page.waitForSelector('#designDialog[open]', {state: 'hidden'});
  console.log('Assembly passed', saved.parts, 'STL verified', exported.size, 'bytes');
  return saved;
}

module.exports = {exerciseAssembly};
