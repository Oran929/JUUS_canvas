"use strict";

// Embed each source image once. SVG references let the offline file show both
// the full annotated image and the individual views cropped from that source.
window.exportCanvasHandoff = async function ({project, node, nodes, finalId, link, modelLink, sampleTarget}) {
  const review = window.HandoffReview;
  let marks = node.handoffMarks || [];
  let selected;
  if (sampleTarget) {
    const mark = marks.find(item => item.id === sampleTarget.markId);
    for (const decision of mark?.review?.decisions || []) {
      const submission = decision.submissions.find(item => item.id === sampleTarget.submissionId);
      if (submission?.samples?.length) selected = {mark, decision, submission};
    }
    if (!selected) throw new Error("未找到这张已保存的打样单，请重新打开问题。");
    marks = [mark];
  }
  const frames = selected ? {} : node.handoffViews || {};
  const sources = new Set([node.id, ...Object.values(frames).map(f => f.sourceNodeId), ...marks.map(m => m.sourceNodeId || node.id)]);
  const modelFiles = new Map();
  const downloadSlots = new Map();
  for (const mark of marks) {
    if (!mark.review) continue;
    if (!selected) {
      for (const option of mark.review.options) sources.add(option.nodeId);
    }
    for (const decision of selected ? [selected.decision] : mark.review.decisions) {
      if (decision.baseline) sources.add(decision.baseline.nodeId);
      if (decision.option) sources.add(decision.option.nodeId);
      for (const submission of selected ? [selected.submission] : decision.submissions) {
        sources.add(submission.nodeId);
        if (submission.sectionNodeId) sources.add(submission.sectionNodeId);
        if (submission.modelFileId) modelFiles.set(submission.modelFileId, submission.modelFileName);
        for (const {plan, results} of submission.samples || []) {
          if (plan.projectFileId) modelFiles.set(plan.projectFileId, plan.projectFileName);
          if (plan.meshFileId) modelFiles.set(plan.meshFileId, plan.meshFileName);
          if (plan.previewNodeId) sources.add(plan.previewNodeId);
          for (const result of results) {
            for (const id of result.photoNodeIds || []) sources.add(id);
          }
        }
      }
    }
  }
  function dataURL(blob) {
    return new Promise((resolve,reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = () => reject(new Error("交接附件读取失败。"));
      reader.readAsDataURL(blob);
    });
  }
  const images = new Map();
  for (const id of sources) {
    const source = nodes.find(n => n.id === id);
    if (!source) throw new Error("有视图或标注找不到来源图片。");
    const response = await fetch(source.url);
    if (!response.ok) throw new Error("无法读取 " + source.label + " 的原图。");
    const blob = await response.blob();
    const data = await dataURL(blob);
    const objectURL = URL.createObjectURL(blob);
    let size;
    try {
      const image = new Image();
      image.src = objectURL;
      await image.decode();
      size = {width:image.naturalWidth, height:image.naturalHeight};
    } finally { URL.revokeObjectURL(objectURL); }
    images.set(id, { ...size, key:"image-"+images.size, source, data });
  }
  const title = selected ? node.label+" · "+selected.submission.versionLabel+" 打样单" : node.label+" · 建模交接";
  const doc = document.implementation.createHTMLDocument(project+" · "+title);
  doc.documentElement.lang = "zh-CN";
  const make = (tag,text) => { const el = doc.createElement(tag); if (text !== undefined) el.textContent = text; return el; };
  const anchor = (text,href) => { const el = make("a",text); el.setAttribute("href",href); return el; };
  const svg = (tag,attrs) => {
    const el = doc.createElementNS("http://www.w3.org/2000/svg",tag);
    for (const [attr,value] of Object.entries(attrs)) el.setAttribute(attr,value);
    return el;
  };
  const charset = make("meta"); charset.setAttribute("charset","utf-8");
  const viewport = make("meta"); viewport.name = "viewport"; viewport.content = "width=device-width, initial-scale=1";
  doc.head.prepend(charset,viewport);
  doc.head.append(make("style",`
    *{box-sizing:border-box}body{max-width:1000px;margin:auto;padding:26px;color:#282c30;background:#f6f5f1;font:16px/1.6 system-ui,sans-serif}h1{line-height:1.25}h2{margin-top:1.5em}
    figure{margin:12px 0;padding:14px;background:white;border:1px solid #d9d7d0;border-radius:10px}figure>svg{display:block;width:100%;max-height:64vh}
    .grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.grid figure>svg{height:180px}a{color:#12666b}li{padding:7px}li:target{background:#fff2b9}
    .revision{margin:12px 0;padding:12px;border-left:3px solid #37757b;background:#fbfaf7}.revision h3,.revision h4{margin:8px 0}.revision time{margin-left:8px;color:#555;font-size:.9em}
    .sample-round{margin:1em 0;padding:14px 18px;border:1px solid #c7d3cf;border-radius:10px;background:white}.sample-round h3,.sample-round h4{margin:.4em 0}.sample-fields{margin:.7em 0}.sample-fields dt{color:#465b55;font-weight:600}.sample-fields dd{margin:0 0 .5em;white-space:pre-wrap;overflow-wrap:anywhere}
    .sample-round figure>svg{max-height:320px}.sample-round a{overflow-wrap:anywhere}
    .compare{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,180px),1fr));gap:8px}.compare figure{margin:4px 0;padding:8px}.compare figure>svg{height:150px}.compare figcaption{overflow-wrap:anywhere}
    svg a:target circle{stroke:#ffc23b;stroke-width:8px}pre{white-space:pre-wrap;overflow-wrap:anywhere}small{display:block;color:#555}
    @media(max-width:640px){body{padding:14px}.grid{grid-template-columns:1fr}}@media print{figure,li{break-inside:avoid}}
  `));
  const main = make("main"); doc.body.append(main);
  main.append(make("h1",title));
  if (!selected) main.append(make("p",project+" · "+(finalId === node.id ? "已设为定稿" : "尚未设为定稿")+
    " · 已确认尺寸 "+marks.filter(m=>m.kind==="dimension"&&m.status==="confirmed").length+" 项"),anchor("在原电脑的画布中定位此版本",link()));
  const defsRoot = svg("svg",{"aria-hidden":"true",width:0,height:0,style:"position:absolute"});
  const defs = svg("defs",{}); defsRoot.append(defs); main.append(defsRoot);
  function picture(im,viewBox) {
    const pic = svg("svg",{viewBox:viewBox.join(" "),role:"img","aria-label":im.source.label+" 图纸"});
    pic.append(svg("use",{href:"#"+im.key})); return pic;
  }
  for (const im of images.values()) defs.append(svg("image",{id:im.key,href:im.data,width:im.width,height:im.height}));
  function comparisonImage(nodeId, title, rect, note) {
    const im = images.get(nodeId), fig = make("figure");
    const clip = rect || {x:0,y:0,w:1,h:1};
    const bounds = [clip.x*im.width, clip.y*im.height, clip.w*im.width, clip.h*im.height];
    const pic = svg("svg",{viewBox:"0 0 "+bounds.slice(2).join(" "),role:"img","aria-label":title});
    const region = svg("svg",{viewBox:bounds.join(" "),width:bounds[2],height:bounds[3],overflow:"hidden"});
    region.append(svg("use",{href:"#"+im.key})); pic.append(region);
    const cap = make("figcaption");
    cap.append(make("strong",title), doc.createTextNode(" · "),anchor("整图","#source-"+im.key));
    if (note) cap.append(make("small",note));
    fig.append(pic,cap);
    return fig;
  }
  function fileLink(container, caption, id, name) {
    if (!id) return;
    const p = make("p");
    if (selected && !downloadSlots.has(id)) {
      p.id = "model-"+id;
      p.append(make("strong",caption+"　"));
      downloadSlots.set(id,p);
    } else {
      p.append(anchor(caption+" · "+name,"#model-"+id));
    }
    container.append(p);
  }
  function fieldList(container, fields) {
    const list = make("dl"); list.className = "sample-fields";
    for (const [label,value] of fields) {
      if (value) list.append(make("dt",label),make("dd",value));
    }
    if (list.children.length) container.append(list);
  }
  function addSamples(container, mark, submission) {
    const rounds = submission.samples || [];
    if (!rounds.length) return;
    container.append(anchor("在原电脑打开打样单",link(mark.id,submission.id)));
    for (const round of rounds.slice().reverse()) {
      const section = make("section"); section.className = "sample-round";
      const plan = round.plan, results = round.results;
      section.append(make("h3",round.label+" · "+window.HandoffSamples.verdictLabel(results.at(-1)?.verdict)));
      const previous = round.previousId && rounds.find(other => other.id === round.previousId);
      if (previous) section.append(make("small","接续盘次 · "+previous.label));
      fieldList(section,[["本盘验证范围",plan.scope],["验样方法",plan.method],["切片与开打配置",plan.setup],["预计用时与用料",plan.estimate]]);
      fileLink(section,"可重切工程 · 3MF",plan.projectFileId,plan.projectFileName);
      fileLink(section,"试片网格 · STL",plan.meshFileId,plan.meshFileName);
      if (plan.previewNodeId) section.append(comparisonImage(plan.previewNodeId,"逐层切片预览"));
      section.append(make("h4","实物回填"));
      if (!results.length) section.append(make("p","待实测，尚无实物回填记录。"));
      for (const record of results) {
        section.append(make("strong",window.HandoffSamples.verdictLabel(record.verdict)+" · "+record.at));
        fieldList(section,[["实测",record.measurements],["实物结论与意见",record.note],["确认人",record.reviewer],
          ["实际设备与材料",record.actualSetup],["实际用时与用料",record.actualUsage]]);
        if (record.photoNodeIds?.length) {
          const gallery = make("div"); gallery.className = "compare";
          for (const id of record.photoNodeIds) gallery.append(comparisonImage(id,"实物照片"));
          section.append(gallery);
        }
      }
      container.append(section);
    }
  }
  function addRevision(row, mark) {
    const flow = mark.review, group = make("section");
    group.className = "revision";
    group.append(make("h3","改法与复核 · "+window.HandoffRevision.stage(flow)));
    const crop = window.HandoffRevision.defaultRect(mark);
    const grid = make("div"); grid.className = "compare";
    if (mark.sourceNodeId && mark.sourceNodeId !== node.id) grid.append(comparisonImage(node.id,"设计依据 "+node.label));
    grid.append(comparisonImage(mark.sourceNodeId || node.id,"问题原图",crop));
    for (const option of flow.options) grid.append(comparisonImage(option.nodeId,option.title,option.rect || crop,option.note));
    group.append(grid);
    for (const [index,decision] of flow.decisions.entries()) {
      const kept = decision.optionId === "current";
      const stamp = make("time",decision.at); stamp.dateTime = decision.at;
      const heading = make("h4",(index === flow.decisions.length-1 ? "本次选择" : "此前选择")+" · "+(kept ? "保留当前" : decision.option.title));
      heading.append(stamp); group.append(heading);
      const base = decision.baseline || mark;
      const decisionCrop = window.HandoffRevision.defaultRect(base);
      const picked = make("div"); picked.className = "compare";
      picked.append(comparisonImage(base.nodeId || mark.sourceNodeId || node.id,"选择时的原图",decisionCrop));
      if (!kept) picked.append(comparisonImage(decision.option.nodeId,"选定时的改法 · "+decision.option.title,
        decision.option.rect || decisionCrop,decision.option.note));
      group.append(picked);
      for (const [i,sub] of decision.submissions.entries()) {
        const verdict = sub.result?.verdict;
        const state = verdict === "passed" ? "复核通过" : verdict === "changes" ? "已退回修改" :
          (i === decision.submissions.length-1 && index === flow.decisions.length-1 ? "待复核" : "未复核，由后续记录接替");
        group.append(make("strong","回挂 "+sub.versionLabel+" · "+state));
        const proof = make("div"); proof.className = "compare";
        proof.append(comparisonImage(sub.nodeId,sub.versionLabel+" · 改后截图",sub.rect || decisionCrop,sub.note));
        if (sub.sectionNodeId) proof.append(comparisonImage(sub.sectionNodeId,"剖面或补充证据"));
        group.append(proof);
        if (sub.modelFileId) group.append(anchor("模型文件 · "+sub.modelFileName,"#model-"+sub.modelFileId));
        if (sub.result) group.append(make("p","复核记录 · "+sub.result.at+(sub.result.note ? " · "+sub.result.note : "")));
        addSamples(group,mark,sub);
      }
    }
    row.append(group);
  }
  const list = make("ol");
  if (selected) {
    const {mark,decision,submission} = selected;
    const summary = make("section"); summary.id = "row-0";
    summary.append(make("p",project+" · "+(decision.baseline?.title || mark.title)),
      make("p","选定改法 · "+decision.option.title+"　｜　白模复核通过 · "+submission.versionLabel));
    main.append(summary);
    addSamples(main,mark,submission);
    main.append(make("h2","本单依据的白模复核记录"),make("p",submission.result.note || "复核通过"));
    fileLink(main,"已复核工作模型",submission.modelFileId,submission.modelFileName);
    const proof = make("div"); proof.className = "compare";
    proof.append(comparisonImage(decision.option.nodeId,"选定改法 · "+decision.option.title,decision.option.rect),
      comparisonImage(submission.nodeId,submission.versionLabel+" · 回挂截图",submission.rect));
    if (submission.sectionNodeId) proof.append(comparisonImage(submission.sectionNodeId,"剖面或补充证据"));
    main.append(proof);
  } else {
    marks.forEach((m,i) => {
      const row = make("li"); row.id = "row-"+i;
      const kind = m.kind==="dimension" ? "尺寸" : "问题";
      const value = m.kind==="dimension" && m.value != null ? " · "+m.value+" mm" : "";
      const viewName = review.views[m.view] || ({ reference:"外观参考", bottom:"底视", section:"剖面" })[m.view];
      row.append(make("strong",m.title+value),doc.createTextNode(" · "+kind+" · "+(m.status==="confirmed"?"已确认":"待核对")+" · "+viewName+"　"),
        anchor("图上位置","#pin-"+i),doc.createTextNode(" · "),anchor("原画布",link(m.id)));
      if (m.note) row.append(make("small",(m.kind === "question" && m.review ? "问题说明 · " : "")+m.note));
      if (m.review && (m.review.options.length || m.review.decisions.length)) addRevision(row,m);
      list.append(row);
    });
    main.append(make("h2","尺寸与问题"),marks.length ? list : make("p","这一版还没有交接标注。"));
  }
  main.append(make("h2","原图与标注"));
  for (const [id,im] of images) {
    const fig = make("figure"); fig.id = "source-"+im.key;
    fig.append(make("figcaption",im.source.label+" · "+(im.source.variantTitle || (id===node.id?"交接版本原图":"视图来源"))));
    const pic = picture(im,[0,0,im.width,im.height]);
    const radius = Math.max(1, Math.min(im.width,im.height)*0.018);
    marks.forEach((m,i) => {
      if ((m.sourceNodeId || node.id) !== id) return;
      const x = im.width*m.x, y = im.height*m.y;
      const g = svg("a",{href:"#row-"+i,id:"pin-"+i,"aria-label":m.title});
      const stroke = m.status==="confirmed"?"#147170":"#9b3c56";
      if (m.end) g.append(svg("line",{x1:x,y1:y,x2:m.end.x*im.width,y2:m.end.y*im.height,stroke,"stroke-width":radius*.25}));
      g.append(svg("circle",{cx:x,cy:y,r:radius,fill:stroke,stroke:"white","stroke-width":radius*.14}));
      const t = svg("text",{x,y,"text-anchor":"middle","dominant-baseline":"central","font-size":radius*1.35,fill:"white"});
      t.textContent = i+1; g.append(t);
      if (m.kind==="dimension" && m.value != null) {
        const left = x > im.width/2;
        const label = svg("text",{x:x+(left?-1:1)*radius*1.3,y:y-radius*.35,"font-size":radius*1.35,"text-anchor":left?"end":"start",fill:stroke,stroke:"white","stroke-width":radius*.17,"paint-order":"stroke"});
        label.textContent=m.value+" mm"; g.append(label);
      }
      pic.append(g);
    });
    fig.append(pic);
    if (im.source.generationPrompt) {
      const detail = make("details"); detail.append(make("summary","本图实际生成提示词"),make("pre",im.source.generationPrompt)); fig.append(detail);
    }
    main.append(fig);
  }
  if (!selected) {
    const layout = review.layout(frames,images,marks);
    main.append(make("h2","五视图比例核对"),make("p",layout.description+" 图中不可见的结构以待核对项为准。"));
    const grid = make("div"); grid.className = "grid"; main.append(grid);
    for (const [role,title] of Object.entries(review.views)) {
      const frame = frames[role], fig = make("figure");
      fig.append(make("strong",title)); grid.append(fig);
      if (!frame) { fig.append(make("p","缺少视图框")); continue; }
      const im = images.get(frame.sourceNodeId);
      fig.append(review.diagram(doc,role,frame,im,layout,"#"+im.key,true),
        make("figcaption",review.evidence[frame.evidence]+" · 来源 "+im.source.label),
        make("small",review.comparison(role,frame,im,marks)));
    }
  }
  if (modelFiles.size && !selected) main.append(make("h2","随包模型文件"));
  for (const [id,name] of modelFiles) {
    const response = await fetch(modelLink(id));
    if (!response.ok) throw new Error("无法导出所挂模型："+name);
    const download = anchor("下载 "+name,await dataURL(await response.blob()));
    download.download = name;
    const paragraph = downloadSlots.get(id) || make("p");
    paragraph.id = "model-"+id;
    paragraph.append(download,make("small","SHA-256 · "+id));
    if (!paragraph.parentNode) main.append(paragraph);
  }
  const bytes = new Blob(["<!doctype html>\n",doc.documentElement.outerHTML],{type:"text/html;charset=utf-8"});
  const address = URL.createObjectURL(bytes), a = document.createElement("a");
  const filename = selected ? node.label+"-"+selected.submission.versionLabel+"-打样单" : node.label+"-建模交接";
  a.href = address; a.download = (project+"-"+filename+".html").replace(/[/\\:*?"<>|]/g,"_");
  document.body.append(a); a.click(); a.remove();
  setTimeout(()=>URL.revokeObjectURL(address),60000);
};
