// Exercise real canvas selection, save/reload and both submit paths against a local receiver.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const http = require('node:http');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const readline = require('node:readline');
const {chromium} = require('../tools/openfilm/node_modules/.pnpm/playwright-core@1.61.1/node_modules/playwright-core');
const accessFor = require('./local-browser-access.cjs');

async function main(useWorkspace) {
  const root = path.resolve(__dirname,'..');
  const data = fs.mkdtempSync(path.join(os.tmpdir(),'canvas-multi-'));
  const posts = [];
  const receiver = http.createServer(async (req,res)=>{
    const bytes = [];
    for await (const chunk of req) bytes.push(chunk);
    const body = Buffer.concat(bytes);
    if (req.method === 'POST' && !body.includes('canvasflow-probe-not-a-real-model')) posts.push({path:req.url,body,headers:req.headers});
    res.writeHead(200,{'Content-Type':'application/json'});
    if (req.url==='/v1/upload') return res.end(JSON.stringify({url:'https://example.org/ref-'+posts.length+'.png'}));
    res.end(JSON.stringify({id:'test-job',status:'queued'}));
  });
  await new Promise(resolve=>receiver.listen(0,'127.0.0.1',resolve));
  const baseUrl = 'http://127.0.0.1:'+receiver.address().port;
  const models = [['video','doubao-seedance-2-0-mini-260615'],['image','gpt-image-2.6-sunburst']].map(([kind,model])=>
    ({id:'aimodel-'+kind,name:model,model,usages:[kind],type:kind,baseUrl,protocol:'openai',authMode:'none',enabled:true,imageTaskMode:'async'}));
  Object.assign(models[0],{referenceInputModes:['file-upload'],fileUploadMediaKinds:['image'],fileUploadPath:'/v1/upload'});
  fs.writeFileSync(path.join(data,'ai-models.json'),JSON.stringify(models));
  const serve = "import server,sys; server.BUILTIN_PROVIDER_FIELDS['baseUrl']=sys.argv[2]; server.main()";
  const child = spawn(path.join(root,'.runtime/python/python.exe'),['-u','-c',serve,'0',baseUrl],{cwd:root,windowsHide:true,
    env:{...process.env,CANVASFLOW_DATA_DIR:data,LOCALAPPDATA:data,PYTHONUTF8:'1'},stdio:['ignore','pipe','inherit']});
  let browser;
  try {
    let origin;
    for await (const line of readline.createInterface({input:child.stdout})) {
      const match = line.match(/running at (http:\/\/127\.0\.0\.1:\d+)/);
      if (match) {origin = match[1]; break;}
    }
    assert.ok(origin);
    browser = await chromium.launch({executablePath:path.join(root,'.runtime/openfilm-browser/chromium_headless_shell-1228/chrome-headless-shell-win64/chrome-headless-shell.exe')});
    const context = await browser.newContext({extraHTTPHeaders:accessFor(root,data,origin).headers,viewport:{width:1700,height:1150}});
    await context.addInitScript(()=>{
      delete window.SpeechRecognition;
      delete window.webkitSpeechRecognition;
      localStorage.setItem('canvasflow-startup-animation','{"enabled":false}');
    });
    const page = await context.newPage();
    const errors=[];
    page.on('pageerror',e=>errors.push(e.message));
    page.setDefaultTimeout(8000);
    await page.route('**/*',route=>{
      const url = new URL(route.request().url());
      if (url.origin!==origin) return route.abort();
      if (url.pathname==='/api/agent/community-skills') return route.fulfill({json:{skills:[]}});
      return route.continue();
    });
    const samples = await page.evaluate(()=>['red','blue','yellow','green','purple','orange','cyan','lime','black','gray'].map(color=>{
      const c=document.createElement('canvas'), ctx=c.getContext('2d');
      ctx.fillStyle=color;ctx.fillRect(0,0,c.width,c.height);
      return c.toDataURL();
    }));
    const refs = [];
    for (const url of samples) {
      const upload = await context.request.post(origin+'/api/media',{data:Buffer.from(url.split(',')[1],'base64'),
        headers:{'Content-Type':'image/png','X-Media-Type':'image/png','X-Media-Name':'colour.png'}});
      assert.ok(upload.ok(),await upload.text());
      refs.push((await upload.json()).media.url);
    }
    // Two distinct nodes can deliberately point to the same local file.
    if (!useWorkspace) {
      refs[7]=refs[3];
      samples[7]=samples[3];
    }
    const nodes = refs.map((previewMedia,i)=>({id:'p'+i,type:'image',title:'图'+i,left:60+(i%5)*440,top:20+Math.floor(i/5)*380,previewMedia}));
    nodes.push({id:'a',type:'prompt',title:'文字甲',copy:'甲场景',left:60,top:810},
      {id:'b',type:'prompt',title:'文字乙',copy:'乙场景',left:550,top:810},
      {id:'video',type:'model',title:'测试视频',left:1140,top:810,frameAspect:'16:9',generationProfile:{
        model:models[0].model,modelId:models[0].id,mode:'全能参考',specs:['16:9','720P','5s','1个'],useWorkspace}},
      {id:'image',type:'image',title:'测试图片',left:1700,top:810});
    const generationSettings={modelId:'stale-model',referenceMode:'mixed2video',aspectRatio:'16:9',resolution:'720P',duration:'5 秒'};
    const {project} = await (await context.request.post(origin+'/api/projects',{data:{projectName:'多参考验证',zoom:0.42,nodes,edges:[],generationSettings}})).json();
    assert.equal(project.generationSettings?.aspectRatio,'16:9','created project');
    const node=id=>page.locator('#canvasStage [data-node-id="'+id+'"]');
    const input=page.locator('#promptInput');
    const order=[3,0,2,4,1,8,6,9,5,7];
    const selected = [...order.map(i=>'p'+i),'a','b'];
    const edgeCount = selected.length * 2;
    await page.goto(origin+'/?project='+project.id);
    const video=(await (await context.request.get(origin+'/api/ai/models')).json()).models.video[0];
    assert.equal(video.videoReferenceFormat,'seedance');
    const saved=page.waitForResponse(r=>r.url()===origin+'/api/projects/'+project.id && r.request().method()==='PUT'
      && r.request().postDataJSON().edges?.length===edgeCount,{timeout:20000});
    saved.catch(()=>{}); // Don't mask an earlier failed interaction when the test closes the page.
    for (const target of ['video','image']) {
      await node(target).locator('.node-title').click();
      await input.fill('组合各张参考图');
      await page.getByRole('button',{name:'画布参考',exact:true}).click();
      for (const id of selected) {
        const pick=node(id).getByRole('button',{name:/^选择\s/});
        assert.notEqual(await pick.getAttribute('aria-disabled'),'true',target+' '+id);
        await pick.click();
      }
      await page.getByRole('button',{name:'退出',exact:true}).click();
      assert.equal(await page.locator('#dockRefs .dock-ref.is-linked').count(),selected.length);
    }
    const result = await saved;
    assert.ok(result.ok());
    await result.finished();
    assert.equal(result.request().postDataJSON().generationSettings.aspectRatio,'16:9','saved project');
    await page.reload();
    await page.waitForFunction(count=>window.CanvasFlowConnections?.getEdges().length===count,edgeCount);
    for (const target of ['video','image']) {
      await node(target).locator('.node-title').click();
      assert.equal(await input.inputValue(),'组合各张参考图');
      if (target==='video') {
        assert.match(await page.locator('#promptDock').innerText(),useWorkspace ? /使用原参数/ : /更改设置/);
        assert.match(await page.locator('#promptDock').innerText(),/doubao-seedance/);
      }
      const endpoint=target==='image'?'/api/ai/image-generate':'/api/generate';
      const posted=page.waitForResponse(r=>r.url()===origin+endpoint);
      await input.press('Control+Enter');
      const response=await posted.catch(async error=>{
        console.error(target,await page.locator('#promptDock').innerText(),await page.locator('#toast').textContent(),posts.map(p=>p.path));
        throw error;
      });
      const req=response.request().postDataJSON();
      if (target==='video') {
        assert.equal(req.generationSettings.modelId,video.id);
        assert.equal(req.generationSettings.aspectRatio,'16:9','video submission');
      }
      assert.deepEqual(req.referenceImages,order.map(i=>refs[i]));
      assert.match(req.prompt,/甲场景/);
      assert.match(req.prompt,/乙场景/);
      assert.ok(response.ok(),(await response.text()).slice(0,350));
    }
    assert.deepEqual(errors,[]);
    assert.deepEqual(posts.map(p=>p.path),[...Array(order.length).fill('/v1/upload'),'/v1/videos','/v1/images/generations']);
    const multipart=p=>new Response(p.body,{headers:{'content-type':p.headers['content-type']}}).formData();
    for (const [i,which] of order.entries()) {
      const upload=(await multipart(posts[i])).get('file');
      assert.deepEqual(Buffer.from(await upload.arrayBuffer()),Buffer.from(samples[which].split(',')[1],'base64'));
    }
    const videoPost=posts.find(v=>v.path==='/v1/videos');
    const body=JSON.parse(videoPost.body);
    assert.deepEqual([body.seconds,body.metadata.ratio,body.metadata.resolution],['5','16:9','720p']);
    assert.deepEqual(body.metadata.content, order.map((_,i)=>({type:'image_url',image_url:{url:'https://example.org/ref-'+(i+1)+'.png'},role:'reference_image'})));
    const imagePost=posts.find(v=>v.path==='/v1/images/generations');
    const generation=JSON.parse(imagePost.body);
    assert.equal(generation.response_format,'b64_json');
    assert.deepEqual(generation.images, order.map(i=>samples[i]));
    for (const prompt of [generation.prompt,body.prompt]) {
      assert.match(prompt,/甲场景/);
      assert.match(prompt,/乙场景/);
    }
    await page.waitForFunction(()=>document.querySelector('#saveStatus')?.textContent.includes('已自动保存'));
    await page.goto('about:blank');
    console.log(useWorkspace?'Workspace':'Original settings', 'verified 2 text inputs + 10 ordered images at both endpoints.');
  } finally {
    await browser?.close();
    child.kill();
    receiver.close();
    fs.rmSync(data,{recursive:true,force:true,maxRetries:5,retryDelay:200});
  }
}
main(true).then(()=>main(false)).catch(error=>{console.error(error);process.exitCode=1;});
