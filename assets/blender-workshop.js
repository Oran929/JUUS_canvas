// Blender projects are immutable snapshots. The editor keeps the input recipe,
// the last saved result and the active camera separate while making a branch.
(() => {
  "use strict";
  const api = "/api/blender/";
  const $ = id => document.getElementById("bw" + id);
  const make = (tag, text, cls) => {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    if (cls) el.className = cls;
    return el;
  };
  const fmt = value => Number(value.toFixed(2));
  const size = dims => dims.map(fmt).join(" × ") + " mm";
  const clean = value => value.trim().replace(/\.(stl|blend)$/i, "");
  const names = {body:"主体", lower:"下部", upper:"上部", cassette:"卡托"};
  const axes = ["x", "y", "z"];

  function mount() {
    const dialog = make("dialog", undefined, "glass-dialog");
    dialog.id = "blenderDialog";
    dialog.setAttribute("aria-labelledby", "bwTitle");
    // Static markup only. All project content is inserted with DOM APIs.
    dialog.innerHTML = `
      <div class="dialog-inner">
        <header class="bw-flex">
          <h2 id="bwTitle"><svg><use href="#i-layers"/></svg>Blender 工坊</h2>
          <label class="sr-only" for="bwName">新版本名称</label>
          <input id="bwName" form="bwRecipe" maxlength="60" required placeholder="新版本名称">
          <span id="bwOrigin" class="bw-clip"></span>
          <button id="bwBuild" class="bw-primary" form="bwRecipe">生成并保存</button>
          <button id="bwClose" aria-label="关闭工坊" title="返回画布"><svg><use href="#i-x"/></svg></button>
        </header>
        <div class="bw-grid">
          <form id="bwRecipe">
            <section>
              <label for="bwSource">对照设计图</label>
              <select id="bwSource"></select>
              <small id="bwRefNote">设计图只作造型参考。</small>
            </section>
            <section>
              <label for="bwBody">建模主体</label>
              <select id="bwBody"></select>
              <div id="bwShape">
                <small>按模板生成原创小精灵，设计图不会自动转成几何体。</small>
                <div id="bwSpirit"></div>
              </div>
              <div id="bwPosition" hidden>
                <small>主体沿 X、Y、Z 平移，单位 mm。</small>
                <div id="bwOffset"></div>
              </div>
            </section>
            <section>
              <label><input type="checkbox" id="bwCut"> 水平分割主体</label>
              <div id="bwCutControls" hidden>
                <div class="bw-row"><label for="bwCutZ">切面 Z</label>
                  <input type="number" required id="bwCutZ" min="-1000" max="1000" step="0.1"><span>mm</span>
                </div>
                <small id="bwCutNote"></small>
              </div>
              <small>沿装配坐标的水平面分成上下件。连接结构须另行设计。</small>
            </section>
            <section id="bwAssembly" hidden>
              <label><input type="checkbox" id="bwCassette"> 装配共用卡托</label>
              <small id="bwCadNote"></small>
              <div id="bwCassetteControls" hidden>
                <div id="bwGapFields"></div>
                <small id="bwGap"></small>
                <details><summary>卡壳与卡托尺寸</summary><div id="bwDetails"></div></details>
              </div>
            </section>
          </form>
          <section class="bw-center">
            <div class="bw-flex bw-toolbar">
              <div id="bwAngles" role="group" aria-label="模型视角">
                <button data-angle="iso" title="轴测">轴测</button><button data-angle="front" title="正视图">正</button>
                <button data-angle="left" title="左视图">左</button><button data-angle="side" title="右视图">右</button>
                <button data-angle="back" title="背视图">背</button><button data-angle="top" title="俯视图">俯</button>
              </div>
              <button id="bwCompare" aria-pressed="false"><svg><use href="#i-image"/></svg>对照</button>
            </div>
            <div id="bwStage">
              <div id="bwReference" hidden><img id="bwImage" alt="对照设计图"><span id="bwCaption"></span></div>
              <div class="bw-mesh">
                <div id="bwView" data-model-interactive></div>
                <div id="bwSketch">
                  <svg viewBox="0 0 320 280" role="img" aria-label="山眠精灵正面造型草图">
                    <defs>
                      <radialGradient id="bwBodyTone" cx=".33" cy=".28" r=".78">
                        <stop stop-color="#e7f8fa"/><stop offset=".6" stop-color="#93c5de"/><stop offset="1" stop-color="#51709d"/>
                      </radialGradient>
                      <radialGradient id="bwShadow"><stop stop-color="#030813"/><stop offset="1" stop-color="#0c1524" stop-opacity="0"/></radialGradient>
                    </defs>
                    <ellipse cx="160" cy="236" rx="134" ry="23" fill="url(#bwShadow)"/>
                    <g fill="url(#bwBodyTone)">
                      <path id="bwProfile"/>
                      <ellipse cx="114" cy="203" rx="23" ry="31" transform="rotate(-30 114 203)"/>
                      <ellipse cx="206" cy="203" rx="23" ry="31" transform="rotate(30 206 203)"/>
                    </g>
                    <g stroke="#346186" stroke-width="5" fill="none" stroke-linecap="round">
                      <path id="bwEyes"/><path d="M150 153q10 10 20 0" stroke-width="4"/>
                    </g>
                    <g fill="#ffdc97">
                      <path d="M170 94a15 15 0 1 1 -18 -18a16 16 0 0 0 18 18"/>
                      <path d="M258 59l4 10 10 4-10 4-4 10-4-10-10-4 10-4zM51 95l3 6 6 3-6 3-3 6-3-6-6-3 6-3z"/>
                      <circle cx="181" cy="82" r="3"/><circle cx="44" cy="174" r="2"/>
                    </g>
                    <path id="bwSketchCut" stroke="#ffb175" stroke-width="2" stroke-dasharray="5 3" hidden/>
                  </svg>
                  <strong>山眠 · 造型示意</strong>
                  <small>生成后可旋转查看实际模型</small>
                </div>
                <div id="bwHint" hidden></div>
              </div>
              <div id="bwLoading" role="status" hidden></div>
            </div>
            <div class="bw-readout">
              <span id="bwShown"></span>
              <span id="bwMeasure" title="宽 × 深 × 高，按装配位置测量"></span>
            </div>
            <div id="bwPieces" hidden>
              <div class="bw-flex" id="bwParts"></div>
              <label class="bw-flex">分解查看 <input id="bwExplode" type="range" min="0" max="200" value="0"><output id="bwSpread">0 mm</output></label>
            </div>
          </section>
          <aside id="bwOutput">
            <div id="bwTabs" class="bw-flex">
              <button id="bwFilesTab" aria-pressed="true">工程与打印件</button>
              <button id="bwSampleTab" aria-pressed="false">打样记录</button>
            </div>
            <div id="bwPending">
              <h3>这次将生成</h3>
              <div id="bwManifest"></div>
              <small>源工程和打印件一起保存在本机。分件后，在 Bambu Studio 里设置材料、支撑，检查切片。</small>
            </div>
            <div id="bwSaved" hidden>
              <div id="bwVersion" class="bw-clip"></div>
              <div id="bwFilesPane">
                <button id="bwContact" type="button" aria-pressed="true" hidden></button>
                <div id="bwFiles"></div>
                <small>打开应用会创建工作副本。外部修改请另存，画布保留生成时的版本。</small>
                <h3>打印前检查</h3><div id="bwChecks"></div>
              </div>
              <div id="bwSamplePane" hidden>
                <form id="bwSampleForm">
                  <label for="bwMaterial">材料</label><input id="bwMaterial" maxlength="80" placeholder="如 PLA · 浅紫">
                  <label for="bwOrientation">打印方向</label><input id="bwOrientation" maxlength="80" placeholder="如背板平放">
                  <label for="bwResult">结论</label><select id="bwResult"><option>待测</option><option>通过</option><option>需调整</option></select>
                  <label for="bwNote">验证部位与实测</label><textarea rows="4" id="bwNote" required maxlength="1000" placeholder="记录实测尺寸、抽插松紧或下一轮调整"></textarea>
                  <input type="file" id="bwSampleFile" accept=".3mf" hidden>
                  <div class="bw-flex">
                    <button type="button" id="bwPickFile" class="bw-clip" title="可附加 128 MiB 以内的 3MF 工程">＋ 添加切片工程 · 3MF</button>
                    <button type="button" id="bwClearFile" aria-label="移除待上传的工程" hidden>×</button>
                  </div>
                  <div class="bw-flex"><button id="bwSaveSample">保存打样记录</button><button id="bwResetSample" type="reset">清空</button></div>
                </form>
                <form id="bwTemplate" hidden>
                  <label for="bwTemplateName">复用已通过的卡托参数</label>
                  <small>只保存本版卡托的尺寸。请核对实测部位、材料和打印方向。</small>
                  <input id="bwTemplateName" maxlength="60" placeholder="模板名称" required>
                  <button id="bwSaveTemplate">存为卡托模板</button>
                </form>
                <div id="bwSamples"></div>
              </div>
            </div>
          </aside>
        </div>
        <footer class="bw-flex"><span id="bwEngine"></span><span id="bwStatus" role="status"></span></footer>
      </div>`;
    document.body.append(dialog);
    return dialog;
  }

  function create({board, request, post, notify, getState, getBase, afterWrite, nameFor}) {
    const dialog = mount();
    const live = s => !!s && s === session && dialog.open && s.projectId === getState().projectId;
    const status = (message, error = false) => {
      $("Status").title = $("Status").textContent = message;
      $("Status").classList.toggle("bw-error", error);
    };
    let session;
    const values = fields => Object.fromEntries(fields.map(f => [f.key, $("-" + f.key).valueAsNumber]));
    const isBody = m => m.format === "stl" && m.design?.kind !== "assembly" && !m.workshop;
    const hasCarrier = () => !!$("Body").value && $("Cassette").checked;
    const dimensions = () => axes.map(key => $("-" + key).valueAsNumber);
    function recipe() {
      const {fields, cassette} = session;
      const id = $("Body").value;
      return {bodyModelId: id || null, params: id ? {} : values(fields),
        cutZ: $("Cut").checked ? $("CutZ").valueAsNumber : null,
        offset: id ? dimensions() : [0, 0, 0],
        cassette: hasCarrier() ? values(cassette) : null};
    }
    const snapshot = () => JSON.stringify([recipe(), $("Source").value, $("Name").value]);
    const sampleDraft = () => $("Note").value.trim() || $("Orientation").value.trim() ||
      $("Material").value.trim() || $("Result").selectedIndex || $("SampleFile").files.length;
    function field(host, f, value, slider = false) {
      const wrap = make("div", "", "bw-control"), row = make("div", "", "bw-row");
      const label = make("label", f.label);
      const input = make("input");
      const {min, max, step} = f;
      Object.assign(input, {type:"number", min, max, step, value:value ?? f.default, required:true});
      label.htmlFor = input.id = "bw-" + f.key;
      input.title = f.label + " · " + min + " – " + max + " " + f.unit;
      row.append(label, input, make("span", f.unit));
      wrap.append(row);
      if (slider) {
        const range = make("input");
        Object.assign(range, {type:"range", min, max, step, value:input.value});
        range.setAttribute("aria-label", "调节" + f.label);
        input.oninput = () => { if (input.value) range.value = input.value; };
        range.oninput = () => { input.value = range.value; };
        wrap.append(range);
      }
      host.append(wrap);
    }

    function initForm(s, origin) {
      const {nodes, models = []} = getState();
      const d = origin?.design?.kind === "assembly" ? origin.design : null;
      const start = origin?.workshop?.recipe || {};
      const bodyId = start.bodyModelId ?? d?.bodyModelId ?? (origin && isBody(origin) ? origin.id : "");
      $("Source").replaceChildren(new Option("不关联设计图", ""),
        ...nodes.map(n => new Option(n.label + " · " + nameFor(n), n.id)));
      const source = origin ? origin.sourceNodeId : getBase();
      if (nodes.some(n => n.id === source)) $("Source").value = source;
      $("Body").replaceChildren(new Option("山眠 · 原创小精灵", ""),
        ...models.filter(isBody).map(m => new Option(m.name, m.id)));
      if (bodyId && !models.some(m => m.id === bodyId && isBody(m))) {
        $("Body").add(new Option("已存原件 · " + (start.bodyName || d?.bodyName || "主体"), bodyId));
      }
      $("Body").value = bodyId;
      $("Cut").checked = start.cutZ != null;
      $("CutZ").value = start.cutZ ?? (bodyId ? 30 : (start.params?.width || 80) / 4);
      $("Cassette").checked = !!(start.cassette || d);
      $("CadNote").textContent = s.openscad ? "OpenSCAD 生成独立卡托，保留原始安装位置。" : "请先安装本机 OpenSCAD。";
      for (const id of ["Spirit", "Offset", "GapFields", "Details"]) $(id).replaceChildren();
      for (const f of s.fields) field($("Spirit"), f, start.params?.[f.key], true);
      axes.forEach((key, i) => field($("Offset"),
        {key, label: key.toUpperCase(), min:-200, max:200, step:.1, unit:"mm"},
        start.offset?.[i] ?? d?.params["body_" + key] ?? 0));
      for (const f of s.cassette) {
        const brief = ["slab_thickness", "face_clearance"].includes(f.key);
        field($(brief ? "GapFields" : "Details"), f, (start.cassette || d?.params)?.[f.key]);
      }
      $("Details").parentElement.open = false;
      $("Recipe").scrollTop = 0;
      $("Output").scrollTop = 0;
      $("SampleForm").reset();
      labels(origin);
      s.paired = !!source && innerWidth >= 1140;
      reference();
    }

    function labels(origin) {
      const {models = []} = getState();
      const body = models.find(m => m.id === $("Body").value);
      const base = origin?.workshop ? clean(origin.name).replace(/ · V\d+$/, "") : body ? clean(body.name) + " · 工坊" : "山眠";
      const taken = new Set(models.map(m => clean(m.name)));
      let title = base.slice(0, 55), version = 2;
      if (origin?.workshop || taken.has(title)) {
        do { title = base.slice(0, 48) + " · V" + version++; } while (taken.has(title));
      }
      $("Name").value = session.suggestion = title;
      $("Origin").title = $("Origin").textContent = origin ? "基于 " + clean(origin.name) : "新建工程";
      $("Build").textContent = origin?.workshop ? "生成新版本" : "生成并保存";
    }

    function reference() {
      const n = getState().nodes.find(n => n.id === $("Source").value);
      $("Compare").hidden = !n;
      $("RefNote").textContent = n ? "随工程保存为参考，不进入打印件。" : "可选一张图，在 Blender 里参考造型。";
      if (n) {
        $("Image").src = n.url;
        $("Caption").textContent = n.label + " · 设计图";
      } else $("Image").removeAttribute("src");
      $("Compare").setAttribute("aria-pressed", !!n && session.paired);
      $("Reference").hidden = !(n && session.paired);
    }
    $("Source").onchange = () => { session.paired = true; reference(); };
    $("Compare").onclick = () => { session.paired = !session.paired; reference(); };

    function enabled(section, show) {
      section.hidden = !show;
      for (const el of section.querySelectorAll("input")) el.disabled = !show;
    }
    function hint(message) {
      $("Hint").textContent = message;
      $("Hint").hidden = !message;
    }
    function sketch(p, cut) {
      const ear = Math.round(Math.min(p.earHeight * 192 / (p.width || 80), 55));
      const h = 74 - ear, gap = Math.min(55, p.eyeGap * 100 / (p.width || 80));
      $("Profile").setAttribute("d", `M160 57Q180 57 197 62 Q237 ${h-16} 238 ${h}
        L245 97C281 165 281 239 160 239C39 239 39 165 75 97L82 ${h}
        Q83 ${h-16} 123 62Q140 57 160 57`);
      $("Eyes").setAttribute("d", `M${149-gap} 134q11 13 22 0M${149+gap} 134q11 13 22 0`);
      $("SketchCut").setAttribute("d", Number.isFinite(cut) ? `M40 ${239 - cut * 208 / (p.width || 80)}h240` : "");
      $("SketchCut").toggleAttribute("hidden", !Number.isFinite(cut));
    }
    function update(event) {
      const s = session;
      const imported = !!$("Body").value;
      enabled($("Shape"), !imported);
      enabled($("Position"), imported);
      enabled($("Assembly"), imported);
      enabled($("CassetteControls"), hasCarrier());
      enabled($("CutControls"), $("Cut").checked);
      const {cutZ, params, cassette, offset, bodyModelId} = recipe();
      $("CutNote").textContent = "绝对高度，橙色参考面仅辅助定位。";
      $("-eyeGap").setCustomValidity(!imported && params.eyeGap > params.width / 2 ? "眼距不能超过宽度的一半。" : "");
      if (cassette) {
        const {slab_width:w, side_clearance:x, slab_thickness:d, face_clearance:y} = cassette;
        $("Gap").textContent = [w,x,d,y].every(Number.isFinite) ? "内部净宽 × 净深　" + size([w + x * 2, d + y * 2]) : "";
      }
      const stale = s.result && snapshot() !== s.initial;
      const raw = !s.result || s.result.workshop.recipe.bodyModelId !== bodyModelId;
      const model = raw ? s.models.find(m => m.id === bodyModelId) : s.result;
      $("Sketch").hidden = !!model || imported;
      if (!model && !imported) sketch(params, cutZ);
      if (model !== s.viewModel) preview(s, model);
      const cutPreview = Number.isFinite(cutZ) && (raw || stale) && Number.isFinite(offset[2]);
      // The source STL has no draft translation. The saved mesh already includes its Z offset.
      const baseZ = model?.workshop?.recipe.offset?.[2] || 0;
      const localCut = cutPreview ? cutZ - offset[2] + baseZ : null;
      s.cutPreview = localCut;
      s.viewer?.setCutHeight(localCut);
      showContacts();
      if (s.info && !model?.workshop && Number.isFinite(localCut)) {
        const bounds = s.info.zRange.map(z => fmt(z + offset[2]));
        $("CutNote").textContent = "平移后主体 Z　" + bounds.join(" 至 ") + " mm";
      }
      $("Shown").textContent = model ? (raw ? "原始主体" : stale ? "上次生成 · 待更新" : "已保存") : "草图参考";
      $("Shown").classList.toggle("bw-warn", !!stale);
      $("Build").disabled = s.busy || !s.blender || (!!cassette && !s.openscad) || !clean($("Name").value);
      $("Build").title = !s.blender ? "需要在本机安装 Blender" : cassette && !s.openscad ? "装配需要 OpenSCAD" : "";
      $("Build").textContent = s.busy ? "处理中…" : s.result ? "生成新版本" : "生成并保存";
      if (!s.result) manifest();
      if (!s.busy && event !== "preview") status($("Build").title || (stale ? "调整尚未生成，文件和打样记录仍属于上次保存的版本。" :
        "本机生成 · 原版本和标注会保留"), !!$("Build").title);
    }
    $("Recipe").oninput = update;
    $("Name").oninput = update;
    $("Body").onchange = () => {
      const s = session;
      if (!s.result && $("Name").value === s.suggestion) labels(s.origin);
      update();
    };

    function manifest() {
      const items = ["Blender 源工程", $("Cut").checked ? "上部与下部 STL" : "主体 STL"];
      if (hasCarrier()) items.push("卡托 STL 与 SCAD");
      items.push("Bambu Studio 交接 3MF");
      $("Manifest").replaceChildren(...items.map(v => make("div", v, "bw-list-item")));
    }

    function angle(name) {
      for (const btn of $("Angles").children) btn.setAttribute("aria-pressed", btn.dataset.angle === name);
      if (name) session.viewer?.view(name);
    }
    for (const btn of $("Angles").children) btn.onclick = () => angle(btn.dataset.angle);
    $("Explode").oninput = () => {
      session.viewer?.setExplode(+$("Explode").value);
      $("Spread").textContent = $("Explode").value + " mm";
      if (Number.isFinite(session.cutPreview)) status(+$("Explode").value ?
        "分解查看已隐藏切割参考面。将分解距离归零可恢复。" : "橙色参考面仅辅助定位。");
    };
    function partControls(s, model) {
      $("Parts").replaceChildren();
      const parts = model?.workshop?.parts || [];
      $("Pieces").hidden = parts.length < 2;
      $("Explode").value = 0;
      $("Spread").textContent = "0 mm";
      for (const {key} of parts) {
        const label = make("label"), box = make("input");
        box.type = "checkbox"; box.checked = true; box.dataset.part = key;
        box.onchange = () => {
          if (!$("Parts").querySelector(":checked")) {
            box.checked = true;
            return status("请至少保留一个可见零件。", true);
          }
          s.viewer?.setPartVisible(key, box.checked);
        };
        label.append(box, names[key] || key);
        $("Parts").append(label);
      }
    }
    async function preview(s, model) {
      const ticket = s.ticket = {};
      s.viewer?.dispose();
      s.viewer = s.info = null;
      s.viewModel = model;
      $("Measure").textContent = "";
      $("Angles").hidden = !model;
      $("Pieces").hidden = true;
      hint(model ? "加载模型…" : $("Body").value ? "已存档的原件将在生成后显示。" : "");
      if (!model) return;
      const current = () => live(s) && ticket === s.ticket;
      try {
        await window.ModelCards.loadThree();
        if (!current()) return;
        s.viewer = window.ModelViewer.create($("View"), {format:"stl", url:model.url, parts:model.parts}, {
          onOrbit() { if (current()) angle(null); },
          onInfo(info) {
            if (!current()) return;
            s.info = info;
            $("Measure").textContent = size(info.dimensions) + "  ·  " + info.triangles.toLocaleString() + " 面";
            partControls(s, model);
            hint("");
            update("preview");
          },
          onError(message) { if (current()) hint(message); }
        });
        angle(model.workshop && !model.workshop.recipe.bodyModelId ? "front" : "iso");
        s.viewer.setCutHeight(s.cutPreview);
      } catch (error) { if (current()) hint(error.message); }
    }

    function link(model, file, text) {
      const a = make("a", text, "bw-download");
      const path = model.workshop.files[file];
      if (path) {
        const url = new URL(path, location.href);
        if (url.origin === location.origin) {
          a.href = url.href;
          a.download = clean(model.name) + "-" + file;
          a.dataset.file = file;
          a.title = "下载 " + a.download;
        }
      }
      return a;
    }
    function exportViews(s, model) {
      if (!s.info || !s.viewer || s.viewModel !== model) return status("请先载入已保存的模型。", true);
      try {
        const sheet = make("canvas");
        sheet.width = 2400; sheet.height = 1780;
        const g = sheet.getContext("2d");
        const title = clean(model.name);
        const text = (content,x,y,font,color,width=2000) => {
          g.fillStyle = color; g.font = font;
          g.fillText(content,x,y,width);
        };
        g.fillStyle = "#0d151f"; g.fillRect(0,0,2400,1780);
        text("JUU   /   STUDIO      +      MODEL REVIEW", 60,67,"600 24px monospace","#9be6d9");
        text(title,60,146,"600 52px sans-serif","#f0f6fc",1390);
        g.textAlign = "right";
        text("装配尺寸   ·   宽 × 深 × 高",2340,74,"26px sans-serif","#a2b6cd");
        text(size(s.info.dimensions),2340,140,"38px monospace","#e5eefa",770);
        g.textAlign = "left";
        const labels = ["正视","左视","右视","背视","俯视","轴测参考"];
        s.viewer.drawSheet((i, canvas) => {
          const x = 60 + (i % 3)*766, y = 202 + Math.floor(i/3)*744;
          g.fillStyle = "#172533"; g.fillRect(x,y,748,726);
          text("0"+(i+1),x+25,y+46,"bold 24px monospace","#88cfc8");
          text(labels[i],x+83,y+47,"500 28px sans-serif","#dceaf7");
          g.drawImage(canvas,x+6,y+70,736,640);
        });
        text("五视图采用相同比例   ·   按保存时的装配位置显示",60,1736,"26px sans-serif","#a3b9cd");
        const overlap = model.workshop.contacts.find(c => c.overlapMm3 > 0);
        g.textAlign = "right";
        text(overlap ? "装配干涉约 " + fmt(overlap.overlapMm3) + " mm³，请调整后复核" : "仅供造型复核，实际配合需打样",
          2340,1736,"26px sans-serif",overlap ? "#ff9c9e" : "#a3b9cd");
        sheet.toBlob(file => {
          if (!file) return status("导出视图失败。", true);
          const a = make("a"); a.download = title + "-五视图.png";
          a.href = URL.createObjectURL(file); a.click();
          setTimeout(() => URL.revokeObjectURL(a.href), 30000);
        });
      } catch (error) { status(error.message, true); }
    }

    function showContacts() {
      const s = session;
      if (!s?.viewer) return;
      const active = s.viewModel === s.result && $("Contact").getAttribute("aria-pressed") === "true";
      s.viewer.setContactBounds(active ? s.regions || [] : []);
    }
    $("Contact").onclick = () => {
      const visible = $("Contact").getAttribute("aria-pressed") === "true";
      $("Contact").setAttribute("aria-pressed", String(!visible));
      if (!visible) {
        $("Explode").value = 0;
        $("Explode").oninput();
        for (const box of $("Parts").querySelectorAll("input:not(:checked)")) box.click();
      }
      showContacts();
    };
    function results(s) {
      const m = s.result, w = m?.workshop;
      $("Pending").hidden = !!w;
      $("Saved").hidden = $("Tabs").hidden = !w;
      $("Files").replaceChildren();
      $("Checks").replaceChildren();
      if (!w) return;
      const conflict = w.contacts?.find(c => c.b === "cassette" && c.overlapMm3 > 0);
      s.regions = conflict?.regionsMm || [];
      $("Contact").hidden = !conflict;
      if (conflict) {
        $("Contact").textContent = "装配干涉约 " + fmt(conflict.overlapMm3) + " mm³" + (s.regions.length ? " · 红框" : "");
        $("Contact").title = "点击切换已保存版本的干涉包围框。分解或隐藏部件时自动隐藏。";
        $("Contact").setAttribute("aria-pressed", "true");
        $("Contact").disabled = !s.regions.length;
      }
      $("Version").title = $("Version").textContent = "已保存 · " + clean(m.name);
      for (const [file, app, installed] of [["scene.blend", "Blender", s.blender], ["plates.3mf", "Bambu Studio", s.bambu]]) {
        if (!w.files[file]) continue;
        const line = make("div", "", "bw-flex bw-file");
        const launch = make("button", "打开 " + app);
        launch.dataset.open = file;
        launch.disabled = !installed;
        launch.title = installed ? "在 " + app + " 中打开工作副本" : "未检测到 " + app + "，可下载文件";
        launch.onclick = () => run("正在打开工作副本…", async () => {
          const {path} = await post(api + "open", {projectId:s.projectId, modelId:m.id, file});
          return "已打开工作副本　" + path;
        });
        line.append(launch, link(m, file, "↓ " + file.split(".").at(-1).toUpperCase()));
        $("Files").append(line);
      }
      const sheet = make("button", "↓ 五视图与轴测图 PNG", "bw-download");
      sheet.id = "bwSheet";
      sheet.onclick = () => exportViews(s, m);
      $("Files").append(sheet);
      if (w.files["cassette.scad"]) $("Files").append(link(m, "cassette.scad", "↓ 卡托源文件 SCAD"));
      for (const p of w.parts) {
        const box = make("div", "", "bw-check");
        const row = make("div", "", "bw-flex");
        row.append(make("b", names[p.key] || p.name),
          make("span", p.closed ? "网格闭合" : "待修复", p.closed ? "bw-ok" : "bw-warn"),
          link(m, p.key + ".stl", "↓ STL"));
        box.append(row, make("small", size(p.dimensions) + " · " + p.triangles.toLocaleString() + " 面"));
        if (p.orientation) box.append(make("small", p.orientation));
        if (p.degenerateFaces) box.append(make("small", p.degenerateFaces + " 个退化面", "bw-warn"));
        $("Checks").append(box);
      }
      const paths = (w.contacts || []).filter(c => c.b === "slab");
      if (paths.length) {
        const count = paths.filter(c => c.intersects).length;
        $("Checks").append(make("small", "抽插抽查 " + paths.length + " 处，" + count + " 处发现表面相交。", count ? "bw-warn" : ""));
      }
      for (const warning of w.warnings || []) $("Checks").append(make("small", warning, "bw-warn"));
      $("Checks").append(make("small", w.notice || "3MF 尚未切片，请在 Bambu Studio 中核对方向、支撑和材料。"));
      $("Checks").append(make("small", "几何检查不能保证可打印。请先打样验证薄壁与配合。"));
      samples(s);
    }
    function samples(s) {
      const list = s.result.workshop.samples || [];
      $("Template").hidden = !s.result.workshop.recipe.cassette || list.at(-1)?.result !== "通过";
      $("TemplateName").value = clean(s.result.name).slice(0, 48) + " · 卡托";
      $("SampleTab").textContent = "打样记录" + (list.length ? " " + list.length : "");
      $("Samples").replaceChildren();
      for (const item of [...list].reverse()) {
        const card = make("div", "", "bw-record");
        const when = new Date(item.createdAt);
        const date = Number.isNaN(when.getTime()) ? "" : when.toLocaleString("zh-CN");
        card.append(make("b", item.result, item.result === "通过" ? "bw-ok" : "bw-warn"),
          make("small", [item.material, item.orientation, date].filter(Boolean).join(" · ")),
          make("p", item.note));
        if (item.fileUrl && item.fileName) {
          const url = new URL(item.fileUrl, location.href);
          if (url.origin === location.origin) {
            const file = make("a", "↓ " + item.fileName, "bw-download bw-clip");
            file.href = url.href;
            file.download = item.fileName;
            file.title = item.fileName;
            card.append(file);
          }
        }
        $("Samples").append(card);
      }
    }
    function tab(sample) {
      $("SamplePane").hidden = !sample;
      $("FilesPane").hidden = sample;
      $("SampleTab").setAttribute("aria-pressed", sample);
      $("FilesTab").setAttribute("aria-pressed", !sample);
      $("Output").scrollTop = 0;
    }
    $("SampleTab").onclick = () => tab(true);
    $("FilesTab").onclick = () => tab(false);

    async function run(label, fn, build = false) {
      const s = session;
      if (!live(s) || s.busy) return;
      s.busy = true;
      const started = Date.now();
      const tick = () => { $("Loading").textContent = label + "　" + Math.floor((Date.now() - started) / 1000) + " 秒"; };
      const timer = build ? setInterval(tick, 1000) : null;
      if (build) tick();
      $("Loading").hidden = !build;
      $("Recipe").inert = $("Output").inert = $("Name").readOnly = $("Close").disabled = true;
      update();
      status(label);
      let message, failed;
      try { message = await fn(); }
      catch (e) { failed = true; message = e.message; }
      finally {
        clearInterval(timer);
        s.busy = false;
        if (live(s)) {
          $("Recipe").inert = $("Output").inert = $("Name").readOnly = $("Close").disabled = false;
          $("Loading").hidden = true;
          update();
          if (message) status(message, failed);
        }
      }
    }
    $("Recipe").onsubmit = e => {
      e.preventDefault();
      const s = session;
      if ($("Build").disabled) return;
      if (sampleDraft()) {
        tab(true);
        return status("请先保存或清空当前版本的打样记录。", true);
      }
      const spec = recipe();
      const originId = s.origin?.design?.bodyModelId || s.origin?.id;
      const body = {projectId:s.projectId, name:clean($("Name").value), recipe:spec,
        sourceNodeId:$("Source").value || null,
        parentModelId:s.result?.id || (spec.bodyModelId === originId ? s.origin.id : spec.bodyModelId)};
      run("Blender 正在生成工程…", async () => {
        const model = await post(api + "create", body);
        if (!live(s)) return;
        s.result = model;
        s.created = true;
        labels(model);
        s.initial = snapshot();
        results(s);
        tab(false);
        preview(s, model);
        await afterWrite();
        return "已保存「" + clean(model.name) + "」。关闭工坊可在画布中查看。";
      }, true);
    };
    function attachment() {
      const file = $("SampleFile").files[0];
      $("PickFile").textContent = file ? file.name : "＋ 添加切片工程 · 3MF";
      $("PickFile").title = file ? file.name : "可附加 128 MiB 以内的 3MF 工程";
      $("ClearFile").hidden = !file;
    }
    $("PickFile").onclick = () => $("SampleFile").click();
    $("ClearFile").onclick = () => { $("SampleFile").value = ""; attachment(); };
    $("SampleFile").onchange = attachment;
    $("SampleForm").onreset = () => queueMicrotask(attachment);
    $("SampleForm").onsubmit = e => {
      e.preventDefault();
      const s = session;
      if (!$("Note").value.trim()) return status("请填写要验证的部位或实测结果。", true);
      const body = {projectId:s.projectId, modelId:s.result.id, material:$("Material").value,
        orientation:$("Orientation").value, note:$("Note").value, result:$("Result").value};
      const file = $("SampleFile").files[0];
      if (file && (!/\.3mf$/i.test(file.name) || !file.size || file.size > 128 * 1024 * 1024)) {
        return status("请使用非空且不超过 128 MiB 的 3MF 工程文件。", true);
      }
      run("正在保存打样记录…", async () => {
        if (file) {
          const info = await request("/api/handoff/models?projectId=" + encodeURIComponent(s.projectId),
            {method:"POST", headers:{"X-Model-Name":encodeURIComponent(file.name)}, body:file});
          body.fileId = info.id;
          body.fileName = file.name;
        }
        const m = await post(api + "sample", body);
        if (!live(s)) return;
        s.result.workshop.samples = m.workshop.samples;
        $("SampleForm").reset();
        samples(s);
        await afterWrite();
        return "打样记录已保存至「" + clean(m.name) + "」。";
      });
    };
    $("Template").onsubmit = e => {
      e.preventDefault();
      const s = session, name = $("TemplateName").value.trim();
      if (!name || $("Template").hidden) return;
      const design = {schemaVersion:1, kind:"cassette", params:s.result.workshop.recipe.cassette};
      run("正在保存卡托模板…", async () => {
        await post("/api/models/preset", {projectId:s.projectId, name, design});
        await afterWrite();
        return "已保存「" + name + "」，可在「建模」的项目模板中使用。";
      });
    };

    function close() {
      const s = session;
      if (!live(s) || s.busy) return;
      if ((s.initial !== snapshot() || sampleDraft()) && !confirm("关闭工坊并放弃未保存的调整或打样记录？已生成的版本会保留。")) return;
      dialog.close();
      if (s.created) {
        const m = s.result;
        const source = m.parentModelId ? "model:" + m.parentModelId : m.sourceNodeId;
        board.comparison = null;
        if (source) board.focusGroup([source, "model:" + m.id]); else board.focus("model:" + m.id);
        notify("已保存「" + clean(m.name) + "」，从模型卡的「工坊」继续。");
      }
    }
    $("Close").onclick = close;
    dialog.oncancel = event => { event.preventDefault(); close(); };
    dialog.onclose = () => {
      if (dialog.open) return;
      session?.viewer?.dispose();
      $("Image").removeAttribute("src");
      session = null;
    };
    async function open(origin) {
      if (document.querySelector("dialog[open]")) return;
      const {projectId} = getState();
      try {
        const [config, models] = await Promise.all([request(api + "catalog"), request("/api/models/catalog")]);
        if (document.querySelector("dialog[open]") || getState().projectId !== projectId) return;
        session?.viewer?.dispose();
        const s = session = {...config, projectId, origin, busy:false, models:getState().models || [],
          cassette:models.templates.find(t => t.kind === "cassette").fields,
          result:origin?.workshop ? origin : null};
        dialog.showModal();
        $("View").replaceChildren();
        $("Measure").textContent = "";
        $("Angles").hidden = $("Pieces").hidden = $("Loading").hidden = true;
        $("Recipe").inert = $("Output").inert = $("Name").readOnly = $("Close").disabled = false;
        $("Engine").textContent = s.blender ? "Blender · 本机" : "未检测到 Blender";
        $("Engine").classList.toggle("bw-error", !s.blender);
        hint("");
        initForm(s, origin);
        s.initial = snapshot();
        results(s);
        tab(false);
        update();
        $("Name").blur();
      } catch (e) {
        if (dialog.open) dialog.close();
        notify(e.message);
      }
    }
    return {open};
  }
  window.BlenderWorkshop = {create};
})();
