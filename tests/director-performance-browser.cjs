// Measure the director without touching a user project or contacting a model.
const assert = require('node:assert/strict');
const {once} = require('node:events');
const {readFileSync, realpathSync} = require('node:fs');
const {createRequire} = require('node:module');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {createInterface} = require('node:readline');
const {inflateSync} = require('node:zlib');
const root = path.join(__dirname, '..');
const {chromium} = createRequire(realpathSync(path.join(root, 'tools/openfilm/node_modules/openfilm/package.json')))('playwright-core');
const chrome = process.env.CF_CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const repeats = Number(process.env.CF_PERF_RUNS || 1);

async function measure(page, mode, duration) {
  return page.evaluate(async ({mode, duration}) => {
    const s = window.__poseDebug.S;
    const draws = {scene:0, monitor:0, preview:0, syncRead:0, asyncRead:0};
    const restore = [];
    const inputDelays = [];
    let lastInput, delivered = 0;
    const onMove = () => {delivered++;lastInput=performance.now();};
    if (mode === 'drag') {
      s.renderer.domElement.addEventListener('pointermove',onMove,true);
      restore.push(()=>s.renderer.domElement.removeEventListener('pointermove',onMove,true));
    }
    function count(target, method, before) {
      if (!target?.[method]) return;
      const original = target[method];
      target[method] = function (...args) {
        before(...args);
        return original.apply(this,args);
      };
      restore.push(() => {target[method] = original;});
    }
    count(s.renderer,'render',scene => {
      if (scene !== s.scene) return;
      if (s.renderer.getRenderTarget()) draws.monitor++;
      else {
        draws.scene++;
        if (lastInput !== undefined) {inputDelays.push(performance.now()-lastInput);lastInput=undefined;}
      }
    });
    count(s.camPreviewRenderer,'render',scene => {if (scene === s.scene) draws.preview++;});
    count(s.renderer,'readRenderTargetPixels',() => draws.syncRead++);
    count(s.renderer,'readRenderTargetPixelsAsync',() => draws.asyncRead++);
    const frameTimes = [];
    const initialPose = s.camera.position.clone();
    const subject = mode === 'drag' && s.project.objects.find(o=>o.id===s.selectedId);
    const startPosition = subject && subject.transform.position.slice();
    let objectTravel = 0;
    let first, previous;
    try {
      await new Promise(resolve => {
        function step(time) {
          if (first === undefined) first = time;
          if (previous !== undefined) {
            const dt = time - previous;
            frameTimes.push(dt);
            if (mode === 'orbit') s.controls.rotate(0.0005 * dt, 0, false);
            if (subject) objectTravel = Math.max(objectTravel,Math.hypot(...subject.transform.position.map((v,i)=>v-startPosition[i])));
          }
          previous = time;
          if (time - first < duration) requestAnimationFrame(step);
          else resolve();
        }
        requestAnimationFrame(step);
      });
    } finally {restore.reverse().forEach(fn => fn());}
    const seconds = (previous - first) / 1000;
    const times = frameTimes.sort((a,b)=>a-b);
    const q = p => +times[Math.ceil(p*times.length)-1].toFixed(1);
    const renderRate = Object.fromEntries(Object.entries(draws).map(([key,n])=>[key,+(n/seconds).toFixed(1)]));
    const inputs = mode === 'drag' ? { delivered, scheduled:inputDelays.length, p95EventToRenderStartMs:+(inputDelays.sort((a,b)=>a-b)[Math.ceil(inputDelays.length*.95)-1] || 0).toFixed(1)} : undefined;
    return {mode, seconds:+seconds.toFixed(2), frames:times.length, p50ms:q(.5), p95ms:q(.95), over33ms:times.filter(ms=>ms>33).length, perSecond:renderRate, inputs, travel:+initialPose.distanceTo(s.camera.position).toFixed(3), objectTravel:+objectTravel.toFixed(3)};
  },{mode,duration});
}

async function measureDrag(page) {
  const id = await page.evaluate(()=>{
    const s = window.__poseDebug.S;
    return (s.project.objects.find(o=>o.name==='模型 33') || s.project.objects.find(o=>o.kind==='character')).id;
  });
  await page.locator('[data-dt-select="'+id+'"]').evaluate(el=>el.click());
  await page.waitForFunction(id=>window.__poseDebug.S.selectedId===id && !!window.__poseDebug.S.transformControl?.object,id);
  await page.waitForTimeout(450);
  const point = await page.evaluate(()=>{
    const s=window.__poseDebug.S, camera=s.camera, dom=s.renderer.domElement, rect=dom.getBoundingClientRect();
    const g=s.transformControl, scale=s.previsGizmos.find(x=>x.getMode()==='scale');
    const center=g.object.getWorldPosition(new s.three.Vector3()).project(camera);
    const cx=rect.left+(1+center.x)*rect.width/2, cy=rect.top+(1-center.y)*rect.height/2;
    const ray=new s.three.Raycaster();
    // Pick an exposed translation shaft through the same scene geometry used for hit testing.
    for(let r=70;r>=10;r-=3) for(let deg=0;deg<360;deg+=6) {
      const x=cx+r*Math.cos(deg*Math.PI/180),y=cy+r*Math.sin(deg*Math.PI/180);
      if(document.elementFromPoint(x,y)!==dom) continue;
      ray.setFromCamera(new s.three.Vector2((x-rect.left)*2/rect.width-1,1-(y-rect.top)*2/rect.height),camera);
      const hits=s.previsGizmos.map(control=>({control,hit:ray.intersectObject(control._gizmo.picker[control.getMode()],true).find(h=>h.object.visible)})).filter(a=>a.hit).sort((a,b)=>a.hit.distance-b.hit.distance);
      if(hits[0]?.control!==g || !['X','Z'].includes(hits[0].hit.object.name)) continue;
      if(scale && ray.intersectObjects(scale._gizmo.gizmo.scale.children.filter(o=>o.visible && o.geometry?.type==='BoxGeometry'),false).length) continue;
      return {x,y};
    }
    return null;
  });
  assert.ok(point,'a draggable axis must be visible');
  await page.mouse.move(point.x,point.y);await page.mouse.down();
  try {
    await page.waitForFunction(()=>window.__poseDebug.S.transformControl.dragging,null,{timeout:2500});
    const started=performance.now(),duration=4500;
    const move=async()=>{
      while(performance.now()-started<duration) {
        await page.mouse.move(point.x+64*Math.sin((performance.now()-started)*.004),point.y);
        await new Promise(resolve=>setTimeout(resolve,12));
      }
    };
    const [metrics]=await Promise.all([measure(page,'drag',duration),move()]);
    assert.ok(metrics.objectTravel>.05 && metrics.travel<.001,'mouse input must move the selected object while the camera stays still');
    return metrics;
  } finally {await page.mouse.up();}
}

async function main() {
  const frozen = process.argv[2] && process.argv[2] !== '-' ? JSON.parse(readFileSync(process.argv[2],'utf8')) : null;
  const boxes = Number(process.argv[3] || 0);
  const fixture = spawn(path.join(root,'.runtime/python/python.exe'),['-u','-c',[
    'import os, tempfile, threading, sys',
    'with tempfile.TemporaryDirectory(prefix="cf-director-perf-") as data:',
    '    os.environ.update(CANVASFLOW_DATA_DIR=data, LOCALAPPDATA=data)',
    '    import server',
    '    server.Handler.log_message = lambda *args: None',
    '    with server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler) as http:',
    '        t=threading.Thread(target=http.serve_forever);t.start()',
    '        print(http.local_access.browser_url(f"http://127.0.0.1:{http.server_port}"),flush=True)',
    '        sys.stdin.readline();http.shutdown();t.join()',
  ].join('\n')],{cwd:root,windowsHide:true,stdio:['pipe','pipe','inherit']});
  const closed = once(fixture,'exit');
  let browser;
  try {
    let link;
    for await (const line of createInterface({input:fixture.stdout})) if(line.startsWith('http://127.0.0.1:')) {link=new URL(line);break;}
    assert.ok(link);
    browser = await chromium.launch({executablePath:chrome,args:['--enable-gpu','--use-angle=d3d11','--disable-software-rasterizer']});
    const page = await browser.newPage({viewport:{width:1440,height:920},deviceScaleFactor:1,reducedMotion:'reduce'});
    await page.route(/^https?:/, route => {
      const url = new URL(route.request().url());
      if (url.origin !== link.origin) return route.abort();
      const asset = frozen?.[url.pathname.slice(1)];
      return asset ? route.fulfill({contentType:'text/javascript; charset=utf-8',body:inflateSync(Buffer.from(asset,'base64'))}) : route.continue();
    });
    await page.addInitScript(()=>localStorage.setItem('canvasflow-startup-animation',JSON.stringify({enabled:false})));
    await page.goto(link.href);await page.waitForURL(link.origin+'/');
    await page.locator('#addNodeBtn').click();
    await page.locator('[data-add="director"]').click();
    await page.getByRole('button',{name:'打开导演台',exact:true}).click();
    await page.waitForFunction(()=>window.CanvasFlowDirector?.sceneStatus().ready);
    if (boxes) await page.evaluate(async count=>{
      const operations=Array.from({length:count},(_,i)=>({op:'create',kind:'geometry',recipe:{type:'box'},id:'perf-box-'+i,name:'模型 '+(i+1),position:[i%6-2,0.4,Math.floor(i/6)-2]}));
      await window.CanvasFlowDirector.applyCommands({operations});
    },boxes);
    const menu = page.locator('[data-pv-monitors]');
    if (await menu.getAttribute('aria-expanded') !== 'true') await menu.click();
    await page.waitForFunction(()=>{const d=window.__poseDebug.S;return [...d.sceneObjects.values()].length>=2 && document.querySelector('.pv-monitor-camera canvas')?.width;});
    await page.waitForTimeout(2200);
    const status = await page.evaluate(()=>{
      const s=window.__poseDebug.S, gl=s.renderer.getContext(), ext=gl.getExtension('WEBGL_debug_renderer_info');
      return {gpu:ext&&gl.getParameter(ext.UNMASKED_RENDERER_WEBGL), canvas:[gl.drawingBufferWidth,gl.drawingBufferHeight],projectObjects:s.project.objects.length, availableMonitors:document.querySelectorAll('.pv-monitor-camera').length};
    });
    console.log(JSON.stringify({variant:frozen?'snapshot':'current',chrome:browser.version(),...status}));
    assert.ok(!/swiftshader/i.test(status.gpu) && status.gpu,'Must use a hardware GPU');
    if (process.env.CF_PERF_GAIN_ONLY) {
      const start=await page.evaluate(()=>{
        const {renderer}=window.__poseDebug.S, el=renderer.domElement, r=el.getBoundingClientRect();
        for(const x of [.5,.6,.4]) for(const y of [.4,.3,.5]) {
          const px=r.left+x*r.width,py=r.top+y*r.height;
          if([0,60].every(offset=>document.elementFromPoint(px+offset,py)===el && document.elementFromPoint(px,py+offset)===el)) return {x:px,y:py,height:r.height};
        }
        return null;
      });
      assert.ok(start);
      const orientation=()=>page.evaluate(()=>{
        const s=window.__poseDebug.S, polar=s.controls.getSpherical(new s.three.Spherical(),true);
        return [polar.theta,polar.phi];
      });
      for (let axis=0;axis<2;axis++) {
        const before=await orientation();
        await page.mouse.move(start.x,start.y);await page.mouse.down();
        await page.mouse.move(start.x+(axis===0?60:0),start.y+(axis===1?60:0),{steps:12});await page.mouse.up();
        const after=await orientation(), degrees=Math.abs(after[axis]-before[axis])*180/Math.PI;
        assert.ok(degrees>1);
        console.log(JSON.stringify({axis:['horizontal','vertical'][axis],mouseCssPixels:60,viewportHeight:start.height,degrees:+degrees.toFixed(2),gain:+(degrees*start.height/(60*360)).toFixed(2)}));
      }
      return;
    }
    const startPose = await page.evaluate(()=>{
      const s=window.__poseDebug.S;
      return [...s.camera.position.toArray(), ...s.controls.getTarget(new s.three.Vector3()).toArray()];
    });
    for (let trial = 1; trial <= repeats; trial++) {
      for (const mode of process.env.CF_PERF_DRAG_ONLY ? [] : ['idle','orbit']) {
        await page.evaluate(pose=>window.__poseDebug.S.controls.setLookAt(...pose,false),startPose);
        await measure(page,mode,1200);
        const metrics = await measure(page,mode,4500);
        if (mode === 'orbit') assert.ok(metrics.travel > .1 && metrics.perSecond.scene > 0, 'orbit must actually move and draw the viewport');
        console.log(JSON.stringify({trial,...metrics}));
      }
      if (process.env.CF_PERF_DRAG || process.env.CF_PERF_DRAG_ONLY) {
        await page.evaluate(pose=>window.__poseDebug.S.controls.setLookAt(...pose,false),startPose);
        console.log(JSON.stringify({trial,...await measureDrag(page)}));
        await page.keyboard.press('Control+z');
      }
    }
  } finally {
    try {await browser?.close();} finally {fixture.stdin.end();await closed;}
  }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
