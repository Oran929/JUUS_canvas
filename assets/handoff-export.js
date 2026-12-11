"use strict";

// Embed each source image once. SVG references let the offline file show both
// the full annotated image and the individual views cropped from that source.
window.exportCanvasHandoff = async function ({project, projectId, node, nodes, finalId, link}) {
  const review = window.HandoffReview;
  const marks = node.handoffMarks || [], frames = node.handoffViews || {};
  const sources = [...new Set([node.id, ...Object.values(frames).map(f => f.sourceNodeId), ...marks.map(m => m.sourceNodeId || node.id)])];
  const images = new Map();
  for (const [index,id] of sources.entries()) {
    const source = nodes.find(n => n.id === id);
    if (!source) throw new Error("有视图或标注找不到来源图片。");
    const response = await fetch(source.url);
    if (!response.ok) throw new Error("无法读取 " + source.label + " 的原图。");
    const blob = await response.blob();
    const data = await new Promise((resolve,reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = () => reject(new Error("图片读取失败。"));
      reader.readAsDataURL(blob);
    });
    const objectURL = URL.createObjectURL(blob);
    let size;
    try {
      const image = new Image();
      image.src = objectURL;
      await image.decode();
      size = {width:image.naturalWidth, height:image.naturalHeight};
    } finally { URL.revokeObjectURL(objectURL); }
    images.set(id, { ...size, key:"image-"+index, source, data });
  }
  const doc = document.implementation.createHTMLDocument(project + " · " + node.label + " 建模交接");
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
    svg a:target circle{stroke:#ffc23b;stroke-width:8px}pre{white-space:pre-wrap;overflow-wrap:anywhere}small{display:block;color:#555}
    @media(max-width:640px){body{padding:14px}.grid{grid-template-columns:1fr}}@media print{figure,li{break-inside:avoid}}
  `));
  const main = make("main"); doc.body.append(main);
  main.append(make("h1",node.label+" · 建模交接"),make("p",project+" · "+(finalId === node.id ? "已设为定稿" : "尚未设为定稿")+
    " · 已确认尺寸 "+marks.filter(m=>m.kind==="dimension"&&m.status==="confirmed").length+" 项"),
    anchor("在原电脑的画布中定位此版本",link()));
  const defsRoot = svg("svg",{"aria-hidden":"true",width:0,height:0,style:"position:absolute"});
  const defs = svg("defs",{}); defsRoot.append(defs); main.append(defsRoot);
  function picture(im,viewBox) {
    const pic = svg("svg",{viewBox:viewBox.join(" "),role:"img","aria-label":im.source.label+" 图纸"});
    pic.append(svg("use",{href:"#"+im.key})); return pic;
  }
  for (const im of images.values()) defs.append(svg("image",{id:im.key,href:im.data,width:im.width,height:im.height}));
  const list = make("ol");
  marks.forEach((m,i) => {
    const row = make("li"); row.id = "row-"+i;
    const kind = m.kind==="dimension" ? "尺寸" : "问题";
    const value = m.kind==="dimension" && m.value != null ? " · "+m.value+" mm" : "";
    const viewName = review.views[m.view] || ({ reference:"外观参考", bottom:"底视", section:"剖面" })[m.view];
    row.append(make("strong",m.title+value),doc.createTextNode(" · "+kind+" · "+(m.status==="confirmed"?"已确认":"待核对")+" · "+viewName+"　"),
      anchor("图上位置","#pin-"+i),doc.createTextNode(" · "),anchor("原画布",link(m.id)));
    if (m.note) row.append(make("small",m.note));
    list.append(row);
  });
  main.append(make("h2","尺寸与问题"),marks.length ? list : make("p","这一版还没有交接标注。"));
  main.append(make("h2","原图与标注"));
  for (const [id,im] of images) {
    const fig = make("figure");
    fig.append(make("figcaption",im.source.label+(id===node.id?" · 交接版本原图":" · 视图来源")));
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
  const bytes = new Blob(["<!doctype html>\n",doc.documentElement.outerHTML],{type:"text/html;charset=utf-8"});
  const address = URL.createObjectURL(bytes), a = document.createElement("a");
  a.href = address; a.download = (project+"-"+node.label+"-建模交接.html").replace(/[/\\:*?"<>|]/g,"_");
  document.body.append(a); a.click(); a.remove();
  setTimeout(()=>URL.revokeObjectURL(address),60000);
};
