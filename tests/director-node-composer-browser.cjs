const assert=require('node:assert/strict');

async function clickEmptyCanvas(page){
  const point=await page.locator('#canvasWrap').evaluate(wrap=>{
    const bounds=wrap.getBoundingClientRect();
    for(let y=bounds.top+75;y<bounds.bottom-100;y+=48){
      for(let x=bounds.left+40;x<bounds.right-40;x+=48){
        if(['canvasWrap','canvasGrid','canvasStage'].includes(document.elementFromPoint(x,y)?.id))return {x,y};
      }
    }
  });
  assert.ok(point,'a patch of bare canvas should be visible');
  await page.mouse.click(point.x,point.y);
}

async function checkDirectorEntry(page,card,{hasPreview,openWith,other}){
  const stage=card.locator('.director-node-stage'),open=stage.getByRole('button',{name:'打开导演台',exact:true});
  const composer=page.locator('#directorCanvasComposer'),editor=page.locator('.director-modal.open');
  assert.equal(await stage.locator('img.director-node-preview').count(),hasPreview?1:0);
  const [surface,button]=await Promise.all([stage.boundingBox(),open.boundingBox()]);
  assert.ok(surface&&button);
  for(const [axis,side] of [['x','width'],['y','height']]){
    assert.ok(Math.abs(surface[axis]+surface[side]/2-button[axis]-button[side]/2)<1,'the open button is centered on '+axis);
  }
  for(const clicks of [1,2]){
    if(clicks===1&&other)await other.locator('.media-node-head').click();
    else await clickEmptyCanvas(page);
    await composer.waitFor({state:'hidden'});
    assert.equal(await card.evaluate(el=>el.classList.contains('selected')),false);
    assert.equal(await open.evaluate(el=>getComputedStyle(el).opacity),'0','entry is hidden away from the card');
    const point=await stage.evaluate(el=>{
      const rect=el.getBoundingClientRect();
      for(const dx of [.13,.87,.25,.75])for(const dy of [.17,.83,.35,.65]){
        const x=rect.x+rect.width*dx,y=rect.y+rect.height*dy;
        const hit=document.elementFromPoint(x,y);
        if(hit?.closest('.director-node-stage')===el&&!hit.closest('button'))return {x,y};
      }
    });
    assert.ok(point,'a visible non-button part of the director node can be selected');
    await page.mouse.move(point.x,point.y);
    assert.equal(await open.evaluate(el=>getComputedStyle(el).opacity),'1','hovering a corner reveals the centered entry');
    await page.mouse.click(point.x,point.y,{clickCount:clicks});
    await composer.waitFor();assert.equal(await card.evaluate(el=>el.classList.contains('selected')),true);
    const promptSizes=await composer.locator('textarea').evaluate(el=>({
      normal:getComputedStyle(document.querySelector('#promptInput')).fontSize,
      director:getComputedStyle(el).fontSize,placeholder:getComputedStyle(el,'::placeholder').fontSize
    }));
    assert.equal(promptSizes.director,promptSizes.normal);
    assert.equal(promptSizes.placeholder,promptSizes.normal);
    assert.equal(await editor.count(),0,'selecting the card keeps the canvas visible');
  }
  const directorPrompt= composer.getByRole('textbox',{name:'场景提示词'});
  await directorPrompt.click();
  assert.deepEqual(await directorPrompt.evaluate(el=>{
    const style=getComputedStyle(el);
    return [el===document.activeElement,style.outlineStyle,style.borderTopWidth];
  }),[true,'none','0px']);
  if(openWith){
    if(openWith==='keyboard'){
      await open.focus();
      await page.keyboard.press('Tab');
      assert.ok(await open.evaluate(button=>document.activeElement!==button));
      await page.keyboard.press('Shift+Tab');
      assert.ok(await open.evaluate(button=>document.activeElement===button),'Tab reaches the open button');
      await page.mouse.move(1,1);
      assert.equal(await open.evaluate(el=>getComputedStyle(el).opacity),'1','keyboard focus reveals the entry without hover');
      await page.keyboard.press('Enter');
    }
    else await open.click();
    await editor.waitFor();
    await page.waitForFunction(()=>window.__poseDebug?.S.viewportReady);
    if(!hasPreview){
      await editor.locator('[data-dock-prompt]').focus();
      assert.equal(await editor.locator('[data-dock-ai-history]').isVisible(),false);
    }
    await editor.locator('.dt-sb-head [data-dt-close]').click();
    await editor.waitFor({state:'detached'});
  }
}

module.exports=async function checkDirectorNodeComposer(page){
  const form=page.locator('#directorCanvasComposer'),node=page.locator('.director-node.selected');
  await form.getByRole('textbox',{name:'场景提示词'}).waitFor();
  const input=form.locator('textarea'),send=form.getByRole('button',{name:'生成可编辑场景'}),notice=form.getByRole('status');
  const modelRoute='**/api/previs/models',textRoute='**/api/ai/text-models',buildRoute='**/api/ai/text-generate',visionRoute='**/api/ai/image-to-text';
  let configured=false,projectModel=false,fail=false,requests=0,visions=0,gate=null,commands=[];
  const routed=[],mentioned=[];
  function pauseRequest(){
    let notify,release;
    const arrived=new Promise(resolve=>notify=resolve),resume=new Promise(resolve=>release=resolve);
    return gate={arrived,notify,resume,release};
  }
  const reply=(route,data)=>route.fulfill({json:data});
  await page.route(modelRoute,r=>reply(r,{models:configured?[
    {id:'scene-test',name:'测试调度模型',enabled:true,supportsScene:true,checked:true},
    {id:'scene-disabled',name:'不支持场景调度',enabled:true,supportsScene:false,checked:true}
  ]:[]}));
  await page.route(textRoute,r=>reply(r,{models:projectModel?[{id:'project-text-test',name:'项目文本测试模型'}]:[]}));
  await page.route(visionRoute,r=>{visions++;return reply(r,{description:'参考图中有一张桌子'});});
  await page.route(buildRoute,async r=>{
    const body=r.request().postDataJSON();
    if(body.purpose!=='scene_agent')return reply(r,{text:'测试项目'});
    requests++;
    routed.push(body.modelId);
    const mapped=body.prompt.match(/场景对象引用（按对应 id 操作）：([^\n]+)/u);
    mentioned.push(mapped?JSON.parse(mapped[1]):[]);
    if(body.modelId!==(projectModel?'project-text-test':'scene-test'))return r.fulfill({status:400,json:{error:'场景模型字段错误'}});
    if(fail)return r.fulfill({status:503,json:{error:'测试模型暂时不可用'}});
    const pending=gate;if(pending){pending.notify();await pending.resume;}
    const operations=body.prompt.includes('执行后检查：')?[]:commands;
    return reply(r,{text:JSON.stringify({message:'已布置场景',operations})});
  });
  try{
    const initialId=await node.getAttribute('data-node-id');
    await checkDirectorEntry(page,page.locator('[data-node-id="'+initialId+'"]'),{hasPreview:false});
    const persisted=page.waitForResponse(r=>['POST','PUT'].includes(r.request().method())&&/\/api\/projects(?:\/|$)/.test(r.url())&&r.request().postData()?.includes('桌子.png')&&r.ok());
    await input.fill('参考图搭建一张桌子');
    const png=await page.evaluate(()=>{const c=document.createElement('canvas');c.width=c.height=8;c.getContext('2d').fillRect(0,0,8,8);return c.toDataURL().split(',')[1];});
    await form.locator('input[type=file]').setInputFiles({name:'桌子.png',mimeType:'image/png',buffer:Buffer.from(png,'base64')});
    await form.locator('.director-canvas-ref img[src^="/media/"]').waitFor();
    await send.click();await notice.filter({hasText:'配置文本模型'}).waitFor();
    assert.equal(await input.inputValue(),'参考图搭建一张桌子');assert.equal(requests,0);
    const saved=await persisted,id=await node.getAttribute('data-node-id');
    await page.goto(new URL('/?project='+encodeURIComponent(saved.request().postDataJSON().projectId),page.url()).href);
    await page.locator('[data-node-id="'+id+'"] .media-node-head').click();
    assert.equal(await input.inputValue(),'参考图搭建一张桌子');
    await form.locator('.director-canvas-ref img[src^="/media/"]').waitFor();
    configured=true;await page.evaluate(()=>window.dispatchEvent(new Event('canvasflow:previs-models-changed')));
    const modelButton=form.getByRole('button',{name:'场景调度模型'});
    await modelButton.click();
    assert.ok(await page.getByRole('option',{name:'不支持场景调度'}).isDisabled());
    await modelButton.press('End');
    await page.keyboard.press('Enter');
    assert.equal(await modelButton.getAttribute('aria-expanded'),'false');
    assert.match(await modelButton.textContent(),/测试调度模型/);
    fail=true;
    await send.click();await page.waitForFunction(()=>document.querySelector('#directorCanvasComposer')?.getAttribute('aria-busy')==='false');
    assert.match(await notice.textContent(),/测试模型暂时不可用/);
    assert.equal(await input.inputValue(),'参考图搭建一张桌子');assert.equal(await node.getAttribute('data-director-project'),null);
    fail=false;
    commands=['desk','desk-2'].map((id,i)=>({op:'create',id,kind:'geometry',name:'画布测试桌',position:[i*2,0,0],recipe:{type:'table'}}));
    commands.push({op:'create',id:'anchor',kind:'empty',name:'测试锚点'},{op:'create',id:'test-group',kind:'sceneGroup',name:'测试镜头组合',members:['desk','anchor']});
    await send.click();
    await notice.filter({hasText:'场景已生成'}).waitFor({timeout:60000});
    await node.locator('.director-node-preview[src^="/media/"]').waitFor();
    const scene=JSON.parse(await node.getAttribute('data-director-project'));
    assert.ok(scene.objects.some(o=>o.name==='画布测试桌'));
    assert.ok(visions>=2);assert.equal(await input.inputValue(),'');
    assert.equal(await page.locator('.director-modal.open').count(),0);
    assert.equal(await node.getByRole('button',{name:'打开导演台'}).isVisible(),true);
    await checkDirectorEntry(page,page.locator('[data-node-id="'+id+'"]'),{hasPreview:true,openWith:'keyboard'});
    commands=[];
    const initialScene=await node.getAttribute('data-director-project');
    await input.fill('移动@画布测试桌');
    const list=form.getByRole('listbox');await list.waitFor();
    assert.equal(await list.getByRole('option').count(),2);
    await input.press('Escape');assert.equal(await list.isVisible(),false);
    const mentionSaved=page.waitForResponse(r=>['POST','PUT'].includes(r.request().method())&&/\/api\/projects(?:\/|$)/.test(r.url())&&r.request().postData()?.includes('@【测试锚点】')&&r.ok());
    await input.fill('移动@画布测试');await input.press('ArrowDown');await input.press('Enter');
    await page.keyboard.insertText('，参考@测试镜头');await list.getByRole('option',{name:/测试镜头组合.*混合分组/}).click();
    await page.keyboard.insertText('和@测试锚点');await list.getByRole('option',{name:/测试锚点.*空对象/}).click();
    const draftText='移动@【画布测试桌 · 2】，参考@【测试镜头组合】和@【测试锚点】';assert.equal(await input.inputValue(),draftText);
    await mentionSaved;await page.reload();await page.locator('[data-node-id="'+id+'"] .media-node-head').click();
    assert.equal(await input.inputValue(),draftText);await send.click();
    await page.waitForFunction(()=>JSON.parse(document.querySelector('.director-node.selected').dataset.directorComposer).status==='error');
    assert.equal(await input.inputValue(),draftText);
    assert.deepEqual(JSON.parse(await node.getAttribute('data-director-project')),JSON.parse(initialScene));
    assert.deepEqual(mentioned.at(-1).map(ref=>ref.id),['desk-2','test-group','anchor']);
    commands=[{op:'sequence',duration:11}];
    const stale=pauseRequest();await input.fill('调整桌子位置');await send.click();await stale.arrived;
    const before=await node.getAttribute('data-director-project');
    // Simulate another author applying an edit while the provider is still working.
    const changed=await node.evaluate(n=>{const p=JSON.parse(n.dataset.directorProject);p.name='保留并发修改';n.dataset.directorProject=JSON.stringify(p);return n.dataset.directorProject;});
    stale.release();gate=null;
    await notice.filter({hasText:/场景已改变|场景已变更|已取消|导演节点已改变/}).waitFor({timeout:30000});
    assert.equal(await node.getAttribute('data-director-project'),changed);
    assert.notEqual(changed,before);assert.equal(await input.inputValue(),'调整桌子位置');
    const departed=pauseRequest(),original=page.locator('[data-node-id="'+id+'"]');
    await input.fill('检查桌面');await send.click();await departed.arrived;
    await node.getByRole('button',{name:'打开导演台'}).click();
    await clickEmptyCanvas(page);
    await page.locator('#addNodeBtn').click();await page.locator('[data-add="prompt"]').click();
    const other=page.locator('.prompt-node.selected');await other.waitFor();await form.waitFor({state:'hidden'});
    departed.release();gate=null;
    await page.waitForFunction(nodeId=>JSON.parse(document.querySelector('[data-node-id="'+nodeId+'"]').dataset.directorComposer).status==='done',id);
    assert.equal(await page.locator('.director-modal.open').count(),0);
    assert.equal(await other.getAttribute('data-director-project'),null);
    await page.locator('#addNodeBtn').press('Enter');await page.locator('[data-add="director"]').click();
    const blankId=await node.getAttribute('data-node-id');assert.notEqual(blankId,id);
    await input.fill('@画布测试桌');await list.waitFor();assert.equal(await list.getByRole('option').count(),0);
    await input.press('Escape');await node.locator('.media-node-head').click();await page.keyboard.press('Delete');
    await page.locator('[data-node-id="'+blankId+'"]').waitFor({state:'detached'});
    await page.keyboard.press('Control+0');
    await checkDirectorEntry(page,original,{hasPreview:true,openWith:'mouse',other:page.locator('.prompt-node').first()});
    projectModel=true;
    await form.getByRole('button',{name:'场景调度模型'}).click();
    await page.getByRole('option',{name:'项目文本模型'}).click();
    commands=[{op:'sequence',duration:12}];
    const waiting=pauseRequest(),prior=requests;
    await input.fill('检查桌子后打开');await send.click();await waiting.arrived;
    await node.getByRole('button',{name:'打开导演台'}).click();
    assert.equal(await page.locator('.director-modal.open').count(),0);
    waiting.release();gate=null;
    await page.waitForFunction(()=>window.__poseDebug?.S.viewportReady&&window.__poseDebug.S.open);
    assert.deepEqual(routed.slice(prior),['project-text-test','project-text-test'],'one plan and its visual review use the project model');
    assert.ok(await page.evaluate(()=>window.__poseDebug.S.project.objects.some(o=>o.name==='画布测试桌')));
    const dock=page.locator('.dt-dock-composer'),dockInput=dock.locator('[data-dock-prompt]');
    const strip=page.locator('.dt-dock-tools'),collapse=strip.getByRole('button',{name:'收起场景输入框'});
    await page.waitForFunction(()=>Math.round(document.querySelector('.dt-dock-composer').getBoundingClientRect().width)===224);
    assert.equal(Math.round((await dock.boundingBox()).height),48);
    assert.equal(Math.round((await strip.boundingBox()).width),128);
    assert.deepEqual(await strip.locator('button:visible').evaluateAll(bs=>bs.map(b=>b.getAttributeNames().find(k=>k.startsWith('data-dock-')))),['data-dock-select','data-dock-shot','data-dock-timeline']);
    assert.equal(await dock.getByRole('combobox').count(),0);assert.ok(await dock.locator('[data-dock-send]').isDisabled());
    const models=page.locator('.pv-project-menu');await models.locator('summary').click();
    assert.equal(await models.getByRole('combobox',{name:'场景调度模型',exact:true}).count(),1);
    await models.locator('summary').click();
    await dockInput.fill('第一行');await dockInput.press('Shift+Enter');await dockInput.press('2');
    await page.waitForFunction(()=>{const f=document.querySelector('.dt-dock-composer');return f.classList.contains('is-multiline')&&Math.round(f.getBoundingClientRect().width)===480;});
    assert.equal(Math.round((await strip.boundingBox()).width),48);assert.ok(await collapse.isVisible());
    assert.ok((await dock.boundingBox()).height>48);assert.equal(await dockInput.inputValue(),'第一行\n2');
    await collapse.click();assert.equal(await dockInput.inputValue(),'第一行\n2');
    await dockInput.fill('');
    const picked=page.waitForEvent('filechooser');await dock.locator('[data-dock-attach]').click();
    await (await picked).setFiles({name:'参考.png',mimeType:'image/png',buffer:Buffer.from(png,'base64')});
    await dock.getByRole('img',{name:'场景参考图'}).waitFor();await dock.getByRole('button',{name:'移除参考图片'}).click();
    assert.equal(await dock.getByRole('button',{name:'移除参考图片'}).count(),0);
    await dockInput.fill('抬高@画布测试桌');await dockInput.press('Escape');
    assert.equal(await dock.getByRole('listbox').isVisible(),false);assert.ok(await dockInput.isVisible());
    await dockInput.fill('抬高@画布测试');await dock.getByRole('option',{name:/画布测试桌 · 1/}).click();
    assert.equal(await dockInput.inputValue(),'抬高@【画布测试桌 · 1】');
    commands=[{op:'update',id:'desk',position:[0,1,0]}];const start=requests;
    await dockInput.press('Enter');
    await page.waitForFunction(()=>window.__poseDebug.S.project.objects.find(o=>o.id==='desk').transform.position[1]===1);
    assert.equal(mentioned[start][0]?.id,'desk');
    assert.equal(await page.evaluate(()=>window.__poseDebug.S.project.objects.find(o=>o.id==='desk-2').transform.position[1]),0);
    await dockInput.fill('解散@测试镜头');await dock.getByRole('option',{name:/测试镜头组合/}).click();
    await page.keyboard.insertText('并移除@测试锚点');await dock.getByRole('option',{name:/测试锚点/}).click();
    const groupStart=requests;commands=[{op:'remove',id:'test-group'},{op:'remove',id:'anchor'}];
    await dockInput.press('Enter');
    await page.waitForFunction(()=>{const p=window.__poseDebug.S.project;return !p.sceneGroups.some(g=>g.id==='test-group')&&!p.objects.some(o=>o.id==='anchor');});
    assert.deepEqual(mentioned[groupStart].map(ref=>ref.id),['test-group','anchor']);
    assert.ok(await page.evaluate(()=>window.__poseDebug.S.project.objects.some(o=>o.id==='desk')));
    await page.evaluate(()=>window.CanvasFlowDirector.close());
    await page.locator('.director-modal').waitFor({state:'detached'});
  } finally {
    gate?.release();gate=null;
    await Promise.all([modelRoute,textRoute,visionRoute,buildRoute].map(pattern=>page.unroute(pattern)));
    await page.evaluate(()=>{localStorage.removeItem('canvasflow-previs-model');localStorage.removeItem('canvasflow-text-model');});
  }
};
