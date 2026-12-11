const assert = require("node:assert/strict");
const test = require("node:test");

global.window = {};
require("../assets/handoff-review.js");
const { layout, comparison } = window.HandoffReview;
const dimension = (axis, value, status = "confirmed") => ({ kind: "dimension", axis, value, status });
const frames = Object.fromEntries(["front", "left", "right", "top"].map(role => [
  role, { sourceNodeId: role, x: .25, y: .25, w: .5, h: .5 }
]));
const sizes = new Map([
  ["front", { width: 200, height: 1200 }],
  ["left", { width: 100, height: 1200 }],
  ["right", { width: 100, height: 1600 }],
  ["top", { width: 200, height: 100 }]
]);

test("all crops use the tallest observed outline, a fixed elevation baseline and a centered top view", () => {
  const marks = [dimension("width", 20), dimension("depth", 10), dimension("height", 120)];
  const plan = layout(frames, sizes, marks);
  const { front, left, right, top } = plan.boxes;
  assert.equal(plan.shared, true);
  assert.equal(front.width, left.width * 2);
  assert.equal(front.width, top.width);
  assert.equal(front.height, left.height);
  assert.equal(right.height, 160);
  assert.equal(top.height, left.width);
  assert.equal(top.y + top.height / 2, 100);
  for (const box of [front, left, right]) {
    assert.equal(box.y + box.height, 180);
    assert.ok(box.y >= 20);
  }
});

test("without depth the drawings fit individually and available width still estimates height", () => {
  const marks = [dimension("width", 20, "pending")];
  const plan = layout(frames, sizes, marks);
  assert.equal(plan.shared, false);
  assert.match(plan.description, /独立预览.*缺少总深/);
  assert.equal(plan.boxes.front.height, plan.boxes.right.height);
  const text = comparison("front", frames.front, sizes.get("front"), marks);
  assert.match(text, /含待核对尺寸.*图中总高折算约 120 mm.*缺少总高/);
});

test("an invalid legacy value, an absent value and conflicting dimensions have distinct reports", () => {
  const width = dimension("width", 20);
  for (const value of [0, -1]) {
    const plan = layout(frames, sizes, [width, dimension("depth", value)]);
    assert.equal(plan.shared, false);
    assert.match(plan.description, /总深含无效数值/);
  }
  const blank = layout(frames, sizes, [width, dimension("depth", undefined, "pending")]);
  assert.match(blank.description, /总深尚未填写数值/);
  const conflict = [width, dimension("depth", 10), dimension("depth", 11)];
  assert.match(layout(frames, sizes, conflict).description, /独立预览.*总深数值冲突/);
  assert.match(comparison("top", frames.top, sizes.get("top"), conflict), /折算约 10 mm.*总深数值冲突/);
  conflict[2].status = "pending";
  const resolved = layout(frames, sizes, conflict);
  assert.equal(resolved.shared, true);
  assert.match(resolved.description, /总深另有待核对值与已确认值不一致/);
});
