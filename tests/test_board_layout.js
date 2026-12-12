const assert = require("node:assert/strict");
const test = require("node:test");

global.window = {};
require("../board.js");
const { layout } = window.StudioBoard;

const image = (id, parentId = null, boardPosition) => ({ id, parentId, boardPosition, generationPrompt: id });
const at = (plan, id) => {
  const { x, y } = plan.items.get(id);
  return { x, y };
};

test("a legacy single result clears the dragged base and its prompt after reopening", () => {
  const position = { x: 12, y: 610 };
  const state = {
    nodes: [image("A", null, position), image("B"), image("C"), image("D"), image("A1", "A")],
    turns: [{ id: "roots", resultIds: ["A", "B", "C", "D"] }, { id: "edit", baseId: "A", resultId: "A1" }],
    tasks: []
  };
  const plan = layout(JSON.parse(JSON.stringify(state)));
  assert.deepEqual(at(plan, "A"), position);
  assert.deepEqual(at(plan, "B"), { x: 340, y: 0 });
  assert.deepEqual(at(plan, "A1"), { x: 12, y: 1216 });
  assert.equal(plan.items.get("A1").parent, "A");
});

test("three alternatives replace only their own placeholders and leave existing branches in place", () => {
  const state = { nodes: [image("A"), image("B"), image("B1", "B")], tasks: [], turns: [] };
  const original = layout(state);
  const variants = ["A1", "A2", "A3"].map(title => ({ title, status: "queued" }));
  state.turns.push({ id: "edit", baseId: "A", mode: "image", status: "running", variants });
  const pending = layout(state);
  const slots = variants.map((_, i) => at(pending, "pending:edit:" + i));
  assert.ok(slots[0].y > original.items.get("A").height);
  assert.ok(slots.every(slot => slot.y === slots[0].y && Math.abs(slot.x - at(original, "B1").x) >= 286));
  assert.equal(slots[1].x - slots[0].x, 340);
  assert.equal(slots[2].x - slots[1].x, 340);

  // Direction order must come from the request, even if results arrive out of order.
  for (const index of [1, 0, 2]) {
    const resultId = variants[index].title;
    state.nodes.push(image(resultId, "A"));
    Object.assign(variants[index], { resultId, status: "done" });
    const plan = layout(JSON.parse(JSON.stringify(state)));
    assert.equal(plan.items.size, 6);
    for (const id of ["A", "B", "B1"]) assert.deepEqual(at(plan, id), at(original, id));
    variants.forEach(({ resultId }, i) => {
      const id = resultId || "pending:edit:" + i;
      assert.deepEqual(at(plan, id), slots[i]);
      assert.equal(plan.items.get(id).parent, "A");
    });
  }
});

test("nested results avoid a manually placed card and keep the selected version's coordinates", () => {
  const position = { x: -122.5, y: 48 };
  const obstacle = { x: -120, y: 900 };
  const state = {
    nodes: [image("A"), image("A1", "A", position), image("B", null, obstacle)],
    tasks: [{ id: "task", status: "pending", baseId: "A1" }]
  };
  const pending = layout(state);
  const slot = at(pending, "pending:task");
  assert.ok(slot.x >= obstacle.x + 286);
  assert.ok(slot.y > position.y + pending.items.get("A1").height);
  state.tasks[0].status = "completed";
  state.nodes.push(image("A2", "A1"));
  const result = layout(state);
  assert.deepEqual(at(result, "A1"), position);
  assert.deepEqual(at(result, "B"), obstacle);
  assert.deepEqual(at(result, "A2"), slot);
});

test("moving one result preserves the other slots in a batch shifted by a neighboring branch", () => {
  const ids = ["A1", "A2", "A3"];
  const state = {
    nodes: [image("A"), image("B"), image("B1", "B"), ...ids.map(id => image(id, "A"))],
    tasks: [], turns: [{ id: "edit", baseId: "A", resultIds: ids }]
  };
  const before = layout(state);
  assert.equal(at(before, "A1").x, 680);
  for (const id of ids) {
    const moved = JSON.parse(JSON.stringify(state));
    const position = { x: 2250, y: 620 };
    moved.nodes.find(n => n.id === id).boardPosition = position;
    const after = layout(moved);
    for (const node of state.nodes) {
      assert.deepEqual(at(after, node.id), node.id === id ? position : at(before, node.id));
    }
  }

  // If dropped on a sibling, only that sibling has to find a new slot.
  state.nodes.find(n => n.id === "A3").boardPosition = at(before, "A1");
  const collision = layout(state);
  assert.deepEqual(at(collision, "A3"), at(before, "A1"));
  assert.deepEqual(at(collision, "A2"), at(before, "A2"));
  assert.deepEqual(at(collision, "A1"), at(before, "A3"));
});

test("concurrent agents keep request order when the later turn finishes first", () => {
  const turns = ["Codex", "Antigravity"].map(agent =>
    ({ id: agent, agent, baseId: "A", mode: "image", status: "running" }));
  const state = { nodes: [image("A"), image("legacy", "A")], tasks: [], turns };
  const before = layout(state);
  const slots = turns.map(turn => at(before, "pending:" + turn.id));
  for (const i of [1, 0]) {
    const resultId = "result-" + i;
    state.nodes.push(image(resultId, "A"));
    Object.assign(turns[i], { resultId, status: "done" });
    const after = layout(JSON.parse(JSON.stringify(state)));
    assert.deepEqual(at(after, "legacy"), at(before, "legacy"));
    turns.forEach((turn, j) => assert.deepEqual(at(after, turn.resultId || "pending:" + turn.id), slots[j]));
  }
});

test("deleted single and batch results leave only live cards and unfinished work on the board", () => {
  const state = {
    nodes: [image("A"), image("A2", "A"), image("A4", "A")],
    deletedNodes: {
      A1: { id: "A1", parentId: "A" },
      A3: { id: "A3", parentId: "A" }
    },
    tasks: [{ id: "manual", status: "pending", baseId: "A1" }],
    turns: [
      { id: "collage", status: "done", baseId: "A", resultId: "A1" },
      { id: "directions", status: "running", baseId: "A1", variants: [
        { status: "done", resultId: "A2" },
        { status: "done", resultId: "A3" },
        { status: "done", resultId: "A4" },
        { status: "running" }
      ] }
    ]
  };
  const { items } = layout(state);
  assert.deepEqual(new Set(items.keys()), new Set(["A", "A2", "A4", "pending:manual", "pending:directions:3"]));
  for (const id of ["A2", "A4", "pending:manual", "pending:directions:3"]) assert.equal(items.get(id).parent, "A");
  assert.equal(items.get("A4").title, "方向 3");
});
