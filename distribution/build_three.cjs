// Offline browser bundle for the 3D preview. Regenerate with Node and the
// following exact dependencies, which need not be installed on end-user Macs.
//   npm install --prefix /tmp/juu-three --no-save --ignore-scripts three@0.170.0 esbuild@0.28.2
//   NODE_PATH=/tmp/juu-three/node_modules node distribution/build_three.cjs
const fs = require("node:fs");
const path = require("node:path");
const esbuild = require("esbuild");
const three = path.resolve(path.dirname(require.resolve("three")), "..");
const version = JSON.parse(fs.readFileSync(path.join(three, "package.json"), "utf8")).version;
if (version !== "0.170.0" || esbuild.version !== "0.28.2") throw Error("Unexpected build dependencies");
const license = fs.readFileSync(path.join(three, "LICENSE"), "utf8");
const exportsFromThree = [
  "WebGLRenderer", "OrthographicCamera", "Mesh", "MeshStandardMaterial", "DoubleSide",
  "LoadingManager", "Scene", "Box3", "Vector3", "Raycaster", "Group", "HemisphereLight",
  "DirectionalLight", "BufferGeometry", "BufferAttribute", "PMREMGenerator",
];
esbuild.buildSync({
  stdin: {
    contents: `export { ${exportsFromThree.join(", ")} } from 'three';
      export { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
      export { STLLoader } from 'three/addons/loaders/STLLoader.js';
      export { OrbitControls } from 'three/addons/controls/OrbitControls.js';
      export { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';`,
    resolveDir: __dirname,
  },
  nodePaths: [path.dirname(three)],
  outfile: path.join(__dirname, "../assets/three-canvas.min.js"),
  banner: {js: `/*! Three.js r170 | Built by distribution/build_three.cjs\n${license}*/`},
  bundle: true, minify: true, format: "iife", globalName: "JuuThree", target: "es2020",
  legalComments: "none",
});
