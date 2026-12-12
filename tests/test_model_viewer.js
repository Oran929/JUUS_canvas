const test = require("node:test");
const assert = require("node:assert/strict");

global.window = {};
require("../assets/model-viewer.js");
const {validate} = window.ModelViewer;
const text = value => new TextEncoder().encode(value).buffer;

test("STL detects a binary solid header, rejects truncation and nonfinite coordinates", () => {
  const bytes = new ArrayBuffer(134), data = new DataView(bytes);
  new Uint8Array(bytes).set(new TextEncoder().encode("solid"));
  data.setUint32(80, 1, true);
  data.setFloat32(108, 1, true);
  data.setFloat32(124, 1, true);
  validate(bytes, "stl");
  assert.throws(() => validate(bytes.slice(0, 133), "stl"));
  data.setFloat32(96, NaN, true);
  assert.throws(() => validate(bytes, "stl"));
  data.setUint32(80, 0xffffffff, true);
  assert.throws(() => validate(bytes, "stl"));
});

test("ASCII STL validates every facet of every solid", () => {
  const part = "solid a\nfacet normal 0 0 1 outer loop vertex 0 0 0 vertex 1e-2 0 0 vertex -.5 1 0 endloop endfacet\nendsolid a\n";
  validate(text("\ufeff" + part + part), "stl");
  for (const bad of ["solid a\nendsolid a", part.replace("-.5", "NaN"), part.replace("vertex 0 0 0", "")]) {
    assert.throws(() => validate(text(part + bad), "stl"));
  }
});

// Reuse one mesh across nodes to check the face limit with a small fixture.
function glb(edit = () => {}, copies = 1) {
  const payload = 36 * 1000;
  const doc = {
    asset: {version: "2.0"}, scenes: [{nodes: Array.from({length: copies}, (_, i) => i)}],
    nodes: Array.from({length: copies}, () => ({mesh: 0})),
    buffers: [{byteLength: payload}], bufferViews: [{buffer: 0, byteLength: payload}],
    meshes: [{primitives: [{attributes: {POSITION: 0}}]}],
    accessors: [{type: "VEC3", componentType: 5126, count: 3000, bufferView: 0}]
  };
  edit(doc);
  const json = JSON.stringify(doc), size = Math.ceil(json.length / 4) * 4;
  const bytes = new ArrayBuffer(28 + size + payload), view = new DataView(bytes);
  for (const [i, value] of [0x46546c67, 2, bytes.byteLength, size, 0x4e4f534a].entries()) view.setUint32(i * 4, value, true);
  new Uint8Array(bytes, 20, size).set(new TextEncoder().encode(json.padEnd(size)));
  view.setUint32(20 + size, payload, true);
  view.setUint32(24 + size, 0x004e4942, true);
  return bytes;
}

test("GLB rejects links, compression, cyclic nodes and unsafe accessors before loading Three.js", () => {
  validate(glb(), "glb");
  for (const change of [
    d => d.buffers[0].uri = "../mesh.bin", d => d.images = [{uri: "https://example.invalid/image.png"}],
    d => d.extras = {URL: "file:///private/image"}, d => d.extensionsUsed = ["KHR_draco_mesh_compression"],
    d => d.bufferViews[0].extensions = {EXT_meshopt_compression: {}},
    d => d.nodes.push({children: [1]}), d => d.nodes[0].children = [0],
    d => d.accessors[0].count = 2 ** 31, d => d.accessors[0].sparse = {}, d => d.bufferViews[0].byteOffset = 4
  ]) assert.throws(() => validate(glb(change), "glb"));
  const corrupt = glb();
  new DataView(corrupt).setFloat32(corrupt.byteLength - 4, Infinity, true);
  assert.throws(() => validate(corrupt, "glb"));
});

test("GLB permits 1.3 million rendered faces and accounts for repeated meshes", () => {
  validate(glb(undefined, 1300), "glb");
  assert.throws(() => validate(glb(undefined, 1301), "glb"), /130 万/);
});
