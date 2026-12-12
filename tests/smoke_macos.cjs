// Run with Playwright available, passing an extracted .app. Never use the live workspace.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { _electron } = require('playwright');
const { exerciseModels, verifyModels } = require('./smoke_models.cjs');

const exe = path.resolve(process.argv[2], 'Contents/MacOS/Juu Studio Canvas');
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'juu-electron-'));
const feed = path.join(tmp, 'empty');
fs.mkdirSync(feed);
fs.writeFileSync(path.join(tmp, 'update-source.txt'), feed);
const env = { ...process.env, JUU_CANVAS_TEST_DIR: tmp };
delete env.ELECTRON_RUN_AS_NODE;
const intel = process.argv.includes('--intel');
let executablePath = exe;
if (intel) {
  executablePath = path.join(tmp, 'intel');
  env.JUU_TEST_EXE = exe;
  fs.writeFileSync(executablePath, '#!/bin/sh\nexec /usr/bin/arch -x86_64 "$JUU_TEST_EXE" "$@"\n', { mode: 0o700 });
}
console.log('Test workspace', tmp);
const errors = [];
let savedModels;

async function run(reopen) {
  const desktop = await _electron.launch({ executablePath, env, timeout: 30000 });
  const watchdog = setTimeout(() => desktop.process().kill('SIGKILL'), 105000);
  try {
    const page = await desktop.firstWindow({ timeout: 10000 });
    page.setDefaultTimeout(12000);
    page.on('pageerror', e => errors.push(e.message));
    page.on('console', msg => {
      if (msg.type() === 'error') {
        console.error('renderer', msg.text().slice(0, 300));
        errors.push(msg.text().slice(0, 300));
      }
    });
    await page.waitForURL('http://127.0.0.1:28766/');
    await page.waitForSelector('#connection[data-state="online"]', { state: 'attached', timeout: 20000 });
    assert.equal(await page.evaluate(() => typeof window.require), 'undefined');
    const data = await desktop.evaluate(({ BrowserWindow, app }) => {
      const w = BrowserWindow.getAllWindows()[0];
      const p = w.webContents.getLastWebPreferences();
      return [app.getPath('sessionData'), p.sandbox, p.contextIsolation, p.nodeIntegration];
    });
    assert.deepEqual(data, [path.join(tmp, 'Desktop'), true, true, false]);
    const architecture = await desktop.evaluate(() => process.arch);
    if (intel) assert.equal(architecture, 'x64');
    console.log('Isolated desktop connected', architecture, await page.title());
    if (reopen) {
      await page.waitForSelector('.sb-node');
      assert.equal(await page.locator('#instruction').inputValue(), '未发送的文字草稿');
      assert.equal(await page.textContent('#currentAgentName'), 'Antigravity');
      assert.equal(await page.inputValue('#imageAgent'), 'Codex');
      assert.equal(await page.locator('#projectTitle').innerText(), '桌面测试');
      console.log('Project, image and draft restored');
      await verifyModels(page, savedModels);
      return;
    }
    const menu = async label => desktop.evaluate(({ Menu }, label) => {
      const item = Menu.getApplicationMenu().items.flatMap(group => group.submenu.items).find(i => i.label === label);
      item.click();
    }, label);
    await menu('新建项目…');
    await page.fill('#newProjectInput', '桌面测试');
    await menu('新建项目…');
    assert.equal(await page.inputValue('#newProjectInput'), '桌面测试');
    await page.press('#newProjectInput', 'Enter');
    await page.getByText('桌面测试', { exact: true }).first().waitFor();
    const [chooser] = await Promise.all([page.waitForEvent('filechooser'), menu('导入图片…')]);
    const example = path.join(__dirname, '../dist/Mac/卡座建模预览.png');
    await chooser.setFiles({
      name: '参考图.png', mimeType: 'image/png',
      buffer: fs.existsSync(example) ? fs.readFileSync(example) : await page.locator('.brand-mark').screenshot()
    });
    await page.waitForSelector('.sb-node');
    const wasOpen = await page.getAttribute('body', 'data-agent-open');
    if (wasOpen !== 'true') await page.click('#agentToggle');
    await page.click('#agentSelectBtn');
    await page.locator('#agentMenu .agent-option').filter({ hasText: 'Antigravity' }).click();
    assert.equal(await page.inputValue('#imageAgent'), 'Codex');
    await page.selectOption('#imageAgent', 'Antigravity');
    assert.equal(await page.textContent('#currentAgentName'), 'Antigravity');
    await page.selectOption('#imageAgent', 'Codex');
    const skills = await page.locator('#turnSkill option').allTextContents();
    console.log('Skill choices in packaged desktop', skills);
    if (skills.includes('产品配合与尺寸验证')) {
      await page.selectOption('#turnSkill', 'product-fit-validation');
      await page.fill('#instruction', '带膜卡夹放到底时，怎么避免袋角被挤皱？先讨论，不出图。');
      await page.locator('#designChat').screenshot({ path: path.join(tmp, 'choices.png'), scale: 'css' });
      await page.fill('#instruction', '');
      await page.selectOption('#turnSkill', 'auto');
    }
    if (wasOpen !== 'true') await page.click('#closeAgent');
    await page.keyboard.press('Meta+k');
    await page.waitForFunction(prev => document.body.dataset.agentOpen !== prev, wasOpen);
    await page.keyboard.press('Meta+k');
    await page.waitForFunction(prev => document.body.dataset.agentOpen === prev, wasOpen);
    await page.locator('button[data-mode="sketch"]').click();
    const frame = await page.locator('.sb-frame').first().boundingBox();
    await page.mouse.move(frame.x + 30, frame.y + 40);
    await page.mouse.down();
    await page.mouse.move(frame.x + 130, frame.y + 110, { steps: 10 });
    await page.mouse.up();
    await page.waitForSelector('.sb-sketch');
    await page.keyboard.press('Meta+z');
    await page.waitForSelector('.sb-sketch', { state: 'detached', timeout: 2500 });
    await page.keyboard.press('Escape');
    console.log('Agent shortcut, drawing and undo passed');
    const zoom = await page.locator('#zoomValue').innerText();
    await menu('缩小');
    await page.waitForFunction(z => document.getElementById('zoomValue').innerText !== z, zoom);
    await menu('适应画布');
    await menu('版本记录');
    await page.waitForSelector('#historyDialog[open]');
    const warning = await desktop.evaluate(({ app, dialog }) => new Promise(resolve => {
      const previous = dialog.showMessageBox;
      dialog.showMessageBox = async (_win, options) => {
        dialog.showMessageBox = previous;
        resolve(options.message);
        return { response: 0 };
      };
      app.quit();
    }));
    assert.match(warning, /编辑/);
    await page.keyboard.press('Escape');
    await page.waitForSelector('#historyDialog[open]', { state: 'hidden' });
    const exported = path.join(tmp, 'handoff.html');
    await desktop.evaluate(({ session }, file) => {
      session.defaultSession.once('will-download', (_event, download) => download.setSavePath(file));
    }, exported);
    await page.click('#handoff');
    await page.click('[data-hf="export"]');
    await page.waitForSelector('[data-hf="export"]:enabled');
    await page.click('[data-hf="close"]');
    for (let i = 0; i < 40 && !fs.existsSync(exported); i++) {
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    const html = fs.readFileSync(exported, 'utf8');
    assert.match(html, /五视图比例核对/);
    assert.match(html, /data:image\/png;base64/);
    console.log('Offline handoff with embedded image passed');
    savedModels = await exerciseModels(page, menu, tmp);
    if (!await page.isVisible('#instruction')) await menu('显示或收起 Agent');
    await page.focus('#instruction');
    await page.keyboard.insertText('text');
    await page.keyboard.press('Meta+z');
    await page.waitForFunction(() => !document.querySelector('#instruction').value, null, { timeout: 2500 });
    await page.fill('#instruction', '未发送的文字草稿');
    await menu('关闭窗口');
    assert.equal(await desktop.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].isVisible()), false);
    assert.equal((await fetch('http://127.0.0.1:28766/api/activity')).status, 200);
    await menu('打开画布');
    assert.equal(await page.locator('#instruction').inputValue(), '未发送的文字草稿');
    await page.screenshot({ path: path.join(tmp, 'canvas.png'), scale: 'css' });
    console.log('Menus, image import, zoom and close / reopen passed');
  } finally {
    await desktop.evaluate(({ dialog }) => {
      dialog.showMessageBox = async () => ({ response: 1 });
    }).catch(() => {});
    await desktop.close();
    clearTimeout(watchdog);
  }
}

(async () => {
  await run(false);
  await run(true);
  await assert.rejects(fetch('http://127.0.0.1:28766/api/health'));
  assert.deepEqual(errors, []);
  console.log('PASS · clean shutdown');
})().catch(error => { console.error(error); process.exitCode = 1; });
