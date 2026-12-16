// Exercise the real app navigation and adapters. Generation POSTs never reach a provider.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const readline = require('node:readline');
const { spawn } = require('node:child_process');
const { chromium } = require('../tools/openfilm/node_modules/.pnpm/playwright-core@1.61.1/node_modules/playwright-core');

const root = path.resolve(__dirname, '..');
const tempData = fs.mkdtempSync(path.join(os.tmpdir(), 'canvasflow-studio-'));
const server = spawn(path.join(root, '.runtime/python/python.exe'), ['-u', '-c', [
  'from server import Handler, ThreadingHTTPServer, ACCOUNT_STORAGE',
  "httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)",
  'ACCOUNT_STORAGE.sync(force=True)',
  "print('STUDIO_PORT', httpd.server_address[1], flush=True)",
  'httpd.serve_forever()'
].join('\n')], {cwd: root, windowsHide: true, env: {...process.env, CANVASFLOW_DATA_DIR: tempData, LOCALAPPDATA: tempData}, stdio: ['ignore','pipe','inherit']});

async function serverOrigin() {
  for await (const line of readline.createInterface({input: server.stdout})) {
    const match = line.match(/^STUDIO_PORT (\d+)$/);
    if (match) return 'http://127.0.0.1:' + match[1];
  }
  throw Error('隔离服务未启动');
}
const row = (key, label, values) => ({
  key, label, field: key, default: values[0], options: values.map(value => ({value, label: String(value)}))
});
const imageModel = {id:'img-model', model:'test-image', name:'图片测试模型', imageReferences:{min:0, max:3}};
const videoModel = {id:'vid-model', model:'test-video', name:'视频测试模型', mediaGenerate:true};
const referenceModel = {id:'vid-ref-model', model:'test-reference', name:'普通参考图测试模型', mediaGenerate:true};
const unconfiguredModel = {id:'vid-custom', model:'custom-video', name:'未配置规格的视频模型'};
const catalog = {models:{t2i:[imageModel],video:[videoModel,referenceModel,unconfiguredModel],text:[],i2t:[],audio:[]}};
const specs = {image:{'test-image':[row('aspectRatio','画面比例',['1:1','16:9']), row('resolution','分辨率',['1K','2K']), row('count','生成张数',[1,3])]},
  video:{'test-video':[row('duration','时长',['5','10']), row('aspectRatio','画面比例',['16:9','9:16'])]}};
const contracts = {'vid-model':{
  providerContract:{max_image:2,max_audio:1,max_video:1,apiReferenceModes:['text2video','singleImage2video','frames2video','mixed2video']},
  params:[
    {name:'mode',type:'select',options:['wensheng','shouweizhen','cankaosheng'].map(value=>({value}))},
    {name:'duration',type:'number',min:4,max:30},
    {name:'images',type:'upload',label:'首尾帧'}, {name:'reference_video',type:'upload'}, {name:'audio',type:'upload'}
  ]
}, 'vid-ref-model':{
  providerContract:{max_image:2, apiReferenceModes:['text2video','image2video']},
  params:[{name:'images',type:'upload',label:'参考图片'}]
}};
const assets = [
  {id:'start',name:'第一帧',kind:'image',url:'/media/start.png'},
  {id:'end',name:'最后一帧',kind:'image',url:'/media/end.png'},
  {id:'sound',name:'配乐',kind:'audio',url:'/media/sound.wav'},
  {id:'clip',name:'运镜素材',kind:'video',url:'https://assets.example.test/clip.mp4'}
];

async function exerciseRelight(page, origin, access, generated) {
  const models = [
    {id:'image-a', name:'棚拍模型', model:'studio-image', provider:'供应商甲', imageReferences:{min:0,max:3}},
    {id:'image-b', name:'棚拍模型', model:'studio-image', provider:'供应商乙', imageReferences:{min:0,max:3}},
    {id:'single-ref', name:'单图模型', model:'single-image', provider:'供应商甲', imageReferences:{min:1,max:1}},
    {id:'text-only', name:'文生图模型', model:'no-reference', provider:'供应商甲', imageReferences:{min:0,max:0}}
  ];
  catalog.models.t2i = models;
  const source = '/media/start.png';
  const response = await page.request.post(origin+'/api/projects', {headers:access.headers, data:{
    projectName:'打光模型测试', nodes:[{id:'subject', type:'image', left:320, top:150, previewMedia:source, modelId:'single-ref'}], edges:[]
  }});
  assert.ok(response.ok());
  const {project} = await response.json();
  await page.goto(origin+'/?project='+project.id);
  await page.locator('[data-node-id=subject] .media-preview').click();
  await page.locator('#nodeQuickToolbar [data-quick-tool=relight]').click();
  const panel = page.locator('#relightEditor');
  const picker = panel.locator('footer button[data-rl-model]');
  const menu = page.locator('#choiceMenu.is-model-menu[data-group="relightModel"]');
  const optionFor = id => menu.locator('[role=option][data-choice-value="'+id+'"]');
  const selected = () => picker.getAttribute('value');
  const pick = async id => {
    await picker.click();
    await optionFor(id).click();
    await menu.waitFor({state:'hidden'});
  };
  await picker.click();
  await menu.waitFor();
  assert.equal(await optionFor('single-ref').getAttribute('aria-selected'), 'true');
  const apply = panel.locator('[data-rl-apply]');
  const edit = panel.getByRole('button', {name:'提示词编辑'});
  const draft = panel.getByLabel('打光提示词', {exact:true});
  const preview = panel.locator('[data-rl-preview]');
  const custom = '只对面部补光，【打光参数】，保留背景的自然阴影。';
  for (const model of models.slice(0,2)) {
    const option = optionFor(model.id);
    await option.waitFor({state:'attached'});
    const label = await option.textContent();
    assert.ok(label.includes(model.name) && label.includes(model.provider), label);
  }
  assert.equal(await optionFor('text-only').count(), 1);
  await page.keyboard.press('Escape');
  await menu.waitFor({state:'hidden'});
  assert.ok(await panel.isVisible(), 'Escape dismisses only the model menu');
  const start = generated.image.length;
  assert.equal(await selected(), 'single-ref');
  assert.ok(await apply.isDisabled(), 'an unmodified default must not enable generation');
  await pick(models[1].id);
  await panel.locator('[data-rl-dir=top]').click();
  await edit.click();
  assert.ok(await apply.isHidden());
  const initial = await draft.inputValue();
  assert.match(initial, /@打光效果/);
  assert.match(await preview.textContent(), /主光源位于顶部/);
  await draft.fill('仅对面部补光');
  assert.match(await preview.textContent(), /仅对面部补光\s+主光源位于顶部/);
  await draft.press('Escape');
  await edit.click();
  assert.equal(await draft.inputValue(), initial);
  await draft.fill(custom);
  await panel.locator('[data-rl-save]').click();
  assert.equal(generated.image.length, start);
  await panel.locator('[data-rl-reset]').click();
  assert.equal(await selected(), models[1].id, 'resetting the lighting preserves the selected model');
  await panel.locator('[data-rl-close]').click();
  await page.locator('#nodeQuickToolbar [data-quick-tool=relight]').click();
  await edit.click();
  assert.equal(await draft.inputValue(), custom);
  await panel.locator('[data-rl-default]').click();
  assert.equal(await draft.inputValue(), initial);
  await panel.locator('[data-rl-cancel]').click();
  await pick('single-ref');
  await panel.locator('[data-rl-smart]').click();
  await panel.locator('[data-rl-prompt]').fill('延续暖色逆光');
  await panel.locator('[data-rl-ref-file]').setInputFiles(path.join(root, 'assets/agent-skills/cover-2.png'));
  const ref = panel.locator('[data-rl-ref-img]');
  await ref.waitFor();
  const data = await ref.getAttribute('src');
  assert.ok(data.startsWith('data:image/png;base64,'));
  assert.ok((await picker.textContent()).includes('单图模型'));
  assert.equal(await selected(), 'single-ref', 'reference counts do not change the selected model');
  assert.ok(await apply.isEnabled());
  await pick(models[0].id);
  catalog.models.t2i = models.filter(model => model.id !== models[0].id);
  await apply.click();
  await panel.locator('[data-rl-model][value=""]').waitFor({state:'attached'});
  assert.equal(await selected(), '', 'a provider disabled after selection requires a new choice');
  assert.ok(await apply.isDisabled());
  assert.equal(await page.locator('.flow-node').count(), 1);
  await pick(models[1].id);
  await panel.locator('[data-rl-dir=left]').click();
  await edit.click();
  const expected = await preview.textContent();
  assert.match(expected, /^只对面部补光，主光源位于左侧/);
  assert.ok(!expected.includes('【打光参数】'));
  await panel.locator('[data-rl-cancel]').click();
  assert.equal(generated.image.length, start);
  const request = page.waitForRequest(req => req.method()==='POST' && new URL(req.url()).pathname==='/api/ai/image-generate');
  await apply.click();
  const result = (await request).postDataJSON();
  assert.equal(result.modelId, models[1].id, 'the chosen provider-specific model ID must reach the image task');
  assert.equal(result.projectId, project.id);
  assert.equal(result.prompt, expected, 'submitted prompt matches the lighting preview exactly');
  assert.match(result.prompt, /光影氛围：延续暖色逆光/);
  assert.match(result.prompt, /同时以打光参考图的光影氛围为基准/);
  assert.ok(result.asyncTask);
  assert.equal(result.referenceImages.length, 2);
  assert.equal(result.referenceImages[0], source);
  assert.ok([data,'/media/uploaded-cover.png'].includes(result.referenceImages[1]), 'the second input is the uploaded lighting reference');
  await panel.waitFor({state:'hidden'});
  const output = page.locator('.flow-node[data-node-id="'+result.outputId+'"]');
  assert.equal(await output.getAttribute('data-model-id'), models[1].id);
  assert.ok(await page.evaluate(id => window.CanvasFlowConnections.getEdges().some(e => e.source==='subject' && e.target===id), result.outputId));
  await page.locator('[data-applied-generation-job-id="image-'+(start+1)+'"]').waitFor({state:'attached'});
  assert.equal(generated.image.length, start+1);
  const stored = await page.request.get(origin+'/api/projects/'+project.id, {headers:access.headers});
  assert.ok(stored.ok());
  const saved = (await stored.json()).project;
  assert.equal(saved.nodes.find(node => node.id===result.outputId)?.modelId, models[1].id);
  assert.equal(saved.nodes.find(node => node.id==='subject')?.modelId, 'single-ref');
  assert.equal(saved.edges.filter(edge => edge.target===result.outputId).length, 2);
}

async function exerciseRelightGuide(page, origin, access, generated) {
  catalog.models.t2i = [imageModel];
  const source = '/media/start.png';
  const created = await page.request.post(origin+'/api/projects', {headers:access.headers, data:{
    projectName:'打光引导图测试', nodes:[{id:'subject',type:'image',left:320,top:150,previewMedia:source}], edges:[]
  }});
  assert.ok(created.ok());
  const {project} = await created.json();
  await page.goto(origin+'/?project='+project.id);
  await page.locator('[data-node-id=subject] .media-preview').click();
  await page.locator('#nodeQuickToolbar [data-quick-tool=relight]').click();
  const panel = page.locator('#relightEditor'), el = name => panel.locator('[data-rl-'+name+']');
  const map = () => el('map').evaluate(c => c.toDataURL());
  const start = generated.image.length;
  await el('guide').click();
  assert.ok(await el('apply').isDisabled());
  await el('map').waitFor({timeout:60000});
  await el('dir=left').click();
  const left = await map();
  await el('dir=right').click();
  const right = await map();
  assert.ok(left !== right, 'opposite directions must change the rendered map');
  const setMain = async (key, value) => {
    const number = el('main-num='+key);
    await number.fill(String(value));
    await number.press('Enter');
    assert.equal(await el('main-range='+key).inputValue(), String(value));
  };
  await setMain('mainYaw', -37);
  await setMain('mainPitch', 23);
  await setMain('brightness', 63);
  const fine = await map();
  await el('main-range=mainYaw').press('ArrowRight');
  assert.equal(await el('main-num=mainYaw').inputValue(), '-36');
  const adjusted = await map();
  assert.ok(adjusted !== fine, 'a single degree changes the lighting map');
  await el('rim').click();
  const guide = await map();
  assert.ok(guide !== adjusted, 'rim light must contribute to the map');
  await el('guide').click();
  assert.ok(await el('map').isHidden());
  await el('guide').click();
  assert.equal(await map(), guide);
  if (await el('smart').getAttribute('aria-checked') !== 'true') await el('smart').click();
  await el('ref-file').setInputFiles(path.join(root, 'assets/agent-skills/cover-2.png'));
  await el('ref-img').waitFor();
  const ref = await el('ref-img').getAttribute('src');
  await el('edit-prompt').click();
  const expected = await el('preview').textContent();
  assert.match(expected, /图二.*左转36°，仰角23°.*轮廓光.*63%.*图三/);
  await el('cancel').click();
  assert.equal(generated.image.length, start, 'previewing never generates');
  const request = page.waitForRequest(req => req.method()==='POST' && req.url().endsWith('/api/ai/image-generate'));
  await el('apply').click();
  const result = (await request).postDataJSON();
  assert.equal(result.prompt, expected);
  assert.equal(result.referenceImages.length, 3);
  assert.equal(result.referenceImages[0], source);
  assert.ok(result.referenceImages[1] === guide, 'input 2 matches the displayed lighting map');
  assert.ok(result.referenceImages[2] === ref, 'input 3 is the optional style');
  await page.locator('[data-applied-generation-job-id="image-'+(start+1)+'"]').waitFor({state:'attached'});
  const edgeIds = () => page.evaluate(id=>window.CanvasFlowConnections.getEdges().filter(e=>e.target===id).map(e=>e.source), result.outputId);
  const ids = await edgeIds();
  assert.equal(ids[0], 'subject');
  assert.equal(new Set(ids).size, 3);
  await page.reload();
  await page.locator('[data-node-id="'+result.outputId+'"] .media-preview').waitFor();
  assert.deepEqual(await edgeIds(), ids, 'preserve reference order on reload');
}

async function exerciseImageBackground(page, origin, access) {
  catalog.models.t2i = [imageModel];
  specs.image[imageModel.model].push(row('background','透明背景',['auto','opaque','transparent']));
  const created = await page.request.post(origin+'/api/projects', {headers:access.headers, data:{
    projectName:'背景设置', nodes:[{id:'picture',type:'image',left:300,top:120,mediaPrompt:'一朵花'}], edges:[]
  }});
  assert.ok(created.ok());
  const {project} = await created.json();
  await page.goto(origin+'/?project='+project.id);
  const openSettings = async () => {
    await page.locator('[data-node-id=picture] .node-title').click();
    await page.locator('#imageAspectSelectBtn').click();
    return page.getByRole('group', {name:'背景', exact:true});
  };
  let options = await openSettings();
  assert.deepEqual(await options.getByRole('button').allTextContents(), ['自动','保留背景','透明背景']);
  assert.equal(await page.locator('[data-image-upstream-field=background]').count(), 0);
  for (const [label, value] of [['保留背景','opaque'], ['自动','auto'], ['透明背景','transparent']]) {
    const saved = page.waitForResponse(res => res.request().method()==='PUT' && res.url().endsWith('/api/projects/'+project.id)
      && res.request().postDataJSON()?.imageGenerationSettings?.modelOptions?.background===value);
    await options.getByRole('button', {name:label, exact:true}).click();
    assert.ok((await saved).ok());
  }
  await page.reload();
  options = await openSettings();
  assert.equal(await options.getByRole('button', {name:'透明背景'}).getAttribute('aria-pressed'), 'true');
  await page.locator('#imageAspectSelectBtn').click();
  await page.locator('#promptInput').fill('一朵花');
  const submit = page.waitForRequest(req => req.method()==='POST' && new URL(req.url()).pathname==='/api/ai/image-generate');
  await page.locator('#generateImageBtn').click();
  assert.equal((await submit).postDataJSON().modelOptions.background,'transparent');
  specs.image[imageModel.model].pop();
  await page.reload();
  options = await openSettings();
  assert.ok(await options.getByRole('button', {name:'透明背景'}).isDisabled());
  assert.equal(await options.getByRole('button', {name:'自动'}).getAttribute('aria-pressed'), 'true');
}

async function exerciseElementNode(page, origin, access) {
  page.setDefaultTimeout(8000);
  const template = {type:'model',top:80,jobStatus:'completed',generated:true};
  const projectResponse = await page.request.post(origin+'/api/projects', {headers:access.headers, data:{
    projectName:'元素替换集成测试', nodes:[
      {...template,id:'clip-a',title:'原片 A',left:150,videoUrl:'/media/clip-a.mp4',trimStart:0.1,trimEnd:0.8},
      {...template,id:'clip-b',title:'原片 B',left:550,videoUrl:'/media/clip-b.mp4'},
      {id:'canvas-image',title:'角色图片',type:'image',left:950,top:80,previewMedia:'/media/start.png'}],edges:[]
  }});
  assert.ok(projectResponse.ok());
  const {project} = await projectResponse.json();
  const clipPath = path.join(root,'tools/openfilm/node_modules/openfilm/library/transitions/wipe/preview.mp4');
  await page.route(/\/media\/clip-(?:a|b|upload)\.mp4$/, route => route.fulfill({contentType:'video/mp4',path:clipPath}));
  await page.goto(origin+'/?project='+project.id);
  await page.locator('[data-node-id=clip-a] .node-title').click();
  await page.locator('#nodeQuickToolbar').getByRole('button',{name:'元素替换',exact:true}).click();
  const card = page.locator('.element-replace-node').first();
  await card.locator('[data-ve=prompt]').waitFor();
  const id = await card.getAttribute('data-node-id');
  const sources = () => page.evaluate(id => window.CanvasFlowConnections.getEdges().filter(e=>e.target===id).map(e=>e.source).sort(),id);
  assert.deepEqual(await sources(), ['clip-a']);
  const player = card.locator('.ve-source video');
  assert.equal(await player.getAttribute('src'), '/media/clip-a.mp4');
  async function choose(kind, title) {
    await card.locator(kind==='video' ? '[data-ve=source]' : '[data-ve=images]').click();
    const box = card.locator('[data-ve='+kind+'-picker]');
    await box.getByRole('button',{name:'从画布选择'}).click();
    await box.getByRole('button',{name:title,exact:true}).click();
  }
  await choose('video','原片 B');
  await choose('image','角色图片');
  assert.deepEqual(await sources(), ['canvas-image','clip-b']);
  await card.locator('[data-ve=images]').click();
  const [chooser] = await Promise.all([page.waitForEvent('filechooser',{timeout:15000}),
    card.locator('[data-ve=image-picker]').getByRole('button',{name:'上传图片'}).click()]);
  await chooser.setFiles(path.join(root,'assets/agent-skills/cover-2.png'));
  await card.locator('[data-ve=thumbs] img[src="/media/uploaded-cover.png"]').waitFor();
  const uploadId = await page.locator('.image-node[data-preview-media="/media/uploaded-cover.png"]').getAttribute('data-node-id');
  const inputIds = ['canvas-image','clip-b',uploadId].sort();
  assert.deepEqual(await sources(),inputIds);
  await card.locator('[data-mode=motion]').click();
  const typed = '按照原片动作让角色移动';
  const saved = page.waitForResponse(resp => resp.ok() && new URL(resp.url()).pathname==='/api/projects/'+project.id
    && resp.request().method()==='PUT' && resp.request().postDataJSON().nodes?.find(n=>n.id===id)?.elementDraft?.prompt===typed);
  await card.locator('[data-ve=prompt]').fill(typed);
  await saved;
  await page.reload();
  await card.locator('[data-ve=prompt]').waitFor();
  assert.equal(await card.locator('[data-ve=prompt]').inputValue(),'按照原片动作让角色移动');
  assert.equal(await player.getAttribute('src'),'/media/clip-b.mp4');
  assert.equal(await card.locator('[data-ve=thumbs] img').count(),2);
  assert.deepEqual(await sources(),inputIds);
  await card.locator('.node-title').click({button:'right'});
  await page.locator('#nodeMenu [data-node-action=duplicate]').click();
  const copy = page.locator('.element-replace-node').last();
  assert.equal(await copy.locator('[data-ve=prompt]').inputValue(),'按照原片动作让角色移动');
  assert.equal(await copy.locator('.ve-source video').getAttribute('src'),'/media/clip-b.mp4');
  assert.equal(await copy.locator('[data-ve=thumbs] img').count(),2);
  await page.keyboard.press('Control+z');
  await page.waitForFunction(() => document.querySelectorAll('.element-replace-node').length === 1);
  assert.deepEqual(await sources(),inputIds);
  await card.locator('.node-title').click();
  await card.locator('[data-ve=source]').click();
  const [videoFile] = await Promise.all([page.waitForEvent('filechooser'),
    card.locator('[data-ve=video-picker]').getByRole('button',{name:'上传视频'}).click()]);
  await videoFile.setFiles(clipPath);
  const uploadedVideo = page.locator('.flow-node[data-node=model][data-video-url="/media/clip-upload.mp4"]');
  await uploadedVideo.waitFor({state:'attached'});
  assert.deepEqual(await sources(),['canvas-image',uploadId,await uploadedVideo.getAttribute('data-node-id')].sort());
  await card.locator('[data-ve=trim]').click();
  const trim = page.getByRole('dialog',{name:'截取视频片段'});
  await trim.locator('.video-trim-start').fill('0.1');
  await trim.getByRole('button',{name:'应用'}).click();
  assert.equal(Number(await uploadedVideo.getAttribute('data-trim-start')),0.1);
  await page.locator('#undoBtn').click();
  await page.locator('#undoBtn').click();
  await uploadedVideo.waitFor({state:'detached'});
  assert.deepEqual(await sources(),inputIds);
  assert.equal(await player.getAttribute('src'),'/media/clip-b.mp4');
  await page.locator('#fitBtn').click();
  await card.locator('[data-ve=source]').click();
  await card.locator('[data-ve=video-picker]').getByRole('button',{name:'从画布选择'}).click();
  await page.locator('[data-node-id=clip-a] .node-title').click();
  assert.equal(await player.getAttribute('src'),'/media/clip-a.mp4');
  assert.deepEqual(await sources(),['canvas-image','clip-a',uploadId].sort());
}

async function exerciseVideoDurations(page, origin, access) {
  const legacy = {id:'duration-range',model:'legacy-range',name:'旧范围模型',
    params:{video:{minDuration:5,maxDuration:15}}};
  const discrete = {id:'duration-steps',model:'legacy-steps',name:'旧档位模型'};
  const options = ['5','10','15'].map(value => ({label:value,value}));
  const oldContract = {params:[{name:'duration',type:'select',options}],providerContract:{minDuration:5,maxDuration:15}};
  await page.route('**/api/ai/models',route => route.fulfill({json:{models:{video:[legacy,discrete],t2i:[]}}}));
  await page.route('**/api/model-specs',route => route.fulfill({json:{
    specs:{video:{[discrete.model]:[row('duration','时长',['5','10','15'])]}},
    contracts:{[discrete.id]:oldContract},
  }}));
  const created = await page.request.post(origin+'/api/projects',{headers:access.headers,data:{
    projectName:'时长输入回归',zoom:.7,generationSettings:{modelId:legacy.id,referenceMode:'text2video',duration:'5 秒'},
    nodes:[{id:'shot',type:'model',title:'镜头',left:260,top:100}],edges:[],
  }});
  assert.ok(created.ok());
  const {project} = await created.json();
  const url = origin + '/?project=' + project.id;
  await page.goto(url);
  const title = page.locator('#canvasStage [data-node-id=shot] .node-title');
  const canvasPrompt = page.locator('#promptInput');
  const modelButton = page.locator('#modelSelectBtn');
  const spec = page.locator('#videoSpecSelectBtn');
  const slider = page.getByRole('slider',{name:'视频时长',exact:true});
  async function assertBounds(control) {
    assert.deepEqual(await control.evaluate(el => [el.min,el.max,el.step]),['4','30','1']);
  }
  const seconds = value => parseInt(value,10);
  async function submit(button, modelId, duration, isStudio) {
    const submitted = page.waitForRequest(req => new URL(req.url()).pathname === '/api/generate' && req.method() === 'POST');
    await button.click();
    const body = (await submitted).postDataJSON();
    assert.equal(body.generationSettings.modelId || body.modelId,modelId);
    assert.equal(seconds(body.generationSettings.duration),duration);
    if (isStudio) assert.equal(seconds(body.studioDraft.settings.duration),duration);
  }
  // Return a terminal test error so that the same canvas node can submit the next duration.
  await page.route('**/api/generate',route=>route.fulfill({status:422,json:{error:'测试已截获提交'}}));
  await title.click();
  await canvasPrompt.fill('列车驶过雪地。');
  for (const [modelId,duration,key] of [[legacy.id,4,'Home'],[discrete.id,7,'Home'],[discrete.id,30,'End']]) {
    await modelButton.click();
    await page.locator('[data-choice-group="model"][data-choice-value="'+modelId+'"]').click();
    await spec.click();
    await assertBounds(slider);
    await slider.press(key);
    if (duration === 7) for (let n=4; n<7; n++) await slider.press('ArrowRight');
    assert.equal(await slider.inputValue(),String(duration));
    assert.equal(await page.getByRole('spinbutton',{name:'输入视频时长',exact:true}).inputValue(),String(duration));
    await spec.click();
    await submit(page.locator('#generateBtn'),modelId,duration,false);
  }
  await page.goto(url);
  await title.click();
  await spec.click();
  assert.equal(await slider.inputValue(),'30','Saved canvas duration survives reopening the project');
  await spec.click();
  const studio = page.locator('.generation-studio');
  const studioTab = page.locator('[data-view="video-studio"]');
  const durationField = studio.locator('[name=duration]');
  await studioTab.click();
  for (const [modelId,duration] of [[legacy.id,4],[discrete.id,7],[discrete.id,30]]) {
    await studio.locator('[name=model]').selectOption(modelId);
    await assertBounds(durationField);
    await durationField.fill(String(duration));
    await studio.locator('[name=prompt]').fill('午后一列火车驶过。');
    await submit(studio.locator('button[type=submit]'),modelId,duration,true);
  }
  await page.reload();
  await studioTab.click();
  await studio.locator('[name=model]:enabled').waitFor();
  assert.equal(await studio.locator('[name=model]').inputValue(),discrete.id);
  assert.equal(await durationField.inputValue(),'30','Studio draft restores the submitted seconds');
}

let browser;
async function main() {
  const origin = await serverOrigin();
  browser = await chromium.launch({executablePath:path.join(root,'.runtime/openfilm-browser/chromium_headless_shell-1228/chrome-headless-shell-win64/chrome-headless-shell.exe')});
  const page = await browser.newPage({viewport:{width:1092,height:871}, reducedMotion:'reduce'});
  const generated = {image:[],video:[]}, jobs = {image:[],video:[]}, errors = [];
  const uploads = [];
  const localPng = path.join(root, 'assets/agent-skills/cover-2.png');
  const uploadUrl = '/media/uploaded-cover.png';
  const batchPrompt = '切换页面后继续提交三张图片';
  let releaseFirst;
  const firstResponseGate = new Promise(resolve => { releaseFirst = resolve; });
  page.on('pageerror',error=>errors.push(error.message));
  await page.addInitScript(()=>{
    delete window.SpeechRecognition;
    delete window.webkitSpeechRecognition;
    localStorage.setItem('canvasflow-startup-animation', JSON.stringify({enabled:false}));
  });
  await page.route('**/*', async route=>{
    const req=route.request(), url=new URL(req.url()), endpoint=url.pathname;
    if(url.origin!==origin)return route.abort();
    if(endpoint==='/api/ai/models')return route.fulfill({json:catalog});
    if(endpoint==='/api/model-specs')return route.fulfill({json:{specs,contracts}});
    if(endpoint==='/api/workspace/materials')return route.fulfill({json:{materials:assets}});
    if(endpoint==='/api/agent/community-skills')return route.fulfill({json:{skills:[]}});
    if(req.method()==='POST' && endpoint==='/api/media'){
      uploads.push({type:req.headers()['content-type'], name:req.headers()['x-media-name'], bytes:req.postDataBuffer()});
      if(req.headers()['content-type']==='video/mp4')return route.fulfill({json:{media:{kind:'video',url:'/media/clip-upload.mp4'}}});
      return route.fulfill({json:{media:{kind:'image',url:uploadUrl}}});
    }
    if(endpoint.startsWith('/media/') && endpoint.endsWith('.png'))return route.fulfill({contentType:'image/png',path:path.join(root,'assets/agent-skills/cover-1.png')});
    if(endpoint==='/media/sound.wav')return route.fulfill({contentType:'audio/wav',body:Buffer.from('RIFF0000WAVE')});
    if(endpoint==='/api/jobs'){
      const kind=url.searchParams.get('kind'), status=url.searchParams.get('status');
      const list=(jobs[kind]||[]).filter(j=>!status||j.status===status);
      return route.fulfill({json:{jobs:list,total:list.length,activeCount:0}});
    }
    if(endpoint.startsWith('/api/jobs/')){
      const job = [...jobs.image,...jobs.video].find(job => endpoint === '/api/jobs/'+job.id);
      if(job)return route.fulfill({json:{job}});
    }
    if(req.method()==='POST' && ['/api/ai/image-generate','/api/generate'].includes(endpoint)){
      const kind=endpoint.endsWith('image-generate')?'image':'video', body=req.postDataJSON();
      generated[kind].push(body);
      const id=kind+'-'+generated[kind].length;
      if (body.prompt === batchPrompt && !jobs.image.some(job => job.prompt === batchPrompt)) {
        await firstResponseGate;
      }
      jobs[kind].unshift({id,kind,prompt:body.prompt,modelId:body.modelId,studioDraft:body.studioDraft,
        status:kind==='image'?'completed':'queued',imageUrl:kind==='image'?'/media/output.png':undefined});
      return route.fulfill({json:{jobId:id}});
    }
    if(req.method()==='POST' && endpoint.startsWith('/api/ai/'))return route.abort();
    return route.continue();
  });
  const studio=page.locator('.generation-studio'), prompt=studio.locator('[name=prompt]');
  const capture = async name => {
    if (!process.argv.includes('--screenshots')) return;
    const dir = path.join(root, 'build-private', 'generation-studio-check');
    fs.mkdirSync(dir, {recursive:true});
    await page.waitForFunction(() => getComputedStyle(document.querySelector('#toast')).opacity === '0');
    await page.screenshot({path:path.join(dir, name+'.png')});
  };
  const open = async kind => {
    await page.locator('[data-view="'+kind+'-studio"]').click();
    await studio.locator('[name=model]:enabled').waitFor();
  };
  const choose = async (slot,name) => {
    await studio.locator('[data-slot="'+slot+'"]').getByRole('button',{name:'素材库',exact:true}).click();
    const picker=page.locator('.studio-material-picker[open]');
    await picker.getByRole('searchbox').fill(name);
    await picker.getByRole('button',{name,exact:true}).click();
    await studio.locator('[data-slot="'+slot+'"] .studio-ref-chip').filter({hasText:name}).waitFor();
  };
  const submit = async (kind,number) => {
    await studio.locator('button[type=submit]').click();
    await studio.locator('[data-job-id="'+kind+'-'+number+'"]').waitFor();
    assert.doesNotMatch(await page.locator('#toastText').textContent(), /模板还在加载中/);
    return generated[kind][number-1];
  };
  const access = require('./local-browser-access.cjs')(root,tempData,origin);
  await page.goto(access.link);
  await page.waitForURL(origin+'/');
  if (process.argv.includes('--video-duration')) {
    await exerciseVideoDurations(page,origin,access);
    console.log('4, 7 and 30 seconds passed on canvas and in the video studio.');
    return;
  }
  await open('image');
  assert.equal(await page.locator('.main-area > .topbar').isHidden(), true);
  await studio.locator('.studio-hero-art').evaluate(img => img.decode());
  await prompt.fill('保留我的构图');
  const sample = studio.getByRole('button', {name:/琥珀香水静物.*使用提示词/});
  await sample.click();
  const withExample = await prompt.inputValue();
  assert.ok(withExample.startsWith('保留我的构图') && withExample.includes('玻璃'));
  await sample.click();
  assert.equal(await prompt.inputValue(),withExample);
  assert.equal(generated.image.length,0);
  await prompt.fill('雪山日出');
  await studio.locator('[name=aspectRatio]').selectOption('16:9');
  await choose('referenceImages','第一帧');
  const img=await submit('image',1);
  assert.equal(img.asyncTask,true);
  assert.equal(img.modelId,imageModel.id);
  assert.equal(img.prompt,'雪山日出');
  assert.deepEqual(img.referenceImages,['/media/start.png']);
  assert.deepEqual(img.studioDraft.refs.referenceImages.map(r=>r.url),img.referenceImages);
  assert.equal(img.studioDraft.settings.aspectRatio,'16:9');
  await studio.locator('[data-result] img').waitFor();
  const originalSize=img.size.split('x').map(Number);
  assert.ok(originalSize[0]>originalSize[1]);
  await prompt.fill('待修改');
  await studio.locator('[name=aspectRatio]').selectOption('1:1');
  await studio.getByRole('button',{name:'移除第一帧'}).click();
  await studio.getByRole('button',{name:'载入参数'}).click();
  assert.equal(await prompt.inputValue(),'雪山日出');
  assert.equal(await studio.locator('[name=aspectRatio]').inputValue(),'16:9');
  assert.equal(await studio.locator('.studio-ref-chip').count(),1);
  await capture('image-studio');

  await open('video');
  await studio.locator('.studio-hero-art').evaluate(img => img.decode());
  await prompt.fill('镜头从雪山移向城市');
  const mode=studio.locator('[name=referenceMode]');
  await studio.getByRole('button',{name:'首尾帧',exact:true}).click();
  assert.equal(await mode.inputValue(),'frames2video');
  await choose('firstFrame','第一帧');
  await choose('lastFrame','最后一帧');
  await studio.locator('[name=duration]').fill('10');
  await prompt.click();
  await capture('video-frames');
  const frames=await submit('video',1);
  assert.equal(frames.modelId,videoModel.id);
  assert.equal(frames.generationSettings.referenceMode,'frames2video');
  assert.equal(frames.generationSettings.modelOptions.mode,'shouweizhen');
  assert.equal(String(frames.generationSettings.duration),'10');
  assert.deepEqual(frames.referenceImages,['/media/start.png','/media/end.png']);
  await studio.getByRole('button',{name:'全能参考',exact:true}).click();
  assert.equal(await mode.inputValue(),'mixed2video');
  await page.setViewportSize({width:390,height:844});
  const rightEdges = await studio.locator('.studio-mode-switch, .studio-form, [data-slot], .studio-submit, .studio-hero-settings')
    .evaluateAll(nodes => nodes.map(node => node.getBoundingClientRect().right));
  assert.ok(rightEdges.every(right => right <= 390),'Studio controls should fit the narrow viewport');
  assert.ok(await studio.locator('.studio-form').evaluate(el => el.clientWidth >= 270));
  await page.setViewportSize({width:1092,height:871});
  await choose('imageRefs','最后一帧');
  await choose('videoRefs','运镜素材');
  await choose('audioRefs','配乐');
  await capture('video-mixed');
  const mixed=await submit('video',2);
  assert.equal(mixed.generationSettings.referenceMode,'mixed2video');
  assert.equal(mixed.generationSettings.modelOptions.mode,'cankaosheng');
  assert.deepEqual(mixed.referenceImages,['/media/end.png']);
  assert.deepEqual(mixed.sourceVideos,['https://assets.example.test/clip.mp4']);
  assert.equal(mixed.sourceAudios[0],'/media/sound.wav');
  assert.equal(mixed.studioDraft.refs.audioRefs[0].url,'/media/sound.wav');
  await prompt.fill('继续调整分镜');
  await open('image');
  assert.equal(await prompt.inputValue(),'雪山日出');
  assert.equal(await studio.locator('.studio-ref-chip').count(),1);
  await open('video');
  assert.equal(await prompt.inputValue(),'继续调整分镜');
  assert.equal(await mode.inputValue(),'mixed2video');
  assert.equal(await studio.locator('.studio-ref-chip').count(),3);

  await open('image');
  const refs = studio.locator('[data-slot=referenceImages]');
  const fileChooser = page.waitForEvent('filechooser');
  await refs.getByRole('button', {name:'本机上传'}).click();
  await (await fileChooser).setFiles(localPng);
  const uploadChip = refs.locator('.studio-ref-chip').filter({hasText:'cover-2.png'});
  await uploadChip.waitFor();
  assert.equal(await uploadChip.locator('img').getAttribute('src'), uploadUrl);
  assert.equal(uploads.length,1);
  assert.equal(uploads[0].type,'image/png');
  assert.equal(uploads[0].name,'cover-2.png');
  assert.ok(uploads[0].bytes.equals(fs.readFileSync(localPng)));

  await prompt.fill(batchPrompt);
  await studio.locator('[name=count]').selectOption('3');
  const firstRequest = page.waitForRequest(request =>
    request.url().endsWith('/api/ai/image-generate') && request.postDataJSON().prompt === batchPrompt);
  await studio.locator('button[type=submit]').click();
  await firstRequest;
  await open('video');
  assert.equal(jobs.image.filter(job=>job.prompt===batchPrompt).length,0);
  const completedBatch = page.waitForFunction(() => document.getElementById('toastText').textContent.includes('3 个图片任务已提交'));
  releaseFirst();
  await completedBatch;
  const submittedImages = generated.image.filter(body => body.prompt === batchPrompt);
  assert.equal(submittedImages.length,3);
  for (const body of submittedImages) {
    assert.equal(body.asyncTask,true);
    assert.equal(String(body.studioDraft.settings.count),'3');
    assert.deepEqual(body.referenceImages,['/media/start.png',uploadUrl]);
  }
  await open('image');
  await studio.locator('[data-job-id=image-4]').waitFor();

  await open('video');
  await mode.selectOption('text2video');
  await studio.getByRole('button',{name:'添加首帧',exact:true}).click();
  assert.equal(await mode.inputValue(),'singleImage2video');
  const picker = page.getByRole('dialog',{name:'选择首帧'});
  await picker.getByRole('button',{name:'第一帧',exact:true}).click();
  await studio.locator('[data-slot=firstFrame] .studio-ref-chip').filter({hasText:'第一帧'}).waitFor();
  const single = await submit('video',3);
  assert.equal(single.modelId,videoModel.id);
  assert.equal(single.generationSettings.referenceMode,'singleImage2video');
  assert.deepEqual(single.referenceImages,['/media/start.png']);
  assert.equal(single.studioDraft.refs.firstFrame[0].url,single.referenceImages[0]);

  await studio.locator('[name=model]').selectOption(referenceModel.id);
  assert.equal(await mode.inputValue(),'text2video');
  assert.equal(await studio.getByRole('button',{name:'添加首帧',exact:true}).count(),0);
  await studio.getByRole('button',{name:'添加参考图',exact:true}).click();
  assert.equal(await mode.inputValue(),'image2video');
  const referencePicker = page.getByRole('dialog',{name:'选择参考图片'});
  const pickerFile = page.waitForEvent('filechooser');
  await referencePicker.getByRole('button',{name:'本机上传',exact:true}).click();
  await (await pickerFile).setFiles(localPng);
  await referencePicker.waitFor({state:'detached'});
  const refChip = studio.locator('[data-slot=imageRefs] .studio-ref-chip').filter({hasText:'cover-2.png'});
  await refChip.waitFor();
  assert.equal(await refChip.locator('img').getAttribute('src'),uploadUrl);
  assert.equal(uploads.length,2);
  assert.ok(uploads[1].bytes.equals(fs.readFileSync(localPng)));
  const reference = await submit('video',4);
  assert.equal(reference.modelId,referenceModel.id);
  assert.equal(reference.generationSettings.referenceMode,'image2video');
  assert.deepEqual(reference.referenceImages,[uploadUrl]);
  assert.equal(reference.studioDraft.refs.imageRefs[0].url,uploadUrl);
  await studio.locator('[name=model]').selectOption(unconfiguredModel.id);
  for (const [value,slot] of [['image2video','imageRefs'],['video2video','videoRefs'],['audio2video','audioRefs']]) {
    await mode.selectOption(value);
    assert.ok(await studio.locator('[data-slot="'+slot+'"]').isVisible());
  }
  await mode.selectOption('mixed2video');
  await prompt.fill('混合参考');
  await choose('imageRefs','第一帧');
  await choose('videoRefs','运镜素材');
  await choose('audioRefs','配乐');
  const custom = await submit('video',5);
  assert.equal(custom.modelId,unconfiguredModel.id);
  assert.deepEqual(custom.referenceImages,['/media/start.png']);
  assert.deepEqual(custom.sourceVideos,['https://assets.example.test/clip.mp4']);
  assert.deepEqual(custom.sourceAudios,['/media/sound.wav']);
  await exerciseRelight(page, origin, access, generated);
  await exerciseRelightGuide(page, origin, access, generated);
  await exerciseElementNode(page, origin, access);
  await exerciseImageBackground(page, origin, access);
  await exerciseVideoDurations(page,origin,access);
  assert.deepEqual(errors,[]);
  console.log('Studio app paths passed: image drafts, video references, model selection, relight requests, element edit uploads, reference graph, trim, save, reload, duplicate, undo.');
}
main().catch(error=>{console.error(error);process.exitCode=1;}).finally(async()=>{
  await browser?.close();
  server.kill();
});
