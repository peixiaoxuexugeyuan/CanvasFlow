const assert = require('node:assert/strict');

async function exerciseScriptStarter(page, origin, access) {
  const headers = access.headers;
  const errors = [];
  const requests = [];
  const model = {id:'script-vision',name:'测试分镜模型',model:'script-vision'};
  const shot = {description:'@阿宁 推开车站的门',duration:5,shotSize:'中景',cameraMove:'推镜',
    lighting:'逆光',dialogueLines:[{type:'line',roleName:'阿宁',text:'到了。'}],
    prompt:'蓝调的车站入口，阿宁握住门把手。',videoPrompt:'随阿宁向前推镜。'};
  const generated = {style:'蓝调写实',assets:[{kind:'character',name:'阿宁',desc:'戴着围巾',referenceImage:1}],
    shots:[shot,{...shot,description:'门后的灯亮起'}]};
  let modelOutput = JSON.stringify(generated);
  let configured = true;
  let pendingReply;
  page.on('pageerror',error => errors.push(error.message));
  await page.route('**/*',route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === '/api/ai/text-models') return route.fulfill({json:{models:configured ? [model] : []}});
    if (url.pathname === '/api/ai/models') return route.fulfill({json:{models:{i2t:configured ? [model] : []}}});
    if (url.pathname === '/api/ai/text-generate') {
      requests.push(route.request().postDataJSON());
      const reply = () => route.fulfill({json:{text:modelOutput}});
      return pendingReply ? pendingReply.then(reply) : reply();
    }
    return route.continue();
  });
  await page.addInitScript(id => {
    localStorage.setItem('canvasflow-startup-animation','{"enabled":false}');
    localStorage.setItem('canvasflow-text-model',id);
  },model.id);
  const stage = page.locator('#canvasStage');
  const scripts = stage.locator('.script-node');
  const panel = page.locator('#scriptPanel');
  const submit = page.locator('#generateScriptBtn');
  const input = page.locator('#promptInput');
  const starters = ['剧本生成分镜脚本','角色生成分镜脚本','自己编写分镜脚本'];
  async function openProject(name, nodes) {
    const response = await page.request.post(origin + '/api/projects',{headers,data:{
      projectName:name,zoom:0.65,nodes,edges:[],
    }});
    assert.ok(response.ok());
    const {project} = await response.json();
    await page.goto(origin + '/?project=' + project.id);
    await stage.waitFor();
    return project.id;
  }
  async function checkStarter(node) {
    for (const name of starters) await node.getByRole('button',{name,exact:true}).waitFor();
  }
  async function incoming(id) {
    return page.evaluate(id => window.CanvasFlowConnections.getEdges().filter(e => e.target === id).map(e => e.source),id);
  }
  async function waitSaved(id, predicate) {
    const deadline = Date.now() + 10000;
    do {
      const response = await page.request.get(origin + '/api/projects/' + id,{headers});
      const {project} = await response.json();
      if (predicate(project)) return project;
      await new Promise(resolve => setTimeout(resolve,100));
    } while (Date.now() < deadline);
    assert.fail('Script inputs or results were not persisted');
  }
  const blank = {id:'script',type:'script',title:'分镜脚本',left:260,top:100};
  const legacy = {id:'previous',type:'script',title:'已有分镜',left:90,top:70,
    shots:JSON.stringify([{id:'existing',description:'原有镜头',duration:'5s'}])};
  const manualProject = await openProject('手写脚本测试',[legacy]);
  const previous = stage.locator('[data-node-id="previous"]');
  await previous.locator('[data-media-action="script-open"]').waitFor();
  await page.locator('#addNodeBtn').click();
  await page.locator('[data-add="script"]').click();
  const manual = scripts.filter({has:page.locator('[data-media-action="script-manual"]')}).last();
  await checkStarter(manual);
  await manual.getByRole('button',{name:starters[2],exact:true}).click();
  await panel.locator('[data-script-row]').waitFor();
  assert.equal(await panel.locator('[data-script-row]').count(),1);
  await panel.locator('[data-script-close]').click();
  await waitSaved(manualProject,p => p.nodes.length === 2 && p.nodes.every(n => JSON.parse(n.shots || '[]').length === 1));
  await page.reload();
  // The saved viewport follows the new script; pan back to the earlier card before opening it.
  await previous.evaluate(node=>{
    const wrap=document.querySelector('#canvasWrap'), bounds=wrap.getBoundingClientRect(), card=node.getBoundingClientRect();
    wrap.dispatchEvent(new WheelEvent('wheel',{deltaX:card.x+card.width/2-bounds.x-bounds.width/2,
      deltaY:card.y+card.height/2-bounds.y-bounds.height/2,bubbles:true,cancelable:true}));
  });
  await previous.locator('[data-media-action="script-open"]').click();
  assert.match(await panel.innerText(),/原有镜头/);
  await panel.locator('[data-script-close]').click();
  assert.equal(requests.length,0);

  for (const [index,mode] of ['story','characters'].entries()) {
    const id = await openProject('生成分镜测试 ' + mode,[blank]);
    const script = stage.locator('[data-node-id="script"]');
    await checkStarter(script);
    await script.getByRole('button',{name:starters[index],exact:true}).click();
    const count = index + 1;
    await page.waitForFunction(count => window.CanvasFlowConnections.getEdges().filter(e => e.target === 'script').length === count,count);
    const sources = await incoming('script');
    await submit.waitFor();
    assert.equal(requests.length,index * 2);
    const source = stage.locator('[data-node-id="' + sources[0] + '"]');
    let seed, characterImages;
    if (mode === 'story') {
      seed = (await source.locator('.node-copy').textContent()).trim();
      assert.ok(seed.length > 50,'The sample story should be editable upstream text');
    } else {
      seed = await input.inputValue();
      assert.ok(seed.trim(),'The character example should prefill a story request');
      const urls = await Promise.all(sources.map(id => stage.locator('[data-node-id="' + id + '"] .image-media-preview')
        .evaluate(async preview => {
          const image = new Image();
          image.src = preview.dataset.previewMedia;
          await image.decode();
          if (image.naturalWidth !== 1280 || image.naturalHeight !== 714) throw Error('Unexpected character reference dimensions');
          return preview.dataset.previewMedia;
        })));
      assert.equal(new Set(urls).size,2);
      assert.ok(urls.every(url => url.startsWith('/media/')));
      characterImages = urls;
      const rich = page.locator('.pm-rich:visible');
      await input.fill('🎬让走入画面');
      await input.evaluate(el => el.setSelectionRange(3,3));
      await input.press('@');
      await page.getByRole('dialog',{name:'引用素材'}).getByRole('button',{name:'角色 2',exact:true}).click();
      await rich.waitFor();
      assert.equal(await rich.locator('.pm-chip').getAttribute('data-id'),sources[1]);
      seed = '🎬让图片 2走入画面';
      assert.equal(await input.inputValue(),seed);
      await waitSaved(id,p => p.nodes.find(n => n.id === 'script')?.mediaPromptMentions?.[0]?.nodeId === sources[1]);
      await page.reload();
      await script.locator('.node-title').click();
      assert.equal(await rich.locator('.pm-chip').getAttribute('data-id'),sources[1]);
      assert.equal(await input.inputValue(),seed);
    }
    modelOutput = '模型返回了不完整的文本';
    await submit.click();
    await page.waitForFunction(() => !document.querySelector('#generateScriptBtn').disabled);
    await page.locator('#toastText').filter({hasText:/返回|重试|格式|解析/}).waitFor();
    assert.equal(JSON.parse(await script.getAttribute('data-shots') || '[]').length,0);
    modelOutput = JSON.stringify(generated);
    await submit.click();
    await page.waitForFunction(() => JSON.parse(document.querySelector('[data-node-id="script"]').dataset.shots || '[]').length === 2);
    const request = requests.at(-1);
    assert.equal(request.modelId,model.id);
    assert.equal(request.purpose,'script_storyboard');
    assert.ok(request.prompt.includes(seed.trim().slice(0,30)));
    assert.equal((request.referenceImages || []).length,mode === 'characters' ? 2 : 0);
    if (characterImages) assert.deepEqual(request.referenceImages,characterImages);
    const saved = await waitSaved(id,p => JSON.parse(p.nodes.find(n => n.id === 'script').shots || '[]').length === 2);
    const stored = saved.nodes.find(n => n.id === 'script');
    assert.equal(stored.scriptStyle,generated.style);
    assert.equal(JSON.parse(stored.scriptAssets)[0].name,'阿宁');
    assert.equal(JSON.parse(stored.shots)[0].videoPrompt,shot.videoPrompt);
    assert.equal(saved.edges.filter(e => e.target === 'script').length,count);
    await page.reload();
    await script.locator('[data-media-action="script-open"]').click();
    assert.equal(await panel.locator('[data-script-row]').count(),2);
    assert.match(await panel.innerText(),/车站的门/);
  }
  configured = false;
  await openProject('自由输入测试',[blank,{id:'note',type:'prompt',title:'其他节点',left:870,top:100}]);
  const direct = stage.locator('[data-node-id="script"]');
  await direct.locator('.node-title').click();
  await input.fill('为末班车的告别设计两个镜头');
  assert.ok(await submit.isDisabled());
  assert.equal(requests.length,4);
  configured = true;
  await page.reload();
  await direct.locator('.node-title').click();
  await input.fill('为末班车的告别设计两个镜头');
  let release;
  pendingReply = new Promise(resolve => { release = resolve; });
  const sent = page.waitForRequest(req => new URL(req.url()).pathname === '/api/ai/text-generate');
  await submit.click();
  assert.match((await sent).postDataJSON().prompt,/末班车的告别/);
  await stage.locator('[data-node-id="note"] .node-title').click();
  release();
  await page.waitForFunction(() => JSON.parse(document.querySelector('[data-node-id="script"]').dataset.shots || '[]').length === 2);
  assert.equal(await stage.locator('[data-node-id="note"]').getAttribute('data-shots'),null);
  const refProject = await openProject('脚本参考图',[blank]);
  await direct.locator('.node-title').click();
  const openRefMenu = async mode => {
    await page.locator('#scriptReferenceBtn').click();
    await page.locator('[data-script-reference="' + mode + '"]').click();
  };
  const files = ['character-1.png','character-2.png'].map(name =>
    require('node:path').resolve(__dirname,'../assets/script-starters',name));
  const chooser = page.waitForEvent('filechooser');
  await openRefMenu('upload');
  await (await chooser).setFiles(files);
  const uploaded = await waitSaved(refProject,p => p.edges.length === 2);
  const images = uploaded.nodes.filter(n => n.type === 'image');
  assert.equal(images.length,2);
  assert.ok(images.every(n => n.previewMedia?.startsWith('/media/') && Number(n.mediaRatio) > 0));
  await openRefMenu('canvas');
  const imageRef = stage.locator('[data-node-id="' + images[0].id + '"] .canvas-ref-overlay');
  await imageRef.click();
  assert.equal((await incoming('script')).length,1);
  await imageRef.click();
  await page.locator('.canvas-ref-banner [aria-label="退出"]').click();
  assert.equal((await incoming('script')).length,2);
  await page.route('**/api/assets', route => route.fulfill({json:{assets:images.map((image,index) =>
    ({kind:'image',id:'library-image-'+index,name:'图库角色 '+index,mediaUrl:image.previewMedia}))}}));
  await openRefMenu('library');
  const library = page.getByRole('dialog',{name:'个人资产库'});
  const confirms = library.locator('[data-confirm]');
  assert.ok(await confirms.isDisabled());
  for (let i=0;i<2;i++) await library.getByRole('button',{name:'图库角色 '+i}).click();
  await confirms.click();
  await library.waitFor({state:'detached'});
  const selected = await waitSaved(refProject,p => p.edges.length === 4);
  assert.equal(selected.nodes.filter(n => n.type === 'image').length,4);
  assert.deepEqual(errors,[]);
}

module.exports = {exerciseScriptStarter};
