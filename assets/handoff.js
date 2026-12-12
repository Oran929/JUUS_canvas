/* One handoff belongs to a version. Each mark identifies the image it annotates. */
(() => {
  "use strict";

  const views = { reference: "外观参考", ...window.HandoffReview.views, bottom: "底视", section: "剖面" };
  const axes = { "": "局部尺寸", ...window.HandoffReview.axes };
  const svgNS = "http://www.w3.org/2000/svg";
  let active = null;

  function element(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text != null) el.textContent = text;
    return el;
  }

  function fillSelect(select, options) {
    for (const [value, label] of Object.entries(options)) select.add(new Option(label, value));
  }

  function open(options) {
    close();
    const owner = options.node;
    const nodes = new Map([[owner.id, owner]]);
    for (const node of options.nodes || []) if (node.url) nodes.set(node.id, node);
    let source = owner;
    let marks = (owner.handoffMarks || []).slice();
    let revisionDialog = null;
    let draft = null;
    let dirty = false;
    let busy = false;
    let picking = null;
    let cursor = { x: 0.5, y: 0.5 };

    const dialog = element("dialog", "glass-dialog hf-dialog");
    dialog.id = "handoffDialog";
    dialog.setAttribute("aria-labelledby", "hf-heading");
    dialog.innerHTML = `
      <div class="dialog-inner">
        <header class="dialog-header"><h2 id="hf-heading"></h2><button type="button" class="icon-button glass-icon" data-hf="close" aria-label="关闭建模交接"><svg><use href="#i-x"></use></svg></button></header>
        <div class="hf-work">
          <section class="hf-board" aria-label="图上标注">
            <label class="hf-source">标注底图<select data-hf="source"></select></label>
            <div class="hf-viewport"><div class="hf-frame">
              <img data-hf="image" draggable="false" alt="">
              <button type="button" class="hf-hit" data-hf="hit" aria-label="图上落点，方向键移动，回车选点"></button>
              <svg class="hf-lines" data-hf="lines" viewBox="0 0 1 1" preserveAspectRatio="none" aria-hidden="true"></svg>
              <div class="hf-pins" data-hf="pins"></div>
              <i class="hf-cursor" data-hf="cursor" aria-hidden="true"></i>
            </div></div>
            <p class="hf-hint" data-hf="hint"></p>
          </section>
          <section class="hf-side" aria-label="交接清单与编辑">
            <h3>交接清单</h3>
            <div data-hf="rows" class="hf-rows"></div>
            <form class="hf-form" data-hf="form" hidden>
              <fieldset>
                <legend data-hf="editorTitle">新标注</legend>
                <div class="hf-revision" data-hf="revision-row" hidden>
                  <button type="button" class="btn glass-pill-btn" data-hf="revision">添加改法</button>
                  <span data-hf="revision-state"></span>
                </div>
                <div class="hf-pair">
                  <label>类型<select data-hf="kind"><option value="question">问题</option><option value="dimension">尺寸</option></select></label>
                  <label>状态<select data-hf="status"><option value="pending">待核对</option><option value="confirmed">已确认</option></select></label>
                </div>
                <label>部位或项目<input data-hf="title" type="text" maxlength="240" placeholder="例如：右后圆窝深度" required></label>
                <label>视图<select data-hf="view"></select></label>
                <div class="hf-pair" data-hf="dimension" hidden>
                  <label>测量项目<select data-hf="axis"></select></label>
                  <label>尺寸（mm）<input data-hf="value" type="number" step="any" min="0" placeholder="待测可留空"></label>
                </div>
                <label>说明<textarea data-hf="note" rows="2" maxlength="2000" placeholder="记录依据、要求或需要核对的细节"></textarea></label>
                <div class="hf-tools">
                  <button type="button" class="link-button" data-hf="start">重选位置</button>
                  <button type="button" class="link-button" data-hf="end" hidden>选第二个端点</button>
                  <button type="button" class="link-button" data-hf="copy" hidden>复制标注链接</button>
                  <button type="button" class="link-button hf-danger" data-hf="delete" hidden>删除</button>
                </div>
                <div class="hf-actions"><button type="submit" class="primary">保存标注</button><button type="button" class="btn glass-pill-btn" data-hf="cancel">取消</button></div>
              </fieldset>
            </form>
          </section>
        </div>
        <footer class="hf-footer">
          <p data-hf="notice" role="status" aria-live="polite"></p>
          <button type="button" class="btn glass-pill-btn" data-hf="review">核对五视图</button>
          <button type="button" class="btn glass-pill-btn" data-hf="export">导出交接包</button>
        </footer>
      </div>`;
    const get = key => dialog.querySelector('[data-hf="' + key + '"]');
    const form = get("form");
    const image = get("image");
    const hit = get("hit");
    const rows = get("rows");

    function message(text, isError = false) {
      get("notice").textContent = text;
      get("notice").classList.toggle("hf-error", isError);
    }

    function sourceOf(mark) {
      return mark.sourceNodeId || owner.id;
    }

    function resetEditor() {
      draft = null;
      dirty = false;
      picking = null;
      form.hidden = true;
    }

    function canLeaveDraft() {
      if (busy) return false;
      if (dirty) message("请先保存或取消正在编辑的标注。", true);
      return !dirty;
    }

    function setSource(node) {
      source = node;
      get("source").value = node.id;
      image.alt = node.label + " 标注底图";
      if (image.getAttribute("src") !== node.url) image.src = node.url;
      cursor = { x: 0.5, y: 0.5 };
      updateCursor();
    }

    function updateCursor() {
      const cross = get("cursor");
      cross.style.left = (cursor.x * 100) + "%";
      cross.style.top = (cursor.y * 100) + "%";
    }

    function showEditor() {
      form.hidden = !draft;
      if (!draft) return;
      for (const key of ["kind", "status", "title", "view", "axis", "value", "note"])
        get(key).value = draft[key] ?? "";
      refreshEditor();
    }

    function refreshEditor() {
      const saved = marks.some(mark => mark.id === draft.id);
      const dimension = draft.kind === "dimension";
      const hasReview = !!draft.review;
      const launch = get("revision");
      get("revision-row").hidden = dimension || !saved || !options.updateReview;
      launch.disabled = dirty || busy;
      launch.textContent = hasReview ? "对比改法与复核" : "添加改法";
      get("revision-state").textContent = window.HandoffRevision?.stage(draft.review) || "";
      get("kind").disabled = hasReview;
      get("status").disabled = hasReview;
      get("status").title = hasReview ? "状态随方案选择和复核结果更新" : "";
      get("editorTitle").textContent = saved ? "编辑标注" : "新标注";
      get("dimension").hidden = !dimension;
      get("value").disabled = !dimension;
      get("value").required = dimension && draft.status === "confirmed";
      get("end").hidden = !dimension;
      get("end").textContent = draft.end ? "重选第二端点" : "选第二个端点";
      get("copy").hidden = !saved;
      get("delete").hidden = !saved;
    }

    function focusSaved(id, fromPin = false) {
      if (!canLeaveDraft()) return;
      const mark = marks.find(item => item.id === id);
      if (!mark) {
        message("这条标注已移除。", true);
        return;
      }
      const linked = nodes.get(sourceOf(mark));
      if (!linked) {
        message("此标注关联的底图在工程中找不到。", true);
        return;
      }
      setSource(linked);
      draft = { ...mark };
      picking = null;
      dirty = false;
      showEditor();
      render();
      message("");
      const target = fromPin ? rows.querySelector('[aria-pressed="true"]') : get("pins").querySelector('[aria-pressed="true"]');
      target?.scrollIntoView({ block: "nearest", inline: "nearest" });
    }

    function summary(mark) {
      if (mark.kind === "question")
        return window.HandoffRevision?.stage(mark.review) || (mark.status === "confirmed" ? "已确认问题" : "待核对问题");
      const size = mark.value == null ? "待测" : mark.value + " mm";
      return size + " · " + (mark.status === "confirmed" ? "已确认" : "待核对");
    }

    function renderRows() {
      rows.replaceChildren();
      if (!marks.length) {
        rows.append(element("p", "hf-empty", "这版还没有尺寸或待核对问题。"));
        return;
      }
      const list = element("ol", "hf-list");
      for (const [index, mark] of marks.entries()) {
        const row = element("li");
        const button = element("button", "hf-item");
        button.type = "button";
        button.dataset.markId = mark.id;
        button.setAttribute("aria-pressed", String(draft?.id === mark.id));
        button.append(element("span", "hf-index", String(index + 1)));
        const info = element("span", "hf-item-info");
        info.append(element("strong", "", mark.title));
        const sourceName = nodes.get(sourceOf(mark))?.label || "底图缺失";
        info.append(element("small", "", [sourceName, views[mark.view], summary(mark)].join(" · ")));
        button.append(info);
        button.onclick = () => focusSaved(mark.id);
        row.append(button);
        list.append(row);
      }
      rows.append(list);
    }

    function position(el, point) {
      el.style.left = (point.x * 100) + "%";
      el.style.top = (point.y * 100) + "%";
    }

    function drawMark(mark, label) {
      const selected = draft?.id === mark.id;
      if (mark.kind === "dimension" && mark.end) {
        const line = document.createElementNS(svgNS, "line");
        line.setAttribute("x1", mark.x);
        line.setAttribute("y1", mark.y);
        line.setAttribute("x2", mark.end.x);
        line.setAttribute("y2", mark.end.y);
        line.classList.toggle("hf-selected", selected);
        get("lines").append(line);
        const end = element("i", "hf-end" + (selected ? " hf-selected" : ""));
        position(end, mark.end);
        get("pins").append(end);
      }
      if (mark.kind === "dimension" && mark.value != null) {
        const point = mark.end ? { x: (mark.x + mark.end.x) / 2, y: (mark.y + mark.end.y) / 2 } : mark;
        const caption = element("span", "hf-measure", mark.value + " mm");
        position(caption, point);
        caption.style.marginTop = point.y < .1 ? "19px" : "-19px";
        if (point.x < .1) caption.style.transform = "translateY(-50%)";
        if (point.x > .9) caption.style.transform = "translate(-100%, -50%)";
        get("pins").append(caption);
      }
      const pin = element("button", "hf-pin", label);
      position(pin, mark);
      pin.type = "button";
      pin.dataset.markId = mark.id;
      pin.setAttribute("aria-label", (mark.title || "新标注") + "，查看清单");
      pin.setAttribute("aria-pressed", String(selected));
      pin.title = mark.title || "新标注";
      pin.onclick = () => {
        if (picking) {
          placePoint({ x: mark.x, y: mark.y });
        } else if (selected) {
          const row = rows.querySelector('[aria-pressed="true"]');
          row?.scrollIntoView({ block: "nearest" });
          row?.focus({ preventScroll: true });
        } else {
          focusSaved(mark.id, true);
        }
      };
      get("pins").append(pin);
    }

    function render() {
      get("lines").replaceChildren();
      get("pins").replaceChildren();
      for (const [index, mark] of marks.entries()) {
        if (sourceOf(mark) === source.id) drawMark(mark.id === draft?.id ? draft : mark, String(index + 1));
      }
      if (draft && !marks.some(mark => mark.id === draft.id)) drawMark(draft, "+");
      renderRows();
      get("hint").textContent = picking === "end" ? "请点选这条尺寸线的第二个端点。" :
        picking === "start" ? "请在图上重新选择标注位置。" : "点击图中部位添加标注，点击编号可查看清单。";
    }

    function placePoint(point) {
      if (busy || !image.naturalWidth) return;
      if (draft && picking) {
        if (picking === "end") draft.end = point;
        else Object.assign(draft, point);
        picking = null;
      } else {
        if (!canLeaveDraft()) return;
        draft = { id: crypto.randomUUID(), kind: "question", title: "", status: "pending", view: "reference", ...point };
        if (source.id !== owner.id) draft.sourceNodeId = source.id;
      }
      dirty = true;
      showEditor();
      render();
      message("");
      get("title").focus({ preventScroll: false });
    }

    function pick(which) {
      picking = which;
      cursor = which === "end" && draft.end ? { ...draft.end } : { x: draft.x, y: draft.y };
      updateCursor();
      render();
      hit.focus({ preventScroll: true });
    }

    hit.onclick = event => {
      if (event.detail === 0) return placePoint({ ...cursor });
      const bounds = hit.getBoundingClientRect();
      const clamp = x => Math.max(0, Math.min(x, 1));
      placePoint({ x: clamp((event.clientX - bounds.left) / bounds.width), y: clamp((event.clientY - bounds.top) / bounds.height) });
    };
    hit.onkeydown = event => {
      const directions = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
      const move = directions[event.key];
      if (!move) return;
      event.preventDefault();
      const step = event.shiftKey ? 0.05 : 0.005;
      cursor.x = Math.min(1, Math.max(0, cursor.x + move[0] * step));
      cursor.y = Math.min(1, Math.max(0, cursor.y + move[1] * step));
      updateCursor();
    };

    function readForm() {
      draft.title = get("title").value;
      draft.view = get("view").value;
      draft.kind = get("kind").value;
      draft.status = get("status").value;
      draft.note = get("note").value;
      delete draft.value;
      delete draft.axis;
      if (draft.kind === "dimension") {
        if (get("axis").value) draft.axis = get("axis").value;
        if (Number.isFinite(get("value").valueAsNumber)) draft.value = get("value").valueAsNumber;
      } else {
        delete draft.end;
        if (picking === "end") picking = null;
      }
    }

    form.oninput = () => {
      dirty = true;
      readForm();
      refreshEditor();
      render();
    };
    get("start").onclick = () => pick("start");
    get("end").onclick = () => pick("end");
    get("cancel").onclick = () => { resetEditor(); render(); message(""); };
    function receiveReview(id, updated) {
      const index = marks.findIndex(item => item.id === id);
      if (index < 0 || !updated) throw Error("这条问题已移除。");
      marks[index] = updated;
      if (draft?.id === id) {
        draft = { ...updated };
        showEditor();
      }
      render();
      return updated;
    }
    function addSource(node) {
      nodes.set(node.id,node);
      if (![...get("source").options].some(o => o.value === node.id)) get("source").add(new Option(node.label,node.id));
      return node;
    }
    function openRevision(sampleId) {
      if (!canLeaveDraft() || !draft || draft.kind !== "question") return;
      const id = draft.id;
      for (const n of options.getNodes?.() || []) addSource(n);
      revisionDialog = window.HandoffRevision.open({
        owner, mark: draft, nodes, getNodes: options.getNodes,
        uploadImage: options.uploadReviewImage && (async file => addSource(await options.uploadReviewImage(file))),
        uploadModel: options.uploadReviewModel, modelLink: options.modelLink,
        sampleLink: options.link && (submissionId => options.link(id, submissionId)),
        exportSample: options.exportSample && (submissionId => options.exportSample(id, submissionId)),
        reload: options.reloadMark && (async () => {
          const latest = await options.reloadMark(id);
          for (const n of options.getNodes?.() || []) addSource(n);
          return receiveReview(id,latest);
        }),
        update: async (action, previousReview, requestId) => {
          const res = await options.updateReview(id, action, previousReview, requestId);
          if (!dialog.isConnected) throw Error("原工程已经关闭。");
          if (!Array.isArray(res.handoffMarks)) throw Error("无法读取保存后的问题。");
          marks = res.handoffMarks.slice();
          return receiveReview(id,marks.find(item => item.id === id));
        }
      }, !draft.review, sampleId);
    }
    get("revision").onclick = () => openRevision();
    get("copy").onclick = async () => {
      const url = options.link(draft.id);
      try { await navigator.clipboard.writeText(url); message("已复制此标注的本机链接。"); }
      catch { message(url); }
    };

    async function writeMark(mark, deleting) {
      if (busy) return;
      const previous = marks.find(item => item.id === mark.id) || null;
      busy = true;
      dialog.setAttribute("aria-busy", "true");
      form.querySelector("fieldset").disabled = true;
      get("source").disabled = true;
      try {
        const result = deleting ? await options.remove(mark.id, previous) : await options.save(mark, previous);
        if (!dialog.isConnected) return;
        if (Array.isArray(result?.handoffMarks)) marks = result.handoffMarks.slice();
        else if (deleting) marks = marks.filter(item => item.id !== mark.id);
        else if (previous) marks = marks.map(item => item.id === mark.id ? mark : item);
        else marks = [...marks, mark];
        resetEditor();
        render();
        busy = false;
        if (!deleting) focusSaved(mark.id);
        message(deleting ? "已删除标注。" : "已保存标注。");
      } catch (error) {
        message(error.message || String(error), true);
      } finally {
        busy = false;
        dialog.removeAttribute("aria-busy");
        form.querySelector("fieldset").disabled = false;
        get("source").disabled = false;
      }
    }

    form.onsubmit = event => {
      event.preventDefault();
      if (!draft || busy) return;
      readForm();
      const mark = { ...draft, title: draft.title.trim(), note: draft.note.trim() };
      if (!mark.title) { message("请填写标注的部位或项目。", true); get("title").focus(); return; }
      if (!mark.note) delete mark.note;
      void writeMark(mark, false);
    };
    get("delete").onclick = () => {
      if (!busy && draft && window.confirm("删除「" + draft.title + "」这条标注？")) void writeMark(draft, true);
    };
    get("source").onchange = event => {
      if (!canLeaveDraft()) { event.target.value = source.id; return; }
      resetEditor();
      setSource(nodes.get(event.target.value));
      render();
      message("");
    };
    function runAction(callback) {
      if (!canLeaveDraft()) return;
      Promise.resolve().then(callback).catch(error => message(error.message || String(error), true));
    }
    get("review").hidden = !options.reviewViews;
    get("review").onclick = () => runAction(options.reviewViews);
    get("export").hidden = !options.exportPackage;
    get("export").onclick = () => runAction(options.exportPackage);
    get("close").onclick = () => { if (!busy) dialog.close(); };
    dialog.oncancel = event => { if (busy) event.preventDefault(); };
    dialog.addEventListener("close", () => {
      if (revisionDialog?.open) revisionDialog.close();
      dialog.remove();
      if (active === dialog) active = null;
    });
    image.onerror = () => message("无法打开这张标注底图。", true);
    dialog.querySelector("h2").textContent = owner.label + " · 建模交接";
    for (const node of nodes.values()) get("source").add(new Option(node.label, node.id));
    fillSelect(get("view"), views);
    fillSelect(get("axis"), axes);
    document.body.append(dialog);
    active = dialog;
    setSource(owner);
    render();
    dialog.showModal();
    if (options.markId) {
      focusSaved(options.markId);
      if (options.sampleId && draft?.id === options.markId && draft.review) openRevision(options.sampleId);
    }
  }

  function close() {
    if (!active) return;
    active.close();
    active.remove();
    active = null;
  }

  window.CanvasHandoff = { open, close };
})();
