// Exercise the signed Mac app using a disposable workspace, never a live project.
// Pass .app [real-ghost-body.stl] [design.png] [--intel]. No printer connection.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { createHash } = require('node:crypto');
const { _electron } = require('playwright');
const args = process.argv.slice(3);
const ghost = args.find(a => /\.stl$/i.test(a));
const reference = args.find(a => /\.png$/i.test(a));
const dir = fs.mkdtempSync(path.join(os.tmpdir(),'juu-workshop-qa-'));
const exe = path.resolve(process.argv[2], 'Contents/MacOS/Juu Studio Canvas');
const env = {...process.env, JUU_CANVAS_TEST_DIR:dir};
delete env.ELECTRON_RUN_AS_NODE;
let executablePath = exe;
if (args.includes('--intel')) {
  executablePath = path.join(dir, 'intel');
  env.JUU_TEST_EXE = exe;
  fs.writeFileSync(executablePath, '#!/bin/sh\nexec /usr/bin/arch -x86_64 "$JUU_TEST_EXE" "$@"\n', {mode:0o700});
}
fs.mkdirSync(path.join(dir,'no-feed'));
fs.writeFileSync(path.join(dir,'update-source.txt'), path.join(dir,'no-feed'));
console.log('Workshop test directory',dir);
const base = 'http://127.0.0.1:28766';
const snapshot = async () => (await fetch(base+'/api/state')).json();
const errors = [];
let spirit, split, assembly, source;

async function run(reopen) {
  const app = await _electron.launch({executablePath,env,timeout:60000});
  const page = await app.firstWindow({timeout:30000});
  page.setDefaultTimeout(45000);
  const shot = async name => {
    await page.mouse.move(4,42);
    await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done()))));
    await page.screenshot({path:path.join(dir,name+'.png'),scale:'css'});
  };
  const card = m=>'.sb-model[data-model-id="'+m.id+'"] .mc-workshop';
  const ready = ()=>page.waitForFunction(()=>document.querySelector('#blenderDialog[open] #bwBuild:enabled')
    && document.querySelector('#bwView canvas')?.width > 1 && document.querySelector('#bwMeasure').textContent);
  const change = async (action,trigger,code=200)=>{
    const [resp]=await Promise.all([page.waitForResponse(r=>r.request().method()==='POST' &&
      new URL(r.url()).pathname===action,{timeout:180000}),trigger()]);
    if(resp.status()!==code) throw Error(action+' '+resp.status()+' '+(await resp.text()).slice(0,225));
    return resp;
  };
  const build = async ()=>{
    const m=await (await change('/api/blender/create',()=>page.click('#bwBuild'),201)).json();
    await ready();
    assert.ok(m.workshop.parts.every(p=>p.closed));
    assert.ok(m.workshop.sliced===false);
    console.log(m.name,m.parts,m.workshop.warnings);
    return m;
  };
  const views = async name => {
    const dest = path.join(dir, name+".png");
    await app.evaluate(({session},dest)=>session.defaultSession.once('will-download',
      (_,item)=>item.setSavePath(dest)) && null,dest);
    await page.click('#bwSheet');
    for (let i=0; i<120; i++) {
      if (fs.existsSync(dest) && fs.statSync(dest).size>10000) {
        const bytes=fs.readFileSync(dest);
        assert.equal(bytes.readUInt32BE(16),2400);
        assert.equal(bytes.readUInt32BE(20),1780);
        return;
      }
      await new Promise(done=>setTimeout(done,110));
    }
    throw Error("Missing orthographic sheet");
  };
  const download=async(m,file,name)=>{
    const dest=path.join(dir,name);
    await app.evaluate(({session},dest)=>session.defaultSession.once('will-download',
      (_,item)=>item.setSavePath(dest)) && null,dest);
    await page.click('#bwFilesPane [data-file="'+file+'"]');
    for(let i=0;i<200;i++){
      if(fs.existsSync(dest) && createHash('sha256').update(fs.readFileSync(dest)).digest('hex')===m.workshop.fileIds[file]) return dest;
      await new Promise(done=>setTimeout(done,80));
    }
    assert.fail('Download missing or mismatched: '+file);
  };
  page.on('pageerror',e=>{errors.push(e.message);console.error(e);});
  page.on('dialog',d=>{console.log('dialog',d.message());d.accept();});
  try {
    await page.waitForURL(base+'/');
    await page.waitForSelector('#connection[data-state="online"]',{state:'attached'});
    console.log('Running', await app.evaluate(()=>process.arch), reopen?'reopened':'initial');
    if(reopen){
      const current=await snapshot();
      for(const m of [spirit,split,assembly].filter(Boolean)) assert.deepEqual(current.models.find(i=>i.id===m.id),m);
      const last=assembly||split;
      await page.click('#fit');
      await page.click(card(last));
      await ready();
      await page.click('#bwSampleTab');
      await page.waitForSelector('#bwSamples a');
      assert.match(await page.innerText('#bwSamples'),/待测/);
      await shot('打样记录');
      await page.click('#bwClose');
      return;
    }
    await app.evaluate(({Menu})=>Menu.getApplicationMenu().items.flatMap(i=>i.submenu.items)
      .find(i=>i.label==='Blender 工坊…').click());
    await page.waitForSelector('#blenderDialog[open]');
    await shot('建模草图');
    spirit=await build();
    assert.equal(spirit.workshop.recipe.params.width,80);
    assert.equal(spirit.workshop.parts.length,1);
    await shot('山眠');
    await views('山眠-五视图');
    await download(spirit,'scene.blend','山眠.blend');
    await download(spirit,'body.stl','山眠.stl');
    for(const a of ['left','side','back','top','iso','front']) {
      const btn='#bwAngles [data-angle="'+a+'"]';
      await page.click(btn);
      assert.equal(await page.getAttribute(btn,'aria-pressed'),'true');
    }
    await page.check('#bwCut');
    await page.fill('#bwCutZ','300');
    await change('/api/blender/create',()=>page.click('#bwBuild'),422);
    await page.waitForSelector('#bwStatus.bw-error');
    assert.equal((await snapshot()).models.length,1);
    await page.fill('#bwCutZ','20');
    split=await build();
    assert.equal(split.parentModelId,spirit.id);
    assert.deepEqual(split.parts.map(p=>p.id),['lower','upper']);
    await page.locator('#bwExplode').evaluate(el=>{el.value='12';el.dispatchEvent(new Event('input',{bubbles:true}));});
    await page.click('#bwAngles [data-angle=iso]');
    await shot('水平分割');
    await download(split,'scene.blend','山眠-分件.blend');
    await download(split,'plates.3mf','山眠-分件.3mf');
    for (const key of ['lower','upper']) await download(split,key+'.stl','山眠-'+key+'.stl');
    await page.click('#bwClose');
    await page.waitForSelector(card(split));
    await shot('模型分支');
    if(ghost){
      if(reference){
        await page.setInputFiles('#uploadImageInput',path.resolve(reference));
        await page.waitForSelector('.sb-node');
        source=(await snapshot()).nodes.at(-1);
      }
      await change('/api/models/upload',()=> page.setInputFiles('#uploadModelInput',path.resolve(ghost)),201);
      const body=(await snapshot()).models.at(-1);
      await page.click(card(body));
      await ready();
      if(source) await page.selectOption('#bwSource',source.id);
      await page.check('#bwCassette');
      await page.fill('#bw-slab_thickness','8');
      assembly=await build();
      assert.equal(assembly.parentModelId,body.id);
      if(source) assert.equal(assembly.sourceNodeId,source.id);
      assert.deepEqual(assembly.parts.map(p=>p.id),['body','cassette']);
      assert.ok(assembly.workshop.contacts.filter(c=>c.b==='slab').length>1);
      assert.ok(assembly.workshop.files['cassette.scad']);
      const overlap = assembly.workshop.contacts.find(p=>p.b==="cassette");
      assert.ok(overlap.overlapMm3>340 && overlap.overlapMm3<360);
      assert.equal(overlap.regionsMm.length,2);
      assert.equal(await page.getAttribute('#bwContact','aria-pressed'),'true');
      await shot('干涉复核');
      await page.click('#bwAngles [data-angle=front]');
      await page.locator('#bwOutput').evaluate(el=>el.scrollTop=el.scrollHeight);
      await shot('卡托装配');
      await page.click('#bwContact');
      assert.equal(await page.getAttribute('#bwContact','aria-pressed'),'false');
      await page.click('#bwAssembly summary');
      await page.fill('#bw-back_wall','1.7');
      await page.fill('#bwName','幽灵 v002 · 8mm 卡托试装候选');
      const earlier=assembly;
      assembly=await build();
      assert.equal(assembly.parentModelId,earlier.id);
      assert.equal(assembly.workshop.contacts[0].overlapMm3,0);
      assert.ok(!assembly.workshop.contacts.filter(c=>c.b==='slab').some(c=>c.intersects));
      assert.ok(await page.locator('#bwContact').isHidden());
      await page.click('#bwAngles [data-angle=front]');
      await shot('设计图对照');
      await views('试装候选-五视图');
      await download(assembly,'cassette.stl','卡托-8mm-背板1.7-待验证.stl');
      await download(assembly,'cassette.scad','卡托-8mm-背板1.7-待验证.scad');
      await download(assembly,'plates.3mf','试装候选.3mf');
      await download(assembly,'scene.blend','试装候选.blend');
      fs.writeFileSync(path.join(dir,'试装复核.json'),JSON.stringify([earlier,assembly].map(m=>({
        name:m.name,params:m.workshop.recipe.cassette,contacts:m.workshop.contacts,
        warnings:m.workshop.warnings,parts:m.workshop.parts})),null,2));
    } else {
      await page.click(card(split));
      await ready();
    }
    const current=assembly||split;
    await page.click('#bwSampleTab');
    await page.fill('#bwMaterial','PLA');
    await page.fill('#bwOrientation',assembly?'卡托背板朝下':'分件平放');
    await page.fill('#bwNote','界面测试 · 尚未打印，需实测配合间隙。');
    const filename=assembly?'试装候选.3mf':'山眠-分件.3mf';
    await page.setInputFiles('#bwSampleFile',path.join(dir,filename));
    const result=await (await change('/api/blender/sample',()=>page.click('#bwSaveSample'))).json();
    assert.equal(result.id,current.id);
    assert.equal(result.workshop.samples[0].result,'待测');
    assert.equal(result.workshop.samples[0].fileId,current.workshop.fileIds['plates.3mf']);
    assert.equal(result.workshop.samples[0].fileName,filename);
    if (assembly) assembly=result; else split=result;
    await page.waitForSelector('#bwSamples a');
    await page.click('#bwClose');
    await page.waitForSelector('#blenderDialog[open]',{state:'hidden'});
  } catch(e){
    console.error('Failure',await page.locator('#bwStatus').textContent({timeout:800}).catch(()=>null));
    await shot('failure').catch(()=>{});
    throw e;
  } finally {
    await app.evaluate(({dialog})=>{dialog.showMessageBox=async()=>({response:1});}).catch(()=>{});
    await app.close();
  }
}
(async()=>{await run(false);await run(true);assert.deepEqual(errors,[]);console.log('PASS · Blender workshop');})()
  .catch(e=>{console.error(e);process.exitCode=1;});
