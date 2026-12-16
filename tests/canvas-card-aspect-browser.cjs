const assert = require('node:assert/strict');

module.exports = async function checkSavedCardSizes(page) {
  const projectId = await page.evaluate(async () => {
    const upload = async (blob, name) => {
      const response = await fetch('/api/media',{method:'POST',headers:{'Content-Type':blob.type,'X-Media-Type':blob.type,'X-Media-Name':name},body:blob});
      if (!response.ok) throw Error('Fixture media upload failed: '+response.status);
      return (await response.json()).media.url;
    };
    const canvas=document.createElement('canvas');
    canvas.width=80;canvas.height=40;
    const image=await upload(await new Promise(resolve=>canvas.toBlob(resolve,'image/png')),'aspect.png');
    canvas.width=40;canvas.height=80;
    const portrait=await upload(await new Promise(resolve=>canvas.toBlob(resolve,'image/png')),'portrait.png');
    const video=await upload(await (await fetch('/assets/film-guidance/rhythm-01.webm')).blob(),'aspect.webm');
    const audio=await upload(await (await fetch('/assets/role-studio/voices/young.mp3')).blob(),'sample.mp3');
    const specs=[
      {id:'native',type:'image',previewMedia:image},{id:'blank',type:'image'},{id:'small',type:'image',previewMedia:image,nodeScale:.6},
      {id:'clip',type:'output',videoUrl:video,jobStatus:'completed'},{id:'movie',type:'model'},{id:'paragraph',type:'prompt',copy:'保留我的正文'},
      {id:'sound',type:'audio',trackId:'local-audio',audioUrl:audio},{id:'script',type:'script',shots:JSON.stringify([{id:'shot-1',duration:3,description:'夜景'}])},
      {id:'studio',type:'director',previewMedia:image},
      {id:'portrait',type:'image',previewMedia:portrait},
    ];
    const nodes=specs.map((spec,i)=>({...spec,...(i<2?{groupId:'image-group'}:{}),left:85+(i%3)*850,top:100+Math.floor(i/3)*690}));
    const response=await fetch('/api/projects',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({projectName:'离线画幅验收',zoom:.42,nodes,edges:[],groups:[{id:'image-group',name:'双图'}]})});
    if(!response.ok)throw Error('Fixture project failed: '+response.status);
    return (await response.json()).project.id;
  });
  assert.ok(projectId);
  await page.goto(new URL('/?project='+encodeURIComponent(projectId),page.url()).href);
  const card=id=>page.locator('.flow-node[data-node-id="'+id+'"]');
  const near=async(id,w,h)=>page.waitForFunction(({id,w,h})=>{
    const node=document.querySelector('[data-node-id="'+id+'"]');
    return node&&Math.abs(node.offsetWidth-w)<=1&&Math.abs(node.offsetHeight-h)<=1;
  },{id,w,h},{timeout:6000}).catch(async error=>{
    const actual=await card(id).evaluate(n=>[n.offsetWidth,n.offsetHeight]);
    throw Error(id+' expected '+w+'×'+h+', received '+actual.join('×'),{cause:error});
  });
  async function deselect(){
    const empty=await page.locator('#canvasWrap').evaluate(wrap=>{
      const r=wrap.getBoundingClientRect();
      for(let y=r.y+45;y<r.bottom-100;y+=35)for(let x=r.x+24;x<r.right-45;x+=35){
        if(['canvasGrid','canvasWrap','canvasStage'].includes(document.elementFromPoint(x,y)?.id))return {x,y};
      }
    });
    if (empty) await page.mouse.click(empty.x,empty.y);
  }
  async function select(id){
    const node=card(id);
    await deselect();
    await node.evaluate(n=>{
      const wrap=document.querySelector('#canvasWrap'),w=wrap.getBoundingClientRect(),r=n.getBoundingClientRect();
      wrap.dispatchEvent(new WheelEvent('wheel',{deltaX:r.x+r.width/2-w.x-w.width/2,deltaY:r.y-w.y-100,bubbles:true,cancelable:true}));
    });
    await node.locator('.media-node-head').click();
    await page.waitForFunction(id=>document.querySelector('.flow-node.selected')?.dataset.nodeId===id,id);
  }
  async function change(id,kind,ratio){
    await select(id);
    const image=kind==='image';
    const trigger=page.locator(image?'#imageAspectSelectBtn':'#videoSpecSelectBtn');
    await trigger.click();
    const option=page.locator('['+(image?'data-aspect':'data-vspec-ratio')+'="'+ratio+'"]:visible');
    await option.click();
    await page.keyboard.press('Escape');
  }
  await near('native',700,350);await near('blank',350,350);await near('small',449,224);
  await near('portrait',350,700);
  await near('paragraph',350,200);await near('sound',320,146);await near('studio',350,350);await near('script',800,400);
  await page.waitForFunction(()=>Number(document.querySelector('[data-node-id="clip"]')?.dataset.mediaRatio)>0);
  const originalVideo=await card('clip').evaluate(n=>[n.offsetWidth,n.offsetHeight]);
  await change('native','image','9:16');await near('native',350,622);await near('blank',350,350);
  assert.equal(await card('native').locator('.image-media-preview').evaluate(el=>getComputedStyle(el).backgroundSize),'contain');
  await change('clip','video','1:1');await near('clip',350,350);await near('movie',350,350);
  assert.equal(await card('clip').locator('.output-video-element,.output-video-cover,.output-video-frame').first().evaluate(el=>getComputedStyle(el).objectFit),'contain');
  await change('clip','video','adaptive');await near('clip',...originalVideo);
  const guidance=page.locator('#filmGuidanceToggle');
  await select('movie');
  assert.equal(await guidance.getAttribute('aria-expanded'),'true','legacy snapshots keep their expanded guide');
  await guidance.click();
  const saved=page.waitForResponse(r=>r.ok()&&['POST','PUT'].includes(r.request().method())&&r.url().includes('/api/projects')&&r.request().postData()?.includes('"frameAspect":"4:3"'));
  await change('movie','video','4:3');await saved;await near('movie',467,350);
  await page.reload();
  await near('movie',467,350);await near('clip',...originalVideo);await near('native',350,622);await near('small',449,224);
  await near('portrait',350,700);
  await select('native');assert.match(await page.locator('#imageAspectLabel').innerText(),/9:16/);
  assert.equal(await guidance.getAttribute('aria-expanded'),'true');
  await select('movie');assert.match(await page.locator('#videoSpecLabel').innerText(),/4:3/);
  assert.equal(await guidance.getAttribute('aria-expanded'),'false','guidance preference persists per node');
  await select('clip');assert.match(await page.locator('#videoSpecLabel').innerText(),/Auto/);
  await select('movie');await page.keyboard.press('Control+d');
  const duplicate=page.locator('.flow-node.selected[data-node="model"]');
  assert.equal(await duplicate.getAttribute('data-frame-aspect'),'4:3');
  await near(await duplicate.getAttribute('data-node-id'),467,350);
  await select('native');
  await deselect();
  await page.locator('.group-frame[data-group-id="image-group"] .group-frame-name').click({button:'right'});
  await page.locator('[data-group-menu-action="duplicate"]').click();
  const copied=page.locator('.image-node[data-frame-aspect="9:16"]:not([data-node-id="native"])');
  await copied.waitFor({state:'attached'});await near(await copied.getAttribute('data-node-id'),350,622);
  console.log('Per-card media aspect, text, sound, script, director cover, custom scale and project reload verified.');
};
