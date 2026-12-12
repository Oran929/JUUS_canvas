// Run with Playwright available, passing an extracted .app. Never use the live workspace.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { _electron } = require('playwright');
const { exerciseProposals } = require('./smoke_proposals.cjs');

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

const {exerciseAssembly} = require('./smoke_assembly.cjs');
const bodyPath = process.argv.slice(3).find(arg => arg.endsWith('.stl'));
const edit = id => '.sb-model[data-model-id="' + id + '"] .mc-edit';
let initial, branch, cassette, assembly;
async function run(reopen) {
  const desktop = await _electron.launch({executablePath, env, timeout:60000});
  const page = await desktop.firstWindow({timeout:30000});
  page.setDefaultTimeout(intel ? 60000 : 22000);
  const menu = label => desktop.evaluate(({Menu}, label) =>
    Menu.getApplicationMenu().items.flatMap(i => i.submenu.items).find(i => i.label === label).click(), label);
  const screen = async name => {
    await page.mouse.move(3, 55);
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    await page.screenshot({path:path.join(tmp,name+'.png'),scale:'css'});
  };
  const ready = () => page.waitForFunction(() =>
    document.querySelector('#designDialog[open] #deSave:enabled') &&
    document.querySelector('#deView canvas')?.width > 1 && document.querySelector('#deMeasure').textContent);
  const change = async (key,value) => {
    await page.fill('#de-'+key, String(value));
    await ready();
  };
  const save = async () => {
    const [res] = await Promise.all([page.waitForResponse('**/api/models/create'),page.click('#deSave:enabled')]);
    assert.ok(res.ok(), await res.text());
    await page.waitForSelector('#designDialog[open]',{state:'hidden'});
    return res.json();
  };
  async function exportFile(button, name) {
    const dest = path.join(tmp,name);
    await desktop.evaluate(({session},file) => session.defaultSession.once('will-download',
      (_e,item) => item.setSavePath(file)) && null,dest);
    await page.click('#deExport');
    await page.click(button);
    for (let i=0; i<120; i++) {
      if (fs.existsSync(dest) && fs.statSync(dest).size>0) return dest;
      await new Promise(resolve => setTimeout(resolve,100));
    }
    assert.fail('Missing download '+name);
  }
  page.on('pageerror', e => { console.error(e); errors.push(e.message); });
  page.on('console', m => { if(m.type()==='error' && !m.text().includes('422')) console.error('browser',m.text().slice(0,180)); });
  try {
    await page.waitForURL('http://127.0.0.1:28766/');
    await page.waitForSelector('#connection[data-state="online"]',{state:'attached'});
    console.log('Design test',await desktop.evaluate(()=>process.arch),reopen?'reopened':'launched');
    if (reopen) {
      const snapshot=await page.evaluate(async()=>await (await fetch('/api/state')).json());
      for (const expected of [initial,branch,cassette,assembly].filter(Boolean)) {
        assert.deepEqual(snapshot.models.find(m=>m.id===expected.id),expected);
      }
      assert.equal(snapshot.modelPresets[0].design.params.width,120);
      await page.click('#newDesignBtn');
      await ready();
      await page.click('.de-preset button:first-child');
      await ready();
      assert.equal(await page.inputValue('#de-width'),'120');
      await page.click('#deUndo');
      await ready();
      await page.click('#deClose');
      console.log('Project, parameter edits, version link and preset survived restart');
      return;
    }
    const image=path.resolve(__dirname,'../dist/Mac/卡座建模预览.png');
    await page.setInputFiles('#uploadImageInput',fs.existsSync(image)?image:{
      name:'设计图.png',mimeType:'image/png',buffer:await page.locator('.brand-mark').screenshot()});
    await page.waitForSelector('.sb-node');
    if (await page.getAttribute('body','data-agent-open')==='true') await menu('显示或收起 Agent');
    await menu('新建参数化模型…');
    await ready();
    assert.match(await page.innerText('#deMeasure'),/96 × 42 × 18/);
    await screen('stand');
    await exerciseProposals(page,tmp);
    await change('width',120);
    assert.equal(await page.inputValue('#de-gap'),'1.4');
    assert.match(await page.innerText('#deMeasure'),/120 × 42 × 18/);
    await page.keyboard.press('Meta+z');
    await page.waitForFunction(()=>document.querySelector('#de-width').value==='96');
    await page.keyboard.press('Meta+Shift+Z');
    await page.waitForFunction(()=>document.querySelector('#de-width').value==='120');
    await page.fill('#de-slot_depth','21');
    await page.waitForSelector('#deMessage:visible');
    assert.ok(await page.isDisabled('#deSave'));
    await page.click('#deUndo'); await ready();
    await page.click('#deNewPreset');
    await page.fill('#dePresetName','加宽卡座');
    await page.click('#deSavePreset');
    await page.waitForSelector('.de-preset');
    const stl = fs.readFileSync(await exportFile('#deSTL','stand.stl'));
    assert.equal(stl.readUInt32LE(80)*50+84,stl.length);
    const scad = fs.readFileSync(await exportFile('#deSCAD','stand.scad'),'utf8');
    assert.match(scad,/120/);
    const preset = await exportFile('#deJSON','stand.json');
    await page.click('#deReset'); await ready();
    await page.setInputFiles('#deImportFile',preset);
    await page.waitForFunction(()=>document.querySelector('#de-width').value==='120');
    await ready();
    initial = await save();
    assert.equal(initial.design.params.width,120);
    assert.equal(initial.fileId,require('node:crypto').createHash('sha256').update(stl).digest('hex'));
    await page.click(edit(initial.id)); await ready();
    await change('gap',1.9);
    branch=await save();
    assert.equal(branch.parentModelId,initial.id);
    assert.equal(branch.design.params.gap,1.9);
    await page.locator('.mc-delta').filter({hasText:'1.4 → 1.9'}).waitFor();
    await page.waitForFunction(()=>!document.getElementById('notice').classList.contains('show'));
    await page.click('#fit');await screen('branches');
    console.log('Stand, native undo/redo, invalid dimensions, STL / SCAD / JSON, presets & branches passed');
    const catalog=await page.evaluate(async()=>await (await fetch('/api/models/catalog')).json());
    if (catalog.openscad) {
      await page.click('#newDesignBtn');await ready();
      await page.click('[data-kind=cassette]');await ready();
      assert.match(await page.innerText('#deDetail'),/7\.6 mm/);
      await change('slab_thickness',8);
      assert.match(await page.innerText('#deDetail'),/8\.6 mm/);
      await screen('cassette');
      cassette=await save();
      assert.equal(cassette.design.params.slab_thickness,8);
      const bytes=Buffer.from(await (await fetch('http://127.0.0.1:28766'+cassette.url)).arrayBuffer());
      const pegs=[];
      for (let face=84;face<bytes.length;face+=50) {
        for (let pos=face+12;pos<face+48;pos+=12) {
          if (bytes.readFloatLE(pos+8)<25) pegs.push(bytes.readFloatLE(pos+4));
        }
      }
      assert.ok(Math.abs(Math.min(...pegs)-.4)<.001 && Math.abs(Math.max(...pegs)-6.4)<.001,
        'The 8 mm shell must not move the locating pegs');
      console.log('OpenSCAD cassette passed');
      const referencePath = process.argv.slice(3).find(arg => arg.endsWith('.png'));
      if (referencePath) {
        await page.setInputFiles('#uploadImageInput',path.resolve(referencePath));
        await page.waitForFunction(()=>document.querySelectorAll('.sb-node').length===2);
      }
      assembly = await exerciseAssembly(page,tmp,bodyPath);
    } else if (bodyPath) throw Error('OpenSCAD is required for this real-body test');
    else console.log('OpenSCAD unavailable, skipped cassette and assembly');
  } catch(e) {
    console.log('Current editor state',await page.evaluate(()=>['deMessage','deMeasure','deStatus','notice'].map(id=>[id,document.getElementById(id)?.textContent])).catch(()=>[]));
    await screen('failure').catch(()=>{});
    throw e;
  } finally {
    await desktop.evaluate(({dialog})=>{dialog.showMessageBox=async()=>({response:1})}).catch(()=>{});
    await desktop.close();
  }
}
(async()=>{await run(false);await run(true);assert.deepEqual(errors,[]);console.log('PASS · model editor')})()
  .catch(e=>{console.error(e);process.exitCode=1});
