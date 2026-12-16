// Exercise both new-scene entry points against an isolated app, without user projects or model calls.
const assert = require('node:assert/strict');
const {once} = require('node:events');
const {realpathSync,readFileSync} = require('node:fs');
const {createRequire} = require('node:module');
const path = require('node:path');
const {createInterface} = require('node:readline');
const {spawn} = require('node:child_process');
const root = path.resolve(__dirname, '..');
process.env.PLAYWRIGHT_BROWSERS_PATH = path.join(root, '.runtime/openfilm-browser');
const {chromium} = createRequire(realpathSync(path.join(root, 'tools/openfilm/node_modules/openfilm/package.json')))('playwright-core');

async function checkForegroundGrid(page) {
  const coverage = await page.evaluate(() => {
    const {renderer,scene,camera,grid}=window.__poseDebug.S;
    const canvas=renderer.domElement, copy=document.createElement('canvas');
    copy.width=canvas.width;copy.height=canvas.height;
    const ctx=copy.getContext('2d',{willReadFrequently:true});
    const foreground=() => {
      renderer.render(scene,camera);ctx.drawImage(canvas,0,0);
      return ctx.getImageData(copy.width*.12,copy.height*.6,copy.width*.76,copy.height*.32).data;
    };
    const visible=grid.visible;
    try {
      grid.visible=true;const withGrid=foreground();
      grid.visible=false;const without=foreground();
      let changed=0;
      for(let i=0;i<withGrid.length;i+=4) if(Math.abs(withGrid[i+2]-without[i+2])>3)changed++;
      return 4*changed/withGrid.length;
    } finally {grid.visible=visible;}
  });
  assert.ok(coverage>.005,'foreground should show the ground grid; changed fraction '+coverage);
}

async function checkAssetExport(page) {
  const editor=page.locator('.director-modal');
  await editor.locator('.pv-export-menu > summary').click();
  await editor.getByRole('button',{name:'3D 资产',exact:true}).click();
  const download=page.waitForEvent('download');
  await editor.locator('[data-pv-download]').click();
  const asset=await download;
  const bytes=readFileSync(await asset.path());
  assert.equal(bytes.toString('ascii',0,4),'glTF');
  const gltf=JSON.parse(bytes.toString('utf8',20,20+bytes.readUInt32LE(12)));
  assert.ok(gltf.meshes.length);
  assert.ok(!gltf.nodes.some(node=>node.extras?.isGrid||node.extras?.directorHelper||node.extras?.directorPath));
  assert.ok(!gltf.meshes.some(mesh=>mesh.primitives.some(primitive=>primitive.mode===1)),'editor grid and axes must stay out of the model');
}

async function checkUnifiedFraming(page) {
  const modal = page.locator('.director-modal.dt-unified');
  await modal.waitFor();
  const prompt = modal.locator('textarea[data-dock-prompt]');
  await prompt.waitFor();
  assert.equal(await modal.locator('.director-sidebar-left').isVisible(), true);
  assert.equal(await modal.locator('.director-sidebar-right').isVisible(), true);
  assert.equal(await modal.locator('form.dt-dock-composer').count(), 1);
  const aspect = modal.locator('[data-dt-sbrail="aspect"]');
  await aspect.click();
  await modal.locator('[data-dt-setaspect="9:16"]').click();
  const toggle = modal.getByRole('button',{name:'构图参考线'});
  const frame = modal.locator('.dt-composition-frame');
  await page.waitForFunction(() => {
    const box = document.querySelector('.dt-composition-frame')?.getBoundingClientRect();
    return box && box.height > 0 && Math.abs(box.width/box.height - 9/16) < .005;
  });
  assert.equal(await toggle.getAttribute('aria-pressed'), 'false');
  const [withoutGrid, withGrid] = await page.evaluate(async () => {
    const button = document.querySelector('[data-dock-shot]');
    const prev = window.CanvasFlowDirectorSnapshot;
    async function capture() {
      const shot = new Promise(resolve => {
        window.CanvasFlowDirectorSnapshot = ({dataUrl}) => resolve(dataUrl);
      });
      button.click();
      const png = await shot;
      await Promise.resolve();
      return png;
    }
    try {
      const first = await capture();
      document.querySelector('.dt-composition-toggle').click();
      return [first, await capture()];
    } finally { window.CanvasFlowDirectorSnapshot = prev; }
  });
  assert.ok(withGrid.startsWith('data:image/png;'));
  assert.equal(withGrid === withoutGrid, true, 'the scene capture must exclude the guides');
  assert.equal(await frame.locator('.dt-composition-grid').isVisible(),true);
  await modal.locator('[data-dt-setaspect="自适应"]').click();
  await frame.waitFor({state:'hidden'});
  await modal.locator('[data-dt-setaspect="16:9"]').click();
  await toggle.click();
  await modal.locator('[data-dt-sbrail="scene"]').click();
}

async function checkSceneConversation(page) {
  await page.evaluate(() => {
    window.savedSceneBuilder = window.CanvasFlowDirectorBuildScene;
    window.CanvasFlowDirectorBuildScene = async ({prompt,feedback}) => {
      if (feedback) return {message:'已核对',operations:[]};
      if(prompt==='取消测试'){
        return new Promise(resolve=>{window.releaseCancelledScene=()=>resolve({message:'迟到的答复',operations:[{op:'create',id:'late-box',kind:'geometry',name:'迟到的方块',recipe:{type:'box'}}]});});
      }
      if (prompt !== '在中央放一个测试方块') throw Error('意外的测试输入');
      return {message:'放好了',operations:[
        {op:'create',id:'dialog-box',kind:'geometry',name:'对话测试方块',recipe:{type:'box'}},
        {op:'create',id:'dialog-point',kind:'empty',name:'焦点',position:[1,2,-1]},
        {op:'create',id:'dialog-group',kind:'sceneGroup',name:'测试组合',members:['dialog-box','dialog-point']},
      ]};
    };
  });
  const prompt=page.locator('[data-dock-prompt]');
  try {
    const history=page.getByRole('button',{name:'历史对话',exact:true});
    const log=page.locator('#dtSceneMessages');
    await prompt.focus();
    assert.equal(await history.isVisible(),true,'the existing canvas-generated conversation should be available');
    await history.click();
    assert.ok(await log.locator('.is-user').count()>0);
    await history.click();
    await prompt.fill('取消测试');await prompt.press('Enter');
    await page.waitForFunction(()=>typeof window.releaseCancelledScene==='function');
    await page.getByRole('button',{name:'取消本次场景调整'}).click();
    await log.getByText('已取消本次调整',{exact:true}).waitFor();
    await page.evaluate(()=>{window.releaseCancelledScene();delete window.releaseCancelledScene;});
    await prompt.fill('模拟搭建失败');await prompt.press('Enter');
    await log.getByText('3D场景搭建失败',{exact:true}).waitFor();
    assert.match(await log.innerText(),/意外的测试输入/);
    await prompt.fill('在中央放一个测试方块');
    await page.locator('[data-dock-send]').click();
    await page.waitForFunction(()=>window.__poseDebug.S.project.objects.some(o=>o.name==='对话测试方块'));
    assert.ok(await page.evaluate(()=>window.__poseDebug.S.project.aiConversation.some(m=>m.content==='在中央放一个测试方块')));
    await page.waitForFunction(()=>!document.querySelector('.dt-dock-composer').classList.contains('is-generating'));
    assert.equal(await history.getAttribute('aria-expanded'),'true');
    assert.equal(await log.locator('.is-user p').last().innerText(),'在中央放一个测试方块');
    assert.match(await log.innerText(),/3D场景搭建完成/);
    assert.match(await log.innerText(),/放好了/);
    const panel=await page.locator('.dt-agent-history').boundingBox(),form=await page.locator('.dt-dock-composer').boundingBox();
    assert.ok(Math.abs(panel.width-form.width)<=2 && Math.abs(panel.y+panel.height-form.y)<=2,'history should meet the prompt and share its width');
    assert.ok(Math.abs(panel.height+form.height-384)<3,'open history should measure 384px with the input');
    assert.equal(await page.evaluate(()=>window.__poseDebug.S.project.objects.some(o=>o.name==='迟到的方块')),false);
    const colors=()=>log.locator('.is-assistant p').last().evaluate(el=>[getComputedStyle(el).color,getComputedStyle(el.closest('section')).backgroundColor]);
    const dark=await colors();
    const projectMenu=page.locator('.pv-project-menu');
    for(const mode of ['light','dark']){
      if(!await projectMenu.evaluate(el=>el.open))await projectMenu.locator('summary').click();
      await projectMenu.getByRole('button',{name:'切换深浅主题'}).click();
      assert.equal(await page.evaluate(()=>document.documentElement.classList.contains('light')),mode==='light');
      if(mode==='light'){
        const light=await colors();assert.notEqual(light[0],dark[0]);assert.notEqual(light[1],dark[1]);
      }
    }
    if(await projectMenu.evaluate(el=>el.open))await projectMenu.locator('summary').click();
    await history.click();
    assert.equal(await log.isVisible(),false);
    assert.equal(await prompt.isVisible(),true);
    await page.locator('[data-dock-collapse]').click();
    assert.equal(await history.isVisible(),false);
    await prompt.focus();await history.click();
    assert.match(await log.innerText(),/放好了/);
    await page.locator('#dtSbPanel [data-scene-group="dialog-group"]').click();
    assert.equal(await page.locator('#dtInspectorTitle').innerText(),'分组动画');
    await page.locator('[data-pv-undo]').click();
    await page.waitForFunction(()=>!window.__poseDebug.S.project.objects.some(o=>o.name==='对话测试方块'));
    assert.equal(await page.locator('#dtSbPanel [data-scene-group="dialog-group"]').count(),0);
  } finally {
    await page.evaluate(()=>{window.CanvasFlowDirectorBuildScene=window.savedSceneBuilder;delete window.savedSceneBuilder;});
  }
}

async function checkCameraView(page) {
  const cameraView = page.locator('[data-dt-mode="camera"]');
  const directorView = page.locator('[data-dt-mode="director"]');
  const frame = page.locator('.dt-composition-frame');
  const view = () => page.evaluate(() => {
    const s = window.__poseDebug.S;
    return {mode:s.viewMode, enabled:s.controls.enabled, fov:s.camera.fov, eye:s.camera.position.toArray(), selected:s.selectedId};
  });
  await page.locator('[data-dt-sbrail="aspect"]').click();
  await page.locator('[data-dt-setaspect="自适应"]').click();
  await page.locator('[data-dt-sbrail="scene"]').click();
  const camera = await page.evaluate(() => {
    const s = window.__poseDebug.S;
    const cam = s.project.objects.find(o => o.kind === 'camera');
    s.controls.setLookAt(3,4,8,1,2,0,false);
    s.controls.update(0);
    return {id:cam.id, fov:cam.fov || 50, eye:s.sceneObjects.get(cam.id).getWorldPosition(new s.three.Vector3()).toArray()};
  });
  const matchesCamera = shot => {
    assert.equal(shot.fov,camera.fov);
    assert.ok(shot.eye.every((v,i) => Math.abs(v-camera.eye[i]) < 1e-5), JSON.stringify(shot));
  };
  await cameraView.click();
  const film = await view();
  assert.equal(film.mode,'camera');
  assert.equal(film.selected,camera.id);
  assert.equal(film.enabled,false);
  matchesCamera(film);
  await frame.waitFor({state:'hidden'});
  assert.equal(await page.locator('.dt-composition-shade').isVisible(),false);
  const canvas = page.locator('.director-viewport-main canvas').first();
  const box = await canvas.boundingBox();
  await page.mouse.move(box.x + box.width*.4,box.y + box.height*.43);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width*.46,box.y + box.height*.46,{steps:4});
  await page.mouse.up();
  await page.mouse.wheel(0,160);
  matchesCamera(await view());
  await directorView.click();
  const free = await view();
  assert.equal(free.mode,'director');
  assert.equal(free.enabled,true);
  assert.ok(!free.selected);
  matchesCamera(free);
  await page.locator('[data-dt-sbrail="aspect"]').click();
  await page.locator('[data-dt-setaspect="16:9"]').click();
  await page.locator('[data-dt-sbrail="scene"]').click();
  await cameraView.click();
  await frame.waitFor({state:'visible'});
  assert.equal(await page.locator('.dt-composition-shade').isVisible(),true);
  matchesCamera(await view());
  const picture = await page.evaluate(async () => {
    const s=window.__poseDebug.S, original=window.CanvasFlowDirectorSnapshot;
    try {
      window.__poseDebug.step(0);
      const src=s.renderer.domElement, frame=s.el.compositionBounds;
      const x=src.width/src.clientWidth,y=src.height/src.clientHeight;
      const crop=document.createElement('canvas');
      crop.width=Math.round(frame.width*x);crop.height=Math.round(frame.height*y);
      crop.getContext('2d').drawImage(src,frame.left*x,frame.top*y,frame.width*x,frame.height*y,0,0,crop.width,crop.height);
      const expected=crop.toDataURL('image/png');
      const shot=await new Promise(resolve=>{
        window.CanvasFlowDirectorSnapshot=resolve;
        document.querySelector('[data-dock-shot]').click();
      });
      return {matches:shot.dataUrl===expected,width:shot.width,height:shot.height};
    } finally {window.CanvasFlowDirectorSnapshot=original;}
  });
  assert.ok(picture.matches,'the captured PNG must contain the pixels shown inside the frame');
  assert.ok(Math.abs(picture.width/picture.height-16/9)<.01);
  await page.getByRole('button',{name:'重置视角',exact:true}).click();
  assert.equal((await view()).mode,'director');
  await cameraView.click();
  matchesCamera(await view());
  await page.getByRole('button',{name:'删除对象',exact:true}).click();
  await page.waitForFunction(() => !window.__poseDebug.S.project.objects.some(o => o.kind === 'camera'));
  assert.ok(await cameraView.isDisabled());
  assert.equal((await view()).mode,'director');
  await page.keyboard.press('Control+z');
  await page.waitForFunction(() => window.__poseDebug.S.project.objects.some(o => o.kind === 'camera'));
  assert.ok(await cameraView.isEnabled());
}

async function checkMixedGroup(page) {
  const control = action => page.locator('[data-scene-action="'+action+'"]:visible').first();
  const row = id => page.locator('[data-dt-select="'+id+'"]');
  await control('empty').click();
  const {actor,camera,point} = await page.evaluate(() => {
    const s=window.__poseDebug.S;
    return {actor:s.project.objects.find(o=>o.kind==='character').id,camera:s.project.activeCameraId,point:s.selectedId};
  });
  await row(camera).click();
  await page.locator('[data-dt-camera-binding="look"]').selectOption(point);
  assert.equal(await page.evaluate(id=>window.__poseDebug.S.project.objects.find(o=>o.id===id).lookAtTargetId,camera),point);
  const state = () => page.evaluate(() => {
    const s=window.__poseDebug.S;
    return JSON.stringify([s.project.objects,s.project.objectAnimationTracks,s.project.cameraTrack,
      s.project.objects.map(o=>s.sceneObjects.get(o.id)?.getWorldPosition(new s.three.Vector3()).toArray())]);
  });
  const before=await state();
  await row(actor).click();
  await row(camera).click({modifiers:['Control']});
  await row(point).click({modifiers:['Control']});
  await control('group').click();
  await page.waitForFunction(() => {
    const s=window.__poseDebug.S;
    return s.project.sceneGroups?.length===1 && JSON.parse(s.nodeEl.dataset.directorProject).sceneGroups?.length===1;
  });
  const group = await page.evaluate(() => window.__poseDebug.S.project.sceneGroups[0]);
  assert.deepEqual(group.memberIds,[actor,camera,point]);
  assert.equal(await state(),before);
  await page.locator('#dtInspector [data-dt-keyframe="位置"]').click();
  await page.keyboard.press('Home');
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('ArrowRight');
  await page.waitForFunction(()=>window.__poseDebug.S.playhead===2);
  const positionX=page.locator('#dtInspector [data-dt-prop="位置"][data-dt-axis="X"]');
  const restX=Number(await positionX.inputValue());
  await positionX.fill(String(restX+4));
  await positionX.press('Tab');
  await page.waitForFunction(({gid,start})=>{
    const s=window.__poseDebug.S,t=s.project.objectAnimationTracks.find(t=>t.objectId===gid);
    return t?.channels['position.x']?.some(k=>k.frame===2 && Math.abs(k.value-start-4)<.001);
  },{gid:group.id,start:restX});
  await page.keyboard.press('Home');
  await page.evaluate(() => window.CanvasFlowDirector.close());
  await page.locator('.director-modal').waitFor({state:'detached'});
  await page.getByRole('button',{name:'打开导演台',exact:true}).click();
  await page.waitForFunction(id => {
    const s=window.__poseDebug?.S;
    return s?.viewportReady && s.project.sceneGroups?.some(g=>g.id===id);
  },group.id);
  await page.locator('[data-scene-group="'+group.id+'"]:visible').first().click();
  await page.keyboard.press('ArrowRight');
  await page.waitForFunction(()=>window.__poseDebug.S.playhead===1);
  assert.ok(Math.abs(Number(await positionX.inputValue())-restX-2)<.01);
  await page.keyboard.press('Home');
  await page.locator('#dtInspector [data-dtl-path-menu]').click();
  await page.locator('[data-dtl-path-create="line"]').click();
  await page.waitForFunction(id=>{
    const track=window.__poseDebug.S.project.objectAnimationTracks.find(t=>t.objectId===id);
    return track?.path?.type==='line' && track.channels['position.z']?.length>1;
  },group.id);
  await control('ungroup').click();
  assert.equal(await state(),before);
  await page.keyboard.press('Control+z');
  await page.waitForFunction(() => window.__poseDebug.S.project.sceneGroups?.length===1);
  await page.locator('[data-scene-group="'+group.id+'"]:visible').first().click();
  await control('ungroup').click();
  await row(point).click();
  await page.locator('#dtInspector [data-dt-delete="'+point+'"]').click();
  const target=await page.evaluate(id=>window.__poseDebug.S.project.objects.find(o=>o.id===id).lookAtTargetId,camera);
  assert.equal(target,undefined);
}

async function checkDirectorDuplicate(page) {
  const actor = await page.evaluate(() => window.__poseDebug.S.project.objects.find(o => o.kind === 'character'));
  await page.locator('[data-dt-select="'+actor.id+'"]').click();
  await page.locator('[data-dt-duplicate="'+actor.id+'"]').click();
  const copy = await page.evaluate(() => {
    const s=window.__poseDebug.S;
    return s.project.objects.find(o=>o.id===s.selectedId && s.sceneObjects.has(o.id));
  });
  assert.notEqual(copy.id, actor.id);
  assert.equal(copy.name, actor.name+' 副本');
  assert.equal(copy.transform.position[0], actor.transform.position[0]+0.8);
  await page.locator('#dtInspector [data-dt-delete="'+copy.id+'"]').click();
  await page.waitForFunction(id => !window.__poseDebug.S.project.objects.some(o=>o.id===id), copy.id);
}

async function checkMonitorCards(page) {
  const modal=page.locator('.director-modal.open.is-previs');
  await modal.locator('[data-dt-sbrail="aspect"]').click();
  await modal.locator('[data-dt-setaspect="自适应"]').click();
  await modal.locator('[data-dt-sbrail="scene"]').click();
  await modal.locator('[data-pv-monitors]').click();
  const monitors=modal.getByRole('complementary',{name:'监视器'});
  const grip=monitors.getByRole('separator',{name:'调整监视器宽度'});
  await grip.press('Home');
  assert.equal(Math.round((await monitors.boundingBox()).width),240);
  await grip.press('ArrowRight');
  assert.equal(Math.round((await monitors.boundingBox()).width),250);
  const handle=await grip.boundingBox(),x=handle.x+handle.width/2,y=handle.y+24;
  await page.mouse.move(x,y);await page.mouse.down();await page.mouse.move(x+42,y);await page.mouse.up();
  assert.equal(Math.round((await monitors.boundingBox()).width),292);
  await modal.locator('[data-pv-monitors]').click();
  await modal.locator('[data-pv-monitors]').click();
  assert.equal(Math.round((await monitors.boundingBox()).width),292);
  const rows=monitors.locator('.pv-monitor-camera');
  assert.equal(await rows.count(),2);
  const first=rows.nth(0),second=rows.nth(1),states=()=>page.evaluate(()=>({
    eye:window.__poseDebug.S.controls.getPosition(undefined,false).toArray(),
    target:window.__poseDebug.S.controls.getTarget(undefined,false).toArray()
  }));
  await first.locator('[data-monitor-camera]').click();
  assert.equal(await modal.locator('[data-pv-camera-picker]').inputValue(),await first.getAttribute('data-monitor-id'));
  assert.equal(await modal.locator('[data-dt-mode=director]').getAttribute('aria-pressed'),'true');
  await second.locator('[data-monitor-camera]').dblclick();
  assert.equal(await modal.locator('[data-dt-mode=camera]').getAttribute('aria-pressed'),'true');
  assert.equal(await second.locator('[data-monitor-enter]').getAttribute('aria-pressed'),'true');
  await second.getByRole('button',{name:'退出机位视角'}).click();
  await first.hover();
  await first.getByRole('button',{name:'定位机位'}).click();
  const scene=await states();
  await monitors.getByRole('button',{name:'查看俯视图'}).click();
  assert.notDeepEqual((await states()).eye,scene.eye);
  await monitors.getByRole('button',{name:'返回 3D 视图'}).click();
  const restored=await states();
  for(const key of ['eye','target'])assert.ok(restored[key].every((n,i)=>Math.abs(n-scene[key][i])<1e-5));
  // With no fixed scene crop, each monitor uses its camera's native output ratio.
  await second.locator('[data-monitor-camera]').click();
  const aspect=modal.locator('[data-pv-aspect]');
  await aspect.evaluate(select=>{select.value='9:16';select.dispatchEvent(new Event('change',{bubbles:true}));});
  await page.waitForFunction(()=>[...document.querySelectorAll('.pv-monitor-camera canvas')].every(canvas=>{
    const pixels=canvas.getContext('2d').getImageData(0,0,224,126).data;
    return pixels.some((v,i)=>i%4===3&&v===255);
  }));
  await page.waitForFunction(()=>{
    const [a,b]=document.querySelectorAll('.pv-monitor-camera canvas');
    return a.toDataURL()!==b.toDataURL();
  });
  await modal.locator('[data-pv-monitors]').click();
}

async function checkDirectorWindow(page, title) {
  const modal=page.locator('.director-modal.dt-unified');
  const menu=modal.locator('.pv-project-menu');
  const dimensions=async selector=>{
    const box=await modal.locator(selector).boundingBox();
    assert.ok(box, selector+' should be visible');
    return box;
  };
  assert.equal(await menu.locator('[data-pv-title]').innerText(),title);
  assert.equal(await modal.locator('.dt-sb-head-title').isVisible(),false);
  assert.equal((await dimensions('.director-sidebar-left')).width,281);
  assert.equal((await dimensions('.dt-sb-head')).y,0);
  assert.equal((await dimensions('#dtInspectorTitle')).height,48);
  const toolbar=await dimensions('.pv-header-left');
  const undo=await dimensions('[data-pv-undo]');
  const redo=await dimensions('[data-pv-redo]');
  assert.equal(Math.round(toolbar.x+toolbar.width-redo.x-redo.width),8,'footer aligns its tools near the right edge');
  assert.equal(Math.round(redo.x-undo.x-undo.width),3,'undo and redo have separate button spacing');
  assert.equal(await modal.locator('.pv-history').evaluate(el=>getComputedStyle(el).backgroundColor),'rgba(0, 0, 0, 0)');
  const views=await dimensions('.director-mode-toggle');
  assert.deepEqual([views.y,views.width,views.height],[8,170,36]);
  await menu.locator('summary').click();
  assert.ok(await menu.locator('[data-pv-save]').isVisible());
  assert.ok(await menu.getByRole('button',{name:title==='3D导演台'?'返回画布':'返回 3D-BOX',exact:true}).isVisible());
  await menu.locator('summary').click();
  if(title==='3D导演台'){
    const original=page.viewportSize();
    try{
      await page.setViewportSize({width:1096,height:881});
      assert.equal((await dimensions('.director-sidebar-right')).y,0);
      assert.equal((await dimensions('.director-mode-toggle')).y,8);
      await modal.locator('[data-dt-sbcollapse]').click();
      assert.equal((await dimensions('.director-sidebar-left')).width,48);
      assert.equal(await modal.locator('.pv-history').isVisible(),false);
      await modal.locator('[data-dt-sbrail="scene"]').click();
      assert.equal((await dimensions('.director-sidebar-left')).width,281);
      await page.setViewportSize({width:750,height:800});
      assert.equal(await modal.locator('.pv-history').isVisible(),false);
      await modal.locator('[data-pv-tree]').click();
      assert.ok(await modal.locator('#dtTreeSearch').isVisible());
      await modal.locator('[data-pv-inspector]').click();
      assert.ok(await modal.locator('#dtInspectorTitle').isVisible());
      await modal.locator('[data-pv-inspector]').click();
    }finally{await page.setViewportSize(original);}
  }
}
async function checkPrevis(page) {
  const modal = page.locator('.director-modal.open.is-previs');
  await modal.locator('.pv-camera-host canvas').waitFor();
  assert.equal(await modal.getByRole('button', {name:/Blender/}).count(), 1);
  await modal.locator('.pv-header-right').getByRole('button', {name:'Blender 建模', exact:true}).click();
  const blender = page.getByRole('dialog', {name:'Blender 本地建模', exact:true});
  await blender.waitFor();
  await blender.getByRole('button', {name:'关闭 Blender 建模'}).click();
  await blender.waitFor({state:'detached'});
  const camera = await modal.locator('[data-pv-camera-picker]').inputValue();
  assert.ok(camera, 'preview still has an active camera');
  assert.equal(await modal.locator('.pv-selection-token').isHidden(), true, 'do not attach the default camera to the prompt');
  await modal.locator('[data-pv-assets]').click();
  assert.equal(await modal.getByRole('treeitem', {selected:true}).count(), 0, 'no initial editing selection');
  await modal.locator(`[data-pv-object="${camera}"]`).click();
  assert.equal(await modal.getByRole('treeitem', {selected:true}).count(), 1);
  await modal.locator('[data-dock-prompt]').focus();
  assert.equal(await modal.locator('.pv-selection-token').isVisible(), true, 'camera can still be selected manually');
  await modal.locator('[data-pv-object="'+camera+'"]').click({button:'right'});
  await modal.getByRole('menuitem',{name:'复制对象'}).click();
  const duplicate = await modal.locator('[data-pv-camera-picker]').inputValue();
  assert.notEqual(duplicate, camera);
  assert.match(await modal.getByRole('treeitem',{selected:true}).innerText(),/副本/);
  await modal.locator('[data-pv-object="'+duplicate+'"]').hover();
  await modal.locator('[data-pv-remove="'+duplicate+'"]').click();
  assert.equal(await modal.locator('[data-pv-camera-picker]').inputValue(), camera);
  await modal.locator('[data-pv-object="'+camera+'"]').click();
  const actor = await page.evaluate(() => window.__poseDebug.S.project.objects.find(o=>o.kind==='character').id);
  const groups = modal.locator('.pv-scene-group-area');
  await modal.locator('[data-pv-object="'+actor+'"]').click({modifiers:['Control']});
  await groups.getByRole('button',{name:'建立分组'}).click();
  assert.equal(await modal.getByRole('treeitem',{selected:true}).count(),2);
  await groups.getByRole('button',{name:'解散分组'}).click();
  await modal.locator('[data-pv-object="'+camera+'"]').click();
}

async function main() {
  const fixture = spawn(path.join(root, '.runtime/python/python.exe'), ['-u', '-c', [
    'import os, sys, tempfile, threading',
    'with tempfile.TemporaryDirectory(prefix="cf-director-selection-") as data:',
    '    os.environ.update(CANVASFLOW_DATA_DIR=data, LOCALAPPDATA=data)',
    '    import server',
    '    server.Handler.log_message = lambda *args: None',
    '    with server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler) as http:',
    '        worker = threading.Thread(target=http.serve_forever, daemon=True); worker.start()',
    '        print(http.local_access.browser_url(f"http://127.0.0.1:{http.server_port}"), flush=True)',
    '        sys.stdin.readline(); http.shutdown(); worker.join()',
  ].join('\n')], {cwd:root, windowsHide:true, stdio:['pipe','pipe','inherit']});
  const closed = once(fixture, 'exit');
  let browser;
  try {
    let link;
    for await (const line of createInterface({input:fixture.stdout})) if (line.startsWith('http://127.0.0.1:')) { link = new URL(line); break; }
    assert.ok(link, 'the isolated app started');
    browser = await chromium.launch({args:['--enable-unsafe-swiftshader']});
    const page = await browser.newPage({viewport:{width:1440,height:920}, reducedMotion:'reduce'});
    await page.route(/^https?:/, route => new URL(route.request().url()).origin === link.origin ? route.continue() : route.abort());
    await page.addInitScript(() => localStorage.setItem('canvasflow-startup-animation', JSON.stringify({enabled:false})));
    await page.goto(link.href);
    await page.waitForURL(link.origin + '/');
    await page.waitForFunction(() => document.documentElement.dataset.canvasflowReady === 'true');

    await page.locator('#addNodeBtn').click();
    await page.locator('[data-add="director"]').click();
    await require('./director-node-composer-browser.cjs')(page);
    await page.getByRole('button', {name:'打开导演台', exact:true}).click();
    await page.waitForFunction(() => window.__poseDebug?.S.viewportReady&&window.CanvasFlowDirector?.sceneStatus().project?.objects.some(o => o.kind === 'camera'));
    await checkForegroundGrid(page);
    await checkDirectorWindow(page,'3D导演台');
    await require('./director-theme-browser.cjs')(page);
    await checkAssetExport(page);
    await checkUnifiedFraming(page);
    await checkSceneConversation(page);
    await checkCameraView(page);
    await checkDirectorDuplicate(page);
    await checkMixedGroup(page);
    await checkPrevis(page);
    // Returning to the director view keeps the draft and releases the camera selection.
    const prompt = page.locator('[data-dock-prompt]');
    await prompt.fill('稍后继续布置机位');
    await page.locator('[data-dt-mode="camera"]').click();
    await page.locator('[data-dt-mode="director"]').click();
    assert.equal(await prompt.inputValue(), '稍后继续布置机位');
    assert.equal(await page.locator('.pv-selection-token').isVisible(), false);
    const disposal = await page.evaluate(() => {
      const materials = new Set();
      window.__poseDebug.S.scene.traverse(node => {
        for (const material of [].concat(node.material || [])) materials.add(material);
      });
      const renderListeners = () => [...materials].reduce((count, material) => {
        return count + (material._listeners?.dispose || []).filter(fn => fn.name === 'onMaterialDispose').length;
      }, 0);
      const before = renderListeners();
      CanvasFlowDirector.close();
      return {before, after:renderListeners()};
    });
    assert.ok(disposal.before > 0, 'scene materials were rendered');
    assert.equal(disposal.after, 0, 'scene materials release all closed renderers');
    await page.locator('.director-modal').waitFor({state:'detached'});

    await page.locator('[data-view="box3d"]').click();
    await page.getByRole('button', {name:'新建空白 3D-BOX'}).click();
    await page.locator('.director-modal.open.is-previs .pv-camera-host canvas').waitFor();
    await checkDirectorWindow(page,'CanvasFlow 3D-BOX');
    await require('./director-theme-browser.cjs')(page);
    await checkPrevis(page);
    const modal = page.locator('.director-modal.open.is-previs');
    for (const [asset, name] of [['character:sam', '角色B'], ['camera', '机位02']]) {
      await modal.getByRole('button', {name:'添加到场景', exact:true}).click();
      await modal.locator(`[data-library-add="${asset}"]`).click();
      await modal.locator('.pv-selection-chip').filter({hasText:name}).waitFor();
      assert.match(await modal.getByRole('treeitem', {selected:true}).innerText(), new RegExp(name));
    }
    await checkMonitorCards(page);
    const projectUrl = page.url();
    await modal.getByRole('button', {name:'截取当前视窗', exact:true}).click();
    const still = page.locator('#canvasStage .image-node[data-source-director-id]');
    await still.waitFor({state:'attached'});
    const nodeId = await still.getAttribute('data-node-id');
    await modal.locator('.pv-project-menu summary').click();
    await modal.locator('.pv-project-menu [data-pv-back]').click();
    await page.locator('.b3-projects [data-open]').first().waitFor();

    // Load the project with the same session and no cached canvas or inline image.
    await page.evaluate(() => {
      localStorage.removeItem('canvasflow-project');
      localStorage.removeItem('canvasflow-projects');
    });
    await page.goto(projectUrl);
    const restored = page.locator(`#canvasStage .image-node[data-node-id="${nodeId}"]`);
    await restored.waitFor({state:'attached'});
    const media = await restored.getAttribute('data-preview-media');
    assert.match(media || '', /^\/media\//, 'director screenshots retain a durable media reference');
    const pixels = await page.evaluate(async url => {
      const picture = new Image();
      picture.src = url;
      await picture.decode();
      return [picture.naturalWidth, picture.naturalHeight];
    }, media);
    assert.ok(pixels.every(value => value > 0));
    console.log('Verified the shared director and 3D-BOX editor, scene commands, framing, editing and saved output.');
  } finally {
    await browser?.close(); fixture.stdin.end(); await closed;
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
