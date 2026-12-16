const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {execFileSync, spawn} = require('node:child_process');
const {once} = require('node:events');
const readline = require('node:readline');
const {chromium} = require('../tools/openfilm/node_modules/.pnpm/playwright-core@1.61.1/node_modules/playwright-core');
const browserAccess = require('./local-browser-access.cjs');
const root = path.resolve(__dirname, '..');

async function configureReverseDefaults(page) {
  const settings = page.locator('#settingsBackdrop');
  const tab = settings.locator('[data-settings-tab=reversePrompt]');
  const form = settings.getByRole('form', {name:'提示词反推模型配置'});
  const count = form.getByLabel('截取画面数');
  const frames = form.getByLabel('截取帧模型');
  const video = form.getByLabel('整段视频模型');
  async function open() {
    await page.locator('#inspectorToggle').click();
    await tab.click();
    await frames.locator('option[value="frames-preferred"]').waitFor({state:'attached'});
  }
  // This value was persisted with the previous 16-frame limit.
  await page.evaluate(() => localStorage.setItem('canvasflow-reverse-prompt-preferences-v1',
    JSON.stringify({frameCount:16, frameModelId:'', videoModelId:''})));
  await open();
  assert.ok(await settings.locator('[data-settings-tab=modelRegistry] + [data-settings-tab=reversePrompt] + [data-settings-tab=shotBreakdown] + [data-settings-tab=mediaKit]').isVisible());
  assert.equal(await count.inputValue(),'16');
  assert.equal(await frames.inputValue(),'');
  assert.equal(await video.inputValue(),'');
  assert.deepEqual(await count.locator('option').evaluateAll(options => options.map(option => option.value)),
    ['', ...Array.from({length:30}, (_, index) => String(index + 1))]);
  assert.deepEqual(await frames.locator('option').evaluateAll(options => options.map(option => option.value)),
    ['', 'frames','frames-preferred']);
  assert.deepEqual(await video.locator('option').evaluateAll(options => options.map(option => option.value)),
    ['', 'full','full-preferred']);
  await count.selectOption('30');
  await frames.selectOption('frames-preferred');
  await video.selectOption('full-preferred');
  await form.getByRole('button',{name:'保存配置'}).click();
  await form.getByText('配置已保存').waitFor();
  await settings.locator('#settingsClose').click();
  await page.reload();
  await open();
  assert.equal(await count.inputValue(),'30');
  assert.equal(await frames.inputValue(),'frames-preferred');
  assert.equal(await video.inputValue(),'full-preferred');
  await settings.locator('#settingsClose').click();
}

async function configureDepthProviders(form, api) {
  const select = form.getByLabel('默认提取方式');
  const save = form.getByRole('button', {name:'保存配置'});
  const read = () => api('GET', '/api/media-tools/depth/settings');
  await form.getByLabel('MediaKit API Key').waitFor();
  assert.deepEqual(await select.locator('option').evaluateAll(items => items.map(item => item.value)),
    ['volcengine', 'wavespeed', 'fal', 'video-depth-anything', 'depth-anything-v2', 'depthcrafter']);
  for (const provider of ['video-depth-anything', 'depth-anything-v2', 'depthcrafter']) {
    await select.selectOption(provider);
    assert.equal(await form.locator('input[type=password]').count(), 0);
    await form.getByLabel('推理设置').selectOption('low');
    await form.getByRole('button', {name:'重新检测'}).click();
    await form.getByText('检测已完成').waitFor();
    assert.equal(await form.getByLabel('推理设置').inputValue(), 'low');
    await save.click();
    await form.getByRole('status').filter({hasText:'配置已保存'}).waitFor();
    const state = await read();
    assert.equal(state.provider, provider);
    assert.equal(state.providers[provider].preset, 'low');
  }
  for (const [provider, label] of [['fal','fal API Key'], ['wavespeed','WaveSpeedAI API Key'], ['volcengine','MediaKit API Key']]) {
    const key = form.getByLabel(label, {exact:true});
    await select.selectOption(provider);
    if (provider === 'fal') await form.getByLabel('模型规格').selectOption('VDA-Base');
    await key.fill('offline-depth-test-' + provider);
    await key.press('Enter');
    await form.getByText('配置已保存', {exact:true}).waitFor();
    assert.equal(await key.inputValue(), '');
    const state = await read();
    assert.equal(state.provider, provider);
    assert.ok(state.providers[provider].configured);
    assert.ok(!JSON.stringify(state).includes('offline-depth-test-'));
    if (provider === 'fal') assert.equal(state.providers.fal.model, 'VDA-Base');
  }
  const state = await read();
  assert.ok(state.providers.fal.configured && state.providers.wavespeed.configured);
}

async function exerciseImage(page, origin, api, models, calls) {
  const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jEOcAAAAASUVORK5CYII=', 'base64');
  const uploaded = await api('POST', '/api/media', {data:png, headers:{
    'Content-Type':'image/png','X-Media-Name':'photo.png','X-Media-Type':'image/png'
  }});
  const source = uploaded.media.url;
  const project = (await api('POST', '/api/projects', {data:{
    projectName:'图片反推测试',
    nodes:[{id:'photo',type:'image',left:330,top:170,title:'图片素材',previewMedia:source}],edges:[]
  }})).project;
  const start = calls.length;
  models.text = [{id:'plain',name:'纯文本模型'}];
  models.i2t = [];
  await page.goto(origin + '/?project=' + project.id);
  const photo = page.locator('[data-node-id=photo]');
  async function openImageTool() {
    await photo.locator('.media-preview').click();
    await page.locator('#nodeQuickToolbar [data-quick-tool=image-to-prompt]').click();
    const dialog = page.getByRole('dialog',{name:'提示词反推'});
    await dialog.waitFor();
    return dialog;
  }

  let dialog = await openImageTool();
  await dialog.getByText(/启用.*图片理解|支持图片理解的模型/).waitFor();
  assert.ok(await dialog.getByRole('button',{name:'确认反推'}).isDisabled());
  assert.equal(await dialog.locator('option[value="plain"]').count(),0);
  await dialog.getByRole('button',{name:'取消'}).click();
  models.i2t = [{id:'vision-a',name:'图像理解一'}, {id:'vision-b',name:'图像理解二'},
    {id:'frames-preferred',name:'视频截帧模型'}];
  dialog = await openImageTool();
  const model = dialog.getByRole('combobox');
  await model.locator('option[value="frames-preferred"]').waitFor({state:'attached'});
  assert.equal(await model.inputValue(),'vision-a','the video frame default must not change the single-image tool');
  await model.selectOption('vision-b');
  assert.equal(await dialog.getByRole('radio').count(),0);
  assert.equal(calls.length, start, 'selecting a model and opening the dialog must not call it');
  await dialog.getByRole('button',{name:'确认反推'}).click();
  await dialog.waitFor({state:'hidden'});
  assert.equal(calls.length,start + 1);
  const {path:route,body} = calls[start];
  assert.equal(route,'/api/ai/text-generate');
  assert.equal(body.modelId,'vision-b');
  assert.ok(!Object.hasOwn(body,'purpose'));
  assert.equal(body.projectId,project.id);
  assert.deepEqual(body.referenceImages,[source]);
  assert.ok(body.prompt.trim());
  const resultText = '测试镜头 ' + calls.length;
  await page.reload();
  await page.locator('.prompt-node .node-copy').filter({hasText:resultText}).waitFor();
  const saved = (await api('GET','/api/projects/'+project.id)).project;
  const result = saved.nodes.find(node=>node.type === 'prompt' && node.copy === resultText);
  assert.ok(result);
  assert.ok(saved.edges.some(edge=>edge.source === 'photo' && edge.target === result.id));
  assert.equal(calls.length,start + 1);

  let deliver;
  const received = new Promise(resolve => {
    page.route('**/api/ai/text-generate', async route => {
      await new Promise(release => { deliver = release; resolve(); });
      await route.fulfill({json:{text:'后台反推结果'}});
    });
  });
  dialog = await openImageTool();
  await dialog.getByRole('button',{name:'确认反推'}).click();
  await received;
  await dialog.getByRole('button',{name:'后台继续'}).click();
  await dialog.waitFor({state:'hidden'});
  const otherId = await page.evaluate(() => window.CanvasFlow.newProject({silent:true}));
  assert.ok(otherId && otherId !== project.id);
  const endpoint = '/api/projects/'+project.id;
  let legacyRead = true, failOnce = true;
  const revisions = [];
  await page.route('**'+endpoint, async route => {
    if (route.request().method() === 'GET' && legacyRead) {
      legacyRead = false;
      const {project:before} = await api('GET', endpoint);
      await api('PUT', endpoint, {data:{revision:before.revision,projectName:'后台保留改名',
        nodes:[...before.nodes,{id:'other-window',type:'prompt',copy:'并发编辑'}]}});
      delete before.revision;
      return route.fulfill({json:{project:before}});
    }
    if (route.request().method() === 'PUT') {
      revisions.push(route.request().postDataJSON().revision);
      if (revisions.length === 2 && failOnce) {
        failOnce = false;
        return route.fulfill({status:503,json:{message:'来源项目暂不可写'}});
      }
    }
    return route.continue();
  });
  deliver();
  await dialog.getByLabel('已生成的提示词').waitFor();
  assert.equal(await dialog.getByLabel('已生成的提示词').inputValue(),'后台反推结果');
  assert.equal(revisions[0],0,'legacy snapshots must still check the revision');
  await dialog.getByRole('button',{name:'重试保存结果'}).click();
  await dialog.waitFor({state:'hidden'});
  await page.waitForFunction(async id => {
    const {project} = await (await fetch('/api/projects/'+id)).json();
    const match = project.nodes.filter(n=>n.copy==='后台反推结果');
    return match.length===1 && project.projectName==='后台保留改名' && project.nodes.some(n=>n.id==='other-window') &&
      project.edges.some(e=>e.source==='photo' && e.target===match[0].id);
  }, project.id);
  assert.equal(await page.locator('.prompt-node .node-copy').filter({hasText:'后台反推结果'}).count(),0);
}

async function exercise(page, origin, access) {
  async function api(method, endpoint, options={}) {
    const response = await page.request.fetch(origin + endpoint, {method, ...options, headers:{...access.headers,...options.headers}});
    assert.ok(response.ok(), endpoint + ' ' + response.status());
    return response.json();
  }
  // High-detail source: full-resolution JPEGs exceed the frame request's 6 MB budget.
  const ffmpegRoot = path.join(root, '.runtime/openfilm-ffmpeg');
  const ffmpegBuild = fs.readdirSync(ffmpegRoot).find(name => name.startsWith('ffmpeg-'));
  const clip = execFileSync(path.join(ffmpegRoot, ffmpegBuild, 'bin/ffmpeg.exe'), [
    '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=768x768:rate=20,noise=alls=100:all_seed=42', '-t', '2',
    '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '12', '-threads', '2',
    '-movflags', 'frag_keyframe+empty_moov', '-f', 'mp4', 'pipe:1'
  ], {windowsHide:true, maxBuffer:12_000_000});
  const media = (await api('POST', '/api/media', {data:clip, headers:{...access.headers, 'Content-Type':'video/mp4',
    'X-Media-Name':'fixture.mp4','X-Media-Type':'video/mp4'}})).media.url;
  const project = (await api('POST','/api/projects',{data:{projectName:'视频工具测试',nodes:[
    {id:'clip',type:'model',left:330,top:150,title:'拍摄参考',videoUrl:media,jobStatus:'completed'}
  ],edges:[]}})).project;
  const models = {
    i2t:[{id:'frames',name:'图像理解'}, {id:'frames-preferred',name:'默认读图模型'}],
    videoUnderstanding:[{id:'full',name:'视频理解'}, {id:'full-preferred',name:'默认视频模型'}]
  };
  const calls = [], errors = [];
  page.on('pageerror', err => errors.push(err.message));
  await page.route('**/*', async route => {
    const req = route.request(), url = new URL(req.url());
    if (url.origin !== origin) return route.abort();
    switch (url.pathname) {
      case '/api/ai/models': return route.fulfill({json:{models:{text:[],video:[],audio:[],t2i:[],...models}}});
      case '/api/agent/community-skills': return route.fulfill({json:{skills:[],count:0}});
      case '/api/ai/text-generate':
      case '/api/ai/video-to-prompt':
        calls.push({path:url.pathname,body:req.postDataJSON()});
        return route.fulfill({json:{text:'测试镜头 ' + calls.length}});
      case '/api/media-tools/depth': {
        const data = req.postDataJSON();
        calls.push({path:url.pathname,body:data});
        return route.fulfill({json:{job:{id:'depth-fixture',owner:'local',projectId:project.id,kind:'video',
          status:'completed',progress:100,providerProtocol:'mediakit-depth',videoUrl:media,outputId:data.nodeId}}});
      }
      case '/api/jobs/depth-fixture': return route.fulfill({json:{job:{id:'depth-fixture',status:'completed',
        kind:'video',providerProtocol:'mediakit-depth',videoUrl:media,progress:100}}});
      default: return route.continue();
    }
  });
  await page.addInitScript(() => localStorage.setItem('canvasflow-startup-animation', JSON.stringify({enabled:false})));
  await page.goto(access.link);
  await page.waitForURL(origin + '/');
  await page.goto(origin + '/?project=' + project.id);
  await configureReverseDefaults(page);
  async function open(tool) {
    const button = page.locator('#nodeQuickToolbar [data-quick-tool=' + tool + ']');
    if (!await button.isVisible()) await page.locator('[data-node-id=clip] .node-title').click();
    await button.click();
    const dialog = page.getByRole('dialog', {name:tool === 'video-depth' ? '深度动作捕捉' : '提示词反推'});
    await dialog.waitFor();
    return dialog;
  }
  let dialog = await open('video-to-prompt');
  assert.equal(calls.length,0);
  assert.equal(await dialog.locator('input:checked').count(), 0);
  assert.ok(await dialog.getByRole('button',{name:'确认反推'}).isDisabled());
  await dialog.getByLabel('截取帧',{exact:true}).check();
  await dialog.getByText(/30 帧.*不含音轨/).waitFor();
  await page.evaluate(() => {
    window.frameSizes = [];
    const encode = HTMLCanvasElement.prototype.toDataURL;
    HTMLCanvasElement.prototype.toDataURL = function(...args) {
      const image = encode.apply(this, args);
      if (args[0] === 'image/jpeg') window.frameSizes.push({width:this.width, size:image.length});
      return image;
    };
  });
  await dialog.getByRole('button',{name:'确认反推'}).click();
  await dialog.waitFor({state:'hidden'});
  assert.equal(calls[0].path, '/api/ai/text-generate');
  assert.equal(calls[0].body.modelId,'frames-preferred');
  assert.equal(calls[0].body.purpose,'video_prompt_frames');
  assert.ok(calls[0].body.referenceImages.every(url => url.startsWith('data:image/jpeg;base64,')));
  assert.equal(calls[0].body.referenceImages.length,30);
  assert.equal([...calls[0].body.prompt.matchAll(/([\d.]+) 秒/g)].length,30);
  const fullSizeBytes = await page.evaluate(() =>
    window.frameSizes.filter(frame => frame.width === 768).reduce((sum, frame) => sum + frame.size, 0));
  assert.ok(fullSizeBytes > 6_000_000, 'original frames should exercise the oversized-clip path');
  const sentBytes = calls[0].body.referenceImages.reduce((sum, frame) => sum + frame.length, 0);
  assert.ok(sentBytes <= 6_000_000);
  console.log('30 JPEG frames: ' + fullSizeBytes + ' encoded bytes at full size, ' + sentBytes + ' bytes submitted.');
  assert.ok(new Set(calls[0].body.referenceImages).size > 1);
  assert.ok(!Object.hasOwn(calls[0].body,'videoUrl'));
  dialog = await open('video-to-prompt');
  assert.ok(await dialog.getByLabel('截取帧',{exact:true}).isChecked());
  await dialog.getByLabel('整段视频',{exact:true}).check();
  await dialog.getByText(/含原有音轨/).waitFor();
  await dialog.getByRole('button',{name:'确认反推'}).click();
  await dialog.waitFor({state:'hidden'});
  assert.deepEqual(calls[1],{path:'/api/ai/video-to-prompt',body:{mode:'video',modelId:'full-preferred',videoUrl:media,projectId:project.id}});
  models.videoUnderstanding = [{id:'full',name:'视频理解'}];
  dialog = await open('video-to-prompt');
  await dialog.getByText(/默认.*不可用/).waitFor();
  assert.ok(await dialog.getByLabel('整段视频',{exact:true}).isChecked());
  assert.ok(await dialog.getByRole('button',{name:'确认反推'}).isDisabled());
  assert.equal(await dialog.getByRole('combobox').inputValue(),'');
  await dialog.getByRole('combobox').selectOption('full');
  assert.ok(await dialog.getByRole('button',{name:'确认反推'}).isEnabled());
  assert.equal(calls.length,2);
  await dialog.getByRole('button',{name:'取消'}).click();
  dialog = await open('video-depth');
  const configure = dialog.getByRole('button',{name:'前往偏好设置'});
  await configure.waitFor();
  assert.ok(await dialog.getByRole('button',{name:'确认提取'}).isDisabled());
  assert.equal(await dialog.locator('input[type=password]').count(),0);
  await configure.click();
  const settings = page.locator('#settingsBackdrop');
  assert.ok(await settings.locator('[data-settings-tab=reversePrompt] + [data-settings-tab=shotBreakdown] + [data-settings-tab=mediaKit].is-active').isVisible());
  await configureDepthProviders(settings.getByRole('form',{name:'深度动作捕捉配置'}), api);
  assert.equal(await page.evaluate(()=>JSON.stringify(localStorage).includes('offline-depth-test-')),false);
  await settings.locator('#settingsClose').click();
  await dialog.waitFor();
  assert.equal(calls.length,2,'saving credentials does not submit a task');
  await dialog.getByRole('button',{name:'确认提取'}).click();
  await dialog.waitFor({state:'hidden'});
  assert.equal(calls[2].body.sourceUrl,media);
  await page.waitForFunction(() => document.querySelector('[data-video-tool=depth]')?.dataset.videoUrl);
  await page.waitForFunction(async id => {
    const data = await (await fetch('/api/projects/' + id)).json();
    return data.project?.nodes.some(n=>n.videoTool === 'depth' && n.videoUrl)
      && data.project.edges.filter(e=>e.source === 'clip').length === 3;
  },project.id);
  await page.reload();
  await page.locator('[data-video-tool=depth]').waitFor();
  const saved = (await api('GET','/api/projects/'+project.id)).project;
  assert.deepEqual(saved.nodes.filter(n=>n.type==='prompt').map(n=>n.copy).sort(),['测试镜头 1','测试镜头 2']);
  assert.equal(calls.length,3);
  await exerciseImage(page,origin,api,models,calls);
  await exerciseDubbing(page, origin, api, media);
  assert.deepEqual(errors,[]);
}

async function checkDubbingList(page, modal, carousel, list) {
  const search = modal.getByRole('searchbox');
  const choices = modal.getByRole('checkbox');
  const chinese = modal.getByRole('checkbox',{name:'中文',exact:true});
  const english = modal.getByRole('checkbox',{name:'英语',exact:true});
  const englishRow = modal.locator('.vd-list-row[data-code="en"]');
  const chineseRow = modal.locator('.vd-list-row[data-code="zh"]');
  const paths = await Promise.all([englishRow,chineseRow].map(row=>row.locator('.vd-wave-base').getAttribute('d')));
  assert.notEqual(paths[0],paths[1],'Different audition tracks must display their own waveform');
  async function clickPart(row, part) {
    const rect = await row.locator(part).boundingBox();
    assert.ok(rect, part+' must be visible');
    await page.mouse.click(rect.x+rect.width/2,rect.y+rect.height/2);
  }
  await chinese.check();
  await search.fill('西班牙语');
  assert.deepEqual(await choices.evaluateAll(inputs=>inputs.map(input=>input.getAttribute('aria-label'))),
    ['墨西哥西班牙语','西班牙西班牙语']);
  await search.fill('es-MX');
  assert.equal(await choices.count(),1);
  assert.equal(await choices.first().getAttribute('aria-label'),'墨西哥西班牙语');
  await search.fill('不存在的语言');
  assert.equal(await choices.count(),0);
  await modal.getByText('未找到匹配的语言',{exact:true}).waitFor();
  await modal.getByText('已选 1 个',{exact:true}).waitFor();
  await search.fill('');
  assert.equal(await choices.count(),30);
  assert.ok(await chinese.isChecked(),'Filtering preserves hidden selections');

  await englishRow.hover();
  const audio = modal.locator('.vd-list-audio');
  const preview = await audio.elementHandle();
  await page.waitForFunction(el=>!el.paused && el.currentTime>.5,preview);
  assert.match(await preview.evaluate(el=>el.currentSrc),/\/en\.mp3(?:\?|$)/);
  assert.ok(await englishRow.evaluate(row=>parseFloat(getComputedStyle(row).getPropertyValue('--vd-progress'))>0));
  assert.ok(!(await english.isChecked()),'Auditioning does not select the language');
  await search.hover();
  await page.waitForFunction(el=>el.paused,preview);
  const pausedAt = await preview.evaluate(el=>el.currentTime);
  await englishRow.hover();
  assert.ok(await preview.evaluate((el,t)=>el.currentTime>=t-.08,pausedAt),'Re-entering the same row resumes from its paused position');
  await page.waitForFunction(({el,t})=>!el.paused && el.currentTime>=t,{el:preview,t:pausedAt});
  await clickPart(englishRow,'.vd-list-play');
  assert.ok(await english.isChecked(),'Clicking the flag selects the language');
  await englishRow.locator('.vd-list-check').waitFor();
  await clickPart(englishRow,'.vd-wave');
  assert.ok(!(await english.isChecked()),'Clicking its waveform toggles the same selection');
  await clickPart(englishRow,'.vd-language-name');
  assert.ok(await english.isChecked());
  await chineseRow.hover();
  const chinesePreview = await audio.elementHandle();
  await page.waitForFunction(el=>!el.paused && el.currentTime>0,chinesePreview);
  assert.match(await chinesePreview.evaluate(el=>el.currentSrc),/\/zh\.mp3(?:\?|$)/);
  assert.ok(await preview.evaluate(el=>el.paused && !el.isConnected),'Changing languages stops the previous sample');
  await carousel.click();
  assert.ok(await chinesePreview.evaluate(el=>el.paused),'Switching views stops the list audio');
  assert.equal(await modal.locator('.vd-strip [data-active="true"] input').inputValue(),'en',
    'Carousel centers the last language chosen in the list');
  const strip = modal.locator('.vd-strip');
  assert.equal(await strip.getByRole('checkbox').count(),30,'All carousel languages are browsable');
  await strip.getByRole('button',{name:'预览日语',exact:true}).click();
  assert.equal(await strip.locator('[data-active=true] input').inputValue(),'ja');
  assert.ok(!await strip.getByRole('checkbox',{name:'日语',exact:true}).isChecked(),
    'Previewing a language leaves its checkbox untouched');
  const german = strip.getByRole('checkbox',{name:'德语',exact:true});
  await german.check();
  assert.equal(await strip.locator('[data-active=true] input').inputValue(),'ja','Checking does not change the preview');
  await german.uncheck();
  await list.click();
  assert.ok(await chinese.isChecked());
  await english.uncheck();

  const viewport = page.viewportSize();
  try {
    await page.setViewportSize({width:390,height:690});
    await search.fill('西班牙语');
    const spanish = modal.getByRole('checkbox',{name:'西班牙西班牙语',exact:true});
    await spanish.check();
    await modal.getByText('已选 2 个',{exact:true}).waitFor();
    await spanish.uncheck();
    assert.ok(await modal.evaluate(el=>el.scrollWidth<=el.clientWidth+1),'Narrow lists must fit horizontally');
  } finally {
    await page.setViewportSize(viewport);
  }
  await search.fill('');
  await chinese.uncheck();
}

async function checkDubbingPreferences(page, tool, modal) {
  const settings = page.locator('#settingsBackdrop');
  const tab = settings.getByRole('button', {name:'多语种翻配', exact:true});
  const form = settings.getByRole('form', {name:'多语种翻配配置'});
  const provider = form.getByLabel('默认翻配服务');
  const save = form.getByRole('button', {name:'保存配置'});
  const seed = form.getByLabel('火山方舟 API Key', {exact:true});
  const eleven = form.getByLabel('ElevenLabs API Key', {exact:true});
  const goToSettings = modal.getByRole('button', {name:'前往设置'});
  async function saveChanges() {
    const response = page.waitForResponse(r=>r.request().method()==='POST' &&
      new URL(r.url()).pathname==='/api/media-tools/dubbing/settings');
    await save.click();
    const saved = await response;
    assert.ok(saved.ok());
    const state = await saved.json();
    assert.ok(!JSON.stringify(state).includes('offline-dubbing-key'));
    await form.getByRole('status').filter({hasText:'配置已保存'}).waitFor();
    return state;
  }
  async function openTool() {
    const response = page.waitForResponse(r=>new URL(r.url()).pathname==='/api/ai/video-dubbing/capabilities');
    await tool.click();
    await modal.waitFor();
    return (await response).json();
  }
  await openTool();
  await goToSettings.click();
  await modal.waitFor({state:'hidden'});
  assert.ok(await settings.locator('[data-settings-tab=mediaKit] + [data-settings-tab=videoDubbing].is-active').isVisible());
  await form.locator('fieldset:enabled').waitFor();
  assert.equal(await provider.inputValue(),'auto');
  assert.deepEqual(await provider.locator('option').evaluateAll(items=>items.map(item=>item.value)),
    ['auto','seed-audio','elevenlabs']);
  for (const [id,key] of [['seed-audio',seed],['elevenlabs',eleven]]) {
    await provider.selectOption(id);
    assert.equal(await key.getAttribute('type'),'password');
    await key.fill('offline-dubbing-key-' + id);
    const state = await saveChanges();
    assert.equal(state.provider,id);
    assert.equal(state.activeProvider,id);
    assert.ok(state.providers[id].hasKey);
    assert.equal(await key.inputValue(),'');
    await settings.locator('#settingsClose').click();
    const capability = await openTool();
    assert.equal(capability.provider,id);
    assert.ok(capability.available);
    assert.ok(await goToSettings.isHidden());
    await modal.getByRole('button',{name:'列表视图'}).click();
    const chinese = modal.getByRole('checkbox',{name:'中文',exact:true});
    await chinese.check();
    assert.ok(await modal.getByRole('button',{name:'生成',exact:true}).isEnabled());
    assert.equal(await modal.getByRole('button',{name:'术语表',exact:true}).isVisible(),id === 'seed-audio');
    await chinese.uncheck();
    await page.keyboard.press('Escape');
    await page.locator('#inspectorToggle').click();
    await tab.click();
    await form.locator('fieldset:enabled').waitFor();
    assert.equal(await provider.inputValue(),id);
    assert.equal(await key.inputValue(),'');
  }
  await provider.selectOption('seed-audio');
  await form.locator('[data-dubbing-clear="seed-audio"]').click();
  const cleared = await saveChanges();
  assert.ok(!cleared.providers['seed-audio'].hasKey && cleared.providers.elevenlabs.hasKey);
  await settings.locator('#settingsClose').click();
  assert.equal((await openTool()).available,false,'A manually selected service must not use the other service’s key');
  await goToSettings.click();
  await provider.selectOption('auto');
  assert.equal((await saveChanges()).activeProvider,'elevenlabs');
  await settings.locator('#settingsClose').click();
}

async function exerciseDubbing(page, origin, api, media) {
  const project = (await api('POST','/api/projects',{data:{
    projectName:'多语种翻配测试', zoom:0.55, nodes:[
      {id:'empty',type:'model',left:160,top:160,title:'空视频'},
      {id:'rendered',type:'model',left:780,top:160,title:'生成的视频',videoUrl:media,jobStatus:'completed'},
      {id:'finished',type:'output',left:1400,top:160,title:'视频成片',videoUrl:media,jobStatus:'completed'},
    ], edges:[],
  }})).project;
  const unconfigured = await api('POST','/api/ai/video-dubbing/capabilities',{data:{}});
  assert.equal(unconfigured.available,false);
  assert.ok(unconfigured.message);
  const persisted = [];
  page.on('response',response=>{
    const request = response.request();
    if (!response.url().endsWith('/api/projects/'+project.id) || request.method()!=='PUT') return;
    const body = request.postDataJSON();
    persisted.push({revision:body.revision, status:response.status(), states:body.nodes?.filter(node=>node.dubbingJobId).map(node=>node.jobStatus)});
  });
  async function waitForSavedOutputs(sourceId, predicate, expectedCount = 2) {
    const deadline = Date.now()+10000;
    let outputs;
    do {
      const {project:saved} = await api('GET','/api/projects/'+project.id);
      outputs = saved.edges.filter(edge=>edge.source===sourceId)
        .map(edge=>saved.nodes.find(node=>node.id===edge.target));
      if (outputs.length===expectedCount && predicate(outputs)) return;
      await new Promise(resolve => setTimeout(resolve,100));
    } while (Date.now()<deadline);
    throw new Error('Unexpected saved output states for '+sourceId+': '+JSON.stringify(outputs)+', saves: '+JSON.stringify(persisted));
  }
  let available = false, reject = false, partial = false, holdStatus = false, polls = 0;
  const submissions = [];
  const samples = [];
  for (const name of ['rhythm-01.webm','rhythm-02.webm']) {
    const upload = await api('POST','/api/media',{data:fs.readFileSync(path.join(root,'assets/film-guidance',name)),
      headers:{'Content-Type':'video/webm','X-Media-Type':'video/webm','X-Media-Name':name}});
    samples.push(upload.media.url);
  }
  const result = {status:'succeeded',results:[],errors:[]};
  const dubbedAudio = (await api('POST','/api/media',{
    data:fs.readFileSync(path.join(root,'assets/video-dubbing/zh.mp3')),
    headers:{'Content-Type':'audio/mpeg','X-Media-Type':'audio/mpeg','X-Media-Name':'dubbed.mp3'},
  })).media.url;
  // Intercept only dubbing endpoints. The project, canvas graph and local media service are real.
  await page.route('**/api/ai/video-dubbing/capabilities', route => available
    ? route.fulfill({json:{available:true,message:'',provider:'seed-audio',supportsGlossaries:true}}) : route.continue());
  await page.route('**/api/ai/video-dubbing', async route => {
    const payload = route.request().postDataJSON();
    submissions.push(payload);
    if (reject) return route.fulfill({status:400,json:{message:'测试服务拒绝此视频'}});
    result.jobId = payload.requestId;
    result.status = partial ? 'partial' : 'succeeded';
    const completed = partial ? payload.languages.slice(0,1) : payload.languages;
    result.results = completed.map((language,index) => ({
      language, ...(!partial ? {url:samples[index]} : {}), ...(index===0 ? {audioUrl:dubbedAudio} : {}),
    }));
    result.errors = partial ? [{language:payload.languages[1],message:'测试音轨不可用'}] : [];
    return route.fulfill({json:{jobId:result.jobId,status:'running',results:[],errors:[]}});
  });
  await page.route('**/api/ai/video-dubbing/status', route => {
    polls++;
    return route.fulfill({json:holdStatus ? {jobId:result.jobId,status:'running',results:[],errors:[]} : result});
  });
  await page.goto(origin + '/?project=' + project.id, {waitUntil:'domcontentloaded'});
  const toolbar = page.locator('#nodeQuickToolbar');
  const tool = toolbar.getByRole('button',{name:'多语种翻配',exact:true});
  const modal = page.getByRole('dialog',{name:'多语种翻配'});
  const list = modal.getByRole('button',{name:'列表视图'});
  const carousel = modal.getByRole('button',{name:'轮播视图'});
  const submit = modal.getByRole('button',{name:'生成',exact:true});
  const selectNode = id => page.locator('[data-node-id="'+id+'"] .node-title').click();
  await selectNode('empty');
  assert.ok(await tool.isDisabled(),'An empty video has no source to dub');
  await selectNode('finished');
  await tool.click();
  await modal.waitFor();
  await modal.getByText(unconfigured.message,{exact:false}).waitFor();
  assert.ok(await submit.isDisabled());
  assert.equal(submissions.length,0,'Opening the dialog must not submit a job');
  const initialBackground = await modal.evaluate(el => getComputedStyle(el).backgroundColor);
  await list.click();
  await modal.locator('.vd-list-row[data-code="zh"]').hover();
  const previewOnClose = await modal.locator('.vd-list-audio').elementHandle();
  await page.waitForFunction(el=>!el.paused && el.currentTime>0,previewOnClose);
  await page.keyboard.press('Escape');
  await modal.waitFor({state:'hidden'});
  await page.waitForFunction(el=>el.paused && !el.getAttribute('src'),previewOnClose);
  await checkDubbingPreferences(page, tool, modal);
  assert.equal(submissions.length,0,'Changing preferences must not generate a dubbing job');
  available = true;
  await page.locator('#themeToggleBtn').click();
  await selectNode('rendered');
  await tool.click();
  assert.notEqual(await modal.evaluate(el => getComputedStyle(el).backgroundColor),initialBackground);
  const sound = modal.getByRole('button',{name:'开启试听'});
  await sound.click();
  await modal.getByRole('button',{name:'静音'}).click();
  await list.click();
  await checkDubbingList(page, modal, carousel, list);
  const choices = modal.getByRole('checkbox');
  const count = await choices.count();
  assert.equal(count,30,'All target languages and regional variants must be selectable');
  for (let i=0;i<8;i++) await choices.nth(i).check();
  assert.equal(await modal.getByRole('checkbox',{checked:true}).count(),8);
  if (count>8) {
    const extra = choices.nth(8);
    if (await extra.isEnabled()) await extra.click();
    assert.equal(await modal.getByRole('checkbox',{checked:true}).count(),8);
  }
  await carousel.click();
  await modal.getByRole('button',{name:'下一种语言'}).click();
  await list.click();
  assert.equal(await modal.getByRole('checkbox',{checked:true}).count(),8,'View changes preserve target languages');
  await page.keyboard.press('Escape');
  await modal.waitFor({state:'hidden'});
  await tool.click();
  assert.equal(await list.getAttribute('aria-pressed'),'true','Reopening the same node keeps its view');
  assert.equal(await modal.getByRole('checkbox',{checked:true}).count(),8,'Reopening keeps its selected languages');
  const restored = modal.getByRole('checkbox',{checked:true});
  while (await restored.count()) await restored.first().uncheck();
  const chinese = modal.getByRole('checkbox',{name:'中文',exact:true});
  const english = modal.getByRole('checkbox',{name:'英语',exact:true});
  await chinese.check();
  await english.check();
  const glossary = modal.getByRole('button',{name:'术语表',exact:true});
  await glossary.click();
  const englishTerms = modal.getByRole('group',{name:'英语',exact:true});
  await englishTerms.getByRole('button',{name:'添加术语',exact:false}).click();
  await englishTerms.getByRole('textbox',{name:'英语 原文 1'}).fill('方舟');
  assert.ok(await submit.isDisabled(),'Half of a term pair cannot be submitted');
  await englishTerms.getByRole('textbox',{name:'英语 译文 1'}).fill('Ark');
  assert.ok(await submit.isEnabled());
  await modal.getByRole('button',{name:'返回语言选择',exact:false}).click();
  await english.uncheck();
  await glossary.click();
  assert.equal(await englishTerms.count(),0,'Only selected languages have an active glossary');
  await modal.getByRole('button',{name:'返回语言选择',exact:false}).click();
  await english.check();
  await glossary.click();
  assert.equal(await englishTerms.getByRole('textbox',{name:'英语 译文 1'}).inputValue(),'Ark');
  await modal.getByRole('button',{name:'返回语言选择',exact:false}).click();
  reject = true;
  await submit.click();
  await modal.getByText('测试服务拒绝此视频',{exact:false}).waitFor();
  assert.equal(await modal.getByRole('checkbox',{checked:true}).count(),2,'A failed request preserves the targets for retry');
  reject = false;
  holdStatus = true;
  await submit.click();
  try { await modal.waitFor({state:'hidden'}); } catch (error) {
    throw new Error('Retry did not close the dialog: ' + await modal.getByRole('status').innerText() +
      ' (submission requests: '+submissions.length+')', {cause:error});
  }
  assert.equal(submissions.length,2);
  const payload = submissions.at(-1);
  assert.equal(payload.sourceId,'rendered');
  assert.equal(payload.projectId,project.id);
  assert.equal(payload.videoUrl,media);
  assert.deepEqual([...payload.languages].sort(),['en','zh']);
  assert.deepEqual(payload.glossaries,{en:[{source:'方舟',target:'Ark'}]});
  await page.evaluate(language => {
    const placeholder = document.querySelector('[data-dubbing-language="' + CSS.escape(language) + '"]');
    const graph = window.CanvasFlowConnections;
    graph.setEdges([...graph.getEdges(), {source:placeholder.dataset.nodeId, target:'empty'}]);
  },result.results[0].language);
  holdStatus = false;
  await waitForSavedOutputs('rendered',outputs=>outputs.filter(node=>node?.jobStatus==='completed' && node.videoUrl).length===2
    && outputs.some(node=>node.type==='audio' && node.audioUrl===dubbedAudio),3);
  await page.reload();
  const saved = (await api('GET','/api/projects/'+project.id)).project;
  for (const edge of saved.edges.filter(edge=>edge.source==='rendered')) {
    const node = saved.nodes.find(item=>item.id===edge.target);
    if (node.type === 'audio') {
      assert.equal(node.audioUrl,dubbedAudio);
      assert.ok(node.trackId,'The isolated output track must be playable after loading');
    } else {
      const expected = result.results.find(item=>item.language===node.dubbingLanguage);
      assert.equal(node.videoUrl,expected?.url,'Each target language retains its own rendered file');
    }
    await page.locator('[data-node-id="'+node.id+'"]').waitFor();
  }
  assert.equal(saved.nodes.find(node => node.id === 'rendered').videoUrl,media);
  const downstreamTypes = saved.edges.filter(edge=>edge.target==='empty')
    .map(edge=>saved.nodes.find(node=>node.id===edge.source)?.type).sort();
  assert.deepEqual(downstreamTypes,['audio','output'],'Both results inherit connections added while pending');
  assert.equal(submissions.length,2,'Reloading a completed job must not generate again');

  partial = true;
  holdStatus = true;
  await selectNode('finished');
  await tool.click();
  await list.click();
  await chinese.check();
  await english.check();
  await modal.getByRole('checkbox',{name:'日语',exact:true}).check();
  await submit.click();
  await modal.waitFor({state:'hidden'});
  await waitForSavedOutputs('finished',outputs=>outputs.every(node=>node?.dubbingJobId && ['queued','running'].includes(node.jobStatus)),3);
  const pollsBeforeReload = polls;
  await page.reload();
  holdStatus = false;
  await page.getByText(/测试音轨不可用/).first().waitFor();
  assert.ok(polls>pollsBeforeReload,'Reload resumes status polling');
  assert.equal(submissions.length,3,'Reload must not re-submit the pending job');
  await waitForSavedOutputs('finished',outputs=>outputs.some(node=>node?.type==='audio' && node.audioUrl===dubbedAudio)
    && outputs.some(node=>node?.jobStatus==='failed' && node.jobError==='测试音轨不可用')
    && outputs.some(node=>node?.jobStatus==='failed' && node.jobError==='未收到此语言的视频或音轨。'),3);
}

async function main() {
  const script = [
    'import os, tempfile, json, threading, sys',
    'with tempfile.TemporaryDirectory(prefix="canvasflow-video-tools-") as data:',
    '    os.environ.update(CANVASFLOW_DATA_DIR=data, LOCALAPPDATA=data)',
    '    import server',
    '    server.Handler.log_message = lambda *args: None',
    '    httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)',
    '    report = httpd.handle_error',
    '    httpd.handle_error = lambda req, addr: None if isinstance(sys.exc_info()[1], ConnectionError) else report(req, addr)',
    '    thread = threading.Thread(target=httpd.serve_forever, daemon=True); thread.start()',
    '    print(json.dumps({"origin":"http://127.0.0.1:"+str(httpd.server_port),"data":data}), flush=True)',
    '    sys.stdin.readline(); httpd.shutdown(); httpd.server_close(); thread.join()'
  ].join('\n');
  const server = spawn(path.join(root,'.runtime/python/python.exe'),['-u','-c',script],{cwd:root,windowsHide:true,stdio:['pipe','pipe','inherit']});
  const closed = once(server,'exit');
  let browser;
  try {
    let fixture;
    for await (const line of readline.createInterface({input:server.stdout})) {
      if (line.startsWith('{"origin"')) { fixture = JSON.parse(line); break; }
    }
    assert.ok(fixture);
    const access = browserAccess(root,fixture.data,fixture.origin);
    browser = await chromium.launch({executablePath:path.join(root,'.runtime/openfilm-browser/chromium_headless_shell-1228/chrome-headless-shell-win64/chrome-headless-shell.exe')});
    const page = await browser.newPage({viewport:{width:1417,height:881},reducedMotion:'reduce'});
    page.setDefaultTimeout(10000);
    await exercise(page,fixture.origin,access);
    console.log('Video and image tools, multilingual dubbing, model selection and reloaded graphs passed.');
  } finally { await browser?.close(); server.stdin.end('\n'); await closed; }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
