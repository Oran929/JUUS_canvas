(() => {
  "use strict";

  const verdicts = {pending:"待实测", passed:"实物通过", reslice:"再切一盘", remodel:"返回改模型"};
  const verdictLabel = verdict => verdicts[verdict || "pending"];
  function el(tag, text, cls) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  }
  function button(key, text, action, primary = false) {
    const b = el("button", text, primary ? "primary" : "btn glass-pill-btn");
    b.type = "button"; b.dataset.sm = key; b.onclick = action;
    return b;
  }
  function link(label, url, filename) {
    const a = el("a", label);
    a.href = url;
    if (filename) a.download = filename;
    else { a.target = "_blank"; a.rel = "noopener"; }
    return a;
  }
  function field(title, control) {
    const label = el("label", title, "rv-field");
    label.append(control);
    return label;
  }
  function textField(form, key, title, value = "", required = false) {
    const oneLine = key === "reviewer";
    const input = el(oneLine ? "input" : "textarea");
    input.maxLength = oneLine ? 120 : 2000;
    if (!oneLine) input.rows = 2;
    input.dataset.sm = key; input.value = value; input.required = required;
    form.append(field(title,input));
    return input;
  }
  function dataRow(list,title,value) {
    if (!value) return;
    const description=el("dd");
    if (typeof value === "string") description.textContent=value;
    else description.append(value);
    list.append(el("dt",title), description);
  }
  function imageName(node) {
    return node.variantTitle ? node.label+" · "+node.variantTitle : node.label;
  }
  const last = items => items?.[items.length-1];

  function open(ctx) {
    let mark = ctx.mark, selectedId, busy = false, dirty = false, attempt;
    const dialog = el("dialog",null,"glass-dialog sm-dialog");
    dialog.id = "handoffSamplesDialog";
    dialog.setAttribute("aria-labelledby","sm-title");
    dialog.innerHTML = `<div class="dialog-inner">
      <header class="dialog-header"><div><p class="breadcrumb" data-sm="source"></p><h2 id="sm-title">打样单</h2></div>
        <button type="button" class="icon-button glass-icon" data-sm="close" aria-label="返回白模复核"><svg><use href="#i-x"></use></svg></button></header>
      <div data-sm="work"><div data-sm="origin" class="sm-origin"></div>
        <div data-sm="tools" class="sm-tools"></div><div data-sm="plates" class="sm-plates"></div><div data-sm="body"></div></div>
      <div class="sm-message"><p role="status" aria-live="polite" data-sm="message"></p><button type="button" data-sm="reload" class="link-button" hidden>重新读取打样单</button></div>
    </div>`;
    const get = key => dialog.querySelector('[data-sm="'+key+'"]');
    const body = get("body");
    const decision = () => mark.review.decisions.find(d => d.id === ctx.decisionId);
    const submission = () => decision()?.submissions.find(r => r.id === ctx.submissionId);
    const plates = () => submission()?.samples || [];
    const plate = () => plates().find(p => p.id === selectedId);
    const currentVersion = () => last(mark.review.decisions)?.id === ctx.decisionId &&
      last(decision()?.submissions)?.id === ctx.submissionId;

    function message(value, error=false, reload=false) {
      get("message").textContent = value;
      get("message").classList.toggle("sm-error", error);
      get("reload").hidden = !(reload && ctx.reload);
    }
    function pending(value) {
      busy = value;
      get("work").inert = value; get("close").disabled = value; get("reload").disabled = value;
      dialog.setAttribute("aria-busy",String(value));
    }
    function abandon() { return !dirty || confirm("放弃打样单中尚未保存的内容？"); }
    get("close").onclick = () => { if (!busy && abandon()) dialog.close(); };
    dialog.oncancel = e => { if (busy || !abandon()) e.preventDefault(); };
    dialog.addEventListener("close",() => dialog.remove(),{once:true});
    get("reload").onclick = async () => {
      if (busy || !abandon()) return;
      pending(true);
      try { mark=await ctx.reload(); attempt=null; render(); message("已读取最新记录。"); }
      catch (e) { message(e.message,true,true); }
      finally { pending(false); }
    };
    function listNodes() {
      for (const n of ctx.getNodes?.() || []) ctx.nodes.set(n.id,n);
      return [...ctx.nodes.values()];
    }
    async function save(action) {
      if (busy) return;
      const signature = JSON.stringify([mark.review.version,action]);
      if (attempt?.signature !== signature) attempt={signature,id:crypto.randomUUID()};
      const requestId=attempt.id;
      pending(true); message("正在保存…");
      try {
        mark=await ctx.update({...action,decisionId:ctx.decisionId,submissionId:ctx.submissionId},mark.review,requestId);
        if (!dialog.isConnected) return;
        if (action.action==="startSample") selectedId=requestId;
        attempt=null; render(); message("已保存。");
      } catch(e) { message(e.message,true,e.httpStatus===409); }
      finally { pending(false); }
    }
    function modelFile(form, key, title, ext, initialId, initialName) {
      let id=initialId;
      const box=el("div",null,"sm-input-block");
      const input=el("input"); input.type="file"; input.accept=ext; input.dataset.sm=key+"-file";
      const value=el("div",null,"sm-links");
      function show(name) {
        value.replaceChildren();
        if (!id) return;
        value.append(link(name,ctx.modelLink(id),name),button(key+"-remove","移除",()=>{
          id=undefined; input.value=""; dirty=true; show();
        }));
      }
      input.onchange=async()=>{
        const f=input.files[0];
        if (!f || busy) return;
        if (!f.name.toLowerCase().endsWith(ext)) {input.value="";message("请选择 "+ext+" 文件。",true); return;}
        pending(true); message("正在上传"+title+"…");
        try { const saved=await ctx.uploadModel(f); id=saved.id; dirty=true; show(saved.name); message("附件已上传，保存后关联到本盘。"); }
        catch(e) { message(e.message,true); }
        finally { input.value=""; pending(false); }
      };
      box.append(field(title,input),value); form.append(box); show(initialName);
      return () => id;
    }
    function imagePicker(form,key,title,initial,multi=false) {
      let ids=[...initial];
      const box=el("div",null,"sm-input-block");
      const select=el("select"); select.dataset.sm=key;
      select.add(new Option("选择工程图片",""));
      for(const n of listNodes()) select.add(new Option(imageName(n),n.id));
      const chosen=el("div",null,"sm-selected-images");
      const file=el("input"); file.type="file"; file.accept="image/png,image/jpeg,image/webp"; file.multiple=multi;
      file.hidden=true; file.dataset.sm=key+"-file";
      function show() {
        chosen.replaceChildren();
        for(const id of ids) {
          const n=ctx.nodes.get(id);
          const row=el("div",null,"sm-links");
          row.append(n ? link(imageName(n),n.url) : el("span","图片缺失"),
            button(key+"-remove","移除",()=>{ids=ids.filter(v=>v!==id);dirty=true;show();}));
          chosen.append(row);
        }
        select.value=multi ? "" : (ids[0] || "");
      }
      function add(id) {
        if (multi) { if (!ids.includes(id)) ids.push(id); }
        else ids=[id];
        dirty=true; show();
      }
      select.onchange=()=>{ if(select.value) add(select.value); else if(!multi){ids=[];dirty=true;show();} };
      file.onchange=async()=>{
        const files=[...file.files]; if(!files.length || busy) return;
        pending(true); message("正在上传图片…");
        try{
          for(const f of files) {
            const n=await ctx.uploadImage(f); ctx.nodes.set(n.id,n);
            if(![...select.options].some(o=>o.value===n.id))select.add(new Option(imageName(n),n.id));
            add(n.id);
          }
          message("图片已上传，保存后关联到本盘。");
        }catch(e){message(e.message,true);}finally{file.value="";pending(false);}
      };
      const controls=el("div",null,"sm-picker");
      controls.append(field(title,select));
      if(ctx.uploadImage)controls.append(button(key+"-upload","上传新图",()=>file.click()),file);
      box.append(controls,chosen); form.append(box); show();
      return ()=>ids.slice();
    }
    function group(form) {
      const g=el("div",null,"sm-columns"); form.append(g); return g;
    }
    function formActions(form,key,saveLabel,submit) {
      for (const control of get("tools").querySelectorAll("button")) {
        control.disabled=true;control.title="请先保存或取消编辑";
      }
      const actions=el("div",null,"sm-actions");
      const send=el("button",saveLabel,"primary"); send.type="submit";send.dataset.sm=key;
      const cancel=button("cancel","取消",()=>{
        if (plates().length) { render(); message(""); }
        else { dirty=false; dialog.close(); }
      });
      actions.append(send,cancel);form.append(actions);
      form.oninput=()=>{dirty=true;};
      form.onsubmit=e=>{e.preventDefault();if(!busy)submit();};
    }
    function planForm(existing,previous) {
      body.replaceChildren(); dirty=false;
      // A new slice keeps the check and geometry. Its own project, path preview
      // and estimates must be chosen for this plate.
      const initial=existing?.plan || previous?.plan || {};
      const form=el("form",null,"sm-form");
      form.append(el("h3",existing ? "编辑 "+existing.label+" 打样单" : previous ? "从 "+previous.label+" 再切一盘" : "首盘交接"));
      const scope=textField(form,"scope","本盘验证范围（必填）",initial.scope,true);
      const method=textField(form,"method","验样方法与判定条件（必填）",initial.method,true);
      const settings=group(form);
      const setup=textField(settings,"setup","设备、材料与切片设置",initial.setup);
      const estimate=textField(settings,"estimate","预计用料与时长",existing?.plan.estimate);
      const files=group(form);
      const mesh=modelFile(files,"mesh","试片网格（STL）",".stl",initial.meshFileId,initial.meshFileName);
      const project=modelFile(files,"project","切片工程（3MF）",".3mf",existing?.plan.projectFileId,existing?.plan.projectFileName);
      const preview=imagePicker(form,"preview","逐层切片预览",existing?.plan.previewNodeId?[existing.plan.previewNodeId]:[]);
      formActions(form,"save-plan","保存打样单",()=>{
        const plan={scope:scope.value.trim(),method:method.value.trim(),setup:setup.value.trim(),estimate:estimate.value.trim(),
          meshFileId:mesh(),projectFileId:project(),previewNodeId:preview()[0]};
        if(!plan.scope || !plan.method) {message("请填写本盘范围和验样方法。",true);return;}
        void save(existing ? {action:"editSample",sampleId:existing.id,plan}
          : {action:"startSample",previousId:previous?.id,plan});
      });
      body.append(form);
    }
    function resultForm(p) {
      body.replaceChildren();dirty=false;
      const form=el("form",null,"sm-form");
      form.append(el("h3",p.label+" · 实物回填"),el("p",p.plan.method,"sm-tip"));
      const measurements=textField(form,"measurements","实测值、单位与量具");
      const photos=imagePicker(form,"photo","实物照片",[],true);
      const actuals=group(form);
      const actualSetup=textField(actuals,"actualSetup","实际机台、料卷与盘面");
      const actualUsage=textField(actuals,"actualUsage","实际用料与耗时");
      const conclusion=group(form);
      const verdict=el("select");verdict.dataset.sm="verdict";
      for(const [value,label] of Object.entries(verdicts))verdict.add(new Option(label,value));
      conclusion.append(field("实物结论",verdict));
      const reviewer=textField(conclusion,"reviewer","确认人");
      const note=textField(form,"note","外观、判定依据或下一步调整");
      formActions(form,"save-result","保存实物记录",()=>{
        const result={measurements:measurements.value.trim(),actualSetup:actualSetup.value.trim(),actualUsage:actualUsage.value.trim(),
          verdict:verdict.value,reviewer:reviewer.value.trim(),note:note.value.trim(),photoNodeIds:photos()};
        if(!result.measurements && !result.note && !result.photoNodeIds.length) {message("请填实测值、意见或附上实物照片。",true);return;}
        void save({action:"recordSample",sampleId:p.id,result});
      });
      body.append(form); measurements.focus({preventScroll:true});
    }
    function pictures(ids) {
      const gallery=el("div",null,"sm-images");
      for(const id of ids) {
        const n=ctx.nodes.get(id);if(!n)continue;
        const a=link(imageName(n),n.url), img=el("img");img.src=n.url;img.alt=imageName(n);
        a.replaceChildren(img,el("span",imageName(n))); gallery.append(a);
      }
      return gallery;
    }
    function resultCard(r) {
      const item=el("article",null,"sm-result");
      const time=new Date(r.at);
      item.append(el("h4",verdictLabel(r.verdict)));
      if(!Number.isNaN(time.getTime()))item.append(el("time",time.toLocaleString("zh-CN",{hour12:false})));
      const dl=el("dl",null,"sm-data");
      dataRow(dl,"确认人",r.reviewer); dataRow(dl,"实测",r.measurements); dataRow(dl,"意见",r.note);
      dataRow(dl,"实际配置",r.actualSetup); dataRow(dl,"实际用量",r.actualUsage);
      item.append(dl);
      if(r.photoNodeIds?.length)item.append(pictures(r.photoNodeIds));
      return item;
    }
    function showPlate(p) {
      const plan=p.plan, result=last(p.results);
      const parent=plates().find(s=>s.id===p.previousId);
      const header=el("div",null,"sm-section-head");
      header.append(el("h3",p.label+" · "+verdictLabel(result?.verdict)));
      if(parent)header.append(el("span","接续 "+parent.label,"sm-tip"));
      if(!result)header.append(button("edit-plan","编辑打样单",()=>planForm(p)));
      const dl=el("dl",null,"sm-data");
      dataRow(dl,"验证范围",plan.scope);dataRow(dl,"验样方法",plan.method);
      dataRow(dl,"切片设置",plan.setup);dataRow(dl,"预计用量",plan.estimate);
      if(plan.meshFileId)dataRow(dl,"试片网格",link(plan.meshFileName,ctx.modelLink(plan.meshFileId),plan.meshFileName));
      if(plan.projectFileId)dataRow(dl,"切片工程",link(plan.projectFileName,ctx.modelLink(plan.projectFileId),plan.projectFileName));
      body.append(header,dl);
      if(plan.previewNodeId)body.append(el("h4","逐层切片预览"),pictures([plan.previewNodeId]));
      if(p.results?.length) {
        body.append(el("h3","实物记录"));
        for(const r of p.results)body.append(resultCard(r));
      }
      const actions=el("div",null,"sm-actions"); body.append(actions);
      if(!result || result.verdict==="pending")actions.append(button("record","回填实物结果",()=>resultForm(p),true));
      if(p===last(plates()) && result?.verdict==="reslice" && currentVersion()) {
        actions.append(button("reslice","同版再切一盘",()=>planForm(null,p),true));
      }
      if(result?.verdict==="remodel") actions.append(button("remodel","回原问题改模型",()=>{
        dialog.close();ctx.returnToModel();
      },true));
    }
    function render() {
      dirty=false;
      const sub=submission(),d=decision();
      body.replaceChildren();get("origin").replaceChildren();get("plates").replaceChildren();get("tools").replaceChildren();
      if(!sub || sub.result?.verdict!=="passed"){message("找不到这份通过复核的回挂版本。",true);return;}
      get("source").textContent=ctx.owner.label+" · "+(d.baseline?.title || mark.title);
      const origin=get("origin");
      origin.append(el("strong","回挂版本 · "+sub.versionLabel));
      if(d.option)origin.append(el("span","选定改法 · "+d.option.title));
      if(!currentVersion())origin.append(el("span","本问题已有后续选择或回挂","sm-tip"));
      if(sub.modelFileId)origin.append(link("取回复核模型 · "+sub.modelFileName,ctx.modelLink(sub.modelFileId),sub.modelFileName));
      const shot=ctx.nodes.get(sub.nodeId),section=ctx.nodes.get(sub.sectionNodeId);
      if(shot)origin.append(link("回挂截图",shot.url));if(section)origin.append(link("复核剖面",section.url));
      if(!plates().length){if(currentVersion())planForm();else message("此版本尚未建立打样单。");return;}
      if(!plate())selectedId=last(plates()).id;
      if(ctx.sampleLink)get("tools").append(button("copy","复制打样单链接",async()=>{
        const url=ctx.sampleLink(ctx.submissionId);
        try{await navigator.clipboard.writeText(url);message("打样单链接已复制。");}catch{message(url);}
      }));
      if(ctx.exportSample)get("tools").append(button("export","导出打样单",async()=>{
        if(busy)return; pending(true);message("正在收集盘文件与图片…");
        try{await ctx.exportSample(ctx.submissionId);message("离线打样单已导出。");}
        catch(e){message(e.message,true);}finally{pending(false);}
      }));
      if (plates().length>1) {
        for(const item of plates()) {
          const b=button("plate",item.label+" · "+verdictLabel(last(item.results)?.verdict),()=>{
            if (item.id!==selectedId && abandon()) {selectedId=item.id;render();message("");}
          });
          b.dataset.plateId=item.id;b.setAttribute("aria-pressed",String(item.id===selectedId));get("plates").append(b);
        }
      }
      showPlate(plate());
    }
    document.body.append(dialog);render();dialog.showModal();
    return dialog;
  }
  window.HandoffSamples={open,verdictLabel};
})();
