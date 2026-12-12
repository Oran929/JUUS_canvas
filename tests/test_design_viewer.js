const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

// Use the bundled STL parser, meshes, scene graph and camera. Only the DOM,
// WebGL driver and orbit input require stand-ins in a headless Node test.
function viewer(source, fetch) {
  const frames = [], info = [], errors = [];
  const element = () => ({
    clientWidth: 480, clientHeight: 320, style: {}, classList: {toggle() {}},
    getContext: () => ({clearRect() {}, drawImage() {}}), append() {}, remove() {},
    setAttribute() {}, addEventListener() {}
  });
  let draw;
  const env = vm.createContext({
    window: {}, document: {createElement: element}, console, ArrayBuffer, DataView, Uint8Array,
    URL, TextDecoder, AbortController, fetch, location: new URL("http://127.0.0.1/"),
    requestAnimationFrame(fn) { draw = fn; return 1; }, cancelAnimationFrame() { draw = null; },
    ResizeObserver: class { observe() {} disconnect() {} }
  });
  for (const file of ["three-canvas.min.js", "model-viewer.js"]) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, "../assets", file), "utf8"), env);
  }
  const T = env.JuuThree;
  env.window.JuuThree = {...T,
    OrbitControls: class {
      target = new T.Vector3();
      addEventListener() {} update() {} dispose() {}
    },
    WebGLRenderer: class {
      domElement = element();
      renderLists = {dispose() {}};
      setSize() {} dispose() {} forceContextLoss() {}
      render(scene, camera) {
        const meshes = [];
        scene.traverse(obj => { if (obj.isMesh) meshes.push(obj); });
        frames.push({meshes, camera});
      }
    }
  };
  const ctrl = env.window.ModelViewer.create(element(), source, {
    onInfo: value => info.push(value), onError: err => errors.push(err)
  });
  return {ctrl, info, errors, frame() { draw(); return frames.at(-1); }};
}

function triangleStrip(count) {
  const data = new ArrayBuffer(84 + 50 * count), view = new DataView(data);
  view.setUint32(80, count, true);
  for (let i = 0; i < count; ++i) {
    const x = i * 10;
    [x, 0, 0, x + 8, 0, 0, x, 4, 5].forEach((v, j) => view.setFloat32(96 + i * 50 + j * 4, v, true));
  }
  return data;
}

const parts = ["body", "cassette", "slab"].map(id => ({id, count: 1}));
const flush = () => new Promise(resolve => setImmediate(resolve));

test("assembly splits by face ranges, preserves part settings, measures assembled size", async () => {
  const {ctrl, frame, info, errors} = viewer({bytes: triangleStrip(3), parts});
  ctrl.setExplode(125);
  ctrl.setPartVisible("slab", false);
  await flush();
  assert.deepEqual(errors, []);
  assert.deepEqual([...info[0].dimensions].map(Math.round), [28, 4, 5]);
  const {meshes} = frame();
  assert.deepEqual(meshes.map(m => m.geometry.attributes.position.getX(0)), [0, 10, 20]);
  assert.deepEqual(meshes.map(m => m.position.x), [0, 125, -125]);
  assert.deepEqual(meshes.map(m => m.visible), [true, true, false]);
  assert.deepEqual(meshes.map(m => m.material.color.getHex()), [0xb7a4eb, 0x66d9e8, 0xf7bd69]);
  let disposed = 0;
  for (const mesh of meshes) mesh.geometry.addEventListener("dispose", () => ++disposed);
  await ctrl.replaceSTL(triangleStrip(4), [{id: "body", count: 2}, ...parts.slice(1)]);
  assert.equal(disposed, 3);
  const next = frame();
  assert.equal(next.meshes[2].visible, false);
  assert.equal(next.meshes[1].position.x, 125);
  assert.equal(info[1].triangles, 4);
  ctrl.setExplode(-10);
  ctrl.setPartVisible("slab", true);
  assert.ok(frame().meshes.every(m => !m.position.x && m.visible));
  ctrl.dispose();
});

test("live edit wins pending fetch, retains camera, rejects broken replacements and cancels on dispose", async () => {
  let finish;
  const fetch = () => new Promise(resolve => { finish = resolve; });
  const {ctrl, frame, info, errors} = viewer({url: "/first.stl", format: "stl"}, fetch);
  const old = ctrl.replaceSTL(triangleStrip(1));
  assert.equal(await ctrl.replaceSTL(triangleStrip(2)), true);
  assert.equal(await old, false);
  finish({ok: true, headers: {get: () => "134"}, arrayBuffer: () => triangleStrip(1)});
  await flush();
  const {camera} = frame();
  camera.zoom = 2.34;
  camera.position.set(3, 4, 5);
  const direction = camera.position.clone().normalize();
  for (const bad of [parts.slice(1), [...parts.slice(0, 2), parts[0]], [{id: "unknown", count: 3}]]) {
    await assert.rejects(ctrl.replaceSTL(triangleStrip(3), bad), /三角面不匹配/);
  }
  await ctrl.replaceSTL(triangleStrip(4));
  assert.equal(frame().camera, camera);
  assert.equal(camera.zoom, 2.34);
  assert.ok(camera.position.clone().normalize().distanceTo(direction) < 1e-8);
  const pending = ctrl.replaceSTL(triangleStrip(5));
  ctrl.dispose();
  assert.equal(await pending, false);
  assert.deepEqual(info.map(i => i.triangles), [2, 4]);
  assert.deepEqual(errors, []);
});
