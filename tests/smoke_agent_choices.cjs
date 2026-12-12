// With Playwright and Chrome available: node tests/smoke_agent_choices.cjs
// An ephemeral server uses the real canvas routes with two stub providers.
'use strict';
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { once } = require('node:events');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const readline = require('node:readline');
const { chromium } = require('playwright');

const output = fs.mkdtempSync(path.join(os.tmpdir(), 'juu-routing-ui-'));
const fit = 'product-fit-validation';
const codex = 'Codex', agy = 'Antigravity';

async function exercise(page, { url, root }) {
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/*', route => route.request().url().startsWith(url) ? route.continue() : route.abort());
  const ready = () => page.waitForSelector('#connection[data-state="online"]', { state: 'attached' });
  const agent = () => page.textContent('#currentAgentName');
  const image = () => page.inputValue('#imageAgent');
  const calls = () => fs.readFileSync(path.join(root, 'calls.jsonl'), 'utf8').trim().split('\n').map(s => JSON.parse(s));
  const offline = async name => {
    for (const agent of [agy, codex]) {
      const flag = path.join(root, agent + '.offline');
      if (name === agent) fs.writeFileSync(flag, '');
      else if (fs.existsSync(flag)) fs.unlinkSync(flag);
    }
    await page.fill('#instruction', '此轮检查额度耗尽后的可用渠道');
    await page.waitForFunction(([chat, image]) =>
      document.querySelector('#create').disabled === chat &&
      document.querySelector('#generate').disabled === image, [name === agy, name === codex]);
  };
  const screen = async name => {
    await page.mouse.move(12, 20);
    await page.locator('#designChat').screenshot({ path: path.join(output, name + '.png') });
  };
  async function choose(next) {
    const previous = await image();
    await page.click('#agentSelectBtn');
    await page.locator('#agentMenu .agent-option').filter({ hasText: next }).click();
    assert.equal(await agent(), next);
    assert.equal(await image(), previous, 'Choosing an agent must not change the image tool');
  }
  async function send(text, mode, skill) {
    const expected = [await agent(), await image(), skill, mode];
    await page.selectOption('#turnSkill', skill);
    await page.fill('#instruction', text);
    const [res] = await Promise.all([
      page.waitForResponse('**/api/chat'),
      page.click(mode === 'image' ? '#generate' : '#create')
    ]);
    assert.equal(res.status(), 202, await res.text());
    const body = res.request().postDataJSON();
    assert.deepEqual([body.agent, body.imageAgent, body.skill, body.mode], expected);
    await page.waitForFunction(async id => {
      const data = await (await fetch('/api/state')).json();
      return data.turns.some(t => t.id === id && t.status !== 'running');
    }, body.id, { polling: 150 });
    const data = await page.evaluate(async () => (await fetch('/api/state')).json());
    const turn = data.turns.find(t => t.id === body.id);
    assert.equal(turn.status, 'done', turn.error);
    assert.equal(turn.directImage, mode === 'image');
    assert.equal(turn.activeAgent, undefined);
    assert.deepEqual(turn.skills, skill === 'none' ? [] : [fit]);
    const row = page.locator('#chatLog [data-turn-id="' + body.id + '"]');
    await row.locator(turn.resultId ? '.chat-result' : '.chat-reply').waitFor();
    assert.equal(await page.inputValue('#turnSkill'), 'auto');
    if (skill !== 'none') assert.match(await row.innerText(), /产品配合与尺寸验证/);
    if (turn.resultId) {
      const node = data.nodes.find(n => n.id === turn.resultId);
      assert.equal(node.source, body.imageAgent);
      assert.equal(node.generationPrompt, '测试图 ' + node.source);
      assert.ok((await row.innerText()).includes(node.source === codex ? 'OpenAI' : 'Nano Banana'));
    }
    return turn;
  }
  await page.goto(url);
  await ready();
  assert.equal(await agent(), codex);
  assert.equal(await image(), codex);
  await page.selectOption('#imageAgent', agy);
  const question = '带膜卡夹怎么检查？先不要画';
  assert.ok(!(await send(question, 'auto', 'auto')).resultId);
  await page.fill('#instruction', '保留外框的圆角');
  await choose(agy);
  assert.equal(await page.inputValue('#instruction'), '保留外框的圆角');
  await page.selectOption('#imageAgent', codex);
  await page.selectOption('#turnSkill', fit);
  await screen('primary');
  await offline(codex);
  assert.ok(!(await send('先讨论卡槽，只要文字', 'auto', 'none')).resultId);
  assert.deepEqual(calls().map(c => c[0]), [codex, agy]);
  assert.ok(calls()[0][2].includes('SKILL_SENTINEL'));
  assert.ok(calls()[1][2].includes(question), 'History must follow the project across providers');
  assert.ok(!calls()[1][2].includes('SKILL_SENTINEL'));
  await offline(null);
  await choose(codex);
  for (const main of [codex, agy]) {
    if (main !== await agent()) await choose(main);
    for (const target of [agy, codex]) {
      await page.selectOption('#imageAgent', target);
      const before = calls().length;
      const turn = await send('生成一张收纳盒设计图，保留圆角', 'auto', fit);
      assert.ok(turn.resultId);
      const batch = calls().slice(before);
      assert.deepEqual(batch.map(c => c[0]), main === target ? [main] : [main, target]);
      assert.ok(batch.every(c => c[2].includes('SKILL_SENTINEL')));
      if (main !== target) {
        assert.ok(batch[0][1] && !batch[1][1], 'Only the image tool may generate');
        assert.ok(!batch[1][2].includes(question), 'Never forward entire history to the image tool');
      }
    }
  }
  const before = calls().length;
  await offline(agy);
  assert.ok((await send('请画一张方形盒子', 'image', fit)).resultId);
  assert.deepEqual(calls().slice(before).map(c => c[0]), [codex], 'Direct output skips the conversation');
  await offline(null);
  await page.fill('#instruction', '');
  assert.equal(await page.locator('#chatLog [data-turn-id]').count(), 7);
  await screen('results');
  await page.click('#projectMenuBtn');
  await page.click('#newProjectBtn');
  await page.fill('#newProjectInput', '第二个项目');
  await page.press('#newProjectInput', 'Enter');
  await page.locator('#projectTitle').filter({ hasText: '第二个项目' }).waitFor();
  assert.equal(await page.locator('#chatLog [data-turn-id]').count(), 0);
  if (await agent() !== codex) await choose(codex);
  await page.selectOption('#imageAgent', agy);
  await page.click('#projectMenuBtn');
  await page.locator('#projectList .project-item').filter({ hasText: '卡夹试装' }).click();
  await page.locator('#projectTitle').filter({ hasText: '卡夹试装' }).waitFor();
  await page.reload();
  await ready();
  assert.equal(await agent(), agy);
  assert.equal(await image(), codex);
  assert.equal(await page.locator('#chatLog [data-turn-id]').count(), 7);
  assert.deepEqual(errors, []);
}

async function run() {
  console.log('Screenshots', output);
  const server = spawn('python3', ['-B', path.join(__dirname, 'mock_agent_server.py')], {
    stdio: ['pipe', 'pipe', 'inherit']
  });
  const closed = once(server, 'close');
  let browser;
  try {
    const input = readline.createInterface({ input: server.stdout });
    const [first] = await Promise.race([once(input, 'line'), closed.then(() => assert.fail('Server exited'))]);
    const config = JSON.parse(first);
    assert.match(config.url, /^http:\/\/127\.0\.0\.1:\d+\/$/);
    browser = await chromium.launch({ channel: 'chrome', headless: true });
    const page = await browser.newPage({ viewport: { width: 1340, height: 860 } });
    page.setDefaultTimeout(10000);
    await exercise(page, config);
    console.log('All four routes, project history, skill selection and direct generation passed');
  } finally {
    server.stdin.end();
    await browser?.close();
    await closed;
  }
}
run().catch(e => { console.error(e); process.exitCode = 1; });
