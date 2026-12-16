// Browser -> real CanvasFlow HTTP handlers -> loopback provider -> saved scene, including reload.
const assert = require('node:assert/strict');
const {once} = require('node:events');
const {realpathSync} = require('node:fs');
const http = require('node:http');
const {createRequire} = require('node:module');
const path = require('node:path');
const {createInterface} = require('node:readline');
const {spawn} = require('node:child_process');
const root = path.join(__dirname,'..');
const {chromium} = createRequire(realpathSync(path.join(root,'tools/openfilm/node_modules/openfilm/package.json')))('playwright-core');

async function main() {
  const calls=[];
  const provider=http.createServer(async(req,res)=>{
    try {
      const chunks=[];for await(const part of req)chunks.push(part);
      const body=JSON.parse(Buffer.concat(chunks)),parts=body.messages?.flatMap(m=>Array.isArray(m.content)?m.content:[{type:'text',text:m.content}]) || [];
      const prompt=parts.map(p=>p.text||'').join('\n');
      const vision=parts.some(p=>p.type==='image_url'),review=prompt.includes('执行后检查：');
      calls.push({path:req.url,model:body.model,kind:vision?'vision':review?'review':'plan',prompt});
      assert.equal(req.url,'/v1/chat/completions');
      assert.equal(body.model,'local-scene-fixture');
      const ask=prompt.match(/\n用户需求：([^\n]+)/)?.[1]||'';
      const read=ask.includes('读取'),capture=ask.includes('四张')||ask.includes('十二张'),record=ask.includes('录制'),resume=ask.includes('续接');
      const message=read?'读到联动验收桌，坐标为 1、0、-2。':'已核对场景。';
      const source=resume?JSON.parse(prompt.split('传 continue_from）：')[1]||'[]').findLast(v=>v.fromThisDirector)?.id:null;
      const operations=read?[{op:'read'}]:capture?[{op:'capture',views:ask.includes('十二张')?'12':'4',aspect_ratio:'1:1'}]:
        record?[{op:'record',aspect_ratio:ask.includes('横屏')?'16:9':'9:16',resolution:ask.includes('1080p')?'1080p':'720p',...(source?{continue_from:source}:{})}]:
        review?[]:[{op:'sequence',duration:2},{op:'create',id:'proof-table',kind:'geometry',name:'联动验收桌',position:[1,0,-2],recipe:{type:'table'}}];
      const content=vision?'画面中可见桌子。':JSON.stringify({message,operations});
      res.writeHead(200,{'content-type':'application/json'}).end(JSON.stringify({choices:[{message:{role:'assistant',content}}],usage:{prompt_tokens:100,completion_tokens:40,total_tokens:140}}));
    } catch(error) {console.error('Loopback provider:',error.message);res.writeHead(400).end('{}');}
  });
  await new Promise(ok=>provider.listen(0,'127.0.0.1',ok));
  const fixture=spawn(path.join(root,'.runtime/python/python.exe'),['-u','-c',[
    'import os, tempfile, threading, sys',
    'with tempfile.TemporaryDirectory(prefix="cf-director-provider-") as data:',
    '    os.environ.update(CANVASFLOW_DATA_DIR=data, LOCALAPPDATA=data)',
    '    import server',
    '    model={"id":"local-scene","type":"i2t","model":"local-scene-fixture","name":"本地验收模型","enabled":True,"authMode":"none","baseUrl":sys.argv[1]}',
    '    server.write_ai_models([model]);server.save_previs_models({"selectedIds":["local-scene"]})',
    '    server.Handler.log_message=lambda *args:None',
    '    with server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler) as http:',
    '        t=threading.Thread(target=http.serve_forever);t.start()',
    '        print(http.local_access.browser_url(f"http://127.0.0.1:{http.server_port}"),flush=True)',
    '        sys.stdin.readline();http.shutdown();t.join()',
  ].join('\n'),'http://127.0.0.1:'+provider.address().port+'/v1'],{cwd:root,windowsHide:true,stdio:['pipe','pipe','inherit']});
  const closed=once(fixture,'exit');
  let browser;
  try {
    let link;
    for await(const line of createInterface({input:fixture.stdout})) if(line.startsWith('http://127.0.0.1:')) {link=new URL(line);break;}
    assert.ok(link);
    browser=await chromium.launch({executablePath:process.env.CF_CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe',args:['--enable-gpu','--use-angle=d3d11']});
    const page=await browser.newPage({viewport:{width:1440,height:920},reducedMotion:'reduce'});
    await page.route(/^https?:\/\//,r=>new URL(r.request().url()).origin===link.origin?r.continue():r.abort());
    await page.addInitScript(()=>localStorage.setItem('canvasflow-startup-animation',JSON.stringify({enabled:false})));
    await page.goto(link.href);await page.waitForURL(link.origin+'/');
    await page.locator('#addNodeBtn').click();await page.locator('[data-add="director"]').click();
    const form=page.locator('#directorCanvasComposer'),node=page.locator('.director-node.selected'),id=await node.getAttribute('data-node-id');
    await form.locator('select').selectOption('local-scene');
    await form.getByRole('textbox',{name:'场景提示词'}).fill('创建联动验收桌，放在坐标 1、0、-2');
    const endpoint=[];
    page.on('response',r=>{if(r.url().endsWith('/api/ai/text-generate'))endpoint.push([r.status(),r.request().postDataJSON().purpose]);});
    const save=page.waitForResponse(r=>['POST','PUT'].includes(r.request().method()) && /\/api\/projects(?:\/|$)/.test(r.url()) && r.request().postData()?.includes('proof-table') && r.ok(),{timeout:60000});
    await form.getByRole('button',{name:'生成可编辑场景'}).click();
    const saved=await save;
    await form.getByRole('status').filter({hasText:'场景已生成'}).waitFor();
    const media=await node.locator('.director-node-preview[src^="/media/"]').getAttribute('src');
    const decoded=await node.locator('.director-node-preview').evaluate(async img=>{await img.decode();return [img.naturalWidth,img.naturalHeight];});
    assert.ok(decoded[0]>0 && decoded[1]>0,'saved media must decode in the authenticated page');
    assert.deepEqual(endpoint,[[200,'scene_agent'],[200,'scene_agent']]);
    const sceneRequests=calls.filter(c=>['plan','review'].includes(c.kind));
    assert.deepEqual(sceneRequests.map(c=>c.kind),['plan','review']);
    assert.ok(sceneRequests.every(c=>c.prompt.includes('联动验收桌')));
    assert.ok(calls.some(c=>c.kind==='vision'));
    const projectId=saved.request().postDataJSON().projectId;
    assert.ok(projectId);
    await page.goto(new URL('/?project='+encodeURIComponent(projectId),link).href);
    const restored=page.locator('.director-node[data-node-id="'+id+'"]');
    await restored.waitFor();
    const scene=JSON.parse(await restored.getAttribute('data-director-project'));
    assert.deepEqual(scene.objects.find(o=>o.id==='proof-table')?.transform.position,[1,0,-2]);
    assert.equal(scene.objects.find(o=>o.id==='proof-table').whitebox.type,'table');
    assert.equal(await restored.locator('.director-node-preview').getAttribute('src'),media);
    console.log('Director: real text generation 200 x2, loopback planning / visual check / review, saved cover, persisted editable table and position restored after reload.');
    await restored.locator('.media-node-head').click();
    const prompt=form.getByRole('textbox',{name:'场景提示词'}),send=form.getByRole('button',{name:'生成可编辑场景'}),notice=form.getByRole('status');
    await prompt.fill('请读取当前场景，桌子在哪里？');await send.click();await notice.filter({hasText:'联动验收桌'}).waitFor();
    const resultNodes=page.locator('.flow-node[data-source-director-id="'+id+'"]');
    assert.equal(await resultNodes.count(),0);
    await page.evaluate(()=>{
      const save=window.CanvasFlowDirectorSnapshot;let calls=0;
      window.CanvasFlowDirectorSnapshot=async options=>{if(++calls===2)throw Error('测试断开');return save(options);};
    });
    await prompt.fill('请截图四张，画幅 1:1');await send.click();
    await notice.filter({hasText:'已保存 1/4'}).waitFor();
    assert.equal(await resultNodes.count(),1);
    const callsAtRetry=calls.length;
    await send.click();await notice.filter({hasText:'已保存 4 个媒体'}).waitFor();
    assert.equal(await resultNodes.count(),4);assert.equal(calls.length,callsAtRetry);
    for(const image of await resultNodes.all())assert.match(await image.getAttribute('data-preview-media'),/^\/media\//);
    const distinct=await resultNodes.evaluateAll(async nodes=>{
      const samples=await Promise.all(nodes.map(async n=>{
        const image=new Image();image.src=n.dataset.previewMedia;await image.decode();
        if(image.naturalWidth!==image.naturalHeight)throw Error('expected square');
        const c=document.createElement('canvas');c.width=c.height=32;c.getContext('2d').drawImage(image,0,0,32,32);return c.toDataURL();
      }));return new Set(samples).size;
    });assert.equal(distinct,4);
    await prompt.fill('请录制 720p 的横屏视频');await send.click();await notice.filter({hasText:'已保存 1 个媒体'}).waitFor({timeout:90000});
    await restored.getByRole('button',{name:'打开导演台'}).click();await page.waitForFunction(()=>window.CanvasFlowDirector.sceneStatus().ready);
    const dock=page.locator('.dt-dock-composer'),dockInput=dock.locator('[data-dock-prompt]');
    const video=page.locator('.output-node[data-source-director-id="'+id+'"]');
    async function captureVideo(text,n){
      await dockInput.fill(text);await dockInput.press('Enter');
      await video.nth(n).waitFor({timeout:90000});
      return video.nth(n).evaluate(async el=>{
        const v=document.createElement('video');v.src=el.dataset.videoUrl||el.querySelector('.output-preview').dataset.videoUrl;
        await new Promise((ok,fail)=>{v.onloadedmetadata=ok;v.onerror=fail;});
        return {id:el.dataset.nodeId,width:v.videoWidth,height:v.videoHeight,duration:v.duration,previous:el.dataset.directorContinueFromNodeKey||''};
      });
    }
    const first=await captureVideo('请录制 1080p 的竖屏视频',1);
    assert.deepEqual([first.width,first.height,first.duration],[1080,1920,2]);
    const next=await captureVideo('请录制 720p 的竖屏视频，续接上一段视频',2);
    assert.deepEqual([next.width,next.height,next.duration,next.previous],[720,1280,2,first.id]);
    await dockInput.fill('请截图十二张，画幅 1:1');await dockInput.press('Enter');
    await page.waitForFunction(id=>document.querySelectorAll('.image-node[data-source-director-id="'+id+'"]').length===16,id,{timeout:45000});
    await page.evaluate(()=>window.CanvasFlowDirector.close());
    await page.waitForTimeout(1600);
    await page.reload();
    await page.locator('.output-node[data-node-id="'+next.id+'"]').waitFor();
    assert.equal(await page.locator('.output-node[data-node-id="'+next.id+'"]').getAttribute('data-director-continue-from-node-key'),first.id);
    console.log('Director: read, four distinct shots + twelve-view capture, interrupted save and duplicate-free retry, background and workspace video generation, and persisted continuation verified.');
  } finally {
    try {await browser?.close();} finally {fixture.stdin.end();await closed;await new Promise(ok=>provider.close(ok));}
  }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
