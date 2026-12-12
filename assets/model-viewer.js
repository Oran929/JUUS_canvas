(() => {
  "use strict";

  const MiB = 1024 ** 2;
  const MAX_BYTES = 64 * MiB, MAX_FACES = 1_300_000;
  const BAD_GLB = "GLB 结构或数据范围有误，请重新导出单文件 GLB。";
  const BAD_STL = "STL 数据不完整，请重新导出二进制或 ASCII STL。";
  const TOO_LARGE = "模型超过预览限制，请精简到 64 MiB、130 万个三角面以内。";
  const NO_GL = "无法启用 WebGL 2。请打开硬件加速后重试，或下载模型在本机查看。";
  const views = {iso: [1, 0.76, 1.35], front: [0, 0, 1], back: [0, 0, -1],
    side: [1, 0, 0], left: [-1, 0, 0], top: [0, 1, 0]};
  const partColors = {body: 0xb7a4eb, cassette: 0x66d9e8, slab: 0xf7bd69, stand: 0x9bd8ec,
    lower: 0xb7a4eb, upper: 0xffb175};
  const valid = (ok, message = BAD_GLB) => { if (!ok) throw Error(message); };
  const natural = n => Number.isSafeInteger(n) && n >= 0;
  const at = (arr, i) => { valid(natural(i) && i < arr.length); return arr[i]; };

  // Do not send arbitrary bytes directly to STLLoader. A bogus header can
  // otherwise cause a huge allocation, including in an invalid text file.
  function readSTL(data) {
    const reader = new DataView(data);
    const count = data.byteLength >= 84 ? reader.getUint32(80, true) : 0;
    if (count && data.byteLength === 84 + count * 50) {
      valid(count <= MAX_FACES, TOO_LARGE);
      for (let i = 84; i < data.byteLength; i += 50) {
        for (let j = i; j < i + 48; j += 4) valid(Math.abs(reader.getFloat32(j, true)) <= 1e9, BAD_STL);
      }
      return null;
    }

    // Strict linear scan. Text STL need not have one vertex per line.
    const text = new TextDecoder().decode(data);
    valid(/^\s*solid\b/.test(text) && !text.includes("\0"), BAD_STL);
    const vertex = /vertex\s+(\S+)\s+(\S+)\s+(\S+)/y;
    const number = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/;
    const positions = new Float32Array(Math.min(Math.floor(data.byteLength / 60), MAX_FACES) * 9);
    let pos = 0, n = 0;
    function take(token) {
      token.lastIndex = pos;
      const result = token.exec(text);
      valid(result && result[0].length < 4096, BAD_STL);
      pos = token.lastIndex;
      return result;
    }
    take(/\s*/y);
    while (pos < text.length) {
      take(/solid\b[^\r\n]*[\r\n]+\s*/y);
      const before = n;
      while (text.startsWith("facet", pos)) {
        const normal = take(/facet\s+normal\s+(\S+)\s+(\S+)\s+(\S+)\s+outer\s+loop\s+/y);
        valid(normal.slice(1).every(v => number.test(v) && Math.abs(+v) <= 1e9), BAD_STL);
        valid(n < MAX_FACES * 9, TOO_LARGE);
        valid(n + 9 <= positions.length, BAD_STL);
        for (let j = 0; j < 3; j++) {
          const point = take(vertex);
          for (const value of point.slice(1)) {
            valid(number.test(value) && Math.abs(+value) <= 1e9, BAD_STL);
            positions[n++] = +value;
          }
          take(/\s+/y);
        }
        take(/endloop\s+endfacet\s+/y);
      }
      valid(n > before, BAD_STL);
      take(/endsolid\b[^\r\n]*\s*/y);
    }
    valid(n > 0, BAD_STL);
    return positions.subarray(0, n);
  }

  function imagePixels(view, mime) {
    const fail = "请在 GLB 内嵌入有效的 PNG 或 JPEG 贴图。";
    let width, height;
    if (mime === "image/png") {
      valid(view.byteLength >= 24 && view.getUint32(0) === 0x89504e47 &&
        view.getUint32(4) === 0x0d0a1a0a && view.getUint32(12) === 0x49484452, fail);
      width = view.getUint32(16); height = view.getUint32(20);
    } else {
      valid(mime === "image/jpeg" && view.byteLength >= 12 && view.getUint16(0) === 0xffd8, fail);
      let i = 2;
      while (i + 9 <= view.byteLength) {
        valid(view.getUint8(i++) === 0xff, fail);
        const marker = view.getUint8(i++);
        if (marker === 0xff) { i--; continue; }
        const length = view.getUint16(i);
        valid(length >= 2 && i + length <= view.byteLength, fail);
        if ([0xc0, 0xc1, 0xc2].includes(marker)) {
          height = view.getUint16(i + 3); width = view.getUint16(i + 5);
          break;
        }
        i += length;
      }
    }
    valid(width && height, fail);
    valid(width <= 8192 && height <= 8192, "单张贴图最长边不能超过 8192 像素。");
    return width * height;
  }

  function checkKeys(value, depth = 0) {
    if (typeof value === "number") valid(Number.isFinite(value));
    if (!value || typeof value !== "object") return;
    valid(depth <= 64);
    for (const [key, child] of Object.entries(value)) {
      valid(!/^(uri|url)$/i.test(key), "禁止外部资源，请将几何和贴图全部嵌入 GLB 的 BIN 区。");
      valid(!["__proto__", "constructor", "prototype"].includes(key));
      if (key === "extensions" || key === "extensionsUsed" || key === "extensionsRequired") {
        const names = Array.isArray(child) ? child : Object.keys(child || {});
        for (const name of names) {
          valid(typeof name === "string");
          valid(!/draco|meshopt|gpu_instancing|basisu|texture_webp|texture_avif/i.test(name),
            "暂不支持 Draco、Meshopt、GPU 实例和压缩贴图，请重新导出未压缩 GLB。");
        }
      }
      checkKeys(child, depth + 1);
    }
  }

  function checkGLB(data) {
    const view = new DataView(data), u32 = i => view.getUint32(i, true);
    valid(data.byteLength >= 32 && u32(0) === 0x46546c67 && u32(4) === 2 &&
      u32(8) === data.byteLength && u32(16) === 0x4e4f534a);
    const size = u32(12), bin = 28 + size;
    valid(size <= 4 * MiB && size % 4 === 0 && bin < data.byteLength && u32(bin - 4) === 0x004e4942 &&
      u32(bin - 8) % 4 === 0 && bin + u32(bin - 8) === data.byteLength);
    let doc;
    try { doc = JSON.parse(new TextDecoder("utf-8", {fatal: true}).decode(new Uint8Array(data, 20, size))); }
    catch { throw Error(BAD_GLB); }
    valid(doc?.asset?.version === "2.0");
    checkKeys(doc);
    const list = value => {
      if (value === undefined) return [];
      valid(Array.isArray(value) && value.length <= 4096);
      return value;
    };
    for (const key of ["buffers", "bufferViews", "accessors", "meshes", "nodes", "images",
      "scenes", "materials", "textures", "skins", "cameras", "animations", "samplers"]) list(doc[key]);
    valid(doc.buffers?.length === 1 && doc.scenes?.length && doc.nodes?.length &&
      doc.accessors?.length && doc.meshes?.length && doc.bufferViews?.length);
    const bytes = doc.buffers[0].byteLength;
    valid(natural(bytes) && bytes > 0 && bytes <= data.byteLength - bin && data.byteLength - bin - bytes < 4);

    let mapped = 0, pixels = 0;
    for (const field of doc.bufferViews) {
      const offset = field.byteOffset ?? 0;
      valid(field.buffer === 0 && natural(offset) && natural(field.byteLength) &&
        field.byteLength > 0 && offset + field.byteLength <= bytes);
      mapped += field.byteLength;
      valid(mapped <= 2 * MAX_BYTES, TOO_LARGE);
    }
    for (const image of doc.images || []) {
      const field = at(doc.bufferViews, image.bufferView);
      pixels += imagePixels(new DataView(data, bin + (field.byteOffset || 0), field.byteLength), image.mimeType);
      valid(pixels <= 32 * 1024 ** 2, "贴图总计超过 3200 万像素，请减小分辨率。");
    }
    const components = {5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4};
    const sizes = {SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4, MAT2: 4, MAT3: 9, MAT4: 16};
    let attributeBytes = 0;
    const maxIndices = new Map();
    for (const attr of doc.accessors) {
      valid(!("sparse" in attr), "暂不支持稀疏访问器，请重新导出普通 GLB。");
      const field = at(doc.bufferViews, attr.bufferView);
      const unit = components[attr.componentType], item = unit * sizes[attr.type], offset = attr.byteOffset ?? 0;
      const stride = field.byteStride ?? item;
      valid(natural(item) && item > 0 && natural(offset) && natural(stride) && stride >= item &&
        stride <= 252 && offset % unit === 0 && stride % unit === 0 && natural(attr.count) &&
        attr.count > 0 && attr.count <= MAX_FACES * 3 && offset + (attr.count - 1) * stride + item <= field.byteLength);
      attributeBytes += attr.count * item;
      valid(attributeBytes <= 2 * MAX_BYTES, TOO_LARGE);
      const base = bin + (field.byteOffset || 0) + offset;
      if (attr.type === "SCALAR" && [5121,5123,5125].includes(attr.componentType)) {
        let max = 0;
        for (let i = 0, j = base; i < attr.count; i++, j += stride) {
          max = Math.max(max, unit === 1 ? view.getUint8(j) : unit === 2 ? view.getUint16(j, true) : view.getUint32(j, true));
        }
        maxIndices.set(attr, max);
      }
      if (attr.type === "VEC3" && attr.componentType === 5126) {
        for (let i = 0, j = base; i < attr.count; i++, j += stride) {
          for (let k = j; k < j + 12; k += 4) valid(Number.isFinite(view.getFloat32(k, true)));
        }
      }
    }

    const stats = doc.meshes.map(mesh => {
      let faces = 0, vertices = 0;
      for (const primitive of list(mesh.primitives)) {
        const mode = primitive.mode ?? 4, vertex = at(doc.accessors, primitive.attributes?.POSITION);
        valid([4,5,6].includes(mode) && vertex.type === "VEC3", "请选择由三角面构成的实体 GLB。");
        const index = primitive.indices === undefined ? null : at(doc.accessors, primitive.indices);
        valid(!index || maxIndices.get(index) < vertex.count);
        for (const id of Object.values(primitive.attributes)) valid(at(doc.accessors, id).count === vertex.count);
        const count = (index || vertex).count;
        valid(count >= 3 && (mode !== 4 || count % 3 === 0));
        faces += mode === 4 ? count / 3 : count - 2;
        vertices += vertex.count;
      }
      return {faces, vertices};
    });
    // GLTFLoader also visits non-default scenes. Validate even inactive
    // nodes, counting mesh instances once regardless of scene membership.
    let faces = 0, vertices = 0, visible = false;
    const parents = new Map();
    for (const [id, node] of doc.nodes.entries()) {
      for (const child of list(node.children)) {
        valid(at(doc.nodes, child) && !parents.has(child));
        parents.set(child, id);
      }
    }
    for (const sc of doc.scenes) {
      const roots = list(sc.nodes);
      valid(new Set(roots).size === roots.length);
      for (const id of roots) valid(at(doc.nodes, id) && !parents.has(id));
    }
    const active = new Set(at(doc.scenes, doc.scene ?? 0).nodes);
    for (const [id, node] of doc.nodes.entries()) {
      let root = id, depth = 1;
      while (parents.has(root)) {
        valid(++depth <= 128, "GLB 节点重复、循环或层级过深。");
        root = parents.get(root);
      }
      if (node.mesh !== undefined) {
        const mesh = at(stats, node.mesh);
        faces += mesh.faces; vertices += mesh.vertices;
        valid(faces <= MAX_FACES && vertices <= MAX_FACES * 3, TOO_LARGE);
        if (active.has(root) && mesh.faces) visible = true;
      }
    }
    valid(stats.reduce((n, mesh) => n + mesh.faces, 0) <= MAX_FACES, TOO_LARGE);
    valid(visible, "GLB 的默认场景没有三角面。");
  }
  function validate(data, format, parts) {
    valid(data instanceof ArrayBuffer && data.byteLength > 0 && data.byteLength <= MAX_BYTES, TOO_LARGE);
    if (format === "stl") {
      const positions = readSTL(data);
      if (parts != null) {
        const error = "装配部件与 STL 三角面不匹配，请重新生成预览。";
        valid(Array.isArray(parts) && parts.length <= Object.keys(partColors).length, error);
        const seen = new Set();
        let count = 0;
        for (const part of parts) {
          valid(typeof part?.id === "string" && Object.hasOwn(partColors, part.id) &&
            !seen.has(part.id) && natural(part.count) && part.count > 0, error);
          seen.add(part.id);
          count += part.count;
        }
        const faces = positions ? positions.length / 9 : new DataView(data).getUint32(80, true);
        valid(!parts.length || count === faces, error);
      }
      return positions;
    }
    valid(format === "glb", "仅支持 STL 和单文件 GLB。");
    try { checkGLB(data); }
    catch (error) { throw error instanceof TypeError || error instanceof RangeError ? Error(BAD_GLB) : error; }
  }

  function releaseModels(models) {
    const resources = new Set(), bitmaps = new Set();
    for (const model of models) model.traverse(obj => {
      if (obj.geometry) resources.add(obj.geometry);
      if (obj.skeleton) resources.add(obj.skeleton);
      for (const material of [obj.material].flat()) {
        if (!material || resources.has(material)) continue;
        resources.add(material);
        for (const map of Object.values(material)) {
          if (!map?.isTexture) continue;
          resources.add(map);
          if (map.image?.close) bitmaps.add(map.image);
        }
      }
    });
    for (const resource of resources) resource.dispose();
    for (const image of bitmaps) image.close();
  }

  async function parse(T, data, format, parts) {
    const positions = validate(data, format, parts);
    if (format === "stl") {
      let geometry;
      if (positions) {
        geometry = new T.BufferGeometry();
        geometry.setAttribute("position", new T.BufferAttribute(positions, 3));
      } else geometry = new T.STLLoader().parse(data);
      const object = new T.Group(), components = new Map();
      const multi = parts?.length > 1;
      let offset = 0;
      for (const part of parts?.length ? parts : [{}]) {
        let shape = geometry;
        if (multi) {
          // Each part occupies consecutive STL faces. Subarray shares the
          // position buffer, including for million-triangle imported bodies.
          const end = offset + part.count * 9;
          const xyz = geometry.attributes.position.array.subarray(offset, end);
          shape = new T.BufferGeometry();
          shape.setAttribute("position", new T.BufferAttribute(xyz, 3));
          const normals = geometry.attributes.normal?.array;
          if (normals) shape.setAttribute("normal", new T.BufferAttribute(normals.subarray(offset, end), 3));
          offset = end;
        }
        shape.computeVertexNormals();
        const mesh = new T.Mesh(shape, new T.MeshStandardMaterial({
          color: multi ? partColors[part.id] : shape.hasColors ? 0xffffff : partColors.stand,
          vertexColors: !!shape.hasColors, roughness: .62, metalness: .08, side: T.DoubleSide
        }));
        mesh.rotation.x = -Math.PI / 2;
        object.add(mesh);
        if (part.id) components.set(part.id, mesh);
      }
      if (multi) geometry.dispose();
      return {object, models: [object], components};
    }
    // The loader can resolve only temporary blobs created for embedded images.
    // No network, filesystem or data URLs are followed, even on a parse error.
    const manager = new T.LoadingManager(), urls = new Set();
    let failedTexture = false;
    manager.onError = () => { failedTexture = true; };
    manager.setURLModifier(url => {
      valid(url.startsWith("blob:"), "GLB 引用了外部文件。");
      urls.add(url); return url;
    });
    try {
      const gltf = await new T.GLTFLoader(manager).parseAsync(data, "");
      if (failedTexture) {
        releaseModels(gltf.scenes);
        throw Error();
      }
      const object = new T.Group();
      object.scale.setScalar(1000); // GLB metres to mm. The scene already uses Y up.
      object.add(gltf.scene);
      return {object, models: gltf.scenes};
    } catch { throw Error("无法解析 GLB。请重新导出含内嵌贴图的未压缩 GLB。"); }
    finally { for (const url of urls) URL.revokeObjectURL(url); }
  }

  function measure(T, object) {
    let triangles = 0;
    object.traverse(mesh => {
      if (!mesh.isMesh) return;
      const g = mesh.geometry, pos = g.attributes.position;
      triangles += (g.index || pos).count / 3;
      valid(triangles <= MAX_FACES, TOO_LARGE);
      if (g.index) for (const i of g.index.array) valid(i < pos.count);
      g.computeBoundingBox(); g.computeBoundingSphere();
    });
    const box = new T.Box3().setFromObject(object, true);
    const size = box.getSize(new T.Vector3());
    valid(triangles > 0 && size.length() > 0 &&
      [...box.min.toArray(), ...box.max.toArray()].every(n => Math.abs(n) <= 1e9),
    "模型为空，或坐标超出预览范围。");
    return {center: box.getCenter(new T.Vector3()), size,
      info: {dimensions: [size.x, size.z, size.y], zRange: [box.min.y, box.max.y], triangles}};
  }

  // All cards and the review dialog share a single offscreen WebGL context.
  // Their visible canvases keep independent snapshots between user actions.
  let engine = null;
  function acquire(T, glb, owner) {
    if (!engine) {
      const canvas = document.createElement("canvas");
      const options = {alpha: true, antialias: true, powerPreference: "low-power"};
      const context = canvas.getContext("webgl2", options);
      valid(context, NO_GL);
      try {
        const renderer = new T.WebGLRenderer({canvas, context, ...options});
        engine = {renderer, owners: new Set()};
        canvas.addEventListener("webglcontextlost", () => {
          if (engine?.renderer === renderer) for (const close of [...engine.owners]) close();
        });
      } catch { throw Error(NO_GL); }
    }
    engine.owners.add(owner);
    if (glb && !engine.env) {
      const room = new T.RoomEnvironment(), pmrem = new T.PMREMGenerator(engine.renderer);
      try { engine.env = pmrem.fromScene(room); }
      finally { pmrem.dispose(); room.dispose(); }
    }
    return engine;
  }
  function release(owner) {
    if (!engine?.owners.delete(owner) || engine.owners.size) return;
    const old = engine;
    engine = null;
    old.env?.dispose(); old.renderer.dispose(); old.renderer.forceContextLoss();
  }

  function create(host, model, {onPick, onPin, onInfo, onError, onOrbit} = {}) {
    const T = window.JuuThree, layer = document.createElement("div");
    const canvas = document.createElement("canvas"), abort = new AbortController();
    layer.className = "mv-layer";
    canvas.setAttribute("aria-label", "拖动旋转模型，滚轮缩放");
    layer.append(canvas); host.append(layer);
    let object, models, scene, root, camera, controls, renderer, center, size, resize, raf;
    let closed = false, picking = false, down = null, pins = [], pendingFocus, direction = "iso";
    let revision = 0, pendingFetch, components = new Map(), explode = 0, aligned = true, cutHeight;
    const hidden = new Set();
    let regions = [];
    const contextLost = () => fail(Error("三维预览已中断，请重新打开模型。"));
    function dispose() {
      if (closed) return;
      closed = true;
      pendingFetch?.abort(); abort.abort(); resize?.disconnect(); cancelAnimationFrame(raf);
      controls?.dispose(); layer.remove();
      if (models) releaseModels(models);
      release(contextLost);
      if (renderer && engine?.renderer === renderer) renderer.renderLists.dispose();
      canvas.width = canvas.height = 1;
      object = models = controls = renderer = scene = root = camera = null;
      components.clear();
      pins = [];
    }
    function fail(error) {
      if (closed) return;
      dispose();
      onError?.(error.message);
    }

    // Pin coordinates persist in model coordinates, Z up, millimetres.
    function local(point) {
      return new T.Vector3(point.x, point.z, -point.y).sub(center);
    }
    function setPins(items = []) {
      if (closed) return;
      for (const item of pins) item.button.remove();
      pins = items.map((pin, i) => {
        const button = document.createElement("button");
        button.type = "button"; button.className = "mv-pin";
        button.textContent = String(i + 1); button.title = pin.text || "";
        button.setAttribute("aria-label", "标注 " + (i + 1) + " " + button.title);
        button.hidden = true;
        button.onclick = () => onPin?.(pin.id);
        layer.append(button);
        return {button, point: pin.point};
      });
      requestDraw();
    }

    // A local overlay is just a guide for the horizontal cut in Blender.
    // The viewer rotates Z-up STL geometry to Y-up, then centers the object.
    function cutGuide(pen, width, height, ratio) {
      const x = size.x * .56, z = size.z * .56;
      pen.save();
      pen.beginPath();
      for (const [u, v] of [[x, z], [-x, z], [-x, -z], [x, -z]]) {
        const p = new T.Vector3(u, cutHeight - center.y, v).project(camera);
        pen.lineTo((p.x + 1) * width / 2, (1 - p.y) * height / 2);
      }
      pen.closePath();
      pen.lineWidth = ratio * 1.5;
      pen.strokeStyle = "#ffb175";
      pen.fillStyle = "#ffb17533";
      pen.setLineDash([ratio * 6, ratio * 3]);
      pen.fill(); pen.stroke();
      pen.restore();
    }
    // Project the measured per-island bounds, never change the exported meshes.
    function drawContacts(pen, width, height, ratio) {
      pen.save();
      pen.strokeStyle = "#ff686d";
      pen.fillStyle = "#ff353518";
      pen.lineWidth = 1.5 * ratio;
      for (const [lo, hi] of regions) {
        const corners = Array.from({length:8}, (_, i) => {
          const p = local({x:(i & 1 ? hi : lo)[0], y:(i & 2 ? hi : lo)[1],
            z:(i & 4 ? hi : lo)[2]}).project(camera);
          return [(1 + p.x) * width / 2, (1 - p.y) * height / 2];
        });
        for (const face of [[0,1,5,4], [2,3,7,6], [0,2,3,1], [4,6,7,5], [0,4,6,2], [1,5,7,3]]) {
          pen.beginPath();
          for (const i of face) pen.lineTo(...corners[i]);
          pen.closePath(); pen.fill(); pen.stroke();
        }
      }
      pen.restore();
    }
    function setContactBounds(boxes) {
      regions = boxes;
      requestDraw();
    }
    function draw() {
      raf = null;
      const w = layer.clientWidth, h = layer.clientHeight;
      if (closed || !renderer || !w || !h) return;
      const ratio = Math.min(window.devicePixelRatio || 1, 2, 2304 / Math.max(w, h));
      const px = Math.max(1, Math.round(w * ratio)), py = Math.max(1, Math.round(h * ratio));
      if (canvas.width !== px || canvas.height !== py) {
        canvas.width = px; canvas.height = py;
      }
      const aspect = w / h, half = frameSize(aspect) * .57;
      camera.left = -half * aspect; camera.right = -camera.left;
      camera.top = half; camera.bottom = -half; camera.updateProjectionMatrix();
      if (renderer.domElement.width !== px || renderer.domElement.height !== py) renderer.setSize(px, py, false);
      renderer.render(scene, camera);
      const pen = canvas.getContext("2d");
      pen.clearRect(0, 0, px, py);
      pen.drawImage(renderer.domElement, 0, 0);
      if (aligned && regions.length) drawContacts(pen, px, py, ratio);
      if (Number.isFinite(cutHeight) && !spread()) cutGuide(pen, px, py, ratio);
      for (const {button, point} of pins) {
        if (!aligned) { button.hidden = true; continue; }
        const v = local(point).project(camera);
        button.hidden = Math.abs(v.x) > 1 || Math.abs(v.y) > 1 || Math.abs(v.z) > 1;
        button.style.left = ((v.x + 1) * 50) + "%";
        button.style.top = ((1 - v.y) * 50) + "%";
      }
    }
    function renderFrame() {
      try { draw(); } catch { fail(Error("三维绘制失败，请检查模型或重新打开预览。")); }
    }
    function requestDraw() {
      if (!closed && renderer && !raf) raf = requestAnimationFrame(renderFrame);
    }
    function spread() {
      if (components.size < 2) return 0;
      // With just the two split halves, center their midpoint in the frame.
      return components.size === 2 && components.has("upper") && components.has("lower") ? explode / 2 : explode;
    }
    function radius() {
      return Math.hypot(size.x + spread() * 2, size.y, size.z);
    }
    function frameSize(aspect) {
      const x = size.x + spread() * 2, {y, z} = size;
      if (direction === "front" || direction === "back") return Math.max(x / aspect, y);
      if (direction === "top") return Math.max(x / aspect, z);
      if (direction === "side" || direction === "left") return Math.max(z / aspect, y);
      return radius() / Math.min(1, aspect);
    }
    function updateAssembly() {
      const distance = spread();
      aligned = distance === 0;
      for (const [id, mesh] of components) {
        mesh.visible = !hidden.has(id);
        if (!mesh.visible) aligned = false;
        const right = id === "cassette" || (id === "lower" && !components.has("cassette"));
        mesh.position.x = right ? distance : id === "slab" || id === "upper" ? -distance : 0;
      }
      down = null;
      layer.classList.toggle("mv-picking", picking && aligned);
      if (!camera) return;
      // With an orthographic camera, moving along the viewing axis adjusts
      // depth clipping without losing the user's orbit or wheel zoom.
      const extent = radius();
      camera.near = extent * .001;
      camera.far = extent * 5;
      camera.position.sub(controls.target).setLength(extent * 2).add(controls.target);
      requestDraw();
    }
    function setPartVisible(id, value) {
      if (closed || !Object.hasOwn(partColors, id)) return;
      if (value) hidden.delete(id); else hidden.add(id);
      updateAssembly();
    }
    function setExplode(mm) {
      if (closed || !Number.isFinite(mm)) return;
      explode = Math.max(0, mm);
      updateAssembly();
    }
    function setCutHeight(mm) {
      if (closed) return;
      cutHeight = mm;
      requestDraw();
    }
    function view(name = "iso") {
      direction = Object.hasOwn(views, name) ? name : "iso";
      pendingFocus = null;
      if (!camera) return;
      camera.zoom = 1;
      camera.position.set(...views[direction]).normalize().multiplyScalar(radius() * 2);
      controls.target.set(0, 0, 0); controls.update(); requestDraw();
    }
    function focusPin(pin) {
      if (closed || !aligned) return;
      if (!camera) { pendingFocus = pin; return; }
      const point = local(pin.point), distance = size.length();
      // Picking direction matters for recesses and the inside of a slot.
      const d = pin.direction;
      const axis = d ? new T.Vector3(d.x, d.z, -d.y).normalize()
        : point.lengthSq() ? point.clone().normalize() : new T.Vector3(...views.iso).normalize();
      direction = "iso"; camera.zoom = 1.85;
      controls.target.copy(point);
      camera.position.copy(point).addScaledVector(axis, distance * 2);
      controls.update(); requestDraw();
    }

    function setPicking(value) {
      picking = !!value;
      layer.classList.toggle("mv-picking", picking && aligned);
    }
    function listen(target, event, listener) {
      target.addEventListener(event, listener, {signal: abort.signal});
    }
    for (const event of ["pointerdown", "pointermove", "pointerup", "pointercancel", "wheel", "click",
      "mousedown", "mouseup", "dblclick", "contextmenu", "touchstart", "touchmove", "touchend"]) {
      listen(layer, event, e => e.stopPropagation());
    }
    listen(canvas, "pointerdown", e => {
      down = picking && aligned && e.button === 0 && e.isPrimary ? {x: e.clientX, y: e.clientY, id: e.pointerId} : null;
    });
    listen(canvas, "pointermove", e => {
      if (down && Math.hypot(e.clientX - down.x, e.clientY - down.y) > 4) down = null;
    });
    listen(canvas, "pointercancel", () => { down = null; });
    listen(canvas, "pointerup", e => {
      if (!picking || !aligned || !camera || down?.id !== e.pointerId) return;
      down = null;
      // A click can arrive before the frame that restores an exploded view.
      // The ray must use the latest camera projection and mesh transforms.
      if (raf) {
        cancelAnimationFrame(raf);
        renderFrame();
        if (closed) return;
      }
      const rect = canvas.getBoundingClientRect(), ray = new T.Raycaster();
      ray.setFromCamera({x: 2 * (e.clientX - rect.left) / rect.width - 1,
        y: 1 - 2 * (e.clientY - rect.top) / rect.height}, camera);
      const hit = ray.intersectObject(object, true)[0];
      if (hit) {
        const v = hit.point.add(center);
        const d = ray.ray.direction;
        onPick?.({x: v.x, y: -v.z, z: v.y}, {x: -d.x, y: d.z, z: -d.y});
      }
    });

    function init(format) {
      const shared = acquire(T, format === "glb", contextLost);
      renderer = shared.renderer;
      scene = new T.Scene();
      if (format === "glb") scene.environment = shared.env.texture;
      root = new T.Group();
      const key = new T.DirectionalLight(0xfff8f2, 1.7), rim = new T.DirectionalLight(0xb8eaff, 1.55);
      key.position.set(-2, 4, 3); rim.position.set(2, 1, -2);
      scene.add(root, key, rim, new T.HemisphereLight(0xffffff, 0x839cb8, 1.4));
      camera = new T.OrthographicCamera();
      controls = new T.OrbitControls(camera, canvas);
      controls.enablePan = false; controls.minZoom = .2; controls.maxZoom = 24;
      if (onOrbit) controls.addEventListener("start", onOrbit);
      controls.addEventListener("change", () => {
        // A preset tightly frames only its two axes. After an orbit, fit the
        // third axis as well, especially when leaving a thin side profile.
        if (direction !== "iso" && camera.position.clone().normalize().dot(new T.Vector3(...views[direction])) < .9999) {
          direction = "iso";
        }
        requestDraw();
      });
      resize = new ResizeObserver(requestDraw); resize.observe(layer);
    }

    async function fetchModel(path) {
      const url = new URL(path, location.href);
      valid(url.origin === location.origin && /^https?:$/.test(url.protocol), "模型必须来自当前画布。");
      const request = pendingFetch = new AbortController();
      try {
        const response = await fetch(url, {signal: request.signal, redirect: "error", mode: "same-origin"});
        if (!response.ok) throw Error();
        if (Number(response.headers.get("content-length")) <= MAX_BYTES) return await response.arrayBuffer();
      } catch { throw Error("无法读取模型，请检查工程文件后重试。"); }
      finally { if (pendingFetch === request) pendingFetch = null; }
      throw Error(TOO_LARGE);
    }

    // Validate and measure before replacing anything on screen. A stale
    // request may finish after a local edit or after the dialog has closed.
    async function load(source) {
      if (closed) return false;
      const current = ++revision;
      pendingFetch?.abort();
      let next;
      try {
        valid(T, "三维预览组件尚未加载。");
        const format = source.format ?? "stl";
        const bytes = Object.hasOwn(source, "bytes") ? source.bytes : await fetchModel(source.url);
        if (closed || current !== revision) return false;
        next = await parse(T, bytes, format, source.parts);
        if (closed || current !== revision) return false;
        const measured = measure(T, next.object);
        const first = !camera;
        if (first) init(format);
        if (models) {
          root.remove(object);
          releaseModels(models);
          renderer.renderLists.dispose();
        }
        if (current > 1) {
          // Pins belong to a particular version of the surface.
          setPins();
          pendingFocus = null;
          scene.environment = null;
        }
        ({models, object, components = new Map()} = next);
        next = null;
        ({center, size} = measured);
        root.position.copy(center).negate(); root.add(object);
        updateAssembly();
        if (first) {
          if (pendingFocus && aligned) focusPin(pendingFocus); else view(direction);
        }
        onInfo?.(measured.info);
        return true;
      } catch (error) {
        if (closed || current !== revision) return false;
        throw error;
      } finally {
        if (next) releaseModels(next.models);
      }
    }
    // A separate orthographic camera keeps the five measured views at one
    // scale. Rendering is synchronous, so the shared WebGL target is never
    // visible to the board in its temporary export state.
    function drawSheet(pen) {
      if (closed || !size) throw Error("等待模型载入后再导出。");
      const max = Math.max(size.x, size.y, size.z);
      const span = max * 1.13;
      const poses = ["front", "left", "side", "back", "top", "iso"];
      const {width, height} = renderer.domElement;
      const eye = new T.OrthographicCamera();
      eye.near = max * .01; eye.far = max * 8;
      try {
        for (const mesh of components.values()) {
          mesh.visible = true;
          mesh.position.x = 0;
        }
        renderer.setSize(920, 800, false);
        for (const [i, key] of poses.entries()) {
          const half = (key === "iso" ? size.length() * 1.03 : span) / 2;
          eye.top = half; eye.bottom = -half;
          eye.right = half * 920 / 800; eye.left = -eye.right;
          eye.up.set(...(key === "top" ? [0,0,-1] : [0,1,0]));
          eye.position.set(...views[key]).normalize().multiplyScalar(3 * max);
          eye.lookAt(0, 0, 0);
          eye.updateProjectionMatrix();
          renderer.render(scene, eye);
          pen(i, renderer.domElement);
        }
      } finally {
        renderer.setSize(width, height, false);
        updateAssembly();
      }
    }

    function replaceSTL(bytes, parts) {
      return load({format: "stl", bytes, parts});
    }
    setPins(model.pins);
    load(model).catch(error => { if (revision === 1) fail(error); });
    return {dispose, view, setPicking, setPins, focusPin, replaceSTL, setPartVisible, setExplode, setCutHeight, setContactBounds, drawSheet};
  }

  window.ModelViewer = {create, validate};
})();
