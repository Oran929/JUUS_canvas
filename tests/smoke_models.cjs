// Run from smoke_macos.cjs inside its disposable workspace, before and after relaunch.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const note = '核对上沿倒角和底座宽度，确认后再打样。';
const card = id => '.sb-model[data-model-id="' + id + '"]';
const link = id => '.sb-model-line[data-model-id="' + id + '"]';

function octahedron(x, y, z) {
  const ring = [[x, 0, 0], [0, 0, -z], [-x, 0, 0], [0, 0, z]];
  return ring.flatMap((a, i) => {
    const b = ring[(i + 1) % 4];
    return [[0, y, 0], a, b, [0, -y, 0], b, a];
  }).flat();
}

function stlBytes() {
  const sample = path.join(__dirname, '../dist/Mac/桌面卡座.stl');
  if (fs.existsSync(sample)) return fs.readFileSync(sample);
  // Same bounds in mm when a clean checkout has no demo files.
  const vertices = octahedron(48, 21, 9);
  const file = Buffer.alloc(84 + 8 * 50);
  file.writeUInt32LE(8, 80);
  vertices.forEach((v, i) => file.writeFloatLE(v, 96 + Math.floor(i / 9) * 50 + 4 * (i % 9)));
  return file;
}

function glbBytes() {
  const vertices = octahedron(.03, .04, .025);
  const positions = Buffer.from(new Float32Array(vertices).buffer);
  const uv = Buffer.alloc(vertices.length / 3 * 8);
  // A white 1x1 PNG exercises Electron's local blob handling for embedded textures.
  const texture = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC', 'base64');
  const bin = Buffer.concat([positions, uv, texture, Buffer.alloc((4 - texture.length % 4) % 4)]);
  const json = Buffer.from(JSON.stringify({
    asset: { version: '2.0' }, scene: 0, scenes: [{ nodes: [0] }], nodes: [{ mesh: 0 }],
    meshes: [{ primitives: [{ attributes: { POSITION: 0, TEXCOORD_0: 1 }, material: 0 }] }],
    images: [{ bufferView: 2, mimeType: 'image/png' }], textures: [{ source: 0 }],
    materials: [{ pbrMetallicRoughness: { baseColorTexture: { index: 0 }, baseColorFactor: [1, .32, .075, 1], metallicFactor: .15, roughnessFactor: .45 } }],
    buffers: [{ byteLength: bin.length }], bufferViews: [{ buffer: 0, byteLength: positions.length },
      { buffer: 0, byteOffset: positions.length, byteLength: uv.length },
      { buffer: 0, byteOffset: positions.length + uv.length, byteLength: texture.length }],
    accessors: [{ bufferView: 0, componentType: 5126, type: 'VEC3', count: vertices.length / 3,
      min: [-.03, -.04, -.025], max: [.03, .04, .025] },
      { bufferView: 1, componentType: 5126, type: 'VEC2', count: vertices.length / 3 }]
  }));
  const padded = Math.ceil(json.length / 4) * 4;
  const file = Buffer.alloc(28 + padded + bin.length, 32);
  file.write('glTF'); file.writeUInt32LE(2, 4); file.writeUInt32LE(file.length, 8);
  file.writeUInt32LE(padded, 12); file.write('JSON', 16); json.copy(file, 20);
  file.writeUInt32LE(bin.length, 20 + padded); file.write('BIN\0', 24 + padded); bin.copy(file, 28 + padded);
  return file;
}

async function mutation(page, endpoint, act) {
  const [response] = await Promise.all([
    page.waitForResponse(r => r.request().method() === 'POST' && new URL(r.url()).pathname === '/api/models/' + endpoint),
    act()
  ]);
  const record = await response.json();
  assert.ok(response.ok(), endpoint + ' failed: ' + JSON.stringify(record));
  return record;
}

// Read the displayed canvas, not just the loader status. A changed alpha
// silhouette confirms the gesture moved the model in the rendered frame.
async function frame(page, selector, previous = 0) {
  const handle = await page.waitForFunction(({ selector, previous }) => {
    const canvas = document.querySelector(selector);
    if (!canvas?.width || !canvas.height) return false;
    const pixels = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data;
    let hash = 0;
    for (let i = 3; i < pixels.length; i += 4 * 23) hash = (Math.imul(hash, 31) + pixels[i]) | 0;
    return hash && hash !== previous && hash;
  }, { selector, previous }, { timeout: 20000 });
  return handle.jsonValue();
}

async function drag(page, selector, dx, dy) {
  const rect = await page.locator(selector).boundingBox();
  const x = rect.x + rect.width * .4, y = rect.y + rect.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + dx, y + dy, { steps: 8 });
  await page.mouse.up();
}

async function dropGLB(page, menu, first) {
  // Make space to drop beside the STL even on a small display.
  let point;
  for (let i = 0; i < 10; i++) {
    point = await page.locator(first).evaluate(el => {
      const r = el.getBoundingClientRect();
      return { clientX: Math.round(r.right + r.width * .7), clientY: Math.round(r.y + r.height / 2) };
    });
    if (point.clientX < await page.evaluate(() => innerWidth - 30)) break;
    await menu('缩小');
  }
  const transfer = await page.evaluateHandle(bytes => {
    const data = new DataTransfer();
    data.items.add(new File([new Uint8Array(bytes)], '琥珀样件.glb', { type: 'model/gltf-binary' }));
    return data;
  }, [...glbBytes()]);
  try {
    const event = { ...point, dataTransfer: transfer };
    await page.dispatchEvent('#stage', 'dragover', event);
    return await mutation(page, 'upload', () => page.dispatchEvent('#stage', 'drop', event));
  } finally {
    await transfer.dispose();
  }
}

async function exerciseModels(page, menu, tmp) {
  const image = await page.getAttribute('.sb-node', 'data-node-id');
  const [chooser] = await Promise.all([page.waitForEvent('filechooser'), menu('导入 3D 模型…')]);
  assert.equal(await chooser.element().getAttribute('id'), 'uploadModelInput');
  const stl = await mutation(page, 'upload', () => chooser.setFiles({
    name: '桌面卡座.stl', mimeType: 'model/stl', buffer: stlBytes()
  }));
  assert.equal(stl.format, 'stl');
  const first = card(stl.id), preview = first + ' .mc-view canvas';
  const initial = await frame(page, preview);
  assert.match(await page.innerText(first + ' .mc-size'), /96.*42.*18/);
  await menu('适应画布');
  const board = () => page.locator('.sb-world').evaluate(el => el.style.transform);
  const original = await board();
  await drag(page, preview, 42, 12);
  const rotated = await frame(page, preview, initial);
  await page.mouse.wheel(0, -180);
  await frame(page, preview, rotated);
  assert.equal(await board(), original, 'Model gestures changed the board transform');
  const moved = await mutation(page, 'position', () => drag(page, first + ' .mc-head', 20, 34));
  assert.ok(moved.boardPosition);
  assert.notDeepEqual(moved.boardPosition, stl.boardPosition);
  await page.click(first + ' .mc-open');
  await page.waitForSelector('#modelDialog[open]');
  if (await page.inputValue('#modelSource') !== image) {
    await mutation(page, 'source', () => page.selectOption('#modelSource', image));
  }
  await page.waitForSelector('#modelImage');
  await page.locator('#modelImage').evaluate(img => img.decode());
  await page.click('#refLarger');
  assert.equal(await page.innerText('#refFit'), '150%');
  await page.click('#refFit');
  assert.equal(await page.innerText('#refFit'), '100%');
  await page.waitForSelector(link(stl.id), { state: 'attached' });
  await frame(page, '#modelView canvas');
  await page.click('#modelPick');
  await page.click('#modelView canvas');
  await page.fill('#modelNote', note);
  const pinned = await mutation(page, 'pin', () => page.click('#modelSave'));
  assert.equal(pinned.pins.length, 1);
  assert.equal(pinned.pins[0].text, note);
  assert.ok(Math.abs(Math.hypot(...Object.values(pinned.pins[0].direction)) - 1) < .001);
  await page.locator('.mc-note-item').filter({ hasText: note }).waitFor();
  await page.waitForSelector('#modelView .mv-pin');
  await page.mouse.move(3, 100);
  await page.screenshot({ path: path.join(tmp, 'model-review.png'), scale: 'css' });
  await page.click('#modelClose');
  await page.waitForSelector('#modelDialog[open]', { state: 'hidden' });
  await page.locator(first + ' .mc-count').filter({ hasText: '1' }).waitFor();
  if (await page.getAttribute('body', 'data-agent-open') === 'true') await menu('显示或收起 Agent');
  await menu('适应画布');
  const glb = await dropGLB(page, menu, first);
  assert.equal(glb.format, 'glb');
  assert.ok(glb.boardPosition);
  await frame(page, card(glb.id) + ' .mc-view canvas');
  assert.match(await page.innerText(card(glb.id) + ' .mc-size'), /60.*50.*80/);
  await menu('适应画布');
  await page.waitForFunction(() => getComputedStyle(document.getElementById('notice')).opacity === '0');
  await page.screenshot({ path: path.join(tmp, 'model-board.png'), scale: 'css' });
  await menu('显示或收起 Agent');
  console.log('STL import, rotation, zoom, movement, image comparison, 3D annotation and GLB drop passed');
  return { stl: pinned, glb, image };
}

async function confirmDelete(page, endpoint, selector) {
  await page.evaluate(() => {
    const original = window.confirm;
    window.confirmedDeletion = false;
    window.confirm = message => {
      window.confirm = original;
      window.confirmedDeletion = Boolean(message);
      return true;
    };
  });
  await mutation(page, endpoint, () => page.click(selector));
  assert.ok(await page.evaluate(() => window.confirmedDeletion), 'Deletion skipped its confirmation');
}

async function verifyModels(page, { stl, glb, image }) {
  const state = await page.evaluate(async () => (await fetch('/api/state')).json());
  assert.deepEqual(state.models.find(m => m.id === stl.id), stl);
  assert.deepEqual(state.models.find(m => m.id === glb.id), glb);
  const first = card(stl.id);
  await frame(page, first + ' .mc-view canvas');
  await frame(page, card(glb.id) + ' .mc-view canvas');
  await page.waitForSelector(link(stl.id), { state: 'attached' });
  assert.deepEqual(await page.locator(first).evaluate(el => ({
    x: parseFloat(el.style.left), y: parseFloat(el.style.top)
  })), stl.boardPosition);
  await page.click(first + ' .mc-open');
  await page.locator('.mc-note-item').filter({ hasText: note }).waitFor();
  await page.waitForSelector('#modelView .mv-pin');
  assert.equal(await page.inputValue('#modelSource'), image);
  await page.click('#modelDialog [data-view="top"]');
  await page.click('.mc-note-focus');
  await page.waitForSelector('.mc-note-item.mc-selected');
  await mutation(page, 'source', () => page.selectOption('#modelSource', ''));
  await page.waitForSelector(link(stl.id), { state: 'detached' });
  await confirmDelete(page, 'pin', '.mc-note-delete');
  await page.waitForSelector('.mc-note-item', { state: 'detached' });
  await page.waitForSelector('#modelView .mv-pin', { state: 'detached' });
  await confirmDelete(page, 'delete', '#modelDelete');
  await page.waitForSelector(first, { state: 'detached' });
  await page.click(card(glb.id) + ' .mc-open');
  await confirmDelete(page, 'delete', '#modelDelete');
  await page.waitForSelector('.sb-model', { state: 'detached' });
  assert.equal(await page.locator('.sb-node').count(), 1);
  assert.equal(await page.getAttribute('.sb-node', 'data-node-id'), image);
  console.log('Restored both models, position and pin, then unlinked and removed models without touching the image');
}

module.exports = { exerciseModels, verifyModels };
