// Model cards own only their previews. Images and linked model data live in
// the project snapshot, separately from the agent's image / sketch draft.
(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const make = (tag, cls, text = "") => {
    const el = document.createElement(tag);
    el.className = cls;
    el.textContent = text;
    return el;
  };
  const number = n => Number(n.toFixed(2)).toString();
  const dimensions = info => info.dimensions.map(number).join(" × ") + " mm";
  const coords = p => [p.x, p.y, p.z].map(number).join(", ") + " mm";
  const formatName = m => m.format.toUpperCase();
  const pinKey = pins => JSON.stringify(pins);
  let bundle;
  function loadThree() {
    if (window.JuuThree) return Promise.resolve();
    if (!bundle) bundle = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = "assets/three-canvas.min.js";
      script.onload = resolve;
      script.onerror = () => {
        script.remove();
        bundle = null;
        reject(Error("三维组件未能载入，请检查本地连接后重试。"));
      };
      document.head.append(script);
    });
    return bundle;
  }

  function create({board, getState, getBase, post, request, afterWrite, renderBoard, notify, nameFor, editor, workshop}) {
    const moves = new Map();
    const cards = new WeakMap();
    const active = new Set();
    const visible = new Set();
    const limit = 4;
    const dialog = $("modelDialog");
    let review;

    function items() {
      const {projectId, models = []} = getState();
      return !moves.size ? models : models.map(m => {
        const move = moves.get(projectId + "/" + m.id);
        return move ? {...m, boardPosition: move.position} : m;
      });
    }

    function move(modelId, position) {
      const {projectId} = getState();
      const key = projectId + "/" + modelId;
      const earlier = moves.get(key);
      const current = {position};
      moves.set(key, current);
      current.done = (async () => {
        try {
          if (earlier) await earlier.done;
          await post("/api/models/position", {projectId, modelId, position});
          if (getState().projectId === projectId) await afterWrite();
        } catch (e) {
          if (moves.get(key) === current && getState().projectId === projectId) notify("模型位置未保存 · " + e.message);
        } finally {
          if (moves.get(key) === current) {
            moves.delete(key);
            if (getState().projectId === projectId) renderBoard();
          }
        }
      })();
      renderBoard();
    }

    async function upload(file, drop) {
      const {projectId, nodes, project} = getState();
      if (!/\.(stl|glb)$/i.test(file.name)) return notify("请选择 STL 或 GLB 模型。");
      if (!file.size || file.size > 64 * 1024 * 1024) return notify("请使用非空且不超过 64 MiB 的模型。");
      const target = drop?.target.closest(".sb-node")?.dataset.nodeId;
      const source = nodes.find(n => n.id === (target || getBase()));
      const query = new URLSearchParams({projectId});
      if (source) query.set("sourceNodeId", source.id);
      if (drop && !target) {
        const pos = board.modelDropPosition(drop.clientX, drop.clientY);
        query.set("x", pos.x);
        query.set("y", pos.y);
      }
      try {
        notify("正在导入 " + file.name);
        const model = await request("/api/models/upload?" + query, {
          method: "POST",
          headers: {"Content-Type": "application/octet-stream", "X-Model-Name": encodeURIComponent(file.name)},
          body: file
        });
        await afterWrite();
        if (getState().projectId !== projectId) return notify("模型已导入「" + project + "」");
        const key = "model:" + model.id;
        if (source && (!drop || target)) {
          board.comparison = null;
          board.focusGroup([source.id, key]);
        } else board.focus(key);
        notify(source ? "已关联设计图 " + source.label + "，可在「对照与标注」中更换。" : "已添加模型，拖动模型可旋转。");
      } catch (e) { notify(e.message); }
    }

    // Keep the most recently used cards live. An evicted card retains a
    // flat preview only, so a large board need not hold every mesh in memory.
    function suspend(card) {
      const data = cards.get(card);
      if (!active.delete(card)) return;
      const image = data.host.querySelector("canvas");
      let still;
      if (image?.width > 1 && data.loaded) {
        still = make("canvas", "mc-still");
        still.width = 320;
        still.height = 220;
        still.getContext("2d").drawImage(image, 0, 0, still.width, still.height);
      }
      data.viewer?.dispose();
      if (still) data.host.replaceChildren(still);
      data.viewer = data.ticket = null;
      data.status.textContent = "点击启用 3D";
      data.status.hidden = false;
    }

    async function activate(card, force = false) {
      const data = cards.get(card);
      if (!data || active.has(card)) return;
      if (active.size >= limit) {
        if (!force) return;
        suspend(active.values().next().value);
      }
      active.add(card);
      const ticket = data.ticket = {};
      data.loaded = false;
      data.status.hidden = false;
      data.status.textContent = "载入模型…";
      const onError = message => {
        if (ticket !== data.ticket) return;
        active.delete(card);
        data.viewer = null;
        data.status.textContent = message + "  点击重试";
        data.status.hidden = false;
      };
      try {
        await loadThree();
        if (data.ticket !== ticket) return;
        data.host.replaceChildren();
        data.viewer = window.ModelViewer.create(data.host, data.model, {
          onInfo: info => {
            data.loaded = true;
            data.status.hidden = true;
            card.querySelector(".mc-size").textContent = dimensions(info);
          },
          onPin: id => inspect(data, id),
          onError
        });
      } catch (e) { onError(e.message); }
    }

    const observer = new IntersectionObserver(entries => {
      for (const {target, isIntersecting} of entries) {
        if (!cards.has(target)) continue;
        if (isIntersecting) visible.add(target);
        else {
          visible.delete(target);
          suspend(target);
        }
      }
      for (const card of visible) {
        if (active.size >= limit) break;
        activate(card);
      }
    });

    function modelCard(model, previous) {
      const card = previous || make("article", "sb-model");
      if (!previous) {
        card.innerHTML = '<header class="mc-head" title="拖动标题移动模型"><span class="mc-format"></span>' +
          '<strong></strong><span class="mc-source"></span></header>' +
          '<div class="mc-window" data-model-interactive><div class="mc-view"></div>' +
          '<button class="mc-status">点击启用 3D</button><button class="mc-reset" title="恢复初始视角">复位</button></div>' +
          '<div class="mc-size-row"><div class="mc-size" title="包围盒 · 宽 × 深 × 高">宽 × 深 × 高</div><span class="mc-delta"></span></div>' +
          '<footer class="mc-bar"><span class="mc-count"></span><button class="mc-edit mc-btn" hidden>调参数</button>' +
          '<button class="mc-workshop mc-btn" title="在 Blender 工坊中查看、分割或保存工作副本" hidden>工坊</button>' +
          '<button class="mc-open mc-btn mc-accent">对照与标注 ↗</button></footer>';
        const data = {host: card.querySelector(".mc-view"), status: card.querySelector(".mc-status")};
        cards.set(card, data);
        card.querySelector(".mc-open").onclick = () => inspect(data);
        card.querySelector(".mc-workshop").onclick = () => workshop.open(data.model);
        card.querySelector(".mc-edit").onclick = () => editor.open(data.model);
        card.querySelector(".mc-reset").onclick = () => data.viewer ? data.viewer.view("iso") : activate(card, true);
        data.status.onclick = () => activate(card, true);
        card.addEventListener("pointerdown", () => {
          if (active.delete(card)) active.add(card);
        }, true);
        observer.observe(card);
      }
      const data = cards.get(card);
      const source = getState().nodes.find(n => n.id === model.sourceNodeId);
      const key = pinKey(model.pins);
      data.model = model;
      const kind = model.design?.kind;
      const edit = card.querySelector(".mc-edit");
      edit.hidden = !!model.workshop || (!kind && model.format !== "stl");
      const start = card.querySelector(".mc-workshop");
      start.hidden = model.format !== "stl";
      start.textContent = model.workshop ? "回到工坊" : "工坊";
      edit.textContent = kind ? "调参数" : "装配";
      edit.title = kind ? "修改参数，另存为新版本" : "作为装配主体，搭配共用卡托";
      card.querySelector(".mc-format").textContent = model.workshop ? "Blender" : kind ? (kind === "assembly" ? "装配" : "参数") : formatName(model);
      card.querySelector("strong").textContent = card.querySelector("strong").title = model.name;
      const parent = getState().models?.find(m => m.id === model.parentModelId);
      const delta = card.querySelector(".mc-delta");
      if (model.workshop) {
        const w = model.workshop;
        delta.title = delta.textContent = w.parts.length + " 件" + (w.samples.length ? " · " + w.samples.at(-1).result : "");
      } else if (parent) {
        editor.compare(model, parent).then(diff => {
          if (data.model === model) delta.title = delta.textContent = diff;
        }).catch(() => { delta.textContent = ""; });
      } else delta.textContent = "";
      const link = card.querySelector(".mc-source");
      link.textContent = parent ? "↳ 分支" : source ? "↗ " + source.label : "";
      link.title = parent ? "来自 " + parent.name : source?.label || "";
      card.querySelector(".mc-count").textContent = model.pins.length + " 条标注";
      if (data.pinKey !== key) {
        data.pinKey = key;
        data.viewer?.setPins(model.pins);
      }
      if (review?.data === data && dialog.open) syncReview();
      return card;
    }

    function remove(card) {
      if (review?.data === cards.get(card) && dialog.open) dialog.close();
      observer.unobserve(card);
      visible.delete(card);
      suspend(card);
      cards.delete(card);
    }

    // Keep a detail under the pointer while the reference image is enlarged.
    const ref = $("modelReference"), image = $("modelImage");
    let zoom = 1, x = 0, y = 0, pan;
    function positionImage() {
      if (!image.naturalWidth || !image.naturalHeight) return;
      const width = ref.clientWidth, height = ref.clientHeight;
      const scale = Math.min(width / image.naturalWidth, height / image.naturalHeight) || 0;
      const bound = (v, size, box) => {
        const max = Math.max(0, (size * scale * zoom - box) / 2);
        return Math.min(max, Math.max(-max, v));
      };
      x = bound(x, image.naturalWidth, width);
      y = bound(y, image.naturalHeight, height);
      image.style.transform = "translate(" + x + "px, " + y + "px) scale(" + zoom + ")";
      image.style.cursor = zoom > 1 ? "grab" : "zoom-in";
      $("refFit").textContent = Math.round(zoom * 100) + "%";
      $("refSmaller").disabled = zoom <= 1;
      $("refLarger").disabled = zoom >= 8;
    }
    function zoomImage(next, event) {
      const bounds = ref.getBoundingClientRect();
      const dx = event ? event.clientX - bounds.left - bounds.width / 2 : 0;
      const dy = event ? event.clientY - bounds.top - bounds.height / 2 : 0;
      const old = zoom;
      zoom = Math.min(8, Math.max(1, next));
      x = dx + (x - dx) * zoom / old;
      y = dy + (y - dy) * zoom / old;
      positionImage();
    }
    $("refSmaller").onclick = () => zoomImage(zoom / 1.5);
    $("refLarger").onclick = () => zoomImage(zoom * 1.5);
    $("refFit").onclick = () => zoomImage(1);
    image.onload = () => zoomImage(1);
    new ResizeObserver(() => { if (dialog.open && !ref.hidden && image.naturalWidth) positionImage(); }).observe(ref);
    ref.addEventListener("wheel", e => {
      e.preventDefault();
      zoomImage(zoom * Math.exp(-e.deltaY * (e.deltaMode ? .06 : .004)), e);
    }, {passive: false});
    image.onpointerdown = e => {
      if (e.button !== 0 || !e.isPrimary) return;
      pan = {id: e.pointerId, x: e.clientX, y: e.clientY, ox: x, oy: y};
      image.setPointerCapture(e.pointerId);
    };
    image.onpointermove = e => {
      if (pan?.id !== e.pointerId) return;
      x = pan.ox + e.clientX - pan.x;
      y = pan.oy + e.clientY - pan.y;
      positionImage();
    };
    image.onpointerup = e => {
      if (pan?.id === e.pointerId && zoom === 1 && Math.hypot(e.clientX - pan.x, e.clientY - pan.y) < 4) zoomImage(2, e);
      pan = null;
    };
    image.onlostpointercapture = () => { pan = null; };

    function syncReview() {
      const r = review, m = r.data.model;
      const {nodes} = getState();
      const select = $("modelSource");
      const choices = nodes.map(n => [n.id, n.label + " · " + nameFor(n)]);
      const optionsKey = JSON.stringify(choices);
      if (r.optionsKey !== optionsKey) {
        select.replaceChildren(new Option(nodes.length ? "不关联设计图" : "暂无设计图", ""),
          ...choices.map(([id, title]) => new Option(title, id)));
        r.optionsKey = optionsKey;
      }
      select.value = m.sourceNodeId || "";
      const source = nodes.find(n => n.id === m.sourceNodeId);
      $("modelReference").hidden = !source;
      if (source && image.getAttribute("src") !== source.url) {
        image.src = source.url;
        image.alt = "设计图 " + source.label;
      } else if (!source) image.removeAttribute("src");
      const key = pinKey(m.pins);
      if (r.pinKey !== key) {
        r.pinKey = key;
        $("modelPinCount").textContent = "修改标注 · " + m.pins.length;
        const list = $("modelNotes");
        list.replaceChildren();
        if (!m.pins.length) list.append(make("p", "mc-empty", "点击「添加标注」，再点选模型表面，写下要修改的地方。"));
        m.pins.forEach((pin, i) => {
          const row = make("div", "mc-note-item");
          row.dataset.pinId = pin.id;
          const jump = make("button", "mc-note-focus");
          jump.append(make("b", "", i + 1), make("span", "", pin.text));
          jump.title = "定位标注 · " + coords(pin.point);
          jump.onclick = () => focus(pin.id);
          const del = make("button", "mc-note-delete", "×");
          del.title = "删除标注 " + (i + 1);
          del.setAttribute("aria-label", del.title);
          del.onclick = () => {
            if (confirm("删除第 " + (i + 1) + " 条标注？")) change("pin", {deletePinId: pin.id});
          };
          row.append(jump, del);
          list.append(row);
        });
      }
      updateTools();
    }

    function updateTools() {
      const r = review;
      const pins = r.data.model.pins;
      r.viewer?.setPicking(!!r.picking);
      r.viewer?.setPins(r.draft ? [...pins, r.draft] : pins);
      $("modelHint").textContent = r.failure || (!r.ready ? "正在载入模型…" :
        r.picking ? "点击模型表面确定标注位置" : r.draft ? "已选中标注位置" : "拖动旋转 · 滚轮缩放");
      $("modelHint").classList.toggle("mc-active", !!r.picking || !!r.draft);
      $("modelPick").textContent = r.picking ? "取消选点" : "＋ 添加标注";
      $("modelPick").disabled = !r.ready || r.busy || !!r.draft || pins.length >= 200;
      $("modelEditor").hidden = !r.draft;
      $("modelSource").disabled = r.busy || !getState().nodes.length;
      $("modelNote").readOnly = r.busy;
      $("modelSave").disabled = r.busy || !$("modelNote").value.trim();
      $("modelDelete").disabled = $("modelCancel").disabled = $("modelClose").disabled = r.busy;
      dialog.querySelectorAll(".mc-note-delete").forEach(el => { el.disabled = r.busy; });
      dialog.querySelectorAll("[data-view]").forEach(el => { el.disabled = !r.ready; });
    }

    function focus(id) {
      const pin = review.data.model.pins.find(p => p.id === id);
      if (!pin) return;
      review.viewer?.focusPin(pin);
      for (const row of $("modelNotes").children) {
        const selected = row.dataset.pinId === id;
        row.classList.toggle("mc-selected", selected);
        if (selected) row.scrollIntoView({block: "nearest"});
      }
    }

    async function inspect(data, pinId) {
      if (dialog.open) return;
      const m = data.model;
      const r = review = {data, projectId: getState().projectId, busy: false};
      $("modelTitle").textContent = m.name;
      $("modelFormat").textContent = formatName(m);
      $("modelMeasure").textContent = "";
      $("modelError").textContent = "";
      $("modelNote").value = "";
      $("modelDownload").href = m.url;
      $("modelDownload").download = m.name;
      syncReview();
      dialog.showModal();
      const onError = message => {
        if (r !== review) return;
        r.failure = message;
        r.ready = false;
        updateTools();
      };
      try {
        await loadThree();
        if (r !== review || !dialog.open) return;
        r.viewer = window.ModelViewer.create($("modelView"), data.model, {
          onInfo(info) {
            if (r !== review) return;
            r.ready = true;
            $("modelMeasure").textContent = "宽 × 深 × 高　" + dimensions(info) +
              "　 · 　" + info.triangles.toLocaleString() + " 个三角面" + (m.format === "stl" ? "　 · 　STL 按毫米读取" : "");
            updateTools();
            if (pinId) focus(pinId);
          },
          onPick(point, direction) {
            if (!r.picking || r !== review) return;
            r.picking = false;
            r.draft = {id: crypto.randomUUID(), point, direction, text: "待保存"};
            $("modelLocation").textContent = "XYZ　" + coords(point);
            updateTools();
            $("modelNote").focus();
          },
          onPin: focus, onError
        });
      } catch (e) { onError(e.message); }
    }

    async function change(action, fields = {}) {
      const r = review;
      if (!r || r.busy) return;
      const modelId = r.data.model.id;
      $("modelError").textContent = "";
      r.busy = true;
      updateTools();
      try {
        const result = await post("/api/models/" + action, {projectId: r.projectId, modelId, ...fields});
        if (r !== review || r.projectId !== getState().projectId) return;
        if (action === "delete") dialog.close();
        else {
          r.data.model = result;
          if (fields.pin) {
            r.draft = null;
            $("modelNote").value = "";
          }
          syncReview();
        }
        await afterWrite();
      } catch (e) {
        if (review === r) {
          $("modelError").textContent = e.message;
          syncReview();
        }
      } finally {
        r.busy = false;
        if (review === r && dialog.open) updateTools();
      }
    }

    $("modelPick").onclick = () => {
      review.picking = !review.picking;
      $("modelError").textContent = "";
      updateTools();
    };
    $("modelSource").onchange = e => change("source", {sourceNodeId: e.target.value || null});
    $("modelNote").oninput = e => { $("modelSave").disabled = !e.target.value.trim(); };
    $("modelEditor").onsubmit = e => {
      e.preventDefault();
      const text = $("modelNote").value.trim();
      if (text && review.draft) change("pin", {pin: {...review.draft, text}});
    };
    $("modelCancel").onclick = () => {
      review.draft = null;
      $("modelNote").value = "";
      $("modelError").textContent = "";
      updateTools();
    };
    $("modelDelete").onclick = () => {
      if (confirm("从画布移除「" + review.data.model.name + "」和所有标注？\n工程中的模型原件会保留。")) change("delete");
    };
    for (const button of dialog.querySelectorAll("[data-view]")) {
      button.onclick = () => review.viewer?.view(button.dataset.view);
    }
    function canClose() {
      return !review.busy && (!$("modelNote").value.trim() || confirm("放弃尚未保存的标注？"));
    }
    dialog.oncancel = e => { if (!canClose()) e.preventDefault(); };
    $("modelClose").onclick = () => { if (canClose()) dialog.close(); };
    dialog.addEventListener("close", () => {
      review?.viewer?.dispose();
      review = null;
      $("modelImage").removeAttribute("src");
      $("modelNote").value = "";
      $("modelNotes").replaceChildren();
    });

    return {make: modelCard, remove, move, upload, items};
  }

  window.ModelCards = {create, loadThree};
})();
