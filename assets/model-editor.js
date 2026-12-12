// The editor sends the same numeric recipe for preview, save, export and AI.
// Existing model nodes and their pins are immutable when creating a branch.
(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const api = "/api/models/";
  const label = {body: "主体", cassette: "卡托", slab: "卡壳"};
  const clean = name => name.replace(/\.stl$/i, "");
  const fmt = value => Number(value.toFixed(2)).toString();
  const node = (tag, text, cls) => {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    if (cls) el.className = cls;
    return el;
  };
  const option = (id, name) => new Option(name, id);
  const fieldsOf = (item, values) => Object.fromEntries(item.fields.map(f => [f.key, values?.[f.key] ?? f.default]));
  const keyOf = data => JSON.stringify(data);
  function download(filename, payload, type) {
    const file = new Blob([payload], {type});
    const a = document.createElement("a");
    a.href = URL.createObjectURL(file);
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 30000);
  }

  function create({board, request, post, notify, getState, getBase, getAgent, afterWrite, nameFor}) {
    const dialog = $("designDialog");
    const views = $("deViews").querySelectorAll("button");
    const kinds = $("deKinds").querySelectorAll("button");
    let session, catalogRequest;
    function loadCatalog() {
      if (!catalogRequest) catalogRequest = request(api + "catalog").catch(error => {
        catalogRequest = null;
        throw error;
      });
      return catalogRequest;
    }
    const live = s => s === session && dialog.open && getState().projectId === s.projectId;
    const template = (kind = session.design.kind) => session.catalog.templates.find(t => t.kind === kind);
    const payload = () => ({projectId: session.projectId, design: session.design});
    const name = () => clean($("deName").value.trim());
    const models = () => getState().models || [];
    const bodies = () => models().filter(m => m.format === "stl" && m.design?.kind !== "assembly" && !m.workshop);
    function status(text, error = false) {
      $("deStatus").textContent = text;
      $("deStatus").classList.toggle("de-error", error);
      $("deStatus").title = text;
    }

    function buttons() {
      const s = session;
      const ready = s.valid && !s.saving;
      $("deSave").disabled = !ready || !name();
      $("deExport").disabled = !ready;
      $("deNewPreset").disabled = $("deSavePreset").disabled = !ready;
      $("deUndo").disabled = s.saving || !s.past.length;
      $("deRedo").disabled = s.saving || !s.future.length;
      $("deAsk").disabled = !ready || s.asking || !$("deInstruction").value.trim();
      $("deAsk").classList.toggle("de-busy", !!s.asking);
      $("deClose").disabled = s.saving;
      $("deName").readOnly = s.saving;
      dialog.querySelector(".de-work").inert = s.saving;
    }

    function recipe(kind, params, bodyId = null) {
      return {schemaVersion: 1, kind, params: fieldsOf(template(kind), params),
        bodyModelId: kind === "assembly" ? bodyId : null};
    }
    function suggestName(kind, parent) {
      const stem = parent ? clean(parent.name).replace(/ · V\d+$/, "") : template(kind).name;
      const names = new Set(models().map(m => clean(m.name)));
      let candidate = stem.slice(0, 60), i = 2;
      while (names.has(candidate)) candidate = stem.slice(0, 50) + " · V" + i++;
      return candidate;
    }
    function reference() {
      const source = getState().nodes.find(n => n.id === $("deSource").value);
      $("deThumb").hidden = !source;
      $("deReference").hidden = true;
      $("deAttach").checked = false;
      $("deAttachLabel").hidden = !source;
      if (source) $("deImage").src = source.url;
      else $("deImage").removeAttribute("src");
      discardProposal();
    }
    function options(s) {
      const source = s.startSource = s.origin ? s.origin.sourceNodeId : getBase();
      $("deSource").replaceChildren(option("", "不关联设计图"),
        ...getState().nodes.map(n => option(n.id, n.label + " · " + nameFor(n))));
      $("deSource").value = source || "";
      reference();
      $("deBody").replaceChildren(option("", "请选择主体 STL"), ...bodies().map(m => option(m.id, m.name)));
      const frozen = [...models(), ...(getState().modelPresets || [])].map(item => item.design)
        .filter(d => d?.kind === "assembly");
      for (const d of frozen) {
        if (![...$("deBody").options].some(o => o.value === d.bodyModelId)) {
          $("deBody").add(option(d.bodyModelId, "已存原件 · " + d.bodyName));
        }
      }
    }

    async function open(origin) {
      if (document.querySelector("dialog[open]")) return;
      const projectId = getState().projectId;
      if (origin?.design && origin.design.schemaVersion !== 1) return notify("请使用支持此版参数的画布打开。");
      try {
        const catalog = await loadCatalog();
        if (document.querySelector("dialog[open]") || projectId !== getState().projectId) return;
        const s = session = {origin, projectId, catalog, parent: origin?.design ? origin : null,
          past: [], future: [], job: 0, asking: false, saving: false, valid: false};
        const kind = s.parent?.design.kind || (origin ? "assembly" : "stand");
        s.design = recipe(kind, origin?.design?.params, origin?.design?.bodyModelId || origin?.id);
        s.startKey = keyOf(s.design);
        s.initialName = suggestName(kind, s.parent);
        $("deName").value = s.initialName;
        $("deSave").textContent = s.parent ? "保存新版本" : "保存到画布";
        $("deParent").textContent = s.parent ? "基于 " + clean(s.parent.name) : "新建";
        $("deParent").title = $("deParent").textContent;
        $("deAgent").value = getAgent() === "Antigravity" ? "Antigravity" : "Codex";
        $("deMeasure").textContent = "";
        $("deInstruction").value = "";
        closePreset();
        options(s);
        presetList();
        exportMenu(false);
        status(s.parent ? "保存为新节点，旧版和标注会保留" : "拖动旋转 · 滚轮缩放");
        dialog.showModal();
        drawRecipe();
        $("deName").blur();
      } catch (error) {
        if (dialog.open) dialog.close();
        notify(error.message);
      }
    }

    function close() {
      if (!session || session.saving) return;
      const s = session;
      const changed = keyOf(s.design) !== s.startKey || name() !== s.initialName ||
        $("deSource").value !== (s.startSource || "") || $("deInstruction").value.trim() || s.asking;
      if (changed && !confirm(s.asking ? "关闭后不再接收这次提案，已发出的请求仍可能消耗额度。确定关闭？" : "放弃尚未保存的模型调整？")) return;
      dialog.close();
    }
    $("deClose").onclick = close;
    dialog.oncancel = e => {
      e.preventDefault();
      if (!$("deFiles").hidden) exportMenu(false);
      else if (!$("deReference").hidden) $("deReference").hidden = true;
      else if (!$("dePresetForm").hidden) closePreset();
      else close();
    };
    dialog.addEventListener("close", () => {
      const s = session;
      if (!s || dialog.open) return;
      clearTimeout(s.timer);
      s.abort?.abort();
      s.releaseFirst?.();
      s.viewer?.dispose();
      session = null;
      $("deImage").removeAttribute("src");
      $("deReference").querySelector("img").removeAttribute("src");
      $("deView").replaceChildren();
    });
    $("deName").oninput = buttons;
    $("deSource").onchange = reference;
    $("deThumb").onclick = () => {
      $("deReference").querySelector("img").src = $("deImage").src;
      $("deReference").hidden = false;
    };
    $("deReference").onclick = () => { $("deReference").hidden = true; };

    function push(list, value) {
      list.push(value);
      if (list.length > 100) list.shift();
    }
    // A drag or a single number-entry session is one undoable edit.
    function change(next, key) {
      const s = session;
      if (s.saving || keyOf(next) === keyOf(s.design)) return;
      if (!key || key !== s.group) push(s.past, s.design);
      s.group = key;
      s.future = [];
      discardProposal();
      const same = next.kind === s.design.kind;
      s.design = next;
      if (same && key) {
        detail();
        queuePreview();
      } else drawRecipe();
    }
    function travel(from, to) {
      const s = session;
      if (s.saving || !s[from].length) return;
      push(s[to], s.design);
      s.design = s[from].pop();
      s.group = null;
      discardProposal();
      drawRecipe();
    }
    $("deUndo").onclick = () => travel("past", "future");
    $("deRedo").onclick = () => travel("future", "past");
    // Rendering a history step replaces the focused number input. The next
    // shortcut may therefore target the document body rather than the dialog.
    window.addEventListener("keydown", e => {
      if (!dialog.open || !(e.metaKey || e.ctrlKey) || e.key.toLowerCase() !== "z" || e.isComposing ||
          e.target.matches('input:not([type]),input[type=text],textarea')) return;
      e.preventDefault();
      $(e.shiftKey ? "deRedo" : "deUndo").click();
    });
    $("deReset").onclick = () => change(recipe(session.design.kind, null, session.design.bodyModelId));
    $("deBody").onchange = () => change({...session.design, bodyModelId: $("deBody").value || null});
    for (const btn of kinds) btn.onclick = () => {
      const kind = btn.dataset.kind, {design} = session;
      if (kind === design.kind) return;
      // Carry the cassette measurements into and back out of assembly mode.
      const keep = kind !== "stand" && design.kind !== "stand";
      const id = bodies().find(m => !m.design)?.id;
      change(recipe(kind, keep ? design.params : null, id));
    };

    function field(f) {
      const wrap = node("div", "", "de-field");
      const input = node("input"), title = node("label", f.key === "show_slab" ? "包含卡壳占位" : f.label);
      input.id = title.htmlFor = "de-" + f.key;
      const line = node("div", "", "de-bar");
      line.append(title, input);
      wrap.append(line);
      const write = (value, key) => {
        const d = session.design;
        change({...d, params: {...d.params, [f.key]: value}}, key);
      };
      if (f.key === "show_slab") {
        input.type = "checkbox"; input.checked = !!session.design.params[f.key];
        input.onchange = () => write(Number(input.checked));
        return wrap;
      }
      const range = node("input");
      range.type = "range"; input.type = "number";
      const paint = () => range.style.setProperty("--pos", (range.valueAsNumber - f.min) * 100 / (f.max - f.min) + "%");
      range.setAttribute("aria-label", "拖动调节" + f.label);
      for (const el of [input, range]) {
        Object.assign(el, {min: f.min, max: f.max, step: f.step, value: session.design.params[f.key]});
        el.title = f.label + "　" + f.min + " – " + f.max + " " + f.unit + "　步长 " + f.step;
        el.oninput = () => {
          const value = el.valueAsNumber;
          if (el === input) {
            input.setCustomValidity("");
            if (!input.validity.valid || !Number.isFinite(value)) {
              input.setCustomValidity(input.title);
              invalidate(input.title);
              return;
            }
          }
          (el === input ? range : input).value = value;
          paint();
          if (!session.valid && session.design.params[f.key] === value) queuePreview();
          else write(value, f.key);
        };
        el.onchange = () => { session.group = null; };
      }
      input.onblur = () => {
        session.group = null;
        if (!input.validity.valid) {
          input.setCustomValidity("");
          input.value = range.value = session.design.params[f.key];
          paint();
          queuePreview();
          status("已恢复上次输入 · " + input.title, true);
        }
      };
      line.append(node("span", f.unit));
      paint();
      wrap.append(range);
      return wrap;
    }

    function drawRecipe() {
      const s = session, {kind, bodyModelId} = s.design;
      if (s.shownKind !== kind) {
        if (s.shownKind && $("deName").value === s.initialName) {
          s.initialName = suggestName(kind, s.parent?.design.kind === kind ? s.parent : null);
          $("deName").value = s.initialName;
        }
        s.shownKind = kind;
        s.hidden = new Set();
        s.angle = "iso";
        s.releaseFirst?.();
        s.viewer?.dispose();
        s.viewer = null;
        $("deMeasure").textContent = "";
        $("deExplode").value = 0;
        $("deExplode").style.setProperty("--pos", "0%");
        $("deSpread").textContent = "0 mm";
        $("dePartList").replaceChildren();
        $("deParams").scrollTop = 0;
        $("deInstruction").placeholder = kind === "stand" ? "比如，把底座加宽 10 mm，保持卡槽净宽不变" :
          "比如，卡壳换成 8 mm 厚，保持前后间隙和壁厚";
      }
      for (const btn of kinds) btn.setAttribute("aria-pressed", btn.dataset.kind === kind);
      $("deBodyRow").hidden = $("deParts").hidden = kind !== "assembly";
      $("deBody").value = bodyModelId || "";
      $("deSCAD").hidden = kind === "assembly";
      $("deEngine").textContent = kind === "stand" ? "本地建模　·　毫米" : "OpenSCAD　·　" + (kind === "assembly" ? "装配参考，需实物验证" : "毫米");
      const params = $("deParams"), scroll = params.scrollTop;
      params.replaceChildren();
      let group;
      for (const f of template().fields) {
        if (f.group !== group) params.append(node("h4", group = f.group));
        params.append(field(f));
      }
      params.scrollTop = scroll;
      detail();
      queuePreview(true);
    }

    function detail() {
      const {kind, params: p} = session.design;
      const box = $("deDetail");
      if (kind !== "stand") {
        box.replaceChildren(node("strong", "卡托内部净空"),
          node("div", fmt(p.slab_width + 2 * p.side_clearance) + " × " + fmt(p.slab_thickness + 2 * p.face_clearance) + " mm"),
          node("small", "净宽 × 净深，含双侧预留间隙"));
        return;
      }
      // A live YZ outline makes the narrow inclined slot legible even at low zoom.
      const w = p.depth, h = p.height, r = p.radius, b = p.bevel, t = p.tilt * Math.PI / 180;
      const c = w / 2 + 1, g = p.gap / (2 * Math.cos(t)), offset = p.slot_depth * Math.tan(t);
      const path = ['M', b,h, 'L',w-b,h,w,h-b,w,r,'A',r,r,0,0,0,w-r,0,'L',c+g,0,
        c+g-offset,p.slot_depth,c-g-offset,p.slot_depth,c-g,0,r,0,'A',r,r,0,0,0,0,r,'L',0,h-b,'Z'];
      const root = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      root.setAttribute("viewBox", [-1,-1,w+2,h+2].join(" "));
      root.setAttribute("aria-label", "卡座侧面截面示意");
      const curve = document.createElementNS(root.namespaceURI, "path");
      curve.setAttribute("d", path.join(" "));
      root.append(curve);
      const text = node("div");
      text.append(node("strong", "卡槽截面"), node("small", "槽底余厚 " + fmt(h - p.slot_depth) + " mm"));
      box.replaceChildren(text, root);
    }

    function invalidate(message = "") {
      const s = session;
      ++s.job;
      clearTimeout(s.timer);
      s.valid = false;
      s.bytes = null;
      s.waiting = false;
      $("deLoading").hidden = true;
      $("deMessage").textContent = message;
      $("deMessage").hidden = !message;
      $("deView").classList.toggle("de-stale", !!message);
      if (message) $("deMeasure").textContent = "";
      buttons();
    }
    function queuePreview(immediate = false) {
      const s = session, {kind, bodyModelId} = s.design;
      if (!s.catalog.openscad && kind !== "stand") {
        invalidate("共用卡托与装配需要本机 OpenSCAD。安装后请重新打开建模窗口。");
        return;
      }
      if (kind === "assembly" && !bodyModelId) {
        invalidate(bodies().length ? "请在左侧选择装配主体。" : "先在画布中导入二进制 STL，再点模型卡上的「装配」。");
        return;
      }
      invalidate();
      if (!s.asking) status("拖动旋转 · 滚轮缩放");
      $("deLoading").hidden = false;
      $("deLoading").textContent = kind === "stand" ? "更新预览…" : "正在计算几何体…";
      const delay = immediate ? 0 : kind === "stand" ? 48 : kind === "assembly" ? 400 : 280;
      s.timer = setTimeout(() => { s.waiting = true; preview(s); }, delay);
    }

    // Serialize expensive CAD work; discard stale responses and collapse
    // many slider events into a single trailing rebuild.
    async function preview(s) {
      if (!live(s) || s.running || !s.waiting) return;
      s.running = true;
      s.waiting = false;
      const job = s.job;
      const current = () => live(s) && s.job === job;
      const fail = message => {
        if (!live(s)) return;
        s.viewer?.dispose();
        s.viewer = null;
        invalidate(message);
      };
      try {
        s.abort = new AbortController();
        const [response] = await Promise.all([
          fetch(api + "preview", {method: "POST", headers: {"Content-Type": "application/json"},
            body: JSON.stringify(payload()), signal: s.abort.signal, redirect: "error"}),
          window.ModelCards.loadThree()
        ]);
        if (!current()) { await response.body?.cancel(); return; }
        if (!response.ok) throw Error((await response.json()).error || "未能生成预览。");
        const parts = JSON.parse(response.headers.get("X-Model-Parts"));
        const bytes = await response.arrayBuffer();
        if (!current()) return;
        const info = result => { s.info = result; };
        if (!s.viewer) {
          await new Promise((resolve, reject) => {
            let first = true;
            s.viewer = window.ModelViewer.create($("deView"), {format: "stl", bytes, parts}, {
              onInfo(result) { first = false; info(result); resolve(); },
              onError(message) {
                s.viewer = null;
                if (first) reject(Error(message)); else fail(message);
              }
            });
            // A change of template may dispose a viewer before onInfo.
            s.releaseFirst = resolve;
            s.viewer.view(s.angle);
          });
          s.releaseFirst = null;
        } else if (!await s.viewer.replaceSTL(bytes, parts)) return;
        if (!current() || !s.viewer) return;
        s.bytes = bytes;
        s.valid = true;
        $("deLoading").hidden = true;
        $("deMeasure").textContent = s.info.dimensions.map(fmt).join(" × ") + " mm　·　" +
          s.info.triangles.toLocaleString() + " 个三角面";
        $("deMeasure").title = "原位包围盒 · 宽 × 深 × 高";
        setParts(s, parts);
        buttons();
      } catch (e) {
        if (current()) invalidate(e.message);
      } finally {
        s.running = false;
        if (live(s) && s.waiting) preview(s);
      }
    }

    function setParts(s, parts) {
      const list = $("dePartList");
      list.replaceChildren();
      if (s.design.kind !== "assembly") return;
      if (!parts.some(p => !s.hidden.has(p.id))) s.hidden.clear();
      for (const part of parts) {
        const line = node("label");
        const box = node("input");
        box.type = "checkbox"; box.dataset.part = part.id;
        box.checked = !s.hidden.has(part.id);
        s.viewer.setPartVisible(part.id, box.checked);
        box.onchange = () => {
          if (!list.querySelector("input:checked")) {
            box.checked = true;
            return status("请至少保留一个可见部件。", true);
          }
          if (box.checked) s.hidden.delete(part.id); else s.hidden.add(part.id);
          s.viewer.setPartVisible(part.id, box.checked);
        };
        line.append(box, label[part.id] || part.id);
        list.append(line);
      }
      s.viewer.setExplode(+$("deExplode").value);
    }
    $("deExplode").oninput = e => {
      e.target.style.setProperty("--pos", e.target.valueAsNumber * 100 / e.target.max + "%");
      $("deSpread").textContent = e.target.value + " mm";
      session.viewer?.setExplode(+e.target.value);
    };
    for (const button of views) button.onclick = () => {
      session.angle = button.dataset.angle;
      session.viewer?.view(session.angle);
    };

    function exportMenu(show) {
      $("deFiles").hidden = !show;
      $("deExport").setAttribute("aria-expanded", show);
    }
    $("deExport").onclick = () => exportMenu($("deFiles").hidden);
    dialog.addEventListener("click", e => {
      if (!e.target.closest("#deExport")) exportMenu(false);
    });
    $("deSTL").onclick = () => {
      if (!session.valid) return;
      download((name() || template().name) + ".stl", session.bytes, "model/stl");
    };
    $("deSCAD").onclick = async () => {
      const s = session, filename = name() || template().name;
      if (!s.valid) return;
      try {
        const result = await post(api + "scad", payload());
        if (live(s)) download(filename + ".scad", result.scad, "text/plain;charset=utf-8");
      } catch (error) { if (live(s)) status(error.message, true); }
    };
    $("deJSON").onclick = () => {
      if (!session.valid) return;
      const title = name() || template().name;
      const {kind, params, schemaVersion} = session.design;
      // Portable templates never reference a project's file IDs.
      const data = {name: title, design: {schemaVersion, kind, params}};
      download(title + ".json", JSON.stringify(data, null, 2), "application/json");
    };
    $("deImport").onclick = () => $("deImportFile").click();
    $("deImportFile").onchange = async e => {
      const file = e.target.files?.[0], s = session;
      e.target.value = "";
      if (!file || !live(s)) return;
      try {
        if (file.size > 32768) throw Error();
        const {design} = JSON.parse(await file.text());
        if (!live(s)) return;
        const item = template(design.kind), values = design.params;
        if (design.schemaVersion !== 1 || !item || typeof values !== "object" || !values ||
            Object.keys(values).length !== item.fields.length ||
            !item.fields.every(f => Number.isFinite(values[f.key]) && values[f.key] >= f.min && values[f.key] <= f.max)) throw Error();
        change(recipe(item.kind, values));
        status(item.kind === "assembly" ? "已载入参数，请重新选择装配主体。" : "已载入参数，请预览并检查尺寸。");
      } catch { if (live(s)) status("请选择由画布导出的有效 JSON 参数模板。", true); }
    };

    function presetList() {
      const list = $("dePresets");
      list.replaceChildren();
      const presets = getState().modelPresets || [];
      if (!presets.length) list.append(node("small", "保存常用尺寸，方便下次复用。"));
      for (const p of presets) {
        const row = node("div", "", "de-bar de-preset");
        const use = node("button", p.name), remove = node("button", "×");
        use.title = p.name + " · " + (template(p.design.kind)?.name || "");
        use.onclick = () => {
          if (p.design.schemaVersion !== 1 || !template(p.design.kind)) return status("模板版本不匹配。", true);
          change(recipe(p.design.kind, p.design.params, p.design.bodyModelId));
          status("已套用「" + p.name + "」");
        };
        remove.title = "删除模板 " + p.name;
        remove.setAttribute("aria-label", remove.title);
        remove.onclick = () => {
          if (confirm("移除模板「" + p.name + "」？已保存的模型会保留。")) {
            write("delete-preset", {projectId: session.projectId, presetId: p.id});
          }
        };
        row.append(use, remove);
        list.append(row);
      }
    }
    function closePreset() {
      $("deNewPreset").hidden = false;
      $("dePresetForm").hidden = true;
    }
    $("deNewPreset").onclick = () => {
      $("deNewPreset").hidden = true;
      $("dePresetForm").hidden = false;
      $("dePresetName").value = name() || template().name;
      $("dePresetName").focus();
      $("dePresetName").select();
    };
    $("deCancelPreset").onclick = closePreset;
    $("dePresetForm").onsubmit = e => {
      e.preventDefault();
      if (session.valid) write("preset", {...payload(), name: $("dePresetName").value.trim()});
    };
    $("deSave").onclick = () => {
      if (!session.valid || !name()) return;
      write("create", {...payload(), name: name(), sourceNodeId: $("deSource").value || null,
        parentModelId: session.parent?.id || null});
    };
    async function write(action, body) {
      const s = session;
      if (!live(s) || s.saving) return;
      s.saving = true;
      buttons();
      status("正在保存…");
      try {
        const result = await post(api + action, body);
        await afterWrite();
        if (!live(s)) return;
        if (action === "create") {
          dialog.close();
          const key = "model:" + result.id;
          const source = result.parentModelId ? "model:" + result.parentModelId : result.sourceNodeId;
          board.comparison = null;
          if (source) board.focusGroup([source, key]); else board.focus(key);
          notify("已保存「" + result.name + "」，点「调参数」可从此版继续。");
        } else {
          closePreset();
          presetList();
          status(action === "preset" ? "模板已保存在当前项目。" : "已移除项目模板。");
        }
      } catch (e) { if (live(s)) status(e.message, true); }
      finally {
        s.saving = false;
        if (live(s)) buttons();
      }
    }

    function discardProposal() {
      $("deProposal").hidden = true;
      $("deProposal").replaceChildren();
      session.revision = (session.revision || 0) + 1;
    }
    $("deInstruction").oninput = () => { discardProposal(); buttons(); };
    $("deAttach").onchange = $("deAgent").onchange = discardProposal;
    $("deAI").onsubmit = async e => {
      e.preventDefault();
      const s = session;
      const instruction = $("deInstruction").value.trim();
      if (!s.valid || s.saving || s.asking || !instruction) return;
      discardProposal();
      const revision = s.revision;
      const sourceNodeId = $("deAttach").checked ? $("deSource").value || null : null;
      const agent = $("deAgent").value;
      s.asking = true;
      status(agent + " 正在生成调参建议…");
      buttons();
      try {
        const {params, summary} = await post(api + "propose", {...payload(), sourceNodeId, instruction, agent});
        if (!live(s)) return;
        if (s.revision !== revision || !s.valid) return status("参数或需求已变化，旧提案已忽略。");
        const box = $("deProposal");
        const changed = template().fields.filter(f => params[f.key] !== s.design.params[f.key]);
        const bar = node("div", "", "de-bar");
        const dismiss = node("button", "收起"); dismiss.type = "button"; dismiss.id = "deDismiss";
        dismiss.onclick = discardProposal;
        bar.append(node("strong", agent + " · " + changed.length + " 项调整"), node("span", "", "de-spacer"), dismiss);
        if (changed.length) {
          const apply = node("button", "应用提案", "de-primary");
          apply.id = "deApply";
          apply.type = "button";
          apply.onclick = () => {
            if (!live(s) || s.revision !== revision || !s.valid) return;
            change({...s.design, params});
            $("deInstruction").value = "";
            buttons();
            status("已应用提案，可继续微调或撤销。");
          };
          bar.append(apply);
        }
        box.replaceChildren(bar, node("p", summary));
        const changes = node("div", "", "de-deltas");
        for (const f of changed) changes.append(node("span", f.label + "　" + s.design.params[f.key] + " → " + params[f.key] + " " + f.unit));
        box.append(changes);
        box.hidden = false;
        status(changed.length ? "核对数值后再应用。原模型仍保留。" : "请补充需求或实测尺寸。");
      } catch (error) {
        if (live(s)) status(error.message, true);
      } finally {
        s.asking = false;
        if (live(s)) buttons();
      }
    };
    async function compare(model, parent) {
      const d = model.design;
      if (!d || d.kind !== parent?.design?.kind) return "";
      const fields = (await loadCatalog()).templates.find(t => t.kind === d.kind)?.fields;
      const changes = [];
      if (d.bodyModelId !== parent.design.bodyModelId) changes.push("更换主体");
      for (const [field, value] of Object.entries(d.params)) {
        const before = parent.design.params[field];
        if (value === before) continue;
        const f = fields?.find(item => item.key === field);
        if (!f) continue;
        changes.push(f.label + " " + before + " → " + value + " " + f.unit);
      }
      return changes.join(" · ");
    }
    return {open, compare};
  }
  window.ModelEditor = {create};
})();
