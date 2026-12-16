'use strict';
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const path = require('node:path');
const fs = require('node:fs');
const run = require('./canvas-node-dock-geometry-browser.cjs');

run(async (page, {addNode, settle}) => {
  page.setDefaultTimeout(10000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const nodes = page.locator('#canvasStage .flow-node');
  const action = async button => { await page.locator('#'+button+'Btn').click(); await settle(page); };
  const waitSaved = async count => page.waitForFunction(async n => {
    const id = new URL(location.href).searchParams.get('project');
    if (!id) return false;
    return (await (await fetch('/api/projects/'+id)).json()).project?.nodes.length === n;
  }, count);
  assert.equal(await nodes.count(), 0);
  await addNode(page, 'model');
  await waitSaved(1);
  const id = await nodes.getAttribute('data-node-id');
  await action('undo');
  assert.equal(await nodes.count(), 0);
  assert.ok(await page.locator('#promptDock').isHidden());
  await action('redo');
  assert.equal(await nodes.getAttribute('data-node-id'), id);
  await action('undo');
  await waitSaved(0);
  await page.reload();
  await page.locator('#canvasEmptyState').waitFor();
  assert.equal(await nodes.count(), 0);
  console.log('First-node undo, redo and persisted empty project passed.');

  const dir = path.resolve(__dirname,'../.runtime/openfilm-ffmpeg');
  const ffmpeg = path.join(dir,fs.readdirSync(dir).find(n=>n.startsWith('ffmpeg-')),'bin/ffmpeg.exe');
  const video = execFileSync(ffmpeg,['-v','error','-f','lavfi','-i','color=green:s=64x64:r=12:d=2',
    '-c:v','libx264','-bf','0','-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1'],{windowsHide:true});
  const origin = new URL(page.url()).origin;
  const post = (endpoint, {data,headers}) => page.evaluate(async ({endpoint,body,headers}) => {
    const res = await fetch(endpoint,{method:'POST', headers:headers || {'Content-Type':'application/json'},
      body:headers ? Uint8Array.from(atob(body),c=>c.charCodeAt(0)) : JSON.stringify(body)});
    if (!res.ok) throw Error(endpoint+' '+res.status);
    return res.json();
  },{endpoint,body:Buffer.isBuffer(data)?data.toString('base64'):data,headers});
  const {media} = await post('/api/media',{data:video,headers:{'Content-Type':'video/mp4','X-Media-Type':'video/mp4','X-Media-Name':'trim.mp4'}});
  const {project} = await post('/api/projects',{data:{projectName:'Trim test',edges:[],nodes:[{
    id:'clip',type:'model',title:'Clip',left:220,top:180,videoUrl:media.url,generated:true,jobStatus:'completed'
  }]}});
  await page.goto(origin+'/?project='+project.id);
  const clip = page.locator('.flow-node[data-node-id="clip"]');
  await page.waitForFunction(()=>document.querySelector('.flow-node[data-node-id="clip"] video')?.duration >= 1.9);
  await clip.click({position:{x:15,y:15}});
  await page.locator('#nodeQuickToolbar [data-quick-tool=video-trim]').click();
  await page.locator('.video-trim-start').press('ArrowRight');
  await page.locator('.video-trim-end').press('ArrowLeft');
  await page.locator('.video-trim-apply').click();
  const range = () => clip.evaluate(el=>[el.dataset.trimStart, el.dataset.trimEnd].map(v=>v==null?null:Number(v)));
  assert.deepEqual(await range(),[0.1,1.9]);
  await action('undo');
  assert.deepEqual(await range(),[null,null]);
  await action('redo');
  assert.deepEqual(await range(),[0.1,1.9]);
  await page.waitForFunction(async id => (await (await fetch('/api/projects/'+id)).json()).project.nodes[0].trimStart === .1,project.id);
  await page.reload();
  await clip.waitFor();
  assert.deepEqual(await range(),[0.1,1.9]);
  assert.deepEqual(errors, []);
  console.log('Video trim, undo, redo and persisted range passed.');
}).catch(e => { console.error(e); process.exitCode = 1; });
