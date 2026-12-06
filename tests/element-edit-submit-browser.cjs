// Real project, local media uploads, browser controls and graph persistence. Provider jobs are intercepted.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {once} = require('node:events');
const {createInterface} = require('node:readline');
const {execFileSync, spawn} = require('node:child_process');
const {chromium} = require('../tools/openfilm/node_modules/.pnpm/playwright-core@1.61.1/node_modules/playwright-core');
const browserAccess = require('./local-browser-access.cjs');
const root = path.resolve(__dirname, '..');

async function exercise(page, origin, access) {
  const call = async (method, endpoint, options = {}) => {
    const response = await page.request.fetch(origin + endpoint, {method,...options,headers:{...access.headers,...options.headers}});
    assert.ok(response.ok(), method + ' ' + endpoint + ' ' + response.status());
    return response.json();
  };
  const ffmpegDir = path.join(root,'.runtime/openfilm-ffmpeg');
  const ffmpeg = path.join(ffmpegDir, fs.readdirSync(ffmpegDir).find(name=>name.startsWith('ffmpeg-')), 'bin/ffmpeg.exe');
  const media = (input, args) => execFileSync(ffmpeg,['-v','error','-f','lavfi','-i',input,...args,'pipe:1'],{windowsHide:true});
  const clipBytes = media('testsrc2=size=80x80:rate=24:d=4',['-c:v','libx264','-movflags','frag_keyframe+empty_moov','-f','mp4']);
  const png = color => media('color=c='+color+':s=64x64',['-frames:v','1','-c:v','png','-f','image2pipe']);
  async function upload(name, mime, bytes) {
    const {media} = await call('POST','/api/media',{data:bytes,headers:{
      'Content-Type':mime,'X-Media-Type':mime,'X-Media-Name':name}});
    return media.url;
  }
  const clip = await upload('reference.mp4','video/mp4',clipBytes);
  const firstImage = await upload('blue.png','image/png',png('blue'));
  const {project} = await call('POST','/api/projects',{data:{projectName:'元素工具浏览器回归',
    nodes:[{id:'clip',type:'output',title:'原片',left:100,top:70,videoUrl:clip,previewMedia:firstImage,jobStatus:'completed'},
      {id:'photo',type:'image',title:'蓝色样本',left:100,top:510,previewMedia:firstImage}],edges:[]}});
  const catalog = JSON.parse(fs.readFileSync(path.join(root,'upstream-model-contracts.json'),'utf8'));
  const specFixture = await call('GET','/api/model-specs');
  assert.ok(specFixture.specs);
  const models = [
    {id:'seed-a',model:'seedance-2.5-guanfang',name:'Seedance 2.5',provider:'线路甲'},
    {id:'seed-b',model:'seedance-2.5-guanfang',name:'Seedance 2.5',provider:'线路乙'},
    {id:'motion',model:'kling-motion-control-v3',name:'动作控制',provider:'动作'},
    {id:'swap',model:'wan2.2-animate-mix',name:'换人',provider:'换人'},
    {id:'upscale',model:'video-enhance',name:'超分',provider:'超分'},
  ].map(model=>({...model,videoLocalReferences:true,mediaGenerate:true}));
  models.push({id:'custom-video',model:'特惠视频-TTseadanco2.5-480',name:'特惠视频-TTseadanco2.5-480',
    provider:'自定义供应商',videoProtocol:'openai',mediaGenerate:false});
  let enabledModels = models;
  const requests = [], jobs = new Map(), errors = [];
  let release;
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/*', async route => {
    const req = route.request(), url = new URL(req.url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === '/api/model-specs') {
      return route.fulfill({json:{...specFixture, contracts:Object.fromEntries(models.map(m=>[m.id,catalog[m.model]]))}});
    }
    if (url.pathname === '/api/ai/models') {
      if (!enabledModels) return route.fulfill({status:503,json:{error:'模型目录暂不可用'}});
      return route.fulfill({json:{models:{video:enabledModels,t2i:[],text:[],tts:[]}}});
    }
    if (url.pathname === '/api/generate') {
      const body = req.postDataJSON();
      requests.push(body);
      const id = 'offline-job-'+requests.length;
      const job = {id,projectId:project.id,kind:'video',outputId:body.outputId,status:'completed',progress:100,videoUrl:clip};
      jobs.set(id,job);
      if (requests.length === 1) await new Promise(resolve => { release = resolve; });
      return route.fulfill({json:{job}});
    }
    const job = jobs.get(url.pathname.replace('/api/jobs/',''));
    if (job) return route.fulfill({json:{job}});
    if (url.pathname.startsWith('/api/ai/') && req.method() === 'POST') return route.abort();
    return route.continue();
  });
  await page.addInitScript(()=>localStorage.setItem('canvasflow-startup-animation', JSON.stringify({enabled:false})));
  await page.goto(access.link);
  await page.waitForURL(origin+'/');
  await page.goto(origin+'/?project='+project.id);
  await page.locator('[data-node-id="clip"] .node-title').click();
  const toolbar = page.locator('#nodeQuickToolbar');
  assert.equal(await toolbar.getByRole('button', {name:'更多', exact:true}).count(), 0);
  assert.equal(await toolbar.getByRole('button', {name:'提示词反推', exact:true}).count(), 1);
  await toolbar.getByRole('button', {name:'元素替换', exact:true}).click();
  const node = page.locator('.element-replace-node');
  const editor = node.locator('.ve-editor');
  await editor.waitFor();
  const previewBox = editor.locator('.ve-source'), cover = previewBox.locator('.output-video-cover');
  await cover.waitFor({state:'visible'});
  assert.equal(await cover.getAttribute('src'),firstImage,'idle editor inherits the result poster');
  await page.emulateMedia({reducedMotion:'no-preference'});
  await previewBox.hover();
  await previewBox.locator('.output-video-frame:not([hidden])').waitFor();
  await page.mouse.move(0,0);
  await previewBox.locator('.output-video-frame[hidden]').waitFor({state:'attached'});
  assert.equal(await cover.isVisible(),true,'return to the same cover after hover');
  const id = await node.getAttribute('data-node-id');
  const field = key => editor.locator('[data-ve="'+key+'"]');
  const values = group => group.locator('button').evaluateAll(items => items.map(button => button.value));
  const dimensions = await node.evaluate(card => {
    const rect = element => element.getBoundingClientRect();
    const box = rect(card);
    const tabs = [...card.querySelectorAll('[role="tab"]')].map(rect);
    const editor = card.querySelector('.ve-editor');
    return {
      width:card.offsetWidth,
      titleAbove:rect(card.querySelector('.node-title')).bottom <= box.top,
      evenTabs:Math.abs(tabs[0].width - tabs[1].width) < 2,
      previewHeight:card.querySelector('.ve-source').offsetHeight,
      uploadHeight:card.querySelector('[data-ve="images"]').offsetHeight,
      actionWidth:rect(card.querySelector('[data-ve="run"]')).width / box.width,
      editorScroll:editor.scrollHeight - editor.clientHeight,
    };
  });
  assert.equal(dimensions.width,320,'Element replacement card uses the reference canvas width');
  assert.ok(dimensions.titleAbove && dimensions.evenTabs,'Heading belongs above the card and mode tabs share its width');
  assert.ok(Math.abs(dimensions.previewHeight-165)<=3 && Math.abs(dimensions.uploadHeight-124)<=3,
    'Reference preview and upload target should retain their proportions');
  assert.ok(dimensions.actionWidth>0.90 && dimensions.editorScroll<=2,'The full-width action fits on the expanded card');
  for (let theme = 0; theme < 2; theme++) {
    const palette = await node.evaluate(card => {
      const style = selector => getComputedStyle(card.querySelector(selector));
      return {
        light:document.documentElement.classList.contains('light'),
        surface:getComputedStyle(card).backgroundColor,
        tab:style('[role="tab"][aria-selected=true]').backgroundColor,
        label:style('h4').color,
        meta:style('[data-ve="meta"]').color,
        disabled:style('[data-ve="run"]').backgroundColor,
      };
    });
    const {light,...colors} = palette;
    assert.deepEqual(colors,light ? {
      surface:'rgb(255, 255, 255)',tab:'rgb(255, 255, 255)',label:'rgb(82, 82, 82)',
      meta:'rgb(145, 145, 145)',disabled:'rgba(0, 0, 0, 0.06)',
    } : {
      surface:'rgb(23, 22, 22)',tab:'rgb(22, 22, 22)',label:'rgb(145, 145, 145)',
      meta:'rgb(82, 82, 82)',disabled:'rgba(255, 255, 255, 0.08)',
    });
    await page.locator('#themeToggleBtn').click();
    await page.waitForFunction(wasLight => document.documentElement.classList.contains('light') !== wasLight, light);
  }
  const guide = editor.getByRole('dialog',{name:'使用说明'});
  const help = editor.getByRole('button',{name:'查看使用说明'});
  const checkGuide = async (title, filename) => {
    const image = guide.getByRole('img',{name:title+'演示'});
    assert.ok(await image.isVisible());
    assert.equal(await image.getAttribute('src'),'assets/element-editor/'+filename+'.webp');
    const width = await image.evaluate(async img => { await img.decode(); return img.naturalWidth; });
    assert.ok(width > 0);
  };
  await help.click();
  await checkGuide('元素替换','element-replacement');
  await guide.getByRole('button',{name:'下一步'}).click();
  await checkGuide('动作迁移','motion-transfer');
  await guide.getByRole('button',{name:'上一步'}).click();
  await checkGuide('元素替换','element-replacement');
  await guide.getByRole('button',{name:'下一步'}).click();
  await guide.getByRole('button',{name:'知道了'}).click();
  assert.ok(await guide.isHidden());
  await field('settings').click();
  await field('model').locator('button[value="seed-b"]').waitFor({state:'attached'}).catch(async error => {
    throw Error(error.message + '\nModel panel: '+ await editor.innerText() + '\nErrors: '+errors.join('\n'));
  });
  const allVideoIds = models.map(model => model.id);
  assert.deepEqual(await values(field('model')), allVideoIds);
  await field('model').locator('button[value="upscale"]').click();
  assert.match(await field('settings').innerText(),/超分/);
  await editor.getByRole('tab',{name:'动作迁移'}).click();
  await field('model').locator('button[value="motion"]').waitFor({state:'attached'});
  assert.deepEqual(await values(field('model')), allVideoIds);
  assert.match(await field('settings').innerText(),/超分/,'switching mode retains the selected model');
  await editor.getByRole('tab',{name:'元素替换'}).click();
  await field('settings').click();
  await field('model').locator('button[value="seed-b"]').click();
  assert.match(await field('model').locator('button[aria-pressed=true]').textContent(),/线路乙/);
  const resolutions = await values(field('resolution'));
  const resolution = resolutions.find(value => value.toLowerCase() === '720p');
  assert.ok(resolution, '720p not found in '+resolutions.join(', '));
  await field('resolution').getByRole('button',{name:resolution,exact:true}).click();
  await field('duration').locator('button[value="6"]').click();
  assert.ok(await field('run').isDisabled());

  await field('images').click();
  await editor.getByRole('button',{name:'从画布选择'}).click();
  await editor.getByRole('button',{name:'蓝色样本'}).click();
  await field('images').click();
  const chooser = page.waitForEvent('filechooser');
  await editor.getByRole('button',{name:'上传图片',exact:true}).click();
  await (await chooser).setFiles({name:'red.png',mimeType:'image/png',buffer:png('red')});
  await field('thumbs').getByText('图片2').waitFor();
  const secondImage = await field('thumbs').locator('img').nth(1).getAttribute('src');
  assert.ok(secondImage.startsWith('/media/') && secondImage !== firstImage);
  assert.ok(await field('run').isDisabled());

  await field('prompt').fill('将@');
  await field('mentions').getByRole('button',{name:'@图片2'}).click();
  await field('prompt').press('End');
  await field('prompt').pressSequentially('@');
  await field('mentions').getByRole('button',{name:'@视频1'}).click();
  const userPrompt = await field('prompt').inputValue();
  assert.match(userPrompt,/@图片2.*@视频1/);
  await field('run').dblclick();
  await page.waitForFunction(() => Boolean(document.querySelector('.element-replace-node [data-ve="run"]:disabled')));
  await page.locator('.flow-node.output-node').last().waitFor();
  try {
    await waitFor(() => Boolean(release));
    assert.equal(requests.length,1);
    assert.ok(await field('run').isDisabled());
    const body = requests[0];
    assert.equal(body.projectId,project.id);
    assert.equal(body.generationSettings.modelId,'seed-b');
    assert.equal(body.generationSettings.elementEditMode,'replace');
    assert.equal(body.generationSettings.referenceMode,'videoEdit2video');
    assert.equal(body.generationSettings.resolution,resolution);
    assert.equal(body.generationSettings.duration,'6');
    assert.ok(body.prompt.includes(userPrompt.trim()));
    assert.deepEqual(body.referenceImages,[firstImage,secondImage]);
    assert.deepEqual(body.sourceVideos,[clip]);
  } finally { release?.(); }
  await field('status').getByText(/已提交/).waitFor();
  await editor.getByRole('tab',{name:'动作迁移'}).click();
  await field('settings').click();
  await field('model').locator('button[value="motion"]').click();
  assert.ok(await field('run').isDisabled(),'motion-control accepts only one image');
  await editor.getByRole('button',{name:'删除图片1'}).click();
  assert.match(await field('prompt').inputValue(),/@图片1.*@视频1/);
  await field('trim').click();
  const trim = page.locator('.video-trim-dialog');
  const start = trim.locator('.video-trim-start');
  await start.press('Home');
  await start.press('ArrowRight');
  await start.press('ArrowRight');
  const end = trim.locator('.video-trim-end');
  await end.press('End');
  const steps = Math.round((Number(await end.inputValue())-3.8)*10);
  for (let i=0; i<steps; i++) await end.press('ArrowLeft');
  assert.equal(Number(await start.inputValue()), .2);
  assert.equal(Number(await end.inputValue()), 3.8);
  await trim.getByRole('button',{name:'应用'}).click();
  const clipResponse = page.waitForResponse(r=>new URL(r.url()).pathname==='/api/media-tools/element-video-source');
  await field('run').click();
  const clipped = await (await clipResponse).json();
  assert.ok(clipped.url?.startsWith('/media/') && clipped.url !== clip);
  assert.ok(Math.abs(clipped.duration-3.6)<.05, 'FFmpeg should prepare only the selected interval');
  await waitFor(()=>requests.length===2);
  assert.equal(requests[1].generationSettings.modelId,'motion');
  assert.equal(requests[1].generationSettings.elementEditMode,'motion');
  assert.equal(requests[1].generationSettings.referenceMode,'mixed2video');
  assert.deepEqual(requests[1].referenceImages,[secondImage]);
  assert.deepEqual(requests[1].sourceVideos,[clipped.url]);
  assert.match(requests[1].prompt,/动作迁移|动作迁移到/);
  await waitFor(async () => {
    const saved = (await call('GET','/api/projects/'+project.id)).project;
    return saved.edges.some(e=>e.source==='clip' && e.target===id)
      && requests.every((body,i) => saved.edges.some(e=>e.source===id && e.target===body.outputId)
        && saved.nodes.some(n=>n.id===body.outputId && n.generationJobId==='offline-job-'+(i+1)));
  });
  await page.reload();
  await field('prompt').waitFor();
  await cover.waitFor({state:'visible'});
  assert.match(await cover.getAttribute('src'),/^data:image\/jpeg/,'trimmed source decodes its own first frame after reopening');
  assert.equal(await editor.getByRole('tab',{name:'动作迁移'}).getAttribute('aria-selected'),'true');
  await field('settings').click();
  assert.equal(await field('model').locator('button[aria-pressed=true]').getAttribute('value'),'motion');
  await field('model').locator('button[value="custom-video"]').click();
  await field('settings').click();
  await editor.getByRole('tab',{name:'元素替换'}).click();
  await field('settings').getByText('特惠视频-TTseadanco2.5-480').waitFor();
  await field('run').click();
  await waitFor(()=>requests.length===3);
  assert.equal(requests[2].generationSettings.modelId,'custom-video');
  assert.equal(requests[2].generationSettings.elementEditMode,'replace');
  assert.deepEqual(requests[2].referenceImages,[secondImage]);
  assert.equal(requests[2].sourceVideos.length,1);
  assert.ok(requests[2].sourceVideos[0].startsWith('/media/'));
  await field('status').getByText(/已提交/).waitFor();
  await page.reload();
  await field('settings').getByText('特惠视频-TTseadanco2.5-480').waitFor();
  enabledModels = models.filter(model => model.id !== 'custom-video');
  await field('settings').click();
  await field('summary').filter({hasText:'请重新选择模型'}).waitFor();
  assert.equal(await field('model').locator('button[aria-pressed=true]').count(),0);
  assert.ok(await field('run').isDisabled());
  enabledModels = [];
  await field('settings').click();
  await field('settings').click();
  await field('summary').filter({hasText:'暂无已启用的视频模型'}).waitFor();
  enabledModels = null;
  await field('settings').click();
  await field('settings').click();
  await field('summary').filter({hasText:'模型目录读取失败'}).waitFor();
  enabledModels = models;
  await field('settings').click();
  await field('settings').click();
  await field('model').locator('button[value="custom-video"][aria-pressed=true]').waitFor();
  assert.deepEqual(errors,[]);
  assert.equal(requests.length,3);
}

async function waitFor(check) {
  const deadline = Date.now()+15000;
  while (!await check()) {
    if (Date.now()>deadline) throw Error('Expected test condition was not reached');
    await new Promise(resolve=>setTimeout(resolve,50));
  }
}

async function main() {
  const script = [
    'import json, os, sys, tempfile, threading',
    'with tempfile.TemporaryDirectory(prefix="cf-element-edit-") as data:',
    '    os.environ.update(CANVASFLOW_DATA_DIR=data, LOCALAPPDATA=data)',
    '    import server',
    '    server.Handler.log_message = lambda *args: None',
    '    with server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler) as http:',
    '        report = http.handle_error',
    '        http.handle_error = lambda req, addr: None if isinstance(sys.exc_info()[1], ConnectionError) else report(req,addr)',
    '        worker=threading.Thread(target=http.serve_forever,daemon=True); worker.start()',
    '        print(json.dumps({"origin":"http://127.0.0.1:"+str(http.server_port),"data":data}),flush=True)',
    '        sys.stdin.readline(); http.shutdown(); worker.join()',
  ].join('\n');
  const server = spawn(path.join(root,'.runtime/python/python.exe'),['-u','-c',script],{cwd:root,windowsHide:true,stdio:['pipe','pipe','inherit']});
  const closed = once(server,'exit');
  let browser;
  try {
    let fixture;
    for await (const line of createInterface({input:server.stdout})) if (line.startsWith('{"origin"')) {fixture=JSON.parse(line);break;}
    assert.ok(fixture);
    const access = browserAccess(root,fixture.data,fixture.origin);
    browser = await chromium.launch({executablePath:path.join(root,'.runtime/openfilm-browser/chromium_headless_shell-1228/chrome-headless-shell-win64/chrome-headless-shell.exe')});
    const page = await browser.newPage({viewport:{width:1850,height:1350},reducedMotion:'reduce'});
    page.setDefaultTimeout(12000);
    await exercise(page,fixture.origin,access);
    console.log('Element editor: both modes selected, two ordered media sources, mentions, exact provider ID, double-click protection and reloaded graph verified offline.');
  } finally { await browser?.close(); server.stdin.end('\n'); await closed; }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
