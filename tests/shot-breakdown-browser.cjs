const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {spawn, execFileSync} = require('node:child_process');
const {once} = require('node:events');
const readline = require('node:readline');
const {chromium} = require('../tools/openfilm/node_modules/.pnpm/playwright-core@1.61.1/node_modules/playwright-core');
const browserAccess = require('./local-browser-access.cjs');
const root = path.resolve(__dirname, '..');
const script = `import json, os, tempfile, threading, sys, time
from pathlib import Path
with tempfile.TemporaryDirectory(prefix='canvasflow-shot-test-') as data:
    os.environ.update(CANVASFLOW_DATA_DIR=data, LOCALAPPDATA=data)
    import server, video_prompt
    def analyze(path, entry, opener, auth, timeout, *, instruction):
        assert path.stat().st_size > 0 and '拆解维度' in instruction and '仅返回 JSON' in instruction
        gate = Path(data)/'analysis-gate'
        with (Path(data)/'provider-calls').open('a', encoding='ascii') as log:
            print('analyze', file=log)
        deadline = time.monotonic() + 45
        while gate.exists():
            if time.monotonic() > deadline:
                raise RuntimeError('Offline fixture gate timed out')
            time.sleep(.04)
        if (Path(data)/'analysis-fail').exists():
            raise video_prompt.VideoServiceError('fixture analysis failed')
        return json.dumps({key:[{'start':0,'end':0.75,'text':key + ' test'}] for key in ('storyboard','cameraMoves','musicRef')}, ensure_ascii=False), {}
    video_prompt.generate = analyze
    vision = {'id':'mock-frames','enabled':True,'usages':['text'],'type':'i2t','name':'测试视觉模型',
              'model':'fixture-vision','authMode':'none','baseUrl':'http://127.0.0.1:11434/v1'}
    native = dict(vision,id='mock',name='测试分析',model='fixture',modelParams={'text':{'videoInput':'chat-video'}})
    server.visible_ai_models = lambda *args, **kwargs: [native,vision]
    def analyze_images(prompt, entry, *, trace, purpose, reference_images):
        assert reference_images
        if purpose == 'script_asset_recognition':
            assert len(reference_images) == 1
            return json.dumps({'assets':[{'kind':'prop','name':'蓝色道具','desc':'参考图中的道具','referenceImage':1}]},ensure_ascii=False), None
        assert entry['id'] == vision['id'] and purpose == 'shot_breakdown_frames' and '时间点' in prompt
        assert all(img.startswith('data:image/jpeg;base64,') for img in reference_images)
        return json.dumps({key:[{'start':0,'end':.5,'text':'抽帧结果'}] for key in ('storyboard','cameraMoves')},ensure_ascii=False), None
    server.generate_text_with_model = analyze_images
    server.provider_has_credentials = lambda entry: True
    server.Handler.log_message = lambda *args: None
    httpd = server.ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
    report = httpd.handle_error
    httpd.handle_error = lambda req, addr: None if isinstance(sys.exc_info()[1], ConnectionError) else report(req,addr)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True); thread.start()
    print(json.dumps({'origin':'http://127.0.0.1:'+str(httpd.server_port),'data':data}), flush=True)
    sys.stdin.readline(); httpd.shutdown(); httpd.server_close(); thread.join()`;
async function waitUntil(check, message, timeout = 18000) {
  const end = Date.now()+timeout;
  while (!await check()) {
    if (Date.now() >= end) throw Error(message);
    await new Promise(resolve=>setTimeout(resolve,80));
  }
}

async function exerciseDurableRuns(page, fixture, access, api, clip) {
  const gate = path.join(fixture.data,'analysis-gate');
  const fail = path.join(fixture.data,'analysis-fail');
  const callsFile = path.join(fixture.data,'provider-calls');
  const calls = () => fs.existsSync(callsFile) ? fs.readFileSync(callsFile,'utf8').trim().split(/\r?\n/).length : 0;
  const release = () => fs.rmSync(gate,{force:true});
  const statusPath = '/api/ai/shot-breakdown/status';
  async function begin(name, activePage = page) {
    const {project} = await api('POST','/api/projects',{data:{projectName:name,
      nodes:[{id:'clip',type:'model',left:40,top:100,title:'原片',videoUrl:clip,jobStatus:'completed'},
        {id:'tool',type:'shot-breakdown',left:490,top:100,title:'逐帧拉片',breakdownModel:'retired-node-choice'}],
      edges:[{id:'clip-to-tool',source:'clip',target:'tool'}]}});
    const url = fixture.origin+'/?project='+project.id;
    const count = calls();
    fs.writeFileSync(gate,'hold');
    await activePage.goto(url);
    const card = activePage.locator('.cf-shot-node');
    const start = card.getByRole('button',{name:'开始拉片'});
    await card.locator('video:not([hidden])').waitFor();
    const [req] = await Promise.all([activePage.waitForRequest(r=>r.url().endsWith('/api/ai/shot-breakdown')),start.click()]);
    const payload = req.postDataJSON();
    assert.equal(payload.projectId,project.id);
    assert.equal(payload.nodeId,'tool');
    assert.ok(payload.requestId);
    assert.equal(payload.modelId,'mock');
    await waitUntil(()=>calls() === count + 1, 'Provider fixture did not start');
    const key = {projectId:project.id,nodeId:'tool',requestId:payload.requestId};
    const status = () => api('POST',statusPath,{data:key});
    assert.equal((await status()).status,'running');
    const saved = async () => (await api('GET','/api/projects/'+project.id)).project;
    return {card,url,payload,status,saved,count};
  }
  let owner, other;
  try {
    owner = await page.context().newPage();
    await owner.goto(browserAccess(root,fixture.data,fixture.origin).link); await owner.waitForURL(fixture.origin+'/');
    const recovered = await begin('刷新并双窗口取回', owner);
    const repeated = api('POST','/api/ai/shot-breakdown',{data:recovered.payload});
    const running = await Promise.race([repeated,new Promise(resolve=>setTimeout(()=>resolve(null),250))]);
    if (running) assert.equal(running.status,'running');
    // Removing the default only affects new submissions. Restoring the paid run
    // still uses its persisted request identity.
    await owner.evaluate(()=>window.CanvasShotBreakdown.saveModelId(''));
    const resumed = owner.waitForRequest(r=>r.url().endsWith(statusPath));
    await owner.reload();
    assert.equal((await resumed).postDataJSON().requestId,recovered.payload.requestId);
    await owner.close(); owner = null;
    other = await page.context().newPage();
    await other.goto(browserAccess(root,fixture.data,fixture.origin).link); await other.waitForURL(fixture.origin+'/');
    const polling = Promise.all([page,other].map(tab=>tab.waitForResponse(r=>r.url().endsWith(statusPath))));
    await Promise.all([page.goto(recovered.url),other.goto(recovered.url)]);
    await Promise.all([page,other].map(tab=>tab.locator('.cf-shot-node video:not([hidden])').waitFor()));
    for (const response of await polling) assert.equal((await response.json()).status,'running');
    release();
    await repeated;
    await waitUntil(async()=> (await recovered.status()).status==='completed','Result was not recorded');
    const [first,second] = await Promise.all([recovered.status(),recovered.status()]);
    assert.deepEqual(first.groups,second.groups);
    await waitUntil(async()=> (await recovered.saved()).groups?.length===3,'Recovered groups were not saved');
    await Promise.all([page,other].map(tab=>tab.locator('.cf-shot-status').filter({hasText:'已将拆解分组添加到画布'}).waitFor()));
    for (const tab of [page,other]) {
      assert.doesNotMatch(await tab.locator('#saveStatus').textContent(),/冲突|副本/);
      await tab.reload();
      await tab.waitForFunction(()=>document.querySelectorAll('.group-frame').length===3);
    }
    const graph = await recovered.saved();
    assert.equal(graph.edges.filter(e=>e.source==='tool').length,3);
    assert.equal(calls(),recovered.count+1,'A repeated submit or recovery called the provider again');
    await other.close(); other=null;
    await page.evaluate(()=>window.CanvasShotBreakdown.saveModelId('mock'));

    const deleted = await begin('运行中删除拉片节点');
    await deleted.card.locator('.node-title').click();
    await page.keyboard.press('Delete');
    await deleted.card.waitFor({state:'detached'});
    await waitUntil(async()=>!(await deleted.saved()).nodes.some(n=>n.id==='tool'),'Removal was not persisted');
    release();
    await waitUntil(async()=> {
      const response = await page.request.post(fixture.origin+statusPath,{headers:access.headers,data:{
        projectId:deleted.payload.projectId,nodeId:'tool',requestId:deleted.payload.requestId}});
      return response.status()===404 || (response.ok() && (await response.json()).status!=='running');
    },'Removed tool is still running');
    await page.reload();
    await page.locator('[data-node-id="clip"]').waitFor();
    assert.equal(await page.locator('.cf-shot-node, .group-frame').count(),0);
    assert.equal((await deleted.saved()).nodes.length,1);
    assert.equal(calls(),deleted.count+1);

    fs.writeFileSync(fail,'fail');
    const failed = await begin('已失败任务不能自动重试');
    release();
    await waitUntil(async()=> (await failed.status()).status==='failed','Provider failure was not recorded');
    const failure = await failed.status();
    assert.match(failure.message,/fixture analysis failed/);
    const failureRead = page.waitForResponse(r=>r.url().endsWith(statusPath));
    await page.reload();
    await failed.card.locator('video:not([hidden])').waitFor();
    assert.equal((await (await failureRead).json()).status,'failed');
    await failed.card.getByRole('status').filter({hasText:'fixture analysis failed'}).waitFor();
    assert.ok(await failed.card.getByRole('button',{name:'重新拉片'}).isEnabled());
    assert.equal(calls(),failed.count+1,'Reload repeated a failed provider job');
    assert.equal((await failed.saved()).groups?.length || 0,0);
  } finally { release(); fs.rmSync(fail,{force:true}); await owner?.close(); await other?.close(); }
}
async function main() {
  const child = spawn(path.join(root,'.runtime/python/python.exe'), ['-u','-X','utf8','-c',script], {cwd:root, windowsHide:true, stdio:['pipe','pipe','inherit']});
  const closed = once(child, 'exit');
  let browser;
  try {
    let fixture;
    for await (const line of readline.createInterface({input:child.stdout})) {
      if (line.startsWith('{"origin"')) { fixture=JSON.parse(line); break; }
    }
    assert.ok(fixture);
    const access=browserAccess(root,fixture.data,fixture.origin);
    browser=await chromium.launch({executablePath:path.join(root,'.runtime/openfilm-browser/chromium_headless_shell-1228/chrome-headless-shell-win64/chrome-headless-shell.exe')});
    const context=await browser.newContext({viewport:{width:1417,height:881}, reducedMotion:'reduce'});
    const page=await context.newPage();
    const errors=[]; page.on('pageerror', error => errors.push(String(error)));
    page.setDefaultTimeout(12000);
    const api=async (method,endpoint,options={}) => {
      const resp=await page.request.fetch(fixture.origin+endpoint,{method,...options,headers:{...access.headers,...options.headers}});
      const data=await resp.json(); assert.ok(resp.ok(), endpoint+' '+JSON.stringify(data)); return data;
    };
    const ffmpegRoot=path.join(root,'.runtime/openfilm-ffmpeg');
    const bin=path.join(ffmpegRoot,fs.readdirSync(ffmpegRoot).find(n=>n.startsWith('ffmpeg-')),'bin/ffmpeg.exe');
    const video=execFileSync(bin,['-v','error','-f','lavfi','-i',
      'color=red:s=64x64:r=12:d=0.25[r];color=blue:s=64x64:r=12:d=1.75[b];[r][b]concat=n=2:v=1:a=0',
      '-f','lavfi','-i','sine=frequency=400','-t','2','-c:v','libx264','-bf','0','-c:a','aac','-movflags','frag_keyframe+empty_moov','-f','mp4','pipe:1'],{windowsHide:true});
    const {media}=await api('POST','/api/media',{data:video,headers:{'Content-Type':'video/mp4','X-Media-Name':'fixture.mp4','X-Media-Type':'video/mp4'}});
    const graph=(await api('POST','/api/projects',{data:{projectName:'拉片测试',nodes:[{id:'clip',type:'model',left:180,top:140,
      title:'镜头',videoUrl:media.url,generated:true,jobStatus:'completed',trimStart:.4,trimEnd:1.5}],edges:[]}})).project;
    let availableModels = [{id:'other',name:'视频理解一'}, {id:'mock',name:'测试模型'}];
    await page.context().route('**/api/ai/models',route=>route.fulfill({json:{models:{text:[{id:'text-only',name:'文本模型'}],video:[],audio:[],t2i:[],videoUnderstanding:availableModels}}}));
    await page.context().addInitScript(() => localStorage.setItem('canvasflow-startup-animation', JSON.stringify({enabled:false})));
    await page.goto(access.link); await page.waitForURL(fixture.origin+'/'); await page.goto(fixture.origin+'/?project='+graph.id);
    await page.locator('[data-node-id=clip] .node-title').click();
    await page.locator('#nodeQuickToolbar [data-quick-tool=video-shot-breakdown]').click();
    const card=page.locator('.cf-shot-node');
    async function expectPosterColor(channel) {
      await page.waitForFunction(({nodeSelector,channel}) => {
        const img=document.querySelector(nodeSelector);
        if (!img || img.hidden || !img.naturalWidth || !img.src.startsWith('data:image/')) return false;
        const canvas=document.createElement('canvas');
        const ctx=canvas.getContext('2d');
        ctx.drawImage(img,0,0,1,1);
        return ctx.getImageData(0,0,1,1).data[channel]>235;
      },{nodeSelector:'.cf-shot-node .output-video-cover',channel});
    }
    const start=card.getByRole('button',{name:'开始拉片'});
    await card.locator('video:not([hidden])').waitFor();
    await expectPosterColor(2); // Source trim starts in the blue section.
    assert.equal(await card.locator('select').count(),0);
    assert.ok(await start.isDisabled());
    await card.getByRole('button',{name:'前往配置'}).click();
    const pane=page.getByRole('form',{name:'逐帧拉片模型配置'});
    const model=pane.getByLabel('拉片分析模型');
    const save=pane.getByRole('button',{name:'保存配置'});
    assert.equal(await page.locator('[data-settings-tab=reversePrompt] + button').getAttribute('data-settings-tab'),'shotBreakdown');
    await model.selectOption('mock');
    assert.deepEqual(await model.locator('option').evaluateAll(options=>options.map(o=>o.value)),['','other','mock']);
    await save.click();
    await pane.getByRole('status').filter({hasText:'配置已保存'}).waitFor();
    availableModels=[];
    await page.locator('#settingsClose').click();
    await card.getByText('已配置的拉片模型不可用。').waitFor();
    assert.ok(await start.isDisabled());
    await card.getByRole('button',{name:'前往配置'}).click();
    await pane.getByText('原模型已停用或移除，请重新选择。').waitFor();
    assert.ok(await model.isDisabled());
    availableModels=[{id:'other',name:'视频理解一'}, {id:'mock',name:'测试模型'}];
    await page.locator('#settingsClose').click();
    assert.equal(await card.locator('[data-dimension][aria-pressed="true"]').count(),3);
    for (const option of await card.locator('[data-dimension]').all()) await option.click();
    assert.ok(await start.isDisabled());
    for (const option of await card.locator('[data-dimension]').all()) await option.click();
    const [reply]=await Promise.all([page.waitForResponse(resp=>resp.url().endsWith('/api/ai/shot-breakdown'),{timeout:18000}),start.click({timeout:7000})]).catch(async error=>{
      const state=await page.evaluate(()=>{const b=document.querySelector('.cf-shot-submit button'),r=b?.getBoundingClientRect();return {status:document.querySelector('.cf-shot-status')?.textContent,dimensions:document.querySelector('.cf-shot-node')?.dataset.breakdownDimensions,model:window.CanvasShotBreakdown.readModelId(),button:b?.outerHTML,hit:r&&document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)?.outerHTML?.slice(0,180)}});
      throw new Error(error.message+'; rendered state '+JSON.stringify(state)+'; page errors '+errors.join(', '));
    });
    assert.equal(reply.request().postDataJSON().modelId,'mock');
    let result=await reply.json(); assert.ok(reply.ok(),JSON.stringify(result));
    if (result.status==='running') {
      const {projectId,nodeId,requestId}=reply.request().postDataJSON();
      await waitUntil(async()=>{
        result=await api('POST','/api/ai/shot-breakdown/status',{data:{projectId,nodeId,requestId}});
        return result.status!=='running';
      },'Initial shot analysis did not finish');
    }
    assert.equal(result.groups.length,3);
    assert.ok(result.groups[0].items[0].imageUrl.startsWith('/media/'));
    assert.equal(result.groups[1].items[0].videoUrl,media.url); assert.equal(result.groups[1].items[0].start,.4);
    assert.ok(result.groups[2].audioUrl.startsWith('/media/'));
    await card.getByRole('status').filter({hasText:'已将拆解分组添加到画布'}).waitFor();
    const saved=(await api('GET','/api/projects/'+graph.id)).project;
    assert.equal(saved.groups.length,3); const tool=saved.nodes.find(n=>n.type==='shot-breakdown');
    assert.equal(saved.edges.filter(e=>e.source===tool.id).length,3);
    assert.ok(saved.nodes.find(n=>n.type==='model'&&n.groupId&&n.trimStart===.4));
    assert.ok(saved.nodes.find(n=>n.type==='audio'&&n.audioUrl));
    await page.reload();
    await card.locator('video:not([hidden])').waitFor();
    assert.equal(await page.locator('.group-frame').count(),3);
    await card.locator('input[type=file]').setInputFiles({name:'replacement.mp4',mimeType:'video/mp4',buffer:video});
    await card.locator('.cf-shot-source-label span').filter({hasText:'replacement.mp4'}).waitFor();
    await expectPosterColor(0); // Uploaded replacement starts at the red first frame.
    await card.locator('.cf-shot-preview').hover();
    await card.getByRole('button',{name:'替换素材'}).click();
    await card.getByRole('button',{name:'从画布选择'}).click();
    await page.locator('[data-node-id=clip] .node-title').click();
    await card.locator('.cf-shot-source-label span').filter({hasText:'镜头'}).waitFor();
    await expectPosterColor(2);

    async function delayAnalysis(text) {
      let capture, release, finish;
      const captured = new Promise(resolve => {capture=resolve;});
      const released = new Promise(resolve => {release=resolve;});
      const finished = new Promise(resolve => {finish=resolve;});
      const handler = async route => {
        capture(route.request().postDataJSON());
        await released;
        try {
          await route.fulfill({json:{groups:[{key:'storyboard',title:'叙事分镜',items:[{start:.4,end:.8,text,videoUrl:media.url}]}],warnings:[]}});
        } catch (error) { if (!/closed|canceled|abort|Invalid Interception/i.test(error.message)) throw error; }
        finally { finish(); }
      };
      await page.route('**/api/ai/shot-breakdown',handler);
      return {captured,done:async () => {release();await finished;await page.unroute('**/api/ai/shot-breakdown',handler);}};
    }
    const cancel = await delayAnalysis('已取消的结果');
    await start.click(); await cancel.captured;
    await card.locator('[data-cancel]').click(); await cancel.done();
    await card.getByRole('status').filter({hasText:'已取消等待'}).waitFor();
    assert.equal(await page.locator('.group-frame').count(),3);
    await card.getByRole('button',{name:'取回拉片结果'}).waitFor();
    const dim = card.locator('[data-dimension]').last();
    await dim.click(); await dim.click();

    const pending = await delayAnalysis('切换项目后台结果');
    await start.click(); assert.equal((await pending.captured).projectId,graph.id);
    await page.evaluate(()=>window.CanvasFlow.newProject({silent:true}));
    await card.waitFor({state:'detached'});
    const savedInBackground = page.waitForResponse(response =>
      response.url().endsWith('/api/projects/'+graph.id) && response.request().method()==='PUT'
      && response.ok() && response.request().postDataJSON()?.nodes?.some(n=>n.copy?.includes('切换项目后台结果')));
    await pending.done();
    const backgroundGraph = (await (await savedInBackground).json()).project;
    assert.equal(backgroundGraph.groups.length,4);
    const backgroundGroup = backgroundGraph.nodes.find(n=>n.copy?.includes('切换项目后台结果')).groupId;
    assert.equal(backgroundGraph.nodes.find(n=>n.groupId===backgroundGroup && n.type==='model')?.filmGuideClosed,true);
    assert.equal(await page.locator('.group-frame').count(),0);
    const original=(await api('GET','/api/projects/'+graph.id)).project;
    assert.equal(original.groups.length,4);
    assert.ok(!original.nodes.some(n=>n.copy?.includes('已取消的结果')));
    await exerciseDurableRuns(page,fixture,access,api,media.url);
    await page.context().unroute('**/api/ai/models');
    const catalog = (await api('GET','/api/ai/models')).models;
    assert.ok(catalog.shotBreakdown.some(model=>model.id==='mock-frames' && model.videoPromptInput==='frames'));
    const framesProject = (await api('POST','/api/projects',{data:{projectName:'本机抽帧',
      nodes:[{id:'clip',type:'model',left:40,top:120,title:'视频',videoUrl:media.url,jobStatus:'completed',trimStart:.4,trimEnd:1.5},
        {id:'analysis',type:'shot-breakdown',left:500,top:120,title:'逐帧拉片'}],
      edges:[{id:'frames-edge',source:'clip',target:'analysis'}]}})).project;
    await page.goto(fixture.origin+'/?project='+framesProject.id);
    await page.locator('.cf-shot-node video:not([hidden])').waitFor();
    await page.evaluate(()=>window.CanvasShotBreakdown.saveModelId('mock-frames'));
    const [frameReply] = await Promise.all([
      page.waitForResponse(response=>response.url().endsWith('/api/ai/shot-breakdown')),
      page.locator('.cf-shot-node').getByRole('button',{name:'开始拉片'}).click()
    ]);
    const frameResult = await frameReply.json();
    assert.equal(frameResult.status,'completed',JSON.stringify(frameResult));
    assert.equal(frameResult.groups[0].items[0].text,'抽帧结果');
    assert.equal(frameResult.groups[1].items[0].start,.4);
    assert.ok(frameResult.groups[2].audioUrl.startsWith('/media/'));
    assert.match(frameResult.groups[2].items[0].text,/原始音轨/);
    await page.locator('.cf-shot-node').getByRole('status').filter({hasText:'已将拆解分组添加到画布'}).waitFor();

    const imageBytes = execFileSync(bin,['-v','error','-f','lavfi','-i','color=blue:s=64x64',
      '-frames:v','1','-c:v','png','-f','image2pipe','pipe:1'],{windowsHide:true});
    const photo = (await api('POST','/api/media',{data:imageBytes,headers:{'Content-Type':'image/png',
      'X-Media-Name':'fixture.png','X-Media-Type':'image/png'}})).media;
    const scriptProject = (await api('POST','/api/projects',{data:{projectName:'脚本识别资产',
      nodes:[{id:'photo',type:'image',left:60,top:90,title:'参考图',previewMedia:photo.url},
        {id:'script',type:'script',left:520,top:90,title:'脚本',shots:JSON.stringify([{id:'original',duration:'5s',description:'原分镜'}])}],
      edges:[{id:'photo-script',source:'photo',target:'script'}]}})).project;
    await page.goto(fixture.origin+'/?project='+scriptProject.id);
    await page.locator('[data-node-id=script] [data-media-action=script-open]').click();
    await page.locator('[data-script-stage=assets]').click();
    await page.getByRole('button',{name:'识别参考图资产'}).click();
    await page.locator('[data-script-asset-name]').filter({hasText:'蓝色道具'}).waitFor();
    await waitUntil(async()=>{
      const project = (await api('GET','/api/projects/'+scriptProject.id)).project;
      const script = project.nodes.find(node=>node.id==='script');
      const assets = typeof script.scriptAssets==='string' ? JSON.parse(script.scriptAssets) : script.scriptAssets;
      const shots = typeof script.shots==='string' ? JSON.parse(script.shots) : script.shots;
      assert.equal(shots[0].description,'原分镜');
      return assets?.some(asset=>asset.name==='蓝色道具' && asset.imageMedia===photo.url);
    },'参考图资产没有保存到脚本');
    assert.deepEqual(errors,[]);
    console.log('Shot breakdown: source replacement, dimensions, trimmed media, groups, cancellation, background save, concurrent recovery after reload, deletion, and terminal failure passed.');
  } finally { await browser?.close(); child.stdin.end('\n'); await closed; }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
