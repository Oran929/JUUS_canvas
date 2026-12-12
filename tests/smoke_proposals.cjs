// Called with a fresh stand and one linked reference. No provider calls or credits.
'use strict';
const assert = require('node:assert/strict');
const path = require('node:path');

async function exerciseProposals(page, tmp) {
  const endpoint = '**/api/models/propose';
  const source = await page.inputValue('#deSource');
  assert.ok(source, 'A reference image must be selected for the attachment test');
  const attach = page.locator('#deAttach');
  const proposal = page.locator('#deProposal');
  const instruction = '把底座加宽 10 mm，卡槽再向后倾斜 3 度，保持槽宽不变。';
  const summary = '示例提案 · 加宽底座并调整后倾角，保留卡槽净宽。';
  const values = () => page.locator('#deParams input[type="number"]').evaluateAll(inputs =>
    Object.fromEntries(inputs.map(el => [el.id.slice(3), el.valueAsNumber])));
  const original = await values();
  assert.equal(original.width, 96);
  assert.equal(original.tilt, 12);
  const suggested = { ...original, width: 106, tilt: 15 };
  let release;
  const hold = new Promise(resolve => { release = resolve; });
  let calls = 0;
  const mock = async route => {
    if (++calls === 3) await hold;
    await route.fulfill({ json: { params: suggested, summary } });
  };
  async function ask(includeImage) {
    await page.fill('#deInstruction', instruction);
    const [req] = await Promise.all([page.waitForRequest(endpoint), page.click('#deAsk:enabled')]);
    assert.equal(req.method(), 'POST');
    const body = req.postDataJSON();
    assert.equal(body.instruction, instruction);
    assert.equal(body.sourceNodeId ?? null, includeImage ? source : null);
    assert.equal(body.design.kind, 'stand');
    assert.deepEqual(body.design.params, original);
  }
  // Block both paid endpoints even if the UI accidentally changes request URLs.
  const guard = /\/api\/(?:models\/propose|chat)(?:\?|$)/;
  const block = route => route.abort();
  await page.route(guard, block);
  await page.route(endpoint, mock);
  try {
    assert.equal(await attach.isChecked(), false);
    await ask(false);
    await proposal.filter({ hasText: summary }).waitFor();
    const diff = await proposal.innerText();
    for (const text of ['96', '106', '12', '15']) assert.ok(diff.includes(text), diff);
    assert.deepEqual(await values(), original, 'Proposal must wait for explicit acceptance');
    await page.mouse.move(4, 100);
    await page.screenshot({ path: path.join(tmp, 'proposal.png'), scale: 'css' });
    await page.click('#deApply');
    await page.waitForSelector('#deSave:enabled');
    assert.deepEqual(await values(), suggested);
    await page.click('#deUndo');
    await page.waitForSelector('#deSave:enabled');
    assert.deepEqual(await values(), original);

    await attach.check();
    await ask(true);
    await page.click('#deDismiss');
    await proposal.waitFor({ state: 'hidden' });
    assert.deepEqual(await values(), original);
    await attach.uncheck();

    // Hold the response until a conflicting manual change is already visible.
    await ask(false);
    await page.fill('#de-width', '98');
    release();
    await page.locator('#deStatus').filter({ hasText: '旧提案已忽略' }).waitFor({ state: 'attached' });
    await page.waitForSelector('#deAsk:enabled');
    assert.equal(await proposal.isVisible(), false, 'A stale proposal should be discarded');
    assert.deepEqual(await values(), { ...original, width: 98 });
    await page.click('#deUndo');
    await page.fill('#deInstruction', '');
    await page.waitForSelector('#deSave:enabled');
    assert.deepEqual(await values(), original);
    assert.equal(calls, 3);
    console.log('Mock AI proposal, opt-in attachment, explicit acceptance, undo and stale response passed');
  } finally {
    release();
    await page.unroute(endpoint, mock);
    await page.unroute(guard, block);
  }
}

module.exports = { exerciseProposals };
