// Measure the actual canvas UI in CSS pixels against an isolated application backend.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {realpathSync} = require('node:fs');
const {createRequire} = require('node:module');
const path = require('node:path');
const {createInterface} = require('node:readline');
const root = path.resolve(__dirname,'..');
const {chromium} = createRequire(realpathSync(path.join(root,'tools/openfilm/node_modules/openfilm/package.json')))('playwright-core');

async function settle(page) {
  // Wait for continuous layout and camera motion to settle, including delayed viewport animations.
  await page.waitForTimeout(380);
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
}

async function zoomTo(page, percent) {
  const current = Number.parseInt(await page.locator('#zoomLabel').innerText(),10);
  const button = page.locator(percent > current ? '#zoomInBtn' : '#zoomOutBtn');
  for (let n=0;n<Math.round(Math.abs(current-percent)/10);n++) await button.evaluate(el=>el.click());
  await page.waitForFunction(p=>parseInt(document.querySelector('#zoomLabel').textContent,10)===p,percent);
}

async function addNode(page,type) {
  const spot=await page.evaluate(()=>{
    const wrap=document.querySelector('#canvasWrap'),r=wrap.getBoundingClientRect();
    for(let y=r.y+60;y<r.bottom-100;y+=64) {
      for(let x=r.x+60;x<r.right-50;x+=64) {
        const hit=document.elementFromPoint(x,y);
        const control=hit?.closest('.flow-node,button,input,#promptDock,.canvas-legend,.canvas-toolbar,.connection-layer,.mini-map,#filmWorkbenchBtn,.group-frame,#canvasEmptyState');
        if(wrap.contains(hit) && !control)return {x,y};
      }
    }
  });
  assert.ok(spot,'blank canvas point for the add menu');
  if(type!=='output') {
    await page.mouse.dblclick(spot.x,spot.y);
    await page.locator('[data-palette-node="'+type+'"]').click();
  } else {
    await page.mouse.click(spot.x,spot.y);
    await page.locator('#addNodeBtn').click();
    await page.locator('[data-add="'+type+'"]').click();
  }
  await page.locator('.flow-node.selected[data-node="'+type+'"]').waitFor({state:'attached'});
  await settle(page);
}

async function centerNode(page) {
  await page.evaluate(()=>{
    const wrap=document.querySelector('#canvasWrap'),r=document.querySelector('.flow-node.selected').getBoundingClientRect(),w=wrap.getBoundingClientRect();
    wrap.dispatchEvent(new WheelEvent('wheel',{deltaX:r.x+r.width/2-w.x-w.width/2,deltaY:r.y-w.y-80,bubbles:true,cancelable:true}));
  });
}

function getMetrics() {
  const node=document.querySelector('.flow-node.selected');
  const dock=document.querySelector('#promptDock');
  const round=n=>Number(n.toFixed(2));
  const rect=el=>{
    if(!el)return null;
    const r=el.getBoundingClientRect();
    return {x:round(r.x),y:round(r.y),w:round(r.width),h:round(r.height),cx:round(r.x+r.width/2),cy:round(r.y+r.height/2)};
  };
  const card=rect(node),bar=rect(dock),wrap=rect(document.querySelector('#canvasWrap'));
  const face=rect(node.querySelector('.media-preview,.director-node-stage,.script-node-stage,.prompt-media-preview'));
  return {type:node.dataset.node,zoom:parseInt(document.querySelector('#zoomLabel').textContent,10),card,face,bar,wrap,
    dimension:node.querySelector('.media-dimension')?.textContent,
    gap:round(bar.y-card.y-card.h),dx:round(bar.cx-card.cx),label:dock.querySelector(node.dataset.node==='image'?'#imageAspectLabel':'#videoSpecLabel')?.textContent};
}

const dockWidths = {image:668, model:668, output:668, director:384, prompt:660, audio:762, script:660};

function near(actual,expected,why,tolerance=1) {
  assert.ok(Math.abs(actual-expected)<=tolerance,why+' expected '+expected+', got '+actual);
}

function verifyGeometry(m) {
  const scale=m.zoom/100;
  const width=m.type==='audio'?320:350;
  near(m.card.w,width*scale,m.type+' card width at '+m.zoom+'%');
  near(m.card.h,350*scale,m.type+' empty card height at '+m.zoom+'%');
  near(m.face.w,m.card.w,m.type+' visible preview width');
  near(m.face.h,m.card.h,m.type+' visible preview height');
  near(m.bar.w,Math.min(dockWidths[m.type],m.wrap.w-16),m.type+' composer width at '+m.zoom+'%');
  near(m.gap,(m.type==='director'?12:16)*scale,m.type+' vertical gap');
  near(m.dx,0,m.type+' centered composer');
  if(m.type==='director')near(m.bar.h,104,'compact director composer height');
  if(m.type==='image')assert.match(m.label,/^1:1(?:\s|$)/);
  if(['model','output'].includes(m.type)){
    assert.match(m.label,/^Auto(?:\s|$)/);
    assert.equal(m.dimension,'Auto','empty Auto video has no fixed pixel size');
  }
}

async function verifyExpanded(page,type) {
  const dock=page.locator('#promptDock');
  const button=dock.locator('#dockExpandEditBtn');
  const before=await dock.boundingBox();
  await button.click();
  await page.locator('#promptDock.is-expanded').waitFor();
  await page.evaluate(()=>Promise.all(document.getAnimations().filter(a=>a.id==='expand-input').map(a=>a.finished)));
  const after=await dock.boundingBox();
  assert.ok(after.height>before.height+20,type+' editor expands');
  const target=dock.locator('textarea:visible,[contenteditable="true"]:visible').first();
  await target.fill('本地布局检查');
  await button.click();
  await page.locator('#promptDock.is-open:not(.is-expanded)').waitFor();
  await page.evaluate(()=>Promise.all(document.getAnimations().filter(a=>a.id==='expand-input').map(a=>a.finished)));
  const restored=await dock.boundingBox();
  near(restored.width,before.width,type+' restored attached width');
  near(restored.x,before.x,type+' restored attached x');
  near(restored.y,before.y,type+' restored attached y');
  const content=await target.evaluate(el=>'value'in el?el.value:el.textContent);
  assert.equal(content,'本地布局检查',type+' editor content survives close');
  await target.fill('');
}

async function verifyMotion(page,type,reduced) {
  await page.emulateMedia({reducedMotion:reduced?'reduce':'no-preference'});
  const image=type==='image',anchor=page.locator(image?'#imageAspectSelectBtn':'#videoSpecSelectBtn');
  const attr=image?'data-aspect':'data-vspec-ratio';
  for(const ratio of ['16:9','9:16']){
    const option=page.locator('['+attr+'="'+ratio+'"]:visible');
    if(!await option.count())await anchor.click();
    const frames=await option.evaluate(el=>new Promise(resolve=>{
      const node=document.querySelector('.flow-node.selected');
      const dock=document.querySelector('#promptDock'),left=node.querySelector('[data-port="in"]'),right=node.querySelector('[data-port="out"]');
      function measure(){
        const r=node.getBoundingClientRect(),b=dock.getBoundingClientRect(),p=right.getBoundingClientRect(),q=left.getBoundingClientRect();
        return {w:r.width,h:r.height,dx:b.x+b.width/2-r.x-r.width/2,gap:b.top-r.bottom,
          portX:p.x+p.width/2-r.right,portY:p.y+p.height/2-r.y-r.height/2,
          inputX:q.x+q.width/2-r.left,inputY:q.y+q.height/2-r.y-r.height/2};
      }
      const frames=[measure()];
      // Sample changed layouts after the application's resize observers, before presentation.
      // Animation-frame callbacks run earlier and may see the previous overlay layout.
      const observer=new ResizeObserver(()=>frames.push(measure()));
      observer.observe(node);
      el.click();
      setTimeout(()=>{observer.disconnect();frames.push(measure());resolve(frames);},350);
    }));
    const first=frames[0],last=frames.at(-1),expectedWidth=ratio==='16:9'?249:140,expectedHeight=ratio==='9:16'?249:140;
    near(last.w,expectedWidth,type+' '+ratio+' final width');
    near(last.h,expectedHeight,type+' '+ratio+' final height');
    const between=frames.slice(1).filter(v=>Math.abs(v.w-first.w)>1&&Math.abs(v.w-last.w)>1);
    if(reduced)assert.equal(between.length,0,type+' respects reduced motion');
    else assert.ok(between.length>0,type+' visibly animates '+ratio+' '+JSON.stringify(frames.map(v=>Math.round(v.w))));
    for(const v of frames){
      near(v.dx,0,type+' composer follows horizontal animation',1.1);
      near(v.gap,6.4,type+' composer follows vertical animation',1.1);
      near(v.portX,first.portX,type+' output port follows width');
      near(v.portY,first.portY,type+' output port follows height');
      near(v.inputX,first.inputX,type+' input port follows width');
      near(v.inputY,first.inputY,type+' input port follows height');
    }
  }
  await page.keyboard.press('Escape');
  await page.locator('#promptDock .dock-body').click({position:{x:5,y:4}});
  await page.emulateMedia({reducedMotion:'no-preference'});
}

async function verifyGuidance(page) {
  const dock=page.locator('#promptDock');
  const control=page.locator('#filmGuidanceToggle');
  assert.equal(await control.getAttribute('aria-expanded'),'false','guidance initially collapsed');
  const closed=await dock.boundingBox();
  await control.click();await settle(page);
  assert.equal(await control.getAttribute('aria-expanded'),'true');
  const open=await dock.boundingBox();
  near(open.width,closed.width,'guide width while expanded');
  near(open.height-closed.height,56,'guide adds a row');
  await control.click();await settle(page);
}

async function run(check) {
  const fixture=spawn(path.join(root,'.runtime/python/python.exe'),['-u','-c',[
    'import os,tempfile,threading,sys',
    'with tempfile.TemporaryDirectory(prefix="cf-node-layout-") as data:',
    '    os.environ.update(CANVASFLOW_DATA_DIR=data,LOCALAPPDATA=data)',
    '    import server',
    '    server.Handler.log_message=lambda *args:None',
    '    with server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler) as http:',
    '        thread=threading.Thread(target=http.serve_forever);thread.start()',
    '        print(http.local_access.browser_url(f"http://127.0.0.1:{http.server_port}"),flush=True)',
    '        sys.stdin.readline();http.shutdown();thread.join()'
  ].join('\n')],{cwd:root,windowsHide:true,stdio:['pipe','pipe','inherit']});
  const closed=once(fixture,'exit');
  let browser;
  try {
    let link;
    for await(const line of createInterface({input:fixture.stdout})) if(line.startsWith('http://127.0.0.1:')) {link=new URL(line);break;}
    assert.ok(link,'isolated backend started');
    browser=await chromium.launch({executablePath:process.env.CF_CHROME||'C:/Program Files/Google/Chrome/Application/chrome.exe'});
    const page=await browser.newPage({viewport:{width:1440,height:960}});
    await page.route(/^https?:\/\//,r=>new URL(r.request().url()).origin===link.origin?r.continue():r.abort());
    await page.addInitScript(()=>localStorage.setItem('canvasflow-startup-animation',JSON.stringify({enabled:false})));
    await page.goto(link.href);await page.waitForURL(link.origin+'/');
    await settle(page);
    if (check) return await check(page, {addNode, centerNode, settle});
    await page.locator('#agentOrb').waitFor();
    for (const type of ['image','model','output','director','audio','script','prompt']) {
      await page.setViewportSize({width:1440,height:960});
      await addNode(page,type);
      for (const z of [40,70,100]) {
        await zoomTo(page,z);await settle(page);await centerNode(page);await settle(page);
        const m=await page.evaluate(getMetrics);
        console.log(JSON.stringify({w:m.wrap.w,node:m.type,z,card:[m.card.w,m.card.h],face:m.face&&[m.face.w,m.face.h],dock:[m.bar.w,m.bar.h],gap:m.gap,dx:m.dx,label:m.label}));
        verifyGeometry(m);
      }
      await zoomTo(page,40);await settle(page);await centerNode(page);
      await settle(page);
      await require('./canvas-dock-popovers-browser.cjs')(page,type);
      if(['image','model','output'].includes(type))await verifyGuidance(page);
      await page.setViewportSize({width:780,height:881});await settle(page);await centerNode(page);await settle(page);
      const narrow=await page.evaluate(getMetrics);
      verifyGeometry(narrow);
      assert.ok(narrow.bar.x>=narrow.wrap.x && narrow.bar.x+narrow.bar.w<=narrow.wrap.x+narrow.wrap.w+1,type+' remains within narrow canvas');
      const tools=page.locator('#promptDock .dock-top button:not(:disabled):visible, #directorCanvasComposer button:not(:disabled):visible');
      for(const tool of await tools.all()) {
        await tool.scrollIntoViewIfNeeded();
        const reachable=await tool.evaluate(el=>{
          const r=el.getBoundingClientRect();
          return el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
        });
        assert.ok(reachable,type+' toolbar must expose '+await tool.getAttribute('aria-label')+' '+await tool.innerText());
      }
      if(type!=='director')await verifyExpanded(page,type);
      await page.setViewportSize({width:1440,height:960});await settle(page);await centerNode(page);await settle(page);
      if(type==='image'||type==='model') {
        await verifyMotion(page,type,false);
        await verifyMotion(page,type,true);
      }
    }
    await require('./canvas-card-aspect-browser.cjs')(page);
  } finally {
    await browser?.close();
    fixture.stdin.end('\n');await closed;
  }
}
module.exports = run;
// Older browser checks compile an uncached copy of this fixture with their own scenario.
if (require.main === module || !require.cache[__filename]) run().catch(error=>{console.error(error);process.exitCode=1;});

