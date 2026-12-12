"use strict";

const $ = (id) => document.getElementById(id);
const shortcutModifier = /Mac/i.test(navigator.platform) ? "⌘" : "Ctrl+";
$("agentShortcut").textContent = shortcutModifier + "K";
$("create").title = "发送给当前助手 (" + shortcutModifier + "Enter)";
$("instruction").placeholder = "描述想法或修改方向，" + shortcutModifier + "Enter 发送…";
const names = { A: "安坐狐狸", B: "眯眼狐狸" };
const originalFiles = { A: "fox_test_001.png", B: "fox_test_002.png" };
const statusNames = { pending: "等待出图", completed: "已回填", cancelled: "已取消" };
const defaultAgents = ["Codex", "Antigravity"];
const imageLabel = agent => ({ Codex: "OpenAI", Antigravity: "Nano Banana" })[agent] || agent;
const requestAgent = payload => payload.mode === "image" ? payload.imageAgent || payload.agent : payload.agent;
const draftPrefix = "juu:fox-canvas:chat:3:";
const migratedKey = "juu:fox-canvas:chat:legacy-owner";
const panelKey = "juu:fox-canvas:agent-open:1";
const projectDrafts = new Map();
const emptyDraft = projectId => ({ projectId, baseId: null, references: [], sketch: null, sketchesByBase: {},
  agent: "Codex", imageAgent: "Codex", skill: "auto", messages: {}, outbox: {} });
let draft = emptyDraft(null);
const sendKey = (agent, projectId = draft.projectId) => projectId + "/" + agent;

function readStored(key) {
  try { return JSON.parse(localStorage.getItem(key)); } catch { return null; }
}

function legacyDraft(snapshot) {
  if (readStored(migratedKey)) return null;
  const old = readStored("juu:fox-canvas:chat:2") || readStored("juu:fox-canvas:draft:1");
  if (!old) return null;
  const singleProject = snapshot.projects.length === 1;
  const hasNode = id => !!id && snapshot.nodes.some(n => n.id === id);
  // Old drafts had no project ID. Recover their selection only in its owning project.
  if (!(singleProject || hasNode(old.baseId) || (!old.baseId && snapshot.projectId === "default"))) return null;
  const agent = old.agent || "Codex";
  const messages = { ...old.messages };
  const outbox = {};
  if (old.instruction && !messages[agent]) messages[agent] = old.instruction;
  for (const [name, message] of Object.entries(old.outbox || {})) {
    if (singleProject || hasNode(message.baseId) || snapshot.turns.some(t => t.id === message.id)) {
      outbox[name] = { ...message, projectId: snapshot.projectId };
    } else if (!messages[name]) {
      // Keep unassigned legacy text editable without replaying it in a different project.
      messages[name] = message.text;
    }
  }
  return { ...emptyDraft(snapshot.projectId), agent, imageAgent: agent, baseId: old.baseId, references: StudioBoard.referencesFor(old), messages, outbox };
}

function activateDraft(snapshot) {
  const projectId = snapshot.projectId;
  if (draft.projectId === projectId) return;
  const previous = draft;
  let next = projectDrafts.get(projectId);
  if (!next) {
    const saved = readStored(draftPrefix + projectId);
    const migrated = saved ? null : legacyDraft(snapshot);
    const stored = saved || migrated;
    next = { ...emptyDraft(projectId), ...stored, references: StudioBoard.referencesFor(stored), projectId };
    // Existing projects used one provider for both tasks. Split the preference only once.
    if (!stored?.imageAgent) next.imageAgent = next.agent;
    delete next.reference;
    delete next.placement;
    projectDrafts.set(projectId, next);
    if (migrated && saveDraft(next)) {
      try { localStorage.setItem(migratedKey, JSON.stringify(projectId)); } catch {}
    }
  }
  // Input entered before the very first snapshot belongs to the first opened project.
  if (!previous.projectId && Object.keys(previous.messages).length) {
    Object.assign(next.messages, previous.messages);
    next.agent = previous.agent;
    next.imageAgent = previous.imageAgent;
    next.skill = previous.skill;
    saveDraft(next);
  }
  draft = next;
  $("instruction").value = draft.messages[draft.agent] || "";
}

// Floating right-side Agent popup open/collapsed state
let agentOpen = window.innerWidth >= 1040;
try {
  const savedPanel = localStorage.getItem(panelKey);
  if (savedPanel === "true" || savedPanel === "false") {
    agentOpen = savedPanel === "true";
  }
} catch {}

const sending = new Set();
const sendErrors = {};
let state = { projectId: "default", project: "正在打开…", projects: [], nodes: [], deletedNodes: {}, tasks: [], finalId: null, turns: [], providers: {} };
let mode = "select", activeTask = null, online = false;
let renamingProject = false, projectMenuOpen = false, agentMenuOpen = false;
let logSignature = "", logProject = null;
let requestedCompare = null, pendingProjectChange = null;
let signature = "", readCounter = 0, renderedCounter = 0, toastTimer;
let editPlacement = null, editReference = null, placementAspect = 1, editDrag = null, composeEpoch = 0;
const imageCache = new Map();
const pendingNodeMoves = new Map();
const nodeFor = (id) => state.nodes.find(item => item.id === id);
const taskFor = (id) => state.tasks.find(item => item.id === id);
const directionTitles = new Map();
const isDefaultOriginal = node => node && node.source === "原稿" && !node.parentId && !!names[node.id];
const nameFor = node => node.variantTitle || directionTitles.get(node.id) || (isDefaultOriginal(node) ? names[node.id] : "") || node.source || "改图版本";
const nodeLabel = id => id ? (nodeFor(id)?.label || state.deletedNodes[id]?.label || "—") : "无底稿";
const baseLabel = id => id ? "底稿 " + nodeLabel(id) : "无底稿";
const clamp = (v, low, high) => Math.max(low, Math.min(high, v));

// Initialize pure-black ambient dithered marine-creature canvas
const abyss = window.AmbientAbyss && $("ambientCanvas") ? new window.AmbientAbyss($("ambientCanvas")) : null;

function saveDraft(owner = draft) {
  if (!owner.projectId || projectDrafts.get(owner.projectId) !== owner) return false;
  try { localStorage.setItem(draftPrefix + owner.projectId, JSON.stringify(owner)); return true; }
  catch { return false; }
}
function element(tag, text, className) {
  const item = document.createElement(tag);
  if (text !== undefined) item.textContent = text;
  if (className) item.className = className;
  return item;
}
function button(text, className, callback) {
  const item = element("button", text, className);
  item.type = "button";
  item.addEventListener("click", callback);
  return item;
}
function notify(message) {
  clearTimeout(toastTimer);
  $("notice").textContent = message;
  $("notice").classList.add("show");
  toastTimer = setTimeout(() => $("notice").classList.remove("show"), 3200);
}
function openDialog(dialog) {
  if (!dialog.open) dialog.showModal();
}
function showError(error) {
  const current = [...document.querySelectorAll("dialog[open]")].pop();
  if (!current) return notify(error.message);
  let message = current.querySelector(".inline-error");
  if (!message) {
    message = element("p", "", "inline-error");
    message.setAttribute("role", "alert");
    current.querySelector(".dialog-inner").append(message);
  }
  message.textContent = error.message;
}
async function request(path, options = {}) {
  const response = await fetch(path, { cache: "no-store", ...options });
  let data;
  try { data = await response.json(); }
  catch { throw new Error("本地服务没有返回可读的结果，请检查连接。"); }
  if (!response.ok) {
    const error = new Error(data.error || "本地服务未能完成这项操作。");
    error.httpStatus = response.status;
    throw error;
  }
  return data;
}
const post = (path, payload) => request(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });

function updatePanelInset() {
  const inset = agentOpen && window.innerWidth >= 1040 ? 416 : 0;
  board?.setViewportInset(inset);
}

function agentList() {
  const keys = Object.keys(state.providers || {});
  const merged = [...defaultAgents];
  for (const k of keys) {
    if (!merged.includes(k)) merged.push(k);
  }
  return merged;
}

function agentBusy(agent) {
  return state.turns.some(t => t.status === "running" && (t.activeAgent || t.agent) === agent)
    || Object.values(draft.outbox).some(p => sending.has(sendKey(p.agent)) && requestAgent(p) === agent);
}

function agentStatusFor(agent) {
  const running = agentBusy(agent);
  if (running) return { code: "running", label: "处理中" };
  if (online && state.providers?.[agent]?.available) return { code: "ready", label: "就绪" };
  return { code: "offline", label: online ? "未接通" : "离线" };
}

function renderRouting() {
  const image = $("imageAgent");
  image.value = draft.imageAgent;
  image.title = "通过 " + draft.imageAgent + " CLI 生成图片，按项目记住选择";
  image.dataset.status = agentStatusFor(draft.imageAgent).code;
  const skill = $("turnSkill");
  const choices = state.skills || [];
  const available = choices.find(s => s.name === draft.skill);
  const missing = !available && !["auto", "none"].includes(draft.skill);
  const catalog = JSON.stringify([choices, missing ? draft.skill : null]);
  if (skill.dataset.catalog !== catalog) {
    skill.replaceChildren(new Option("自动", "auto"), ...choices.map(s => new Option(s.title, s.name)),
      new Option("本轮关闭", "none"));
    if (missing) skill.add(new Option("已失效", draft.skill));
    skill.dataset.catalog = catalog;
  }
  skill.value = draft.skill;
  skill.dataset.status = missing ? "offline" : "ready";
  skill.title = missing ? "此技能已不可用，请重新选择" : available?.description ||
    (draft.skill === "none" ? "本轮不加载工作室技能" :
      choices.length ? "按本轮内容自动匹配工作室技能，也可指定一项" : "未找到工作室技能库");
}

function renderAgentMenu() {
  const list = agentList();
  if (!list.includes(draft.agent)) draft.agent = list[0];
  if ($("currentAgentName")) $("currentAgentName").textContent = draft.agent;
  if ($("agentStatusDot")) $("agentStatusDot").dataset.status = agentStatusFor(draft.agent).code;
  const menu = $("agentMenu");
  if (!menu) return;
  menu.replaceChildren();
  for (const name of list) {
    const active = draft.agent === name;
    const status = agentStatusFor(name);
    const opt = document.createElement("button");
    opt.type = "button";
    opt.className = "agent-option" + (active ? " is-active" : "");
    opt.setAttribute("role", "menuitemradio");
    opt.setAttribute("aria-checked", String(active));
    const check = element("span", undefined, "agent-option-check");
    if (active) check.innerHTML = '<svg aria-hidden="true"><use href="#i-check"/></svg>';
    const title = element("span", name, "agent-option-name");
    const badge = element("span", status.label, "agent-option-state" + (status.code === "ready" ? " is-ready" : status.code === "running" ? " is-running" : ""));
    opt.append(check, title, badge);
    opt.addEventListener("click", () => {
      setAgentMenuOpen(false);
      chooseAgent(name);
    });
    menu.append(opt);
  }
}

function setAgentMenuOpen(open) {
  agentMenuOpen = !!open;
  if ($("agentMenu")) $("agentMenu").hidden = !agentMenuOpen;
  if ($("agentSelectBtn")) $("agentSelectBtn").setAttribute("aria-expanded", String(agentMenuOpen));
  if (agentMenuOpen) renderAgentMenu();
}

function setAgentOpen(open, { focusInput = false } = {}) {
  agentOpen = !!open;
  if (!agentOpen) setAgentMenuOpen(false);
  document.body.dataset.agentOpen = String(agentOpen);
  $("agentToggle").setAttribute("aria-expanded", String(agentOpen));
  try { localStorage.setItem(panelKey, String(agentOpen)); } catch {}
  updatePanelInset();
  // Focus before the transition. A delayed focus can steal the next drawing
  // gesture and send its undo shortcut to the text field.
  if (agentOpen && focusInput) $("instruction").focus({ preventScroll: true });
}

function connection(connected) {
  const status = connected ? "online" : "error";
  if ($("connection").dataset.state === status) return;
  online = connected;
  const label = online ? "本地工程已连接" : "本地服务未连接";
  $("connection").dataset.state = status;
  $("connection").title = label;
  $("connection").lastElementChild.textContent = label;
  render();
}

function updateCreate() {
  const agent = draft.agent;
  const provider = state.providers?.[agent];
  const running = agentBusy(agent);
  const imageAvailable = online && state.providers?.[draft.imageAgent]?.available;
  const imageBusy = agentBusy(draft.imageAgent);
  const missingSkill = $("turnSkill").dataset.status === "offline";
  const anyRunning = state.turns.some(t => t.status === "running") || agentList().some(name => sending.has(sendKey(name)));
  document.body.dataset.agentBusy = String(anyRunning);
  const available = online && provider?.available === true;
  const disabled = !draft.messages[agent]?.trim() || missingSkill || !!draft.outbox[agent];
  $("create").disabled = disabled || !available || running;
  $("generate").disabled = disabled || !imageAvailable || imageBusy;
  let hint = "";
  if (!online) hint = "本地服务未连接，输入会保留在这台设备。";
  else if (missingSkill) hint = "此技能已不可用，请重新选择。";
  else if (sending.has(sendKey(agent))) hint = "正在发送…";
  else if (draft.outbox[agent]) hint = "请先确认上一条消息的发送结果。";
  else if (sendErrors[sendKey(agent)]) hint = sendErrors[sendKey(agent)];
  else if (!available) hint = imageAvailable ? agent + " 未接通，仍可单张直出。" :
    provider?.reason || (agent + " 尚未接通，可以先写下草稿。");
  else if (running) hint = agent + " 正在处理中。";
  else if (!imageAvailable) hint = imageLabel(draft.imageAgent) + " 未接通，仍可讨论设计。";
  else if (imageBusy) hint = imageLabel(draft.imageAgent) + " 正在忙，可以继续讨论。";
  $("createHint").textContent = hint;
}

function selectBase(id) {
  if (draft.baseId === id) return;
  if (draft.sketch) draft.sketchesByBase[draft.baseId] = draft.sketch;
  draft.sketch = draft.sketchesByBase[id] || null;
  delete draft.sketchesByBase[id];
  draft.baseId = id;
  // Placements belong to the old base. Keep the source crops for the new one.
  draft.references = draft.references.map(({ placement, ...crop }) => crop);
  ++composeEpoch;
}

function updateSketch(strokes) {
  draft.sketch = strokes.length ? { nodeId: draft.baseId, strokes } : null;
  if (!saveDraft()) notify("浏览器未能保存手绘草稿，本页仍可继续使用。");
  render();
}

const board = new window.StudioBoard($("stage"), {
  onDelete: deleteNode,
  makeModel: (model, card) => modelCards.make(model, card),
  removeModel: card => modelCards.remove(card),
  onModelMove: (id, position) => modelCards.move(id, position),
  onBase(id) {
    if (!nodeFor(id)) return;
    selectBase(id); mode = "select"; activeTask = null; clearCanvasLink();
    saveDraft(); render();
  },
  onMove(nodeId, position) {
    const projectId = state.projectId;
    const key = projectId + "/" + nodeId;
    const previous = pendingNodeMoves.get(key);
    const move = { position };
    pendingNodeMoves.set(key, move);
    // Preserve drop order even when two moves on one card reach a busy server.
    move.done = (async () => {
      try {
        if (previous) await previous.done;
        const saved = await post("/api/nodes/position", { projectId, nodeId, position });
        if (state.projectId === projectId && nodeFor(nodeId)) {
          nodeFor(nodeId).boardPosition = saved.position;
          signature = "";
          renderedCounter = ++readCounter; // Ignore snapshots taken before this save.
        }
      } catch (error) {
        if (state.projectId === projectId && pendingNodeMoves.get(key) === move) notify("图卡位置未保存：" + error.message);
      } finally {
        if (pendingNodeMoves.get(key) === move) {
          pendingNodeMoves.delete(key);
          if (state.projectId === projectId) renderBoard();
        }
      }
    })();
    renderBoard();
  },
  onAgent(id) {
    if (nodeFor(id)) {
      selectBase(id); mode = "select"; activeTask = null; clearCanvasLink();
      saveDraft(); render();
    }
    setAgentOpen(true, { focusInput: true });
  },
  onReference(ref) {
    if (!ref || !nodeFor(ref.nodeId)) return;
    draft.references = [...draft.references, ref];
    activeTask = null;
    saveDraft(); render();
    if (window.innerWidth >= 1040) setAgentOpen(true);
    $("refList").lastElementChild?.scrollIntoView({ block: "nearest" });
    notify("已添加参考 #" + draft.references.length + "，可继续圈选。");
  },
  onStroke(id, points) {
    if (mode !== "sketch" || id !== draft.baseId) return;
    const strokes = draft.sketch?.strokes || [];
    const count = strokes.reduce((sum, stroke) => sum + stroke.points.length, points.length);
    if (strokes.length >= 256 || count > 16000) {
      notify("本轮手绘已达到上限，请先撤销一笔或发出本轮。");
      return;
    }
    activeTask = null;
    updateSketch([...strokes, { points }]);
  },
  onTask(id) {
    const turn = state.turns.find(t => t.id === id);
    if (turn) {
      setAgentOpen(true);
      const row = Array.from($("chatLog").children).find(item => item.dataset.turnId === turn.id);
      row?.scrollIntoView({ block: "nearest" });
    } else openTask(id);
  },
  onMode(next) { setMode(next); },
  onZoom(value) { $("zoomValue").textContent = Math.round(value * 100) + "%"; },
  onTransform(tx, ty) { abyss?.setParallax(tx, ty); }
});

const modelContext = {
  board, request, post, notify, renderBoard, nameFor,
  getState: () => state,
  getBase: () => draft.baseId,
  getAgent: () => draft.agent,
  afterWrite() {
    renderedCounter = ++readCounter;
    return refresh();
  }
};
const modelEditor = window.ModelEditor.create(modelContext);
const blenderWorkshop = window.BlenderWorkshop.create(modelContext);
const modelCards = window.ModelCards.create({...modelContext, editor: modelEditor, workshop: blenderWorkshop});

function setMode(next) {
  if (next === "sketch" && !nodeFor(draft.baseId)) return;
  if (next === "sketch" && window.innerWidth < 1040) setAgentOpen(false);
  mode = next; renderBoard();
}
function renderBoard() {
  const nodes = pendingNodeMoves.size ? state.nodes.map(node => {
    const move = pendingNodeMoves.get(state.projectId + "/" + node.id);
    return move ? { ...node, boardPosition: move.position } : node;
  }) : state.nodes;
  board.setData({ ...state, nodes, models: modelCards.items() }, { baseId: draft.baseId, references: draft.references, sketch: draft.sketch, mode, taskId: activeTask });
  document.querySelectorAll(".tool[data-mode]").forEach(el => {
    const active = el.dataset.mode === mode;
    el.classList.toggle("active", active); el.setAttribute("aria-pressed", active);
    if (el.dataset.mode === "sketch") el.disabled = !draft.baseId;
  });
  const count = draft.sketch?.strokes.length || 0;
  $("sketchRow").hidden = mode !== "sketch";
  $("sketchCount").textContent = "底稿 " + nodeLabel(draft.baseId) + " · " + count + " 笔";
  $("undoSketch").disabled = $("clearSketch").disabled = !count;
  $("pickRef").classList.toggle("armed", mode === "mark");
  $("pickRef").setAttribute("aria-pressed", String(mode === "mark"));
  $("pickRef").querySelector("span").textContent = mode === "mark" ? "完成圈选" : (draft.references.length ? "继续圈选" : "圈选参考");
  $("stageHint").textContent = {
    select: state.models?.length ? "拖动标题移动模型 · 拖动模型旋转 · 滚轮缩放" : "点击选底稿 · 拖动图卡调整位置 · " + shortcutModifier + "K 呼出或收起 Agent 弹窗",
    mark: "在同一张或不同图片上连续拖出参考范围 · Esc 完成",
    sketch: "在底稿上拖动绘制 · Esc 完成",
    pan: "拖动画布自由浏览 · 滚轮缩放"
  }[mode];
}
function loadImage(url) {
  if (!imageCache.has(url)) {
    imageCache.set(url, new Promise((resolve, reject) => {
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => { imageCache.delete(url); reject(new Error("图片加载失败，请检查原图文件。")); };
      img.src = url;
    }));
  }
  return imageCache.get(url);
}
function cropToCanvas(canvas, img, box, maxSize, contain = false) {
  const sw = img.naturalWidth * box.w, sh = img.naturalHeight * box.h;
  if (!contain) {
    const scale = Math.min(maxSize / sw, maxSize / sh, 1);
    canvas.width = Math.max(1, Math.round(sw * scale)); canvas.height = Math.max(1, Math.round(sh * scale));
  }
  const ctx = canvas.getContext("2d");
  const scale = Math.min(canvas.width / sw, canvas.height / sh);
  const w = sw * scale, h = sh * scale;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(img, box.x * img.naturalWidth, box.y * img.naturalHeight, sw, sh,
    (canvas.width - w) / 2, (canvas.height - h) / 2, w, h);
}

function referenceSummary(record) {
  return StudioBoard.referencesFor(record).map((ref, i) =>
    "参考 #" + (i + 1) + " " + nodeLabel(ref.nodeId) + (ref.placement ? "（已试摆）" : "")
  ).join("、");
}

let referenceListStamp = "";
function renderReferences() {
  const list = $("refList");
  const stamp = JSON.stringify([draft.projectId, draft.baseId, draft.references.map(ref => {
    const node = nodeFor(ref.nodeId);
    return [ref, node?.label, node?.url, node && nameFor(node)];
  })]);
  if (referenceListStamp === stamp) return;
  referenceListStamp = stamp;
  list.hidden = !draft.references.length;
  const rows = draft.references.map((ref, i) => {
    const node = nodeFor(ref.nodeId);
    const label = "#" + (i + 1) + " · " + node.label;
    const row = element("li", undefined, "ref-row");
    const thumb = element("canvas");
    thumb.width = 144; thumb.height = 144;
    thumb.setAttribute("aria-hidden", "true");
    loadImage(node.url).then(img => cropToCanvas(thumb, img, ref, 144, true)).catch(() => {
      thumb.title = "参考缩略图暂时无法载入";
    });
    const title = element("strong", label + " · " + nameFor(node));
    title.title = title.textContent;
    const actions = element("div", undefined, "ref-links");
    const compose = button(ref.placement ? "调位置 ↗" : "试摆 ↗", "link-button", () => openPlacement(draft.references[i]));
    compose.setAttribute("aria-label", "试摆参考 " + label);
    compose.disabled = !draft.baseId;
    const remove = button("移除", "link-button quiet", () => {
      draft.references = draft.references.filter((_, index) => index !== i);
      saveDraft(); render();
      const next = list.children[Math.min(i, list.children.length - 1)];
      (next?.querySelector(".quiet") || $("pickRef")).focus({ preventScroll: true });
    });
    remove.setAttribute("aria-label", "移除参考 " + label);
    actions.append(compose, remove);
    row.append(thumb, title, actions);
    return row;
  });
  list.replaceChildren(...rows);
}

function renderProjectList() {
  const list = $("projectList");
  if (!list) return;
  list.replaceChildren();
  const projects = state.projects?.length
    ? state.projects
    : [{ id: state.projectId || "default", name: state.project || "未命名项目", nodeCount: state.nodes.length, active: true }];
  for (const item of projects) {
    const row = document.createElement("button");
    row.type = "button";
    row.className = "project-item" + (item.active ? " is-active" : "");
    row.setAttribute("role", "menuitemradio");
    row.setAttribute("aria-checked", String(!!item.active));
    const check = element("span", undefined, "project-item-check");
    if (item.active) check.innerHTML = '<svg aria-hidden="true"><use href="#i-check"/></svg>';
    const name = element("span", item.name, "project-item-name");
    const count = element("span", item.nodeCount + " 张图" + (item.modelCount ? " · " + item.modelCount + " 个模型" : ""), "project-item-count");
    row.append(check, name, count);
    row.addEventListener("click", () => {
      if (item.active) { setProjectMenuOpen(false); return; }
      switchProject(item.id);
    });
    const remove = button("删除", "project-delete", () => deleteProject(item));
    remove.setAttribute("role", "menuitem");
    remove.setAttribute("aria-label", "删除项目「" + item.name + "」");
    remove.disabled = !online;
    const group = element("div", undefined, "project-row");
    group.setAttribute("role", "none");
    group.append(row, remove);
    list.append(group);
  }
}

function setProjectMenuOpen(open) {
  projectMenuOpen = !!open;
  $("projectMenu").hidden = !projectMenuOpen;
  $("projectMenuBtn").setAttribute("aria-expanded", String(projectMenuOpen));
  if (projectMenuOpen) {
    renderProjectList();
  } else {
    $("newProjectForm").hidden = true;
    $("newProjectBtn").hidden = false;
    $("newProjectInput").value = "";
  }
}

function beginProjectRename() {
  if (renamingProject || !online) return;
  setProjectMenuOpen(false);
  renamingProject = true;
  const titleEl = $("projectTitle");
  const input = $("projectTitleInput");
  titleEl.hidden = true;
  input.hidden = false;
  input.value = state.project || titleEl.textContent || "";
  input.focus();
  input.select();
}

async function finishProjectRename(commit) {
  if (!renamingProject) return;
  renamingProject = false;
  const titleEl = $("projectTitle");
  const input = $("projectTitleInput");
  const nextName = input.value.trim();
  input.hidden = true;
  titleEl.hidden = false;
  if (!commit || !nextName || nextName === state.project) return;
  const projectId = state.projectId;
  const previous = state.project;
  state.project = nextName;
  titleEl.textContent = nextName;
  document.title = nextName + " · Juu Canvas";
  try {
    const res = await post("/api/project/rename", { name: nextName, projectId });
    if (state.projectId !== projectId) return;
    state.project = res.project;
    const listed = state.projects.find(item => item.id === projectId);
    if (listed) listed.name = res.project;
    signature = "";
    render();
    notify("已重命名为「" + res.project + "」");
  } catch (error) {
    if (state.projectId !== projectId) return;
    state.project = previous;
    titleEl.textContent = previous;
    document.title = previous + " · Juu Canvas";
    notify(error.message);
  }
}

function applyProjectSnapshot(next, { resetView = false } = {}) {
  const previous = state;
  const projectId = next.projectId || "default";
  const switched = projectId !== previous.projectId;
  if (switched && renamingProject) finishProjectRename(false);
  state = { ...next, projectId, deletedNodes: next.deletedNodes || {}, turns: next.turns || [], providers: next.providers || {}, projects: next.projects || [] };
  if (state.projects.length) {
    for (const item of previous.projects) {
      if (state.projects.some(project => project.id === item.id)) continue;
      projectDrafts.delete(item.id);
      try { localStorage.removeItem(draftPrefix + item.id); } catch {}
    }
  }
  activateDraft(state);
  const referencePrompt = state.referencePrompt || "";
  const refCard = $("referencePromptCard");
  if (refCard.hidden || switched) refCard.open = !!referencePrompt;
  refCard.hidden = false;
  if ($("referencePromptText").textContent !== referencePrompt) {
    $("referencePromptText").textContent = referencePrompt;
  }
  $("editReferencePrompt").textContent = referencePrompt ? "编辑原文" : "添加原文";
  signature = JSON.stringify(next);
  directionTitles.clear();
  for (const turn of state.turns) {
    for (const direction of StudioBoard.directionsFor(turn)) {
      if (direction.resultId && direction.title) directionTitles.set(direction.resultId, direction.title);
    }
  }
  for (const agent of agentList()) {
    const queued = draft.outbox[agent];
    if (queued && state.turns.some(t => t.id === queued.id && t.agent === agent)) acknowledge(queued);
  }
  if (switched) {
    activeTask = null; mode = "select"; logSignature = ""; ++composeEpoch;
    for (const dialog of document.querySelectorAll("dialog[open]")) dialog.close();
  }
  let draftChanged = false;
  if ((draft.baseId || state.nodes.length) && !nodeFor(draft.baseId)) {
    const removed = state.deletedNodes[draft.baseId];
    const child = removed && !switched && previous.nodes.find(n => n.parentId === removed.id && nodeFor(n.id));
    selectBase(removed?.parentId || child?.id || state.nodes[0]?.id || null);
    if (removed) mode = "select";
    activeTask = null;
    logSignature = "";
    draftChanged = true;
  }
  for (const id of Object.keys(draft.sketchesByBase)) {
    if (state.deletedNodes[id]) {
      delete draft.sketchesByBase[id];
      draftChanged = true;
    }
  }
  if (draft.references.some(ref => !nodeFor(ref.nodeId))) {
    draft.references = draft.references.filter(ref => nodeFor(ref.nodeId));
    draftChanged = true;
  }
  if (draftChanged) saveDraft();
  if (editReference && !draft.references.includes(editReference)) $("composeDialog").close();
  const linkedNode = new URLSearchParams(location.hash.slice(1));
  const linkedId = linkedNode.get("node");
  if (!switched && linkedNode.get("project") === projectId && state.deletedNodes[linkedId] &&
      previous.nodes.some(n => n.id === linkedId)) clearCanvasLink();
  if (switched || resetView) {
    board.autoFit = true;
    board.comparison = null;
  }
  render();
  if (switched || resetView) board.fit();
  return { previous, switched };
}

function changeProject(path, payload, onOpen, { resetView = true } = {}) {
  // Switching changes the server's active project. Order writes and discard older poll results.
  renderedCounter = ++readCounter;
  const previous = pendingProjectChange || Promise.resolve();
  const change = previous.then(async () => {
    try {
      const next = await post(path, payload);
      if (pendingProjectChange !== change) return;
      applyProjectSnapshot(next, { resetView });
      connection(true);
      await onOpen(next);
    } catch (error) {
      if (pendingProjectChange === change) notify(error.message);
    }
  }).finally(() => {
    if (pendingProjectChange === change) pendingProjectChange = null;
  });
  pendingProjectChange = change;
  return change;
}

function switchProject(projectId) {
  setProjectMenuOpen(false);
  return changeProject("/api/projects/switch", { projectId }, next => {
    clearCanvasLink();
    notify("已切换到项目「" + (next.project || "未命名项目") + "」");
  });
}

function deleteProject(item) {
  if (!window.confirm("从画布删除项目「" + item.name + "」？\n项目会从列表中移除，项目文件仍保留在本机。")) return;
  const previousId = state.projectId;
  setProjectMenuOpen(false);
  $("projectMenuBtn").focus();
  return changeProject("/api/projects/delete", { projectId: item.id }, next => {
    if (previousId !== next.projectId) clearCanvasLink();
    notify("已删除项目「" + item.name + "」");
  }, { resetView: false });
}

async function deleteNode(nodeId) {
  const node = nodeFor(nodeId);
  if (!node) return;
  const projectId = state.projectId;
  const children = state.nodes.filter(child => child.parentId === nodeId);
  const parent = nodeFor(node.parentId);
  const effect = children.length
    ? children.length + " 张下级图卡会" + (parent ? "直接连回 " + parent.label : "成为顶层图卡") + "。"
    : "这张设计将从画布移除。";
  if (!window.confirm("删除图卡 " + node.label + "？\n" + effect)) return;
  try {
    await post("/api/nodes/delete", { projectId, nodeId });
    if (state.projectId !== projectId) return;
    renderedCounter = ++readCounter;
    await refresh();
    if (state.projectId === projectId) notify("已删除图卡 " + node.label + "。");
  } catch (error) {
    if (state.projectId === projectId) notify(error.message);
  }
}

async function createNewProject(name) {
  const clean = (name || "").trim();
  if (!clean) return;
  setProjectMenuOpen(false);
  return changeProject("/api/projects", { name: clean }, next => {
    clearCanvasLink();
    notify("已新建项目「" + next.project + "」");
  });
}

function uploadProjectImage(projectId, file) {
  const stem = file.name.replace(/\.[^.]+$/, "");
  return request("/api/projects/upload?projectId=" + encodeURIComponent(projectId), {
    method: "POST", headers: { "Content-Type": file.type || "image/png", "X-Node-Name": encodeURIComponent(stem) }, body: file
  });
}
async function uploadCanvasImage(file) {
  if (!file || !draft.projectId) return;
  const owner = draft;
  const projectName = state.project;
  try {
    const node = await uploadProjectImage(owner.projectId, file);
    await refresh();
    if (owner.sketch) owner.sketchesByBase[owner.baseId] = owner.sketch;
    owner.baseId = node.id;
    owner.sketch = null;
    owner.references = [];
    saveDraft(owner);
    if (draft === owner && nodeFor(node.id)) {
      clearCanvasLink();
      render();
      board.focus(node.id);
    }
    notify("已上传图片 " + node.label + " 到「" + projectName + "」");
  } catch (error) {
    notify(error.message);
  }
}

function render() {
  const projectName = state.project || "未命名项目";
  if ($("projectTitle") && !renamingProject) $("projectTitle").textContent = projectName;
  document.title = projectName + " · Juu Canvas";
  const histCrumb = document.querySelector("#historyDialog .breadcrumb");
  if (histCrumb) histCrumb.textContent = projectName;
  if ($("emptyCanvas")) $("emptyCanvas").hidden = !online || state.nodes.length > 0 || !!state.models?.length;
  if (projectMenuOpen) renderProjectList();
  renderBoard();
  const base = nodeFor(draft.baseId);
  const baseRow = $("baseRow"); baseRow.replaceChildren();
  if (base) {
    const img = element("img"); img.src = base.url; img.alt = "";
    const meta = element("div", undefined, "base-meta");
    meta.append(element("strong", base.label + " · " + nameFor(base)), element("small", (isDefaultOriginal(base) && originalFiles[base.id]) || base.source));
    if (draft.sketch) meta.append(button("手绘 " + draft.sketch.strokes.length + " 笔", "link-button", () => previewSketch(draft.sketch)));
    baseRow.append(img, meta);
  } else {
    const meta = element("div", undefined, "base-meta");
    meta.append(element("strong", "空白画布"), element("small", "直接描述即可从零出图"));
    baseRow.append(meta);
  }
  $("pickRef").disabled = !state.nodes.length;
  $("handoff").disabled = !base;
  renderReferences();
  renderAgentMenu();
  renderRouting();
  $("instructionLabel").textContent = "给 " + draft.agent + " 发消息";
  renderChat();
  updateCreate();
  if ($("historyDialog").open) renderHistory();
  if ($("taskDialog").open) renderTask();
}
async function refresh() {
  if (pendingProjectChange) return;
  const counter = ++readCounter;
  try {
    const next = await request("/api/state");
    if (counter < renderedCounter) return;
    renderedCounter = counter;
    const sig = JSON.stringify(next);
    if (sig !== signature) {
      const { previous } = applyProjectSnapshot(next);
      const linkedProject = new URLSearchParams(location.hash.slice(1)).get("project");
      if (linkedProject && linkedProject !== next.projectId && previous.projectId === linkedProject) clearCanvasLink();
      for (const task of next.tasks) {
        if (task.status === "completed" && previous.tasks.some(t => t.id === task.id && t.status === "pending")) {
          const result = nodeFor(task.resultId);
          if (result) notify("版本 " + result.label + (result.parentId ? " 已接到 " + nodeLabel(result.parentId) + " 下方。" : " 已加入画布。"));
        }
      }
    }
    connection(true);
    openRequestedComparison();
  } catch (error) {
    if (counter >= renderedCounter) {
      renderedCounter = counter;
      connection(false);
      $("stageHint").textContent = "请从安装好的 Juu Studio Canvas 或原工程启动器重新打开画布";
    }
  }
}
function focusNode(id, { keepLink = false } = {}) {
  if (!nodeFor(id)) return;
  selectBase(id); mode = "select"; activeTask = null;
  if (!keepLink) clearCanvasLink();
  saveDraft(); render(); board.focus(id);
}
function renderHistory() {
  const versions = $("versions"), tasks = $("taskList"); versions.replaceChildren(); tasks.replaceChildren();
  for (const node of state.nodes) {
    const row = element("div", undefined, "version-row"), img = element("img");
    img.src = node.url; img.alt = "";
    const meta = element("div");
    meta.append(element("strong", node.label + " · " + nameFor(node)), element("small", node.parentId ? "底稿 " + nodeLabel(node.parentId) + " · " + node.source : "原始方案"));
    const actions = element("div", undefined, "row-actions");
    actions.append(button("定位", "link-button", () => { $("historyDialog").close(); focusNode(node.id); }));
    actions.append(button("复制版本链接", "link-button", () => copyNodeLink(state.projectId, node.id)));
    const isFinal = state.finalId === node.id;
    actions.append(button("建模交接", "link-button", () => {
      $("historyDialog").close();
      focusNode(node.id);
      openHandoff(node.id);
    }));
    actions.append(button(isFinal ? "撤销定稿" : "设为定稿", "link-button quiet", async () => {
      try { await post("/api/final", { projectId: state.projectId, nodeId: isFinal ? null : node.id }); await refresh(); }
      catch (error) { showError(error); }
    }));
    if (isFinal) meta.append(element("span", "定稿", "status-label"));
    row.append(img, meta, actions); versions.append(row);
  }
  const legacyTasks = state.tasks.filter(task => !task.turnId);
  if (!legacyTasks.length) return;
  tasks.append(element("h3", "手动改图记录"));
  for (const task of legacyTasks.reverse()) {
    const row = element("div", undefined, "task-row"), meta = element("div");
    meta.append(element("strong", "从 " + nodeLabel(task.baseId) + " 改图 · " + task.agent), element("small", statusNames[task.status] || task.status));
    row.append(meta, button("查看", "link-button", () => { $("historyDialog").close(); openTask(task.id); })); tasks.append(row);
  }
}
function openTask(id) {
  if (!taskFor(id)) return;
  activeTask = id;
  renderBoard(); renderTask(); openDialog($("taskDialog"));
}
function renderTask() {
  const task = taskFor(activeTask);
  if (!task) return;
  $("taskTitle").textContent = statusNames[task.status] || "任务详情";
  $("taskKicker").textContent = task.agent + " / 底稿 " + nodeLabel(task.baseId);
  const content = $("taskContent"); content.replaceChildren();
  content.append(element("p", referenceSummary(task) || (task.sketch ? "底稿与手绘" : "仅用底稿"), "meta-line"), element("div", task.instruction, "task-brief"));
  if (task.sketch) content.append(button("查看底稿手绘", "link-button", () => previewSketch(task.sketch)));
  if (task.status === "completed") {
    if (state.deletedNodes[task.resultId]) content.append(element("p", "结果 " + nodeLabel(task.resultId) + " 已从画布删除。", "subtle"));
    else content.append(button("定位结果 " + nodeLabel(task.resultId), "primary", () => { $("taskDialog").close(); focusNode(task.resultId); }));
    return;
  }
  if (task.status !== "pending") return;
  if (task.turnId) {
    content.append(element("p", "生成进度保存在对应助手的对话中。", "subtle"));
    return;
  }
  const actions = element("div", undefined, "actions");
  actions.append(button("导入已有结果", "btn glass-pill-btn", () => input.click()));
  const input = element("input"); input.type = "file"; input.accept = "image/png,image/jpeg,image/webp"; input.hidden = true;
  input.addEventListener("change", async () => {
    const file = input.files[0]; if (!file) return;
    try {
      await request("/api/tasks/" + task.id + "/result", { method: "POST", headers: { "Content-Type": file.type }, body: file });
      await refresh();
    } catch (error) { showError(error); }
  });
  content.append(actions, input, element("h3", "结果回填位置"), element("div", task.outputPath, "task-copy"), element("p", "新图保存后会自动接到底稿下方，也可以导入一张已有结果。", "subtle"));
  const cancel = button("取消这个等待中的任务", "link-button quiet", async () => {
    try { await post("/api/tasks/" + task.id + "/cancel", {}); await refresh(); }
    catch (error) { showError(error); }
  });
  content.append(cancel);
}
function acknowledge(payload) {
  const owner = projectDrafts.get(payload.projectId);
  if (owner?.outbox[payload.agent]?.id !== payload.id) return;
  delete owner.outbox[payload.agent];
  delete sendErrors[sendKey(payload.agent, payload.projectId)];
  if (owner.messages[payload.agent]?.trim() === payload.text) owner.messages[payload.agent] = "";
  if (payload.skill && owner.skill === payload.skill) {
    owner.skill = "auto";
    if (draft === owner) renderRouting();
  }
  if (draft === owner && draft.agent === payload.agent) $("instruction").value = owner.messages[payload.agent] || "";
  saveDraft(owner);
}

function clearCanvasLink() {
  const params = new URLSearchParams(location.hash.slice(1));
  if (params.has("compare") || params.has("node") || params.has("project"))
    history.replaceState(null, "", location.pathname + location.search);
  requestedCompare = null;
}

window.canvasNodeLink = (projectId, nodeId, markId, sampleId) => {
  const url = new URL(location.href);
  const params = new URLSearchParams({ project: projectId, node: nodeId });
  if (markId) params.set("mark", markId);
  if (markId && sampleId) params.set("sample", sampleId);
  url.hash = params.toString();
  return url.href;
};

async function copyNodeLink(projectId, nodeId) {
  const url = window.canvasNodeLink(projectId, nodeId);
  try {
    await navigator.clipboard.writeText(url);
    notify("已复制版本链接。");
  } catch {
    window.prompt("请复制这个版本的链接", url);
  }
}

function compareTurn(turn) {
  board.focusComparison(turn.id);
  if (window.innerWidth <= 800) setAgentOpen(false);
  history.replaceState(null, "", "#compare=" + encodeURIComponent(turn.id));
}

function openRequestedComparison() {
  if (!requestedCompare || !online) return;
  const turn = state.turns.find(t => t.id === requestedCompare);
  requestedCompare = null;
  if (!turn || StudioBoard.directionsFor(turn).filter(v => !state.deletedNodes[v.resultId]).length < 2) {
    notify("这个链接指向的方向组尚不可用。");
    return;
  }
  const log = $("chatLog");
  const row = Array.from(log.children).find(item => item.dataset.turnId === turn.id);
  if (row) log.scrollTop += row.getBoundingClientRect().top - log.getBoundingClientRect().top;
  compareTurn(turn);
}

async function openCanvasLocation() {
  const hash = location.hash;
  const params = new URLSearchParams(hash.slice(1));
  requestedCompare = params.get("compare");
  if (!params.has("node") && !params.has("project") && !params.has("mark")) {
    if (pendingProjectChange) await pendingProjectChange;
    if (location.hash === hash) await refresh();
    return;
  }
  requestedCompare = null;
  const projectId = params.get("project"), nodeId = params.get("node"), markId = params.get("mark");
  if (!projectId || !nodeId) {
    notify("版本链接不完整，需要同时指定项目和版本。");
  } else {
    await changeProject("/api/projects/switch", { projectId }, () => {
      if (location.hash !== hash) return;
      if (state.deletedNodes[nodeId]) {
        clearCanvasLink();
        return notify("图卡 " + nodeLabel(nodeId) + " 已从画布删除。");
      }
      if (!nodeFor(nodeId)) return notify("在这个项目中找不到链接指向的版本。");
      if (!markId) {
        for (const dialog of document.querySelectorAll("dialog[open]")) dialog.close();
      }
      focusNode(nodeId, { keepLink: true });
      if (markId) return window.openHandoffMark?.(nodeId, markId, params.get("sample"));
    });
  }
  if (!online) await refresh();
}
window.addEventListener("hashchange", openCanvasLocation);

function makeAgentAvatar() {
  const badge = element("span", undefined, "agent-badge-dot");
  badge.innerHTML = '<svg aria-hidden="true"><use href="#i-sparkle"/></svg>';
  return badge;
}

function renderTurnResults(section, turn, directions) {
  const many = directions.length > 1;
  if (many) {
    const group = element("div", undefined, "chat-directions");
    const ready = directions.filter(v => nodeFor(v.resultId) || state.deletedNodes[v.resultId]).length;
    group.append(element("strong", "方向对比 · " + ready + "/" + directions.length + " 已回填"));
    if (directions.filter(v => !state.deletedNodes[v.resultId]).length > 1)
      group.append(button("画布并排看 ↗", "link-button", () => compareTurn(turn)));
    section.append(group);
  }
  let grid = null;
  directions.forEach((direction, i) => {
    const result = nodeFor(direction.resultId);
    const title = direction.title || result?.variantTitle || (many ? "方向 " + (i + 1) : "");
    if (!result) {
      const row = element("div", undefined, "chat-direction-state" + (direction.status === "error" ? " is-error" : ""));
      const removed = state.deletedNodes[direction.resultId];
      row.append(element("strong", title || removed?.label || "改图"),
        element("span", removed ? "已从画布删除" : StudioBoard.progressLabel(direction.status)));
      if (direction.error) row.append(element("small", direction.error));
      section.append(row);
      return;
    }
    if (!grid) {
      grid = element("div", undefined, "chat-results-grid");
      section.append(grid);
    }
    const locate = button("", "chat-result", () => {
      focusNode(result.id);
      if (window.innerWidth <= 800) setAgentOpen(false);
    });
    const image = element("img"); image.src = result.url; image.alt = "";
    const meta = element("span");
    meta.append(element("strong", result.label + " · " + (title || nameFor(result))), element("small", "+ 定位并用作底稿 ↗"));
    locate.append(image, meta);
    grid.append(locate);
  });
}

function previewSketch(sketch) {
  const node = nodeFor(sketch?.nodeId) || state.deletedNodes[sketch?.nodeId];
  if (!node) return;
  const img = element("img");
  img.alt = "底稿 " + node.label;
  const holder = $("sketchPreview");
  holder.replaceChildren(img);
  img.onload = () => {
    if (holder.firstChild === img) holder.append(StudioBoard.sketchOverlay(img, sketch.strokes));
  };
  img.onerror = () => { if (holder.firstChild === img) notify("底稿图片暂时无法载入。"); };
  img.src = node.url;
  $("sketchTitle").textContent = "底稿 " + node.label + " · 手绘 " + sketch.strokes.length + " 笔";
  openDialog($("sketchDialog"));
}

function showTurn(turn) {
  const section = element("article", undefined, "chat-turn");
  section.dataset.turnId = turn.id;
  const top = element("header", undefined, "message-head is-user");
  const context = [baseLabel(turn.baseId)];
  if (StudioBoard.referencesFor(turn).length) context.push(referenceSummary(turn));
  if (turn.mode === "image") context.push("直接出图");
  top.append(element("small", context.join(" · ")));
  if (turn.sketch) top.append(button("查看手绘 " + turn.sketch.strokes.length + " 笔", "link-button", () => previewSketch(turn.sketch)));
  section.append(top, element("div", turn.text, "chat-text chat-user"));
  const author = element("header", undefined, "message-head is-agent");
  const directions = StudioBoard.directionsFor(turn);
  const image = turn.imageAgent || turn.agent;
  author.append(makeAgentAvatar());
  if (turn.directImage) {
    author.append(element("span", "直出 · " + imageLabel(image), "message-route"));
  } else {
    author.append(element("span", "主 Agent · " + turn.agent));
  }
  if (!turn.directImage && (directions.length || turn.imageBrief || (turn.mode === "image" && turn.status !== "done")))
    author.append(element("span", "生图 · " + imageLabel(image), "message-route"));
  if (turn.skills?.length) {
    const names = turn.skills.map(name => state.skills?.find(s => s.name === name)?.title || name);
    author.append(element("span", "技能 · " + names.join("、"), "message-skills"));
  }
  section.append(author);
  if (turn.imageBrief && turn.status !== "running") {
    const details = element("details", undefined, "chat-brief");
    details.append(element("summary", "主 Agent 整理的绘图要求"),
      element("div", turn.imageBrief, "chat-text chat-reply"));
    if (turn.status === "error") {
      details.open = true;
      details.append(button("放回绘图要求，核对素材后可直接出图", "link-button chat-retry", () => {
        if ($("instruction").value.trim()) return notify("请先保存输入框中的草稿。");
        $("instruction").value = draft.messages[draft.agent] = turn.imageBrief;
        saveDraft(); updateCreate(); $("instruction").focus();
      }));
    }
    section.append(details);
  }
  if (turn.reply) section.append(element("div", turn.reply, "chat-text chat-reply"));
  if (turn.status === "running" && !directions.length) {
    const drawing = turn.activeAgent ? turn.activeAgent === image
      && (turn.agent !== image || turn.mode === "image") : turn.mode === "image";
    section.append(element("p", drawing ? imageLabel(image) + " 正在出图…" : "正在处理…", "chat-state"));
  }
  if (turn.status === "error") {
    section.append(element("p", turn.error || "本轮未能完成。", "chat-state chat-error"));
    const restore = button("将消息放回输入框", "link-button chat-retry", () => {
      const current = draft.messages[draft.agent] || "";
      const value = current ? current + "\n" + turn.text : turn.text;
      if (value.length > $("instruction").maxLength) return notify("输入框空间不足，请先保存已有草稿。");
      $("instruction").value = value;
      draft.messages[draft.agent] = value;
      saveDraft(); updateCreate(); $("instruction").focus();
    });
    section.append(restore);
  }
  renderTurnResults(section, turn, directions);
  return section;
}

function renderChat() {
  const agent = draft.agent;
  const turns = state.turns;
  const queue = Object.values(draft.outbox).filter(p => !turns.some(t => t.id === p.id));
  const stamp = JSON.stringify([draft.projectId, agent, turns, queue, state.skills, state.providers,
    queue.map(p => [sending.has(sendKey(p.agent)), sendErrors[sendKey(p.agent)]]),
    state.nodes.map(n => [n.id, n.label, n.variantTitle, n.url]), online]);
  if (stamp === logSignature) return;
  logSignature = stamp;
  const log = $("chatLog");
  const atEnd = logProject !== draft.projectId || log.scrollHeight - log.scrollTop - log.clientHeight < 50;
  const oldTop = log.scrollTop;
  logProject = draft.projectId;
  log.replaceChildren();
  if (!turns.length && !queue.length) log.append(element("p", "和 " + agent + " 讨论设计，或用「直接出图」跳过对话。切换主 Agent 后仍可接着聊。", "chat-empty"));
  for (const turn of turns) log.append(showTurn(turn));
  for (const pending of queue) {
    const key = sendKey(pending.agent);
    const box = element("article", undefined, "chat-turn");
    const context = [requestAgent(pending), baseLabel(pending.baseId), referenceSummary(pending),
      pending.sketch && "手绘 " + pending.sketch.strokes.length + " 笔"].filter(Boolean).join(" · ");
    box.append(element("header", context, "message-head is-user"), element("div", pending.text, "chat-text chat-user"));
    if (sending.has(key)) box.append(element("p", "正在发送…", "chat-state"));
    else {
      box.append(element("p", sendErrors[key] || "发送结果待确认。重试会使用原消息编号。", "chat-state chat-error"));
      const retry = button("重试原消息", "link-button chat-retry", () => deliver(pending));
      retry.disabled = !online || !state.providers?.[requestAgent(pending)]?.available;
      box.append(retry);
    }
    log.append(box);
  }
  log.scrollTop = atEnd ? log.scrollHeight : oldTop;
}

function createTurn(mode) {
  if ((mode === "image" ? $("generate") : $("create")).disabled) return;
  const agent = draft.agent;
  const payload = { id: crypto.randomUUID(), projectId: draft.projectId, agent, baseId: draft.baseId,
    imageAgent: draft.imageAgent, skill: draft.skill,
    references: draft.references, sketch: draft.sketch, text: draft.messages[agent].trim(), mode };
  draft.outbox[agent] = payload; saveDraft();
  setMode("select");
  deliver(payload);
}

async function deliver(payload) {
  const { id, agent, projectId } = payload;
  const owner = draft;
  const key = sendKey(agent, projectId);
  if (projectId !== owner.projectId || owner.outbox[agent]?.id !== id
      || !online || !state.providers?.[requestAgent(payload)]?.available || sending.has(key)) return;
  sending.add(key); delete sendErrors[key]; renderChat(); updateCreate();
  try {
    const turn = await post("/api/chat", payload);
    if (turn.id !== id || turn.agent !== agent) throw new Error("本地服务返回了另一条消息，等待同步确认。");
    if (draft === owner) {
      renderedCounter = ++readCounter;
      if (!state.turns.some(t => t.id === id)) state.turns.push(turn);
    }
    acknowledge(payload);
  } catch (error) {
    if (owner.outbox[agent]?.id === id) {
      sendErrors[key] = error.message;
      // The local chat route returns 503 before enqueueing if a required CLI is missing.
      if ((error.httpStatus >= 400 && error.httpStatus < 500) || error.httpStatus === 503) delete owner.outbox[agent];
      else sendErrors[key] = "发送结果待确认。恢复连接后可重试原消息。";
      saveDraft(owner);
    }
  } finally {
    sending.delete(key); renderChat(); updateCreate();
    await refresh();
  }
}

async function openPlacement(ref) {
  const base = nodeFor(draft.baseId);
  if (!ref || !base) return;
  const epoch = ++composeEpoch;
  try {
    const others = draft.references.filter(other => other !== ref && other.placement);
    const [baseImg, refImg, otherPatches] = await Promise.all([
      loadImage(base.url), loadImage(nodeFor(ref.nodeId).url),
      Promise.all(others.map(async other => {
        const img = await loadImage(nodeFor(other.nodeId).url);
        const patch = element("canvas");
        cropToCanvas(patch, img, other, 640);
        positionPatch(patch, other.placement);
        return patch;
      }))
    ]);
    if (epoch !== composeEpoch || !draft.references.includes(ref) || draft.baseId !== base.id) return;
    editReference = ref;
    $("placementSource").textContent = "参考 #" + (draft.references.indexOf(ref) + 1) + " · " + nodeLabel(ref.nodeId) + " → 底稿 " + base.label;
    $("placedReferences").replaceChildren(...otherPatches);
    $("placementBase").src = baseImg.src;
    cropToCanvas($("placementPatch"), refImg, ref, 640);
    placementAspect = (refImg.naturalWidth * ref.w / (refImg.naturalHeight * ref.h)) / (baseImg.naturalWidth / baseImg.naturalHeight);
    const w = Math.min(.32, placementAspect * .65), h = w / placementAspect;
    editPlacement = ref.placement ? { ...ref.placement } : { x: (1 - w) / 2, y: (1 - h) / 2, w, h };
    $("removePlacement").disabled = !ref.placement;
    const maxPercent = Math.min(1, placementAspect) * 100;
    $("patchSize").max = maxPercent; $("patchSize").min = Math.min(4, maxPercent / 4); $("patchSize").step = "any";
    paintPatch(); openDialog($("composeDialog"));
  } catch (error) { if (epoch === composeEpoch) showError(error); }
}
function positionPatch(patch, box) {
  patch.style.left = box.x * 100 + "%";
  patch.style.top = box.y * 100 + "%";
  patch.style.width = box.w * 100 + "%";
  patch.style.height = box.h * 100 + "%";
}
function paintPatch() {
  positionPatch($("placementPatch"), editPlacement);
  $("patchSize").value = editPlacement.w * 100;
}
function movePatch(x, y) {
  editPlacement.x = clamp(x, 0, 1 - editPlacement.w); editPlacement.y = clamp(y, 0, 1 - editPlacement.h); paintPatch();
}
$("placementPatch").addEventListener("pointerdown", e => {
  const rect = $("placementFrame").getBoundingClientRect();
  editDrag = { id: e.pointerId, x: e.clientX, y: e.clientY, left: editPlacement.x, top: editPlacement.y, rect };
  e.currentTarget.setPointerCapture(e.pointerId); e.preventDefault();
});
$("placementPatch").addEventListener("pointermove", e => {
  if (editDrag?.id !== e.pointerId) return;
  movePatch(editDrag.left + (e.clientX - editDrag.x) / editDrag.rect.width, editDrag.top + (e.clientY - editDrag.y) / editDrag.rect.height);
});
for (const event of ["pointerup", "pointercancel", "lostpointercapture"]) $("placementPatch").addEventListener(event, () => { editDrag = null; });
$("placementPatch").addEventListener("keydown", e => {
  const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
  if (!d) return; e.preventDefault();
  const step = e.shiftKey ? .05 : .01; movePatch(editPlacement.x + d[0] * step, editPlacement.y + d[1] * step);
});
$("patchSize").addEventListener("input", e => {
  editPlacement.w = Number(e.target.value) / 100;
  editPlacement.h = Math.min(1, editPlacement.w / placementAspect);
  movePatch(editPlacement.x, editPlacement.y);
});
function finishPlacement(placement) {
  const index = draft.references.indexOf(editReference);
  if (index !== -1) {
    const ref = { ...editReference };
    if (placement) ref.placement = { ...placement };
    else delete ref.placement;
    draft.references = draft.references.map((item, i) => i === index ? ref : item);
    saveDraft(); render();
  }
  $("composeDialog").close();
  $("refList").children[index]?.querySelector(".link-button")?.focus({ preventScroll: true });
}
$("applyPlacement").addEventListener("click", () => finishPlacement(editPlacement));
$("removePlacement").addEventListener("click", () => finishPlacement(null));

for (const close of document.querySelectorAll("[data-close]")) close.addEventListener("click", () => close.closest("dialog").close());
for (const dialog of document.querySelectorAll("dialog")) dialog.addEventListener("close", () => { dialog.querySelectorAll(".inline-error").forEach(el => el.remove()); });
$("taskDialog").addEventListener("close", () => { activeTask = null; renderBoard(); });
$("composeDialog").addEventListener("close", () => { editReference = null; editDrag = null; });
for (const el of document.querySelectorAll(".tool[data-mode]")) el.addEventListener("click", () => {
  if (el.dataset.mode === "mark" && mode === "mark") {
    setMode("select"); setAgentOpen(true);
  } else if (el.dataset.mode === "sketch" && mode === "sketch") setMode("select");
  else setMode(el.dataset.mode);
});
function undoStroke() {
  if (draft.sketch) updateSketch(draft.sketch.strokes.slice(0, -1));
}
$("undoSketch").addEventListener("click", undoStroke);
$("clearSketch").addEventListener("click", () => updateSketch([]));

function chooseAgent(agent) {
  if (!agentList().includes(agent) || draft.agent === agent) return;
  // Preserve older per-agent drafts if both have text. New drafts follow the conversation.
  if (!draft.outbox[draft.agent] && !draft.messages[agent]) {
    draft.messages[agent] = draft.messages[draft.agent] || "";
    delete draft.messages[draft.agent];
  }
  draft.agent = agent;
  $("instruction").value = draft.messages[agent] || "";
  saveDraft(); render();
}

$("imageAgent").addEventListener("change", e => {
  draft.imageAgent = e.target.value;
  delete sendErrors[sendKey(draft.agent)];
  saveDraft(); renderRouting(); updateCreate();
});

$("turnSkill").addEventListener("change", e => {
  draft.skill = e.target.value;
  delete sendErrors[sendKey(draft.agent)];
  saveDraft(); renderRouting(); updateCreate();
});

$("agentSelectBtn").addEventListener("click", e => {
  e.stopPropagation();
  setAgentMenuOpen(!agentMenuOpen);
});

$("agentToggle").addEventListener("click", () => setAgentOpen(true, { focusInput: true }));
$("closeAgent").addEventListener("click", () => setAgentOpen(false));

// Top-left project rename (double-click) & project switcher popover
$("projectTitle").addEventListener("dblclick", e => {
  e.stopPropagation();
  beginProjectRename();
});
$("projectTitle").addEventListener("keydown", e => {
  if (e.key === "Enter" || e.key === "F2") {
    e.preventDefault();
    beginProjectRename();
  }
});
$("projectTitleInput").addEventListener("keydown", e => {
  if (e.key === "Enter" && !e.isComposing) {
    e.preventDefault();
    finishProjectRename(true);
  } else if (e.key === "Escape") {
    e.preventDefault();
    e.stopPropagation();
    finishProjectRename(false);
  }
});
$("projectTitleInput").addEventListener("blur", () => finishProjectRename(true));

$("projectMenuBtn").addEventListener("click", e => {
  e.stopPropagation();
  if (renamingProject) finishProjectRename(true);
  setProjectMenuOpen(!projectMenuOpen);
});
$("newProjectBtn").addEventListener("click", () => {
  $("newProjectBtn").hidden = true;
  $("newProjectForm").hidden = false;
  $("newProjectInput").value = "";
  $("newProjectInput").focus();
});
$("newProjectForm").addEventListener("submit", e => {
  e.preventDefault();
  createNewProject($("newProjectInput").value);
});
$("newProjectInput").addEventListener("keydown", e => {
  if (e.key === "Escape") {
    e.preventDefault();
    e.stopPropagation();
    $("newProjectForm").hidden = true;
    $("newProjectBtn").hidden = false;
  }
});
document.addEventListener("pointerdown", e => {
  if (projectMenuOpen && !e.target.closest("#projectMenu") && !e.target.closest("#projectMenuBtn")) {
    setProjectMenuOpen(false);
  }
  if (agentMenuOpen && !e.target.closest("#agentMenu") && !e.target.closest("#agentSelectBtn")) {
    setAgentMenuOpen(false);
  }
});

// Upload image onto current canvas (dock button, empty-canvas button, or drag-and-drop)
$("uploadImageBtn").addEventListener("click", () => $("uploadImageInput").click());
$("emptyUploadBtn").addEventListener("click", () => $("uploadImageInput").click());
$("uploadModelBtn").addEventListener("click", () => $("uploadModelInput").click());
$("emptyModelBtn").addEventListener("click", () => $("uploadModelInput").click());
$("blenderBtn").addEventListener("click", () => blenderWorkshop.open());
$("emptyBlenderBtn").addEventListener("click", () => blenderWorkshop.open());
$("newDesignBtn").addEventListener("click", () => modelEditor.open());
$("emptyDesignBtn").addEventListener("click", () => modelEditor.open());
$("uploadModelInput").addEventListener("change", e => {
  const file = e.target.files?.[0];
  e.target.value = "";
  if (file) modelCards.upload(file);
});
$("emptyAgentBtn").addEventListener("click", () => setAgentOpen(true, { focusInput: true }));
$("uploadImageInput").addEventListener("change", async e => {
  const file = e.target.files?.[0];
  e.target.value = "";
  if (file) await uploadCanvasImage(file);
});
$("designCanvas").addEventListener("dragover", e => {
  if (e.dataTransfer?.types?.includes("Files")) e.preventDefault();
});
$("designCanvas").addEventListener("drop", async e => {
  const files = [...(e.dataTransfer?.files || [])];
  if (!files.length) return;
  e.preventDefault();
  const model = files.find(file => /\.(stl|glb)$/i.test(file.name));
  if (model) return modelCards.upload(model, e);
  const file = files.find(f => /^image\/(png|jpeg|webp)$/.test(f.type));
  if (file) await uploadCanvasImage(file);
  else notify("请拖入 PNG、JPEG、WebP 图片，或 STL、GLB 模型。");
});

$("zoomOut").addEventListener("click", () => board.zoomBy(1 / 1.15));
$("zoomIn").addEventListener("click", () => board.zoomBy(1.15));
$("fit").addEventListener("click", () => board.fit());
$("pickRef").addEventListener("click", () => {
  if (mode === "mark") setMode("select");
  else {
    setMode("mark");
    if (window.innerWidth < 1040) setAgentOpen(false);
  }
});
$("create").addEventListener("click", () => createTurn("auto"));
$("generate").addEventListener("click", () => createTurn("image"));
$("history").addEventListener("click", () => { renderHistory(); openDialog($("historyDialog")); });
function openHandoff(nodeId, markId, sampleId) {
  const projectId = state.projectId;
  const node = nodeFor(nodeId);
  if (!node) return;
  const link = (id, submissionId) => window.canvasNodeLink(projectId, nodeId, id, submissionId);
  function current() {
    if (state.projectId !== projectId || !nodeFor(nodeId)) throw new Error("工程已切换，请在原工程重新打开交接。");
    return nodeFor(nodeId);
  }
  const getMark = id => current().handoffMarks?.find(mark => mark.id === id);
  const modelLink = id => "/api/handoff/models/" + encodeURIComponent(projectId) + "/" + encodeURIComponent(id);
  function sourceImages() {
    const archived = Object.values(state.deletedNodes).map(image => ({ ...image, label: image.label + "（已移出画布）" }));
    return [...state.nodes, ...archived];
  }
  function plainMark(mark) {
    if (!mark) return null;
    const {review, ...fields} = mark;
    return fields;
  }
  async function persist(path, fields) {
    current();
    const result = await post(path, { projectId, nodeId, ...fields });
    if (state.projectId === projectId) {
      const saved = nodeFor(nodeId);
      if (saved && result.handoffMarks) saved.handoffMarks = result.handoffMarks;
      if (saved && result.handoffViews) saved.handoffViews = result.handoffViews;
      // An earlier poll may contain the pre-save state.
      renderedCounter = ++readCounter;
      signature = "";
    }
    return result;
  }
  function exportPackage(sampleTarget) {
    return window.exportCanvasHandoff({project:state.project, projectId, node:current(),
      nodes:sourceImages(), finalId:state.finalId, link, modelLink, sampleTarget});
  }
  window.CanvasHandoff.open({projectId, node, nodes:sourceImages(), markId, sampleId, link, modelLink, getMark,
    getNodes: () => { current(); return sourceImages(); },
    reloadMark: async id => { await refresh(); return getMark(id); },
    uploadReviewImage: async file => {
      current();
      const image = await uploadProjectImage(projectId,file);
      await refresh();
      current();
      return image;
    },
    uploadReviewModel: async file => {
      current();
      return request("/api/handoff/models?projectId=" + encodeURIComponent(projectId), {
        method:"POST", headers:{"Content-Type":"application/octet-stream", "X-Model-Name":encodeURIComponent(file.name)}, body:file
      });
    },
    updateReview: (id, action, previousReview, requestId = crypto.randomUUID()) => persist("/api/handoff/review", {
      ...action, id, expectedVersion:previousReview?.version || 0, requestId
    }),
    save: (mark, previousMark) => persist("/api/handoff/mark", {mark:plainMark(mark), previousMark:plainMark(previousMark)}),
    remove: (id, previousMark) => persist("/api/handoff/mark", {remove:true, id, previousMark:plainMark(previousMark),
      previousReviewVersion:previousMark?.review?.version || 0}),
    reviewViews: () => window.HandoffReview.open({node:current(), nodes:sourceImages(),
      save:(view, frame, previousFrame) => persist("/api/handoff/view", {view, frame, previousFrame})}),
    exportPackage: () => exportPackage(),
    exportSample: (markId, submissionId) => exportPackage({markId, submissionId})
  });
}
window.openHandoffMark = openHandoff;
$("handoff").addEventListener("click", () => openHandoff(draft.baseId));
let referenceEdit = null;
$("editReferencePrompt").addEventListener("click", () => {
  referenceEdit = { projectId: state.projectId, previousReferencePrompt: state.referencePrompt || "" };
  $("referencePromptInput").value = referenceEdit.previousReferencePrompt;
  $("referencePromptDialog").querySelector(".inline-error")?.remove();
  openDialog($("referencePromptDialog"));
  $("referencePromptInput").focus();
});
$("referencePromptDialog").addEventListener("close", () => { referenceEdit = null; });
$("referencePromptForm").addEventListener("submit", async event => {
  event.preventDefault();
  const edit = referenceEdit;
  if (!edit || $("saveReferencePrompt").disabled) return;
  $("saveReferencePrompt").disabled = true;
  try {
    await post("/api/projects/reference-prompt", { ...edit, referencePrompt: $("referencePromptInput").value });
    if (edit === referenceEdit) {
      $("referencePromptDialog").close();
      $("referencePromptCard").open = true;
    }
    await refresh();
  } catch (error) {
    if (edit === referenceEdit) showError(error);
  } finally {
    $("saveReferencePrompt").disabled = false;
  }
});
$("instruction").value = draft.messages[draft.agent] || "";
$("instruction").addEventListener("input", e => {
  draft.messages[draft.agent] = e.target.value;
  if (!draft.outbox[draft.agent]) delete sendErrors[sendKey(draft.agent)];
  saveDraft(); updateCreate();
});
$("instruction").addEventListener("keydown", e => {
  if (e.key === "Enter" && !e.isComposing && (e.ctrlKey || e.metaKey)) {
    e.preventDefault(); createTurn("auto");
  }
});

// Global shortcuts: ⌘K / Ctrl+K toggles Agent popup; Esc collapses popup; V/H/M switch canvas tools
window.addEventListener("keydown", e => {
  if (document.querySelector("dialog[open]")) return;
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    setAgentOpen(!agentOpen, { focusInput: !agentOpen });
    return;
  }
  if (e.key === "Escape") {
    if (agentMenuOpen) { setAgentMenuOpen(false); return; }
    if (projectMenuOpen) { setProjectMenuOpen(false); return; }
    if (mode === "mark" || mode === "sketch") { setMode("select"); return; }
    if (agentOpen) { setAgentOpen(false); return; }
  }
  const tag = document.activeElement?.tagName;
  if (tag === "TEXTAREA" || tag === "INPUT" || tag === "SELECT") return;
  if (mode === "sketch" && (e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === "z") {
    e.preventDefault(); undoStroke(); return;
  }
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  const key = e.key.toLowerCase();
  if (key === "v") setMode("select");
  else if (key === "h") setMode("pan");
  else if (key === "m") setMode("mark");
  else if (key === "p") setMode("sketch");
});

window.addEventListener("resize", updatePanelInset);

setAgentOpen(agentOpen);
render();
if (location.protocol === "file:") connection(false);
openCanvasLocation();
setInterval(() => { if (!document.hidden) refresh(); }, 1500);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
