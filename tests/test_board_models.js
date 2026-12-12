const assert = require("node:assert/strict");
const test = require("node:test");

global.window = {};
require("../board.js");
const { StudioBoard } = window;
const model = (id, sourceNodeId = null, boardPosition = null) => ({ id, sourceNodeId, boardPosition, pins: [] });
const at = (plan, id) => {
  const { x, y } = plan.items.get(id);
  return { x, y };
};

test("linked and independent models fill free space without joining an image version group", () => {
  const state = {
    nodes: [{ id: "A", generationPrompt: "原文" }, { id: "B" }],
    tasks: [{ id: "t", status: "pending", baseId: "A" }]
  };
  const old = StudioBoard.layout(state);
  const models = [model("1", "A"), model("2", "B"), model("3")];
  const plan = StudioBoard.layout({ ...state, models });
  for (const id of old.items.keys()) assert.deepEqual(at(plan, id), at(old, id));
  assert.deepEqual(at(plan, "model:1"), { x: 680, y: 0 });
  assert.deepEqual(at(plan, "model:2"), { x: 1054, y: 0 });
  assert.deepEqual(at(plan, "model:3"), { x: 1428, y: 0 });
  assert.equal(plan.items.get("model:1").parent, undefined);
  assert.equal(plan.items.get("model:1").model.sourceNodeId, "A");
  assert.equal(plan.items.get("pending:t").parent, "A");
  const edges = [];
  StudioBoard.prototype.drawConnections.call({
    plan, lines: { replaceChildren() {} }, referenceEdges: [],
    versionLine: (source, item) => edges.push(["version", source.id, item.id]),
    modelLine: (source, item) => edges.push(["model", source.id, item.id])
  });
  assert.deepEqual(edges, [
    ["version", "A", "pending:t"], ["model", "A", "model:1"], ["model", "B", "model:2"]
  ]);
});

test("manual model positions reserve their full width and survive source removal", () => {
  const position = { x: -25, y: 0 };
  const models = [model("m", "A", position)];
  const plan = StudioBoard.layout({ nodes: [{ id: "A" }], tasks: [], models });
  assert.deepEqual(at(plan, "model:m"), position);
  assert.deepEqual(at(plan, "A"), { x: position.x + 320 + 54, y: 0 });
  models[0].sourceNodeId = null;
  const reopened = StudioBoard.layout({ nodes: [], tasks: [], models });
  assert.deepEqual(at(reopened, "model:m"), position);
  assert.equal(reopened.ordered.length, 1);
});

test("a model drop and focus both account for viewport transforms and the wider card", () => {
  const board = Object.create(StudioBoard.prototype);
  board.container = { getBoundingClientRect: () => ({ left: 20, top: 10 }), clientWidth: 400, clientHeight: 900 };
  Object.assign(board, { tx: 130, ty: -15, scale: .5, rightInset: 0, transform() {} });
  const position = board.modelDropPosition(350, 95);
  assert.deepEqual(position, { x: 240, y: 20 });
  board.plan = StudioBoard.layout({ nodes: [], tasks: [], models: [model("1", null, position)] });
  board.scale = 2;
  board.focusGroup(["model:1"], false);
  assert.equal(board.scale, (400 - 44) / 320);
  assert.equal(board.tx + board.scale * (position.x + 160), 200);
});

test("models retain the viewer on refresh and release it on removal or project switch", () => {
  const board = Object.create(StudioBoard.prototype);
  const released = [];
  let mounts = 0;
  Object.assign(board, {
    container: { dataset: {} }, world: { append() { mounts++; } }, ui: {}, state: { projectId: "p" },
    cards: new Map(), prompts: new Map(), frames: new Map(), drawConnections() {},
    callbacks: {
      makeModel(model, card) {
        return card || { dataset: {}, classList: { add() {}, toggle() {} }, style: {}, remove() {} };
      },
      removeModel: card => released.push(card)
    }
  });
  const state = { projectId: "p", nodes: [], tasks: [], models: [model("1")] };
  board.setData(state);
  const first = board.cards.get("model:1");
  state.models[0].boardPosition = { x: -80, y: 102 };
  board.setData(state);
  assert.equal(board.cards.get("model:1"), first);
  assert.equal(first.style.left, "-80px");
  assert.equal(mounts, 1);
  board.discardDraft = () => {};
  board.setData({ ...state, projectId: "q" });
  assert.equal(released[0], first);
  const second = board.cards.get("model:1");
  assert.notEqual(second, first);
  board.setData({ ...state, projectId: "q", models: [] });
  assert.equal(released[1], second);
  assert.equal(board.cards.size, 0);
});

test("dragging a model header moves only the model, without selecting it as an image", () => {
  const board = Object.create(StudioBoard.prototype);
  const saved = [];
  const card = { dataset: { modelId: "m" }, closest: query => query.includes(".sb-model") ? card : null };
  Object.assign(board, {
    plan: StudioBoard.layout({ nodes: [], tasks: [], models: [model("m")] }),
    ui: { mode: "select" }, scale: .5, tx: 100, ty: 50, world: {}, pointerMap: new Map(),
    cards: new Map(), prompts: new Map(), positionCard() {}, drawConnections() {}, discardDraft() {},
    container: {
      dataset: {}, setPointerCapture() {}, focus() {},
      getBoundingClientRect: () => ({ left: 0, top: 0 })
    },
    callbacks: { onBase: assert.fail, onMove: assert.fail, onModelMove: (...args) => saved.push(args) }
  });
  const press = { pointerId: 1, button: 0, clientX: 120, clientY: 56, target: card, preventDefault() {} };
  board.pointerStart(press);
  board.pointerEnd(press, false);
  assert.equal(saved.length, 0);
  board.pointerStart(press);
  const release = { ...press, clientX: 150, clientY: 42 };
  board.pointerMove(release);
  assert.deepEqual(at(board.plan, "model:m"), { x: 60, y: -28 });
  board.pointerEnd(release, false);
  assert.deepEqual(saved, [["m", { x: 60, y: -28 }]]);
});

test("model viewport input is isolated from board gestures and global shortcuts", () => {
  const board = Object.create(StudioBoard.prototype);
  const events = {};
  board.container = { addEventListener(name, handler) { events[name] = handler; } };
  board.world = {};
  board.pointerMap = new Map();
  window.addEventListener = () => {};
  board.installInput();
  const target = { closest: selector => selector.includes("[data-model-interactive]") };
  const event = { button: 0, target, preventDefault: assert.fail };
  events.pointerdown(event);
  assert.equal(board.pointerMap.size, 0);
  events.wheel({ ...event, ctrlKey: true });
  let stopped = false;
  events.keydown({ ...event, code: "Space", stopPropagation: () => { stopped = true; } });
  assert.equal(stopped, true);
});

test("a saved model version follows its moved parent and falls back to the image if removed", () => {
  const a = model("a", "A", {x:410,y:82});
  const b = {...model("b", "A"), parentModelId:"a"};
  const state = {nodes:[{id:"A"}],tasks:[],models:[a,b]};
  const layout = StudioBoard.layout(state);
  assert.deepEqual(at(layout, "model:b"), {x:784,y:82});
  const link = plan => {
    const edges = [];
    StudioBoard.prototype.drawConnections.call({
      plan, lines:{replaceChildren() {}}, referenceEdges:[],
      modelLine:(p,c) => edges.push([p.id,c.id])
    });
    return edges;
  };
  assert.deepEqual(link(layout), [["A","model:a"],["model:a","model:b"]]);
  assert.deepEqual(link(StudioBoard.layout({...state,models:[b]})), [["A","model:b"]]);
});
