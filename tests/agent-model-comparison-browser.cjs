const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const readline = require('node:readline');
const {chromium} = require('../tools/openfilm/node_modules/.pnpm/playwright-core@1.61.1/node_modules/playwright-core');
const accessFor = require('./local-browser-access.cjs');

const root = path.resolve(__dirname, '..');
const data = fs.mkdtempSync(path.join(os.tmpdir(), 'canvasflow-agent-compare-'));
const models = ['fixture-image-a', 'fixture-image-b'];
const modelNames = ['图片模型甲', '图片模型乙'];
const prompt = '使用同一张参考图绘制黑白版画。';
const referenceFile = path.join(root, 'assets/agent-skills/cover-1.png');
const reference = fs.readFileSync(referenceFile).toString('base64');
const calls = [], chats = [], errors = [];
let speechCalls = 0;
let blendId;
const outputs = ['cover-2.png', 'cover-7.png'].map(file =>
  fs.readFileSync(path.join(root, 'assets/agent-skills', file)).toString('base64'));

function brainDelta(body) {
  const results = body.messages.filter(item => item.role === 'tool').map(item => JSON.parse(item.content));
  const read = results.find(result => result.nodes);
  const tool = (name, args) => ({tool_calls:[{index:0, id:'call-' + results.length,
    type:'function', function:{name, arguments:JSON.stringify(args)}}]});
  const user = body.messages.filter(message => message.role === 'user').map(message => String(message.content)).at(-1) || '';
  if (user.includes('手动图片节点验收')) {
    if (results.some(result => result.ok === false)) throw Error(JSON.stringify(results.at(-1)));
    if (!read) return tool('read_canvas', {});
    const ref = read.nodes.find(node => node.title === '参考原图.png' && node.hasImage);
    if (!results.some(result => result.status === 'requires_manual_run'))
      return tool('prepare_generation', {kind:'image',modelId:models[1],title:'手动图片节点',prompt,referenceNodeIds:[ref.id]});
    return {content:'手动图片节点已准备。'};
  }
  if (user.startsWith('读取本地模型任务 ')) {
    const completed = results.find(result => result.id === blendId && result.downloads);
    if (completed) return {content:'建模任务完成，工程文件已可下载。'};
    return tool('inspect_blender', {jobId:user.split(' ').at(-1)});
  }
  if (user.includes('场景与分镜验收')) {
    if (results.some(result => result.ok === false)) throw Error(JSON.stringify(results.at(-1)));
    const director = results.find(result => result.type === 'director');
    const script = results.find(result => result.type === 'script');
    switch (results.length) {
      case 0: return tool('create_node', {type:'director', title:'导演验收'});
      case 1: return tool('previs_scene', {action:'apply', nodeId:director.nodeId, operations:[
        {op:'create', id:'chair', kind:'geometry', name:'场景座椅', recipe:{type:'chair'}, position:[0,0,0]},
        {op:'create', id:'camera', kind:'camera', name:'全景机位', position:[1,2,4]}]});
      case 2: return tool('previs_scene', {action:'read', nodeId:director.nodeId});
      case 3:
        assert.ok(results[2].scene.objects.some(row => row.id === 'chair'));
        return tool('create_node', {type:'script', title:'分镜验收'});
      case 4: return tool('edit_storyboard', {nodeId:script.nodeId, action:'append', rows:[{description:'镜头掠过座椅',duration:'7s'}]});
      case 5: return tool('manage_groups', {action:'create',name:'分镜组',nodeIds:[script.nodeId,director.nodeId]});
      case 6: return tool('inspect_blender', {});
      case 7:
        if (!results[6].available) return {content:'场景与分镜已编排。本机未安装 Blender。'};
        return tool('model_with_blender', {name:'验收方块', taskId:'preview-box',
          operations:[{op:'create', id:'fixture-box', shape:'box'}]});
      default:
        blendId = results.at(-1).id;
        assert.match(blendId, /^blend-[a-f0-9]+$/);
        return {content:'场景与分镜已编排。本地建模已提交。'};
    }
  }
  if (body.messages.some(message => message.role === 'user' && String(message.content).includes('本地配音测试'))) {
    if (results.find(result => result.jobId)) return {content:'配音任务已提交。'};
    return tool('generate_audio', {taskId:'speech-fixture', prompt:'本地配音测试', mode:'speech', modelId:'fixture-speech', title:'测试旁白'});
  }
  if (!read) return tool('read_canvas', {});
  const ref = read.nodes.find(node => node.hasImage && node.title === '参考原图.png');
  assert.ok(ref, 'read_canvas gives the planning model the attached image node');
  const generated = results.filter(result => result.imageApplied);
  if (results.some(result => result.ok === false)) throw Error('tool returned ' + JSON.stringify(results.filter(r => r.ok === false)));
  // Replay the first receipt with the original task ID after both successful calls.
  if (generated.length < 3) {
    const index = generated.length % models.length;
    return tool('generate_image', {taskId:'compare-' + index, modelId:models[index], prompt, title:'版画',
      referenceNodeIds:[ref.id], size:'1024x1024'});
  }
  return {content:'两个模型的版画已分别放入画布。'};
}

// Only provider traffic is simulated. Requests from the browser go through the real
// Agent stream, tool dispatcher, media storage, project persistence and auth.
const provider = http.createServer(async (req, res) => {
  try {
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const body = JSON.parse(Buffer.concat(chunks));
    if (req.url.endsWith('/chat/completions')) {
      const delta = brainDelta(body);
      res.writeHead(200, {'Content-Type':'text/event-stream'});
      res.end('data: ' + JSON.stringify({choices:[{delta}]}) + '\n\ndata: [DONE]\n\n');
    } else if (req.url.endsWith('/audio/speech')) {
      assert.equal(body.model, 'fixture-speech');
      speechCalls++;
      const sample = fs.readFileSync(path.join(root, 'assets/role-studio/voices/young.mp3'));
      res.writeHead(200, {'Content-Type':'audio/mpeg'});
      res.end(sample);
    } else {
      assert.ok(req.url.endsWith('/images/edits'), 'must use the reference image route: ' + req.url);
      const which = models.indexOf(body.model);
      assert.ok(which >= 0);
      assert.equal(body.prompt, prompt);
      assert.ok(JSON.stringify(body).includes(reference), 'provider received the original reference bytes');
      calls.push(body.model);
      res.writeHead(200, {'Content-Type':'application/json'});
      res.end(JSON.stringify({data:[{b64_json:outputs[which]}]}));
    }
  } catch (error) {
    errors.push(error.message);
    res.writeHead(500); res.end('fixture assertion: ' + error.message);
  }
});
async function main() {
  await new Promise(resolve => provider.listen(0, '127.0.0.1', resolve));
  const baseUrl = 'http://127.0.0.1:' + provider.address().port + '/v1';
  const settings = ['fixture-brain', ...models].map((id, index) => ({
    id, model:id, enabled:true, name: index ? modelNames[index - 1] : '测试文本模型',
    type:index ? 't2i' : 'i2t', usages:[index ? 't2i' : 'text'], authMode:'none', baseUrl,
    imageTransport:'json-image-edits', imageTaskMode:'sync',
  }));
  settings.push({id:'fixture-speech', model:'fixture-speech', name:'本地配音测试模型',
    type:'tts', usages:['tts'], authMode:'none', baseUrl, enabled:true});
  fs.writeFileSync(path.join(data, 'ai-models.json'), JSON.stringify(settings));
  const server = spawn(path.join(root,'.runtime/python/python.exe'), ['-u', 'server.py', '0'], {
    cwd:root, env:{...process.env, CANVASFLOW_DATA_DIR:data, LOCALAPPDATA:data, PYTHONUTF8:'1'},
    windowsHide:true, stdio:['ignore','pipe','ignore']
  });
  let browser;
  try {
    let origin;
    for await (const line of readline.createInterface({input:server.stdout})) {
      const match = line.match(/running at (http:\/\/127\.0\.0\.1:\d+)/);
      if (match) {origin = match[1]; break;}
    }
    assert.ok(origin, 'fixture app started');
    browser = await chromium.launch({executablePath:path.join(root,
      '.runtime/openfilm-browser/chromium_headless_shell-1228/chrome-headless-shell-win64/chrome-headless-shell.exe')});
    const context = await browser.newContext({
      extraHTTPHeaders:accessFor(root, data, origin).headers, viewport:{width:1600,height:1000}, reducedMotion:'reduce'
    });
    await context.addInitScript(expectedOrigin => {
      if (location.origin === expectedOrigin) {
        localStorage.setItem('canvasflow-startup-animation', '{"enabled":false}');
      }
    }, origin);
    context.setDefaultTimeout(18000);
    context.on('page', opened => opened.on('pageerror', error => errors.push(error.message)));
    const page = await context.newPage();
    await context.route('**/*', route => {
      const url = new URL(route.request().url());
      if (url.origin !== origin) return route.abort();
      if (url.pathname === '/api/agent/community-skills') return route.fulfill({json:{skills:[]}});
      if (url.pathname === '/api/agent/chat') chats.push(route.request().postDataJSON());
      return route.continue();
    });
    const create = async nodes => (await (await context.request.post(origin + '/api/projects', {
      data:{projectName:'单入口模型对比', nodes, edges:[]}
    })).json()).project;
    const start = await create([]);
    await page.goto(origin + '/?project=' + start.id);
    await page.locator('[data-view=agent-hub]').click();
    await page.getByRole('button',{name:'添加附件',exact:true}).click();
    const opening = page.waitForEvent('filechooser');
    await page.locator('.cah-popover-attach button').filter({hasText:'本地上传'}).click();
    await (await opening).setFiles({name:'参考原图.png',mimeType:'image/png',buffer:Buffer.from(reference,'base64')});
    await page.locator('.cah-attachment').waitFor();
    await page.getByRole('button',{name:'智能生成',exact:true}).click();
    await page.locator('.cah-popover-gen button').filter({hasText:'自动生成'}).click();
    const request = '请用图片模型甲和图片模型乙使用同一参考图和提示词，分别生成一张，汇总结果。';
    await page.getByRole('textbox',{name:'描述你的创作灵感'}).fill(request);
    await page.getByRole('button',{name:'开始工作流',exact:true}).click();

    async function verify(entry, initialNodes) {
      await page.getByText('两个模型的版画已分别放入画布。', {exact:false}).last().waitFor();
      const projectId = new URL(page.url()).searchParams.get('project');
      const posted = chats.find(item => item.canvas.projectId === projectId && !item.resume);
      const ref = posted.canvas.nodes.find(n => n.title === '参考原图.png');
      assert.ok(posted.canvas.images[ref.id].startsWith('/media/'));
      assert.equal(chats.filter(item => item.canvas.projectId === projectId && !item.resume).length, 1);
      if (initialNodes > 3) assert.equal(Object.keys(posted.canvas.images).length, initialNodes);
      let saved;
      for(let attempt = 0; attempt < 60; attempt++) {
        saved = (await (await context.request.get(origin + '/api/projects/' + projectId)).json()).project;
        if (saved?.edges?.length === 2 && models.every(id => saved.nodes.some(node => node.modelId === id))) break;
        await new Promise(resolve => setTimeout(resolve, 120));
      }
      assert.equal(saved.nodes.length, initialNodes + 2);
      assert.equal(saved.edges.length, 2);
      const rows = models.map((id, i) => {
        const row = saved.nodes.find(n => n.modelId === id);
        assert.ok(row.title.includes(modelNames[i]));
        assert.equal(row.modelName, modelNames[i]);
        assert.equal(row.mediaPrompt, prompt);
        assert.ok(row.previewMedia, 'output persisted as server media');
        assert.ok(saved.edges.some(e => e.source === ref.id && e.target === row.id));
        return row;
      });
      assert.equal(rows[0].top,rows[1].top);
      assert.ok(rows[1].left > rows[0].left);
      assert.notEqual(rows[0].previewMedia,rows[1].previewMedia);
      await page.reload();
      for (const row of rows) {
        const card = page.locator('.image-node[data-node-id="' + row.id + '"]');
        await card.locator('.has-image').waitFor();
        assert.equal(await card.getAttribute('data-model-id'),row.modelId);
        assert.equal(await card.getAttribute('data-model-name'),row.modelName);
        assert.equal(await card.getAttribute('data-media-prompt'),prompt);
      }
      console.log(entry + ': 2 model-labelled image outputs, 2 reference edges, distinct media, horizontal layout and reload passed');
      return posted.canvas.images[ref.id];
    }
    const handle = await verify('Agent 首页', 1);
    const nodes = Array.from({length:5}, (_, i) => ({
      type:'image', id:'ref-' + i, title:i === 4 ? '参考原图.png' : '其他素材 ' + i,
      titleCustom:true, previewMedia:handle, left:60 + 380 * i, top:50
    }));
    const canvas = await create(nodes);
    await page.goto(origin + '/?project=' + canvas.id);
    await page.locator('.image-node[data-node-id=ref-4]').waitFor({state:'attached'});
    await page.locator('#agentOrb').click();
    await page.locator('#agentGenBtn').click();
    await page.locator('#agentGenMenu button').filter({hasText:'智能生成'}).click();
    await page.locator('#agentInput').fill(request);
    await page.locator('#agentInput').press('Enter');
    for (const [i, index] of [0, 1, 0].entries()) {
      const card = page.locator('.agent-ask').nth(i);
      await card.waitFor();
      const contents = await card.innerText();
      assert.ok(contents.includes(modelNames[index]) || contents.includes(models[index]), contents);
      assert.ok(contents.includes('参考原图.png'));
      assert.equal(calls.length, 2 + Math.min(i, 2));
      await card.getByRole('button', {name:/确认生成/}).click();
    }
    await verify('普通画布', 5);
    assert.deepEqual(calls,[...models,...models]);
    const audioProject = await create([]);
    await page.goto(origin + '/?project=' + audioProject.id);
    await page.locator('#agentOrb').click();
    await page.locator('#agentInput').fill('本地配音测试');
    await page.locator('#agentInput').press('Enter');
    await page.locator('.agent-ask').getByRole('button',{name:/确认生成/}).click();
    const audio = page.locator('.audio-node[data-applied-generation-job-id][data-audio-url^="/media/"]');
    await audio.waitFor();
    const id = await audio.getAttribute('data-applied-generation-job-id');
    assert.equal(await audio.getAttribute('data-generation-job-id'), id);
    assert.equal(await audio.getAttribute('data-model-id'), 'fixture-speech');
    await page.reload();
    await audio.waitFor();
    assert.equal(await audio.getAttribute('data-applied-generation-job-id'), id);
    assert.equal(await audio.getAttribute('data-model-name'), '本地配音测试模型');
    assert.equal(speechCalls, 1);
    console.log('音频回执: real local task completed, linked playable fixture audio and persisted the model/job after reload');
    const production = await create([]);
    await page.goto(origin + '/?project=' + production.id);
    await page.locator('#agentOrb').click();
    await page.locator('#agentInput').fill('场景与分镜验收');
    await page.locator('#agentInput').press('Enter');
    await page.getByText(/场景与分镜已编排/).last().waitFor();
    const script = page.locator('.flow-node[data-node=script]');
    const director = page.locator('.flow-node[data-node=director]');
    for (const reload of [false, true]) {
      if (reload) {
        await page.waitForFunction(() => document.querySelector('#saveStatus')?.textContent.includes('已自动保存'));
        await page.reload();
      }
      await director.waitFor({state:'attached'});
      const scene = JSON.parse(await director.getAttribute('data-director-project'));
      assert.deepEqual(scene.objects.map(o => o.id), ['chair','camera']);
      assert.ok(JSON.parse(await script.getAttribute('data-shots')).some(row => row.description === '镜头掠过座椅' && row.duration === '7s'));
      assert.ok(await script.getAttribute('data-group-id'));
      assert.equal(await script.getAttribute('data-group-id'), await director.getAttribute('data-group-id'));
      assert.ok(await page.getByText('分镜组',{exact:true}).count());
    }
    if (blendId) {
      let job;
      for (let i=0; i<200; i++) {
        job = (await (await context.request.get(origin + '/api/blender/jobs/' + blendId)).json()).job;
        if (['succeeded','failed'].includes(job.status)) break;
        await new Promise(resolve => setTimeout(resolve,300));
      }
      assert.equal(job.status,'succeeded',job.error);
      for (const format of ['glb','blend']) {
        const download = await context.request.get(origin + '/api/blender/jobs/' + blendId + '/download?format=' + format);
        assert.equal(download.status(),200);
        assert.ok((await download.body()).length > 1000);
      }
      await page.locator('#agentOrb').click();
      await page.locator('#agentInput').fill('读取本地模型任务 ' + blendId);
      await page.locator('#agentInput').press('Enter');
      await page.getByText('建模任务完成，工程文件已可下载。',{exact:false}).last().waitFor();
      for (const format of ['GLB','BLEND']) {
        const event = page.waitForEvent('download');
        await page.getByRole('link',{name:'下载 ' + format,exact:true}).click();
        assert.equal((await event).suggestedFilename(), 'CanvasFlow-Model.' + format.toLowerCase());
      }
      console.log('Blender: native local worker completed, both GLB and BLEND downloaded');
    }
    console.log('3D预演、原生分镜和分组: create, apply, read, persist and reload passed');
    const manual = await create([nodes.at(-1)]);
    const previousCallCount = calls.length;
    await page.goto(origin + '/?project=' + manual.id);
    await page.locator('#agentOrb').click();
    await page.locator('#agentGenBtn').click();
    await page.locator('#agentGenMenu button').filter({hasText:'手动生成'}).click();
    await page.locator('#agentInput').fill('手动图片节点验收');
    await page.locator('#agentInput').press('Enter');
    await page.getByText('手动图片节点已准备。',{exact:false}).last().waitFor();
    const image = page.locator('.image-node[data-model-id="' + models[1] + '"]');
    await image.waitFor();
    const imageId = await image.getAttribute('data-node-id');
    let stored;
    for (let i=0; i<100; i++) {
      const project = (await (await context.request.get(origin + '/api/projects/' + manual.id)).json()).project;
      stored = project.nodes.find(n => n.id === imageId);
      if (stored && project.edges.some(e => e.source === nodes.at(-1).id && e.target === imageId)) break;
      await page.waitForTimeout(100);
    }
    assert.equal(stored.mediaPrompt,prompt);
    assert.equal(stored.generationProfile.modelId,models[1]);
    assert.deepEqual(stored.generationProfile.boundMediaSlots,{image:1});
    assert.equal(calls.length,previousCallCount);
    await page.reload();
    await image.locator('.media-preview').click();
    await page.locator('#generateImageBtn').click();
    await image.locator('.has-image').waitFor();
    assert.deepEqual(calls.slice(previousCallCount),[models[1]]);
    console.log('准备并手动运行: refresh preserved model B, exact prompt and original reference bytes');
    assert.deepEqual(errors,[]);
  } finally {
    await browser?.close();
    server.kill();
  }
}
main().catch(error => {console.error(error,errors);process.exitCode=1;}).finally(() => provider.close());
