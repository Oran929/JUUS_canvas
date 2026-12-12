(() => {
  "use strict";

  function element(tag, text, cls) {
    const e = document.createElement(tag);
    if (text != null) e.textContent = text;
    if (cls) e.className = cls;
    return e;
  }
  function button(text, action, cls = "btn glass-pill-btn", control) {
    const b = element("button", text, cls);
    b.type = "button";
    b.onclick = action;
    if (control) b.dataset.rv = control;
    return b;
  }
  function field(title, control) {
    const label = element("label", title, "rv-field");
    label.append(control);
    return label;
  }
  function textInput(name, value, limit, multiline = false) {
    const input = element(multiline ? "textarea" : "input");
    input.value = value || ""; input.maxLength = limit; input.dataset.rv = name;
    if (multiline) input.rows = 2;
    return input;
  }
  function fullImageLink(node, label) {
    const a = element("a", label || nodeName(node), "link-button");
    a.href = node.url; a.target = "_blank"; a.rel = "noopener";
    return a;
  }
  function nodeName(n) { return n.variantTitle ? n.label + " · " + n.variantTitle : n.label; }
  function latest(review) {
    const decisions = review?.decisions || [];
    const decision = decisions[decisions.length - 1];
    const returns = decision?.submissions || [];
    return { decision, returned: returns[returns.length - 1] };
  }
  function stage(review) {
    if (!review) return "";
    const {decision, returned} = latest(review);
    if (!decision) return "待选方案";
    if (decision.optionId === "current") return "已保留原方案";
    if (!returned) return "已选方案，待回挂";
    if (!returned.result) return "新版待复核";
    return returned.result.verdict === "passed" ? "复核通过" : "已退回修改";
  }
  function selectedLabel(d) { return d.optionId === "current" ? "保留原方案" : d.option.title; }
  function sameOption(a,b) {
    return !!a && !!b && a.id === b.id && a.nodeId === b.nodeId && a.title === b.title &&
      (a.note || "") === (b.note || "") && ["x","y","w","h"].every(k => a.rect?.[k] === b.rect?.[k]);
  }
  const clamp = (v, lo, hi) => Math.max(lo,Math.min(hi,v));
  function defaultRect(mark) {
    return {x:clamp(mark.x-.16,0,.68),y:clamp(mark.y-.16,0,.68),w:.32,h:.32};
  }

  function thumbnail(node, rect, title, outline) {
    const box = element("div", null, "rv-image");
    if (!node) { box.append(element("span","图片缺失")); return box; }
    const image = new Image();
    const canvas = element("canvas");
    canvas.setAttribute("role","img"); canvas.setAttribute("aria-label",title);
    box.append(canvas);
    image.onload = () => {
      const r = rect || {x:0,y:0,w:1,h:1};
      const w = r.w*image.naturalWidth, h = r.h*image.naturalHeight;
      const scale = Math.min(1,900/Math.max(w,h));
      canvas.width = Math.max(1,Math.round(w*scale));
      canvas.height = Math.max(1,Math.round(h*scale));
      const context=canvas.getContext("2d");
      context.drawImage(image,r.x*image.naturalWidth,r.y*image.naturalHeight,w,h,0,0,canvas.width,canvas.height);
      if(outline) {
        const box=[outline.x*canvas.width,outline.y*canvas.height,outline.w*canvas.width,outline.h*canvas.height];
        context.strokeStyle="#253141";context.lineWidth=Math.max(2,canvas.width/150);
        context.strokeRect(...box);
        context.strokeStyle="#80e5f1";context.lineWidth/=2;context.strokeRect(...box);
      }
    };
    image.onerror = () => box.replaceChildren(element("span","图片读取失败"));
    image.src = node.url;
    return box;
  }

  // A frame uses the pixel coordinates of its source image, normalized to [0,1].
  function framePicker(getSource, initial) {
    const root = element("div",null,"rv-framer");
    const select = element("select");
    select.dataset.rv = "frame-mode";
    select.add(new Option("同机位，沿用问题位置","same"));
    select.add(new Option("用整张作局部图","full"));
    select.add(new Option("自定义局部范围","custom"));
    const isFull = initial && initial.x === 0 && initial.y === 0 && initial.w === 1 && initial.h === 1;
    select.value = initial ? (isFull ? "full" : "custom") : "same";
    const custom = element("div",null,"rv-crop-area");
    const stage = element("div",null,"rv-crop-stage");
    const img = new Image(); img.alt = "框选局部区域"; img.draggable = false;
    const outline = element("span",null,"rv-crop-outline"); stage.append(img,outline);
    const coords = element("div",null,"rv-coords"), fields = {};
    let rect = initial ? {...initial} : null, first = null, drag = null;
    function paint() {
      outline.hidden = !rect;
      if (rect) Object.assign(outline.style,{left:rect.x*100+"%",top:rect.y*100+"%",width:rect.w*100+"%",height:rect.h*100+"%"});
      for (const [k,input] of Object.entries(fields)) input.value = rect ? Number((rect[k]*100).toFixed(4)) : "";
    }
    for (const [k,label] of [["x","左"],["y","上"],["w","宽"],["h","高"]]) {
      const input = element("input"); input.type = "number"; input.min = "0"; input.max = "100"; input.step = "any";
      fields[k] = input;
      input.oninput = () => {
        const r = Object.fromEntries(Object.entries(fields).map(([key,i]) => [key,i.valueAsNumber/100]));
        if (Object.values(r).every(Number.isFinite) && r.w > 0 && r.h > 0 && r.x >= 0 && r.y >= 0 && r.x+r.w <= 1.000001 && r.y+r.h <= 1.000001) {
          rect = r;
          Object.assign(outline.style,{left:r.x*100+"%",top:r.y*100+"%",width:r.w*100+"%",height:r.h*100+"%"}); outline.hidden=false;
        } else { rect=null; outline.hidden=true; }
      };
      coords.append(field(label+"（%）",input));
    }
    const point = e => { const b=img.getBoundingClientRect();return {x:clamp((e.clientX-b.left)/b.width,0,1),y:clamp((e.clientY-b.top)/b.height,0,1)}; };
    const range = (a,b) => ({x:Math.min(a.x,b.x),y:Math.min(a.y,b.y),w:Math.abs(a.x-b.x),h:Math.abs(a.y-b.y)});
    stage.onpointerdown = e => {
      if (drag || !img.naturalWidth || e.button !== 0) return;
      drag={id:e.pointerId,start:point(e),cx:e.clientX,cy:e.clientY};
      stage.setPointerCapture(e.pointerId);
    };
    stage.onpointermove = e => { if (drag?.id===e.pointerId) { rect=range(first || drag.start,point(e));paint(); } };
    stage.onpointerup = e => {
      if (drag?.id!==e.pointerId) return;
      if (first || Math.hypot(e.clientX-drag.cx,e.clientY-drag.cy)>3) { rect=range(first || drag.start,point(e));first=null; }
      else { first=drag.start; rect=null; }
      drag=null; paint();
    };
    stage.onpointercancel = () => { first=drag=null; };
    function changed(reset) {
      if (reset) { rect=null;first=drag=null; }
      const src = getSource();
      custom.hidden = select.value!=="custom";
      stage.hidden = !src;
      if (!custom.hidden && src) img.src=src.url;
      paint();
    }
    custom.append(element("p","拖框或点两个对角，也可输入相对图片的百分比。"),stage,coords);
    root.append(field("对照范围",select),custom); select.onchange=()=>changed(false); changed(false);
    return {root, changed, value() {
      if (select.value==="same") return undefined;
      if (select.value==="full") return {x:0,y:0,w:1,h:1};
      if (!rect?.w || !rect?.h) throw Error("请标出自定义局部范围。");
      return rect;
    }};
  }

  function open(ctx, startAdding = false, linkedSampleId) {
    let mark=ctx.mark, busy=false, local=true, editing=false, attempt=null;
    let sampleDialog = null;
    const verdictDrafts=new Map();
    const nodes=ctx.nodes;
    const dialog=element("dialog",null,"glass-dialog rv-dialog"); dialog.id="handoffRevisionDialog";
    dialog.setAttribute("aria-labelledby","rv-title");
    dialog.innerHTML=`<div class="dialog-inner"><header class="dialog-header"><div><p class="breadcrumb" data-rv="owner"></p><h2 id="rv-title"></h2></div><button class="icon-button glass-icon" type="button" data-rv="close" aria-label="返回建模交接"><svg><use href="#i-x"></use></svg></button></header>
      <div data-rv="work"><p class="rv-note" data-rv="question"></p><div class="rv-toolbar"><h3>改法对比</h3><button type="button" class="btn glass-pill-btn" data-rv="zoom"></button><button type="button" class="primary" data-rv="add">添加改法</button></div>
      <div class="rv-gallery" data-rv="cards"></div><div data-rv="edit"></div><div data-rv="current"></div><div data-rv="history"></div></div>
      <div class="rv-message"><p aria-live="polite" role="status" data-rv="message"></p><button type="button" class="link-button" data-rv="reload" hidden>重新读取问题</button></div></div>`;
    const get=k=>dialog.querySelector('[data-rv="'+k+'"]');
    function message(text,error=false,reload=false) {
      get("message").textContent=text;get("message").classList.toggle("rv-error",error);
      get("reload").hidden = !(reload && ctx.reload);
    }
    function pending(flag) {
      busy=flag;get("work").inert=flag;get("close").disabled=flag;get("reload").disabled=flag;
      dialog.setAttribute("aria-busy",String(flag));
    }
    async function commit(action) {
      if (busy) return;
      const signature=JSON.stringify([mark.review?.version || 0,action]);
      if (attempt?.signature!==signature) attempt={signature,requestId:crypto.randomUUID()};
      pending(true);message("正在保存…");
      try {
        const next=await ctx.update(action,mark.review,attempt.requestId);
        if (!dialog.isConnected) return;
        mark=next; attempt=null; editing=false; render();
        message("已保存。");
      } catch(e) { message(e.message,true,e.httpStatus===409); }
      finally { pending(false); }
    }
    get("reload").onclick=async()=>{
      if (busy) return;
      if (editing && !confirm("重新读取会关闭本次未保存的编辑，继续读取？")) return;
      pending(true);
      try { mark=await ctx.reload();editing=false;attempt=null;render();message("已读取最新记录。"); }
      catch(e){message(e.message,true,true);}
      finally{pending(false);}
    };
    const frame = (record, baseline = mark) => local ? (record?.rect || defaultRect(baseline)) : null;
    function panel(title,nodeId,rect,note,outline) {
      const n=nodes.get(nodeId);
      const fig=element("figure",null,"rv-card");
      const caption=element("figcaption");
      caption.append(element("strong",title));
      if (note) caption.append(element("p",note));
      if (n) caption.append(fullImageLink(n,"查看整图 · "+nodeName(n)));
      fig.append(thumbnail(n,rect,title,outline),caption);
      const actions=element("div",null,"rv-actions"); fig.append(actions);
      return {fig,actions};
    }
    function renderCards() {
      const container=get("cards"), held=latest(mark.review).decision;
      container.replaceChildren();
      const sourceId=mark.sourceNodeId || ctx.owner.id;
      if (sourceId!==ctx.owner.id) {
        const base=panel("设计依据 · "+ctx.owner.label,ctx.owner.id,null);
        container.append(base.fig);
      }
      const source=panel("当前问题图",sourceId,frame(),null,local?null:defaultRect(mark));
      if (held?.optionId==="current") source.actions.append(element("strong","已保留原方案","rv-selected"));
      else source.actions.append(button("保留原方案",()=>choose("current"),"link-button","keep"));
      container.append(source.fig);
      for (const option of mark.review?.options || []) {
        const p=panel(option.title,option.nodeId,frame(option),option.note);
        p.fig.dataset.optionId=option.id;
        const same = held?.optionId===option.id && sameOption(held.option,option);
        if (same) p.actions.append(element("strong","已选方案","rv-selected"));
        else p.actions.append(button("选用此方案",()=>choose(option.id),"btn glass-pill-btn","choose"));
        p.actions.append(button("编辑",()=>showForm("option",option),"link-button","edit-option"),
          button("移除",()=>{if (!editing && confirm("移除候选「"+option.title+"」？历史选择将保留。"))void commit({action:"removeOption",optionId:option.id});},"link-button","remove-option"));
        container.append(p.fig);
      }
      const sel=get("zoom");sel.textContent=local?"看全图":"看问题局部";sel.setAttribute("aria-pressed",String(local));
    }
    function choose(optionId) {
      if (editing) return;
      void commit({action:"select",optionId});
    }
    function availableNodes() {
      for (const n of ctx.getNodes?.() || []) nodes.set(n.id,n);
      return [...nodes.values()];
    }
    function imageField(name,title,initial,changed,optional=false) {
      const wrap=element("div",null,"rv-picker");
      const select=element("select");select.dataset.rv=name;select.required=!optional;
      select.add(new Option(optional?"不附图片":"选择工程图片",""));
      for (const n of availableNodes()) select.add(new Option(nodeName(n),n.id));
      const preview=element("span");
      function updatePreview() {
        const selected=nodes.get(select.value);
        preview.replaceChildren();
        if(selected)preview.append(fullImageLink(selected,"查看所选图"));
      }
      select.value=initial || "";
      select.onchange=()=>{updatePreview();changed?.();};
      updatePreview();
      const upload=element("input"); upload.type="file";upload.accept="image/png,image/jpeg,image/webp";
      upload.hidden=true;upload.dataset.rv=name+"-file";
      const add=button("上传新图",()=>upload.click(),"btn glass-pill-btn",name+"-upload");
      upload.onchange=async()=>{
        const file=upload.files[0];if (!file || busy) return;
        pending(true);message("正在上传图片…");
        try {
          const n=await ctx.uploadImage(file);
          if (!dialog.isConnected) return;
          nodes.set(n.id,n);
          for (const picker of dialog.querySelectorAll("select[data-rv-image]")) {
            if (![...picker.options].some(o=>o.value===n.id))picker.add(new Option(nodeName(n),n.id));
          }
          select.value=n.id;updatePreview();changed?.();message("已上传 "+nodeName(n));
        } catch(e){message(e.message,true);}
        finally{upload.value="";pending(false);}
      };
      select.dataset.rvImage="";
      wrap.append(field(title,select),preview);
      if (ctx.uploadImage) wrap.append(add,upload);
      return {wrap,select};
    }
    function showForm(kind,existing) {
      if (editing || busy) return;
      editing=true;
      const form=element("form",null,"rv-form");const area=get("edit");area.replaceChildren(form);
      const title=element("h3",kind==="option"?(existing?"编辑改法":"添加改法"):"回挂新版");
      const name=textInput("name",kind==="option"?existing?.title:"",kind==="option"?240:120);
      name.required=true;
      const notes=textInput("note",existing?.note,2000,true);
      let framer;
      const picker=imageField("source",kind==="option"?"候选截图":"新版同机位截图",existing?.nodeId,()=>framer?.changed(true));
      framer=framePicker(()=>nodes.get(picker.select.value),existing?.rect);
      form.append(title,field(kind==="option"?"改法名称":"模型版本名",name),picker.wrap,framer.root,
        field(kind==="option"?"修改说明":"改动与回验说明",notes));
      let section=null,model=null;
      if (kind==="submission") {
        section=imageField("section","剖面或复核凭据",null,null,true);form.append(section.wrap);
        if (ctx.uploadModel) {
          const file=element("input");file.type="file";file.dataset.rv="model-file";
          file.accept=".blend,.step,.stp,.stl,.3mf,.obj,.igs,.iges,.fcstd,.f3d,.glb,.scad";
          const info=element("small","","rv-muted");
          const clear=button("移除附件",()=>{model=null;file.value="";info.textContent="";clear.hidden=true;},"link-button");
          clear.hidden=true;
          file.onchange=async()=>{
            const f=file.files[0];if(!f||busy)return;
            pending(true);message("正在上传模型…");model=null;info.textContent="";clear.hidden=true;
            try{model=await ctx.uploadModel(f);info.textContent=model.name;clear.hidden=false;message("模型已上传，保存后将关联到新版。");}
            catch(e){file.value="";message(e.message,true);}
            finally{pending(false);}
          };
          const attachment=element("div",null,"rv-actions");attachment.append(info,clear);
          form.append(field("附模型文件（可选）",file),attachment);
        }
      }
      const save=element("button",kind==="option"?"保存改法":"保存新版","primary");save.type="submit";save.dataset.rv="save";
      const cancel=button("取消",()=>{editing=false;render();message("");},"btn glass-pill-btn","cancel");
      const actions=element("div",null,"rv-actions");actions.append(save,cancel);form.append(actions);
      form.onsubmit=e=>{
        e.preventDefault();if(busy)return;
        const data={nodeId:picker.select.value,note:notes.value.trim()};
        if(!name.value.trim()) {name.focus();message("请填写名称。",true);return;}
        try{const rect=framer.value();if(rect)data.rect=rect;}
        catch(err){message(err.message,true);return;}
        if(!data.note)delete data.note;
        if(kind==="option") {
          // A failed attempt must keep the same id when the user retries the form.
          form.dataset.optionId ||= existing?.id || crypto.randomUUID();
          void commit({action:"putOption",option:{...data,id:form.dataset.optionId,title:name.value.trim()}});
        } else {
          if(section.select.value)data.sectionNodeId=section.select.value;
          if(model)data.modelFileId=model.id;
          void commit({action:"submit",decisionId:latest(mark.review).decision.id,submission:{...data,versionLabel:name.value.trim()}});
        }
      };
      get("add").disabled=true;get("cards").inert=true;get("current").inert=true;
      form.scrollIntoView({block:"nearest"});name.focus({preventScroll:true});
    }
    function renderReturn(record, container, baseline) {
      const card=panel("回挂 · "+record.versionLabel,record.nodeId,frame(record,baseline),record.note);
      container.append(card.fig);
      const section=nodes.get(record.sectionNodeId);
      if(section) container.append(panel("剖面或复核凭据",section.id,null).fig);
      if(record.modelFileId && ctx.modelLink) {
        const a=element("a",record.modelFileName || "下载模型","link-button");
        a.href=ctx.modelLink(record.modelFileId);a.download=record.modelFileName || "";card.actions.append(a);
      }
    }
    function openSamples(decisionId, submissionId) {
      if (busy || editing || sampleDialog?.open) return;
      async function sync(promise) {
        mark = await promise;
        render();
        return mark;
      }
      sampleDialog = window.HandoffSamples.open({
        ...ctx, mark, decisionId, submissionId,
        update: (...args) => sync(ctx.update(...args)),
        reload: ctx.reload && (() => sync(ctx.reload())),
        returnToModel: () => {
          const current=latest(mark.review);
          if (current.decision?.id === decisionId && current.returned?.id === submissionId) {
            showForm("submission");
          } else {
            message("本问题已有后续选择或回挂，请先核对当前模型版本。");
            get("current").scrollIntoView({block:"nearest"});
          }
        }
      });
    }
    function historyItem(d,isCurrent) {
      const wrap=element("div",null,"rv-history-item");
      wrap.append(element("strong",(isCurrent?"本次选择 · ":"之前选择 · ")+selectedLabel(d)));
      if(d.at)wrap.append(element("small",dateText(d.at),"rv-muted"));
      const baseline=nodes.get(d.baseline?.nodeId);
      if(baseline) {
        const position="（左起 "+Math.round(d.baseline.x*100)+"%，上起 "+Math.round(d.baseline.y*100)+"%）";
        wrap.append(fullImageLink(baseline,"选择时的问题图 · "+nodeName(baseline)+position));
      }
      if(d.option && nodes.has(d.option.nodeId))wrap.append(fullImageLink(nodes.get(d.option.nodeId),"选定时的截图"));
      if(d.option?.note)wrap.append(element("p",d.option.note));
      for(const r of d.submissions || []) {
        const row=element("div",null,"rv-history-return");
        const label=r.result?(r.result.verdict==="passed"?"复核通过":"退回修改"):"待复核";
        row.append(element("span",r.versionLabel+" · "+label));if(nodes.has(r.nodeId))row.append(fullImageLink(nodes.get(r.nodeId),"同机位截图"));
        if(r.sectionNodeId && nodes.has(r.sectionNodeId))row.append(fullImageLink(nodes.get(r.sectionNodeId),"剖面"));
        if(r.modelFileId && ctx.modelLink){const a=element("a",r.modelFileName || "模型","link-button");a.href=ctx.modelLink(r.modelFileId);a.download=r.modelFileName || "";row.append(a);}
        if(r.note)row.append(element("p",r.note));if(r.result?.note)row.append(element("p","复核意见 · "+r.result.note));
        if(r.samples?.length)row.append(button("查看打样单",()=>openSamples(d.id,r.id),"link-button","sample-history"));
        wrap.append(row);
      }
      return wrap;
    }
    function dateText(value) {
      const d=new Date(value);
      return Number.isNaN(d.getTime())?"":d.toLocaleString("zh-CN",{hour12:false});
    }
    function progress() {
      const current=get("current"),hist=get("history");current.replaceChildren();hist.replaceChildren();
      const all=mark.review?.decisions || [], {decision:d, returned:r}=latest(mark.review);
      if(!d)return;
      current.append(element("h3",stage(mark.review)+" · "+selectedLabel(d)));
      if(d.optionId!=="current") {
        const option=mark.review.options.find(item=>item.id===d.optionId);
        if(r || !sameOption(d.option,option)) {
          const baseline=d.baseline || mark;
          const grid=element("div",null,"rv-gallery");
          grid.append(panel("选定时 · "+d.option.title,d.option.nodeId,frame(d.option,baseline),d.option.note).fig);
          if(r)renderReturn(r,grid,baseline);
          current.append(grid);
        }
        if(r) {
          if(r.result?.note)current.append(element("p","复核意见 · "+r.result.note));
          if(!r.result) {
            const notes=textInput("verdict-note",verdictDrafts.get(r.id),2000,true);
            notes.oninput=()=>verdictDrafts.set(r.id,notes.value);
            const verify=verdict=>{
              if(busy||editing)return;
              const note=notes.value.trim();
              if(verdict==="changes" && !note) {message("请填写需要返改的地方。",true);notes.focus();return;}
              void commit({action:"verify",decisionId:d.id,submissionId:r.id,verdict,note});
            };
            const row=element("div",null,"rv-actions");
            row.append(button("通过复核",()=>verify("passed"),"primary","pass"),button("退回修改",()=>verify("changes"),"btn glass-pill-btn","return"));
            current.append(field("复核意见",notes),row);
          }
        }
        const nextActions=element("div",null,"rv-actions");
        if(r?.result?.verdict==="passed") {
          nextActions.append(button(r.samples?.length ? "打开打样单" : "发起打样",()=>openSamples(d.id,r.id),"primary","sample"));
        }
        nextActions.append(button(r && !r.result ? "另挂新版" : "回挂新版",()=>showForm("submission"),"btn glass-pill-btn","attach"));
        current.append(nextActions);
      }
      const history=element("details");history.dataset.rv="history-list";history.append(element("summary","选择与回传记录（"+all.length+" 次选择）"));
      for(const [i,decision] of all.entries())history.append(historyItem(decision,i===all.length-1));
      hist.append(history);
    }
    function render() {
      get("owner").textContent=nodeName(ctx.owner)+" · 白模复核";
      dialog.querySelector("h2").textContent=mark.title;
      get("question").textContent=mark.note || "";get("question").hidden=!mark.note;
      get("edit").replaceChildren();get("add").disabled=false;get("cards").inert=false;get("current").inert=false;
      renderCards();progress();
    }
    get("add").onclick=()=>showForm("option");
    get("zoom").onclick=()=>{local=!local;renderCards();progress();};
    function canClose() {return !busy && (!editing || confirm("关闭本次未保存的编辑？"));}
    get("close").onclick=()=>{if(canClose())dialog.close();};
    dialog.oncancel=e=>{if(!canClose())e.preventDefault();};
    dialog.addEventListener("close",()=>{
      if(sampleDialog?.open)sampleDialog.close();
      dialog.remove();
    },{once:true});
    document.body.append(dialog);render();dialog.showModal();
    if(startAdding)showForm("option");
    if(linkedSampleId) {
      const decision=mark.review?.decisions.find(d=>d.submissions.some(r=>r.id===linkedSampleId && r.samples?.length));
      if(decision)openSamples(decision.id,linkedSampleId);
      else message("在这条问题里找不到链接的打样单。",true);
    }
    return dialog;
  }
  window.HandoffRevision={open,stage,defaultRect};
})();
