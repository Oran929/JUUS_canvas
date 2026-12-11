"use strict";

window.HandoffReview = (() => {
  const views = { front: "主视", top: "俯视", left: "左视", right: "右视", back: "背视" };
  const evidence = { inferred: "推演，待核对", visible: "原图可见", verified: "已核实" };
  const axes = { width: "总宽", depth: "总深", height: "总高" };
  const imageSizes = new Map();

  function imageSize(url) {
    if (!imageSizes.has(url)) {
      imageSizes.set(url, new Promise((resolve, reject) => {
        const img = new Image();
        img.onload = () => resolve({ width: img.naturalWidth, height: img.naturalHeight });
        img.onerror = () => { imageSizes.delete(url); reject(new Error("视图原图读取失败，请重试。")); };
        img.src = url;
      }));
    }
    return imageSizes.get(url);
  }

  function axisValue(marks, axis) {
    const name = axes[axis];
    const matches = marks.filter(m => m.kind === "dimension" && m.axis === axis);
    if (!matches.length) return { error: "缺少" + name + "标注" };
    const confirmed = matches.filter(m => m.status === "confirmed");
    const candidates = (confirmed.length ? confirmed : matches).filter(m => m.value != null);
    if (!candidates.length) return { error: name + "尚未填写数值" };
    if (candidates.some(m => !Number.isFinite(m.value) || m.value <= 0))
      return { error: name + "含无效数值，须为大于零的毫米数" };
    const value = candidates[0].value;
    if (candidates.some(m => m.value !== value)) return { error: name + "数值冲突" };
    const warning = confirmed.length && matches.some(m => m.value != null && m.value !== value)
      ? name + "另有待核对值与已确认值不一致" : "";
    return { value, confirmed: !!confirmed.length, warning };
  }

  const horizontalAxis = view => view === "left" || view === "right" ? "depth" : "width";
  const number = n => Number(n.toFixed(2)).toLocaleString("zh-CN", { maximumFractionDigits: 2 });

  function comparison(view, frame, size, marks) {
    const horizontal = horizontalAxis(view);
    const vertical = view === "top" ? "depth" : "height";
    const span = axisValue(marks, horizontal), target = axisValue(marks, vertical);
    const notes = [span.warning, target.warning].filter(Boolean);
    if (span.error) return [span.error, target.error, ...notes].filter(Boolean).join("。") + "。";
    const measured = span.value * ((frame.h * size.height) / (frame.w * size.width));
    const actual = axes[horizontal] + " " + number(span.value) + " mm，图中" + axes[vertical] + "折算约 " + number(measured) + " mm";
    if (target.error) {
      const basis = span.confirmed ? "按已确认尺寸" : "含待核对尺寸";
      return [basis + " · " + actual, target.error, ...notes].join("。") + "。";
    }
    const label = span.confirmed && target.confirmed ? "按已确认尺寸" : "含待核对尺寸";
    const difference = measured - target.value;
    const delta = (difference > 0 ? "+" : "") + number(difference) + " mm";
    return [label + " · " + actual + "，标注 " + number(target.value) + " mm（差 " + delta + "）", ...notes].join("。") + "。";
  }

  function layout(frames, sizes, marks) {
    const width = axisValue(marks, "width"), depth = axisValue(marks, "depth");
    const shared = !width.error && !depth.error;
    const boxes = {};
    let largest = 0;
    // Normalize lengths first so even large physical values can be fitted to one viewport.
    const unit = shared ? Math.max(width.value, depth.value) : 1;
    for (const role of Object.keys(views)) {
      const frame = frames[role], size = frame && sizes.get(frame.sourceNodeId);
      if (!size) continue;
      const aspect = (frame.h * size.height) / (frame.w * size.width);
      const span = horizontalAxis(role) === "depth" ? depth : width;
      const w = shared ? span.value / unit : 1;
      boxes[role] = { width: w, height: w * aspect };
      largest = Math.max(largest, w, w * aspect);
    }
    for (const [role, box] of Object.entries(boxes)) {
      const scale = 160 / (shared ? largest : Math.max(box.width, box.height));
      box.width *= scale;
      box.height *= scale;
      box.x = (200 - box.width) / 2;
      box.y = role === "top" ? (200 - box.height) / 2 : 180 - box.height;
    }
    const problems = [width.error, depth.error, width.warning, depth.warning].filter(Boolean);
    const basis = width.confirmed && depth.confirmed ? "按已确认的总宽、总深" : "按总宽、总深（含待核对值）";
    const description = shared ? basis + "统一显示比例，立面底线对齐" : "各方向独立预览";
    return { boxes, shared, description: [description, ...problems].join("。") + "。" };
  }

  function diagram(doc, role, frame, size, plan, href, reuseImage = false) {
    const create = (name, attrs) => {
      const element = doc.createElementNS("http://www.w3.org/2000/svg", name);
      for (const [key,value] of Object.entries(attrs)) element.setAttribute(key,value);
      return element;
    };
    const root = create("svg", { viewBox:"0 0 200 200", role:"img", "aria-label":views[role] + (plan.shared ? "共同比例" : "独立比例预览") });
    const bounds = [size.width * frame.x, size.height * frame.y, size.width * frame.w, size.height * frame.h];
    const clip = create("svg", { ...plan.boxes[role], viewBox:bounds.join(" "), overflow:"hidden" });
    clip.append(create(reuseImage ? "use" : "image", reuseImage ? {href} : {href,width:size.width,height:size.height}));
    root.append(clip);
    if (role !== "top") root.append(create("line",{x1:10,x2:190,y1:180,y2:180,stroke:"#447780","stroke-width":0.65}));
    return root;
  }

  function option(select, key, label) { select.add(new Option(label, key)); }

  function open({ node, nodes, save }) {
    const dialog = document.createElement("dialog");
    dialog.className = "glass-dialog ho-review";
    dialog.setAttribute("aria-label", "五视图核对");
    dialog.innerHTML = `<div class="dialog-inner"><header class="dialog-header"><h2>五视图核对</h2><button type="button" class="link-button ho-done">完成</button></header>
      <div class="ho-review-grid"><div><div class="ho-review-fields"><label>方向<select class="ho-role"></select></label>
      <label>图片<select class="ho-source"></select></label><label>该面依据<select class="ho-evidence"></select></label></div>
      <p>在图上框住该方向的产品外轮廓，贴紧四边。可拖框，也可依次点两个对角。</p>
      <div class="ho-review-stage"><img alt="所选视图原图" draggable="false"><span class="ho-box" hidden></span></div>
      <div class="ho-review-actions"><button type="button" class="primary ho-save">保存视图框</button><button type="button" class="link-button ho-delete">移除此方向</button></div>
      <p class="ho-review-msg" role="status"></p></div><aside><h3>按标注核对比例</h3><div class="ho-results"></div>
      <p>侧面按总宽或总深折算图高，俯视按总宽折算图深。结果只反映框选图的比例。</p></aside></div></div>`;
    const get = sel => dialog.querySelector(sel);
    const role = get(".ho-role"), source = get(".ho-source"), basis = get(".ho-evidence");
    for (const [id, label] of Object.entries(views)) option(role, id, label);
    for (const n of nodes) option(source, n.id, n.label + (n.variantTitle ? " · " + n.variantTitle : ""));
    for (const [id, label] of Object.entries(evidence)) option(basis, id, label);
    const picture = get(".ho-review-stage img"), stage = get(".ho-review-stage");
    const box = get(".ho-box"), message = get(".ho-review-msg");
    const saveButton = get(".ho-save"), removeButton = get(".ho-delete");
    let frames = { ...node.handoffViews }, rect, first, drag, previous, busy = false, report = 0;
    const find = id => nodes.find(n => n.id === id);
    function paint() {
      box.hidden = !rect;
      if (rect) Object.assign(box.style, { left: rect.x * 100 + "%", top: rect.y * 100 + "%", width: rect.w * 100 + "%", height: rect.h * 100 + "%" });
      saveButton.disabled = busy || !rect?.w || !rect?.h || !picture.naturalWidth;
      removeButton.disabled = busy || !previous;
    }
    function loadPicture() {
      first = drag = null;
      picture.src = find(source.value).url;
      paint();
    }
    function chooseRole() {
      previous = frames[role.value] || null;
      source.value = previous?.sourceNodeId || node.id;
      basis.value = previous?.evidence || "inferred";
      rect = previous;
      message.textContent = "";
      loadPicture();
    }
    async function results() {
      const seq = ++report, sizes = new Map();
      const sources = new Set(Object.values(frames).map(frame => frame.sourceNodeId));
      await Promise.all([...sources].map(async id => {
        const source = find(id);
        if (!source) return;
        try { sizes.set(id, await imageSize(source.url)); }
        catch { /* Report the unreadable image in its own view. */ }
      }));
      if (seq !== report) return;
      const marks = node.handoffMarks || [];
      const plan = layout(frames, sizes, marks);
      const note = document.createElement("p");
      note.textContent = plan.description;
      const rows = [note];
      for (const [id, label] of Object.entries(views)) {
        const frame = frames[id], size = frame && sizes.get(frame.sourceNodeId);
        let text = "缺少外轮廓框", preview;
        if (size) {
          text = evidence[frame.evidence] + "。 " + comparison(id, frame, size, marks);
          preview = diagram(document, id, frame, size, plan, find(frame.sourceNodeId).url);
        } else if (frame) {
          text = "原图暂时无法读取。";
        }
        const row = document.createElement("p"), btn = document.createElement("button");
        btn.type = "button"; btn.className = "link-button"; btn.textContent = label;
        btn.onclick = () => { if (!busy) { role.value = id; chooseRole(); } };
        row.append(btn, document.createTextNode(" " + text));
        if (preview) row.append(preview);
        rows.push(row);
      }
      get(".ho-results").replaceChildren(...rows);
    }
    function point(e) {
      const r = picture.getBoundingClientRect();
      const fraction = x => Math.max(0, Math.min(1, x));
      return { x: fraction((e.clientX-r.left)/r.width), y: fraction((e.clientY-r.top)/r.height) };
    }
    function corners(a,b) {
      return { x: Math.min(a.x,b.x), y: Math.min(a.y,b.y), w: Math.abs(a.x-b.x), h: Math.abs(a.y-b.y) };
    }
    stage.onpointerdown = e => {
      if (busy || !picture.naturalWidth || e.button !== 0 || drag) return;
      const p = point(e);
      drag = { id: e.pointerId, start:p, origin:first || p, wasSecond:!!first, cx:e.clientX, cy:e.clientY };
      stage.setPointerCapture(e.pointerId);
    };
    stage.onpointermove = e => {
      if (drag && drag.id === e.pointerId) { rect = corners(drag.origin,point(e)); paint(); }
    };
    stage.onpointerup = e => {
      if (!drag || drag.id !== e.pointerId) return;
      if (drag.wasSecond || Math.hypot(e.clientX-drag.cx,e.clientY-drag.cy) >= 3) {
        rect = corners(drag.origin,point(e)); first = null; message.textContent = "";
      } else {
        first = drag.start; rect = null; message.textContent = "请点另一个对角。";
      }
      drag = null; paint();
    };
    stage.onpointercancel = () => { first = drag = null; rect = previous?.sourceNodeId === source.value ? previous : null; paint(); };
    source.onchange = () => { rect = null; message.textContent = ""; loadPicture(); };
    role.onchange = chooseRole;
    picture.onload = paint;
    picture.onerror = () => { paint(); message.textContent = "所选图片无法载入。"; };
    async function apply(frame) {
      if (busy) return;
      busy = role.disabled = source.disabled = basis.disabled = true; paint();
      try {
        const res = await save(role.value, frame, previous);
        frames = res.handoffViews; chooseRole(); results(); message.textContent = frame ? "已保存，可切换方向继续。" : "已移除。";
      } catch (err) { message.textContent = err.message; }
      finally { busy = role.disabled = source.disabled = basis.disabled = false; paint(); }
    }
    saveButton.onclick = () => apply({ x:rect.x, y:rect.y, w:rect.w, h:rect.h, sourceNodeId:source.value, evidence:basis.value });
    removeButton.onclick = () => apply(null);
    get(".ho-done").onclick = () => dialog.close();
    dialog.addEventListener("close", () => dialog.remove(), { once:true });
    document.body.append(dialog); dialog.showModal(); chooseRole(); results();
  }
  return { views, axes, evidence, imageSize, comparison, layout, diagram, open };
})();
