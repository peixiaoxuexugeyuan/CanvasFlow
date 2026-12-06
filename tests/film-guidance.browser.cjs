const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { once } = require('node:events');
const path = require('node:path');
const readline = require('node:readline');
const {setTimeout: delay} = require('node:timers/promises');
const { chromium } = require('../tools/openfilm/node_modules/.pnpm/playwright-core@1.61.1/node_modules/playwright-core');
const browserAccess = require('./local-browser-access.cjs');

const root = path.resolve(__dirname, '..');
const button = (parent, name) => parent.getByRole('button', { name, exact: true });
const repetitions = (text, phrase) => text.split(phrase).length - 1;

async function exercise(page, origin, access) {
  const created = await page.request.post(origin + '/api/projects', { headers: access.headers, data: {
    projectName: '影视指导回归', zoom: 0.65,
    imageGenerationSettings: {cameraControl:{enabled:true,camera:'arri_alexa_35'}},
    nodes: [
      { id: 'video', type: 'model', title: '视频镜头', left: 300, top: 100 },
      { id: 'photo', type: 'image', title: '照片镜头', left: 940, top: 100 },
    ], edges: [],
  } });
  assert.ok(created.ok());
  const { project } = await created.json();
  const requests = [];
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === '/api/ai/models') return route.fulfill({ json: { models: {
      video: [{ id: 'qa-video', name: '测试视频', model: 'qa-video' }],
      t2i: [{ id: 'qa-image', name: '测试图像', model: 'qa-image' }],
    } } });
    if (url.pathname === '/api/model-specs') return route.fulfill({ json: { specs: {}, contracts: {} } });
    if (url.pathname === '/api/generate' || url.pathname === '/api/ai/image-generate') {
      requests.push({ path: url.pathname, body: route.request().postDataJSON() });
      return route.fulfill({ status: 422, json: { message: '已捕获测试请求' } });
    }
    return route.continue();
  });
  await page.addInitScript(() => localStorage.setItem('canvasflow-startup-animation', '{"enabled":false}'));
  await page.goto(access.link);
  await page.waitForURL(origin + '/');
  await page.goto(origin + '/?project=' + project.id);

  const row = page.locator('#filmGuidanceRow');
  const toggle = page.locator('#filmGuidanceToggle');
  const target = id => page.locator('#canvasStage [data-node-id="' + id + '"] .node-title');
  const slot = name => row.getByRole('button', { name: new RegExp('^(选择' + name + '$|' + name + ' · )') });
  async function selectNode(id) {
    await target(id).click();
    await toggle.waitFor();
  }
  async function library(name) {
    await slot(name).click();
    const dialog = page.getByRole('dialog', { name, exact: true });
    await dialog.waitFor();
    return dialog;
  }
  async function choose(name, title) {
    const dialog = await library(name);
    await dialog.getByRole('searchbox').fill(title);
    if (!await dialog.locator('.fg-gallery-rail').count()) await button(dialog, title).click();
    await button(dialog, '确定').click();
    await dialog.waitFor({ state: 'detached' });
    await button(row, name + ' · ' + title).waitFor();
  }
  async function openGuideEditor(parent,label,key) {
    await button(parent,'提示词编辑').click();
    const editor = page.getByRole('dialog',{name:label + ' · 提示词编辑',exact:true});
    if (key) {
      const current = editor.locator('.preset-prompt-card.is-current');
      await current.waitFor();
      assert.equal(await current.getAttribute('data-dock-prompt-card'),key);
    }
    return editor;
  }
  async function savePrompts(editor,action) {
    const response = page.waitForResponse(r => new URL(r.url()).pathname === '/api/dock-prompts' && r.request().method() === 'PUT');
    await button(editor,action).click();
    const result = await response;
    assert.equal(result.ok(),true);
    assert.equal(result.request().postDataJSON().partial,true);
    await editor.locator('[data-dock-prompt-save]:enabled').waitFor();
    return result.request().postDataJSON().prompts;
  }
  await selectNode('video');
  await toggle.click();
  assert.deepEqual(await row.evaluate(el => [el.offsetHeight, el.inert, el.getAnimations().length]), [0,true,0]);
  await page.emulateMedia({reducedMotion:'no-preference'});
  const reveal = await row.evaluate(async el => {
    const trigger = document.querySelector('#filmGuidanceToggle');
    const first = el.querySelector('button');
    const startY = trigger.getBoundingClientRect().y;
    trigger.click();
    const animations = el.getAnimations();
    const height = animations.find(animation => animation.transitionProperty === 'height');
    const opacity = animations.find(animation => animation.transitionProperty === 'opacity');
    if (!height || !opacity) throw Error('影视指导展开应同时过渡高度和透明度');
    for (const effect of [height,opacity]) {
      effect.pause();
      effect.currentTime = 80;
    }
    const middle = el.offsetHeight;
    const alpha = Number(getComputedStyle(el).opacity);
    const moved = trigger.getBoundingClientRect().y - startY;
    trigger.click();
    const inertWhileClosing = el.inert;
    void el.offsetHeight;
    trigger.click();
    await Promise.all(el.getAnimations().map(animation => animation.finished));
    return {duration:height.effect.getTiming().duration, middle, alpha, moved, inertWhileClosing,
      open:el.offsetHeight, interactive:!el.inert, retained:el.querySelector('button') === first};
  });
  assert.equal(reveal.duration,160);
  assert.ok(reveal.middle > 0 && reveal.middle < 56 && reveal.alpha > 0 && reveal.alpha < 1);
  assert.ok(Math.abs(reveal.moved - reveal.middle) <= 1);
  assert.ok(reveal.inertWhileClosing && reveal.interactive && reveal.retained);
  assert.equal(reveal.open,56);
  assert.deepEqual(await row.locator('.fg-slot-main').allTextContents(), ['风格','配色','构图','节奏','相机']);

  const catalog = await page.evaluate(() => window.CanvasFlowGuideCatalog);
  assert.deepEqual(Object.fromEntries(Object.entries(catalog).map(([key,items]) => [key,items.length])),
    {composition:12,palette:18,rhythm:9,style:14});
  const assets = [...new Set(Object.values(catalog).flat().flatMap(item => [item.cover, item.preview].filter(Boolean)))];
  for (const name of ['style.png','palette.png','composition.png','rhythm.png','camera.png','viewfinder.webp'])
    assets.push('assets/film-guidance/' + name);
  for (const asset of assets) {
    const media = await page.evaluate(async url => {
      const response = await fetch(url);
      const type = response.headers.get('Content-Type');
      await response.body?.cancel();
      return { status:response.status, type };
    }, asset);
    assert.equal(media.status, 200, asset);
    assert.match(media.type, /^(image|video)\//,asset);
  }
  // Exercise every item at normal motion speed, then cover the reduced-motion path below.
  await page.emulateMedia({reducedMotion:'no-preference'});
  for (const [kind,label] of [['rhythm','节奏'],['style','风格']]) {
    const dialog = await library(label);
    for (let i = 1; i < catalog[kind].length; i++) {
      const next = catalog[kind][i];
      const motion = await dialog.evaluate((root, id) => {
        const slide = Array.from(root.querySelectorAll('.fg-gallery-rail article')).find(node => node.dataset.id === id);
        const before = slide.getBoundingClientRect().x;
        root.querySelector('button[aria-label="下一个"]').click();
        const active = root.querySelector('.is-center');
        return {same:slide === active, movedFrom:before, time:getComputedStyle(active).transitionDuration,
          title:root.querySelector('.fg-caption strong').textContent};
      },next.id);
      assert.equal(motion.same,true);
      assert.match(motion.time,/0\.42s/);
      assert.equal(motion.title,next.name);
      if (i === 1) {
        const position = await dialog.locator('.is-center').evaluate(async node => {
          const running = node.getAnimations();
          const slide = running.find(animation => animation.transitionProperty === 'transform');
          if (!slide) throw Error('画廊切换缺少位移动画');
          await slide.ready;
          slide.pause();
          slide.currentTime = slide.effect.getTiming().duration / 2;
          const middle = node.getBoundingClientRect().x;
          for (const animation of running) animation.finish();
          return [middle,node.getBoundingClientRect().x];
        });
        assert.ok(motion.movedFrom > position[0] && position[0] > position[1], JSON.stringify({kind,motion,position}));
      }
    }
    assert.equal(await button(dialog,'下一个').isDisabled(),true);
    await button(dialog,'取消').click();
  }
  for (const [kind,label] of [['palette','配色'],['composition','构图']]) {
    const dialog = await library(label);
    const names = await dialog.evaluate(root => Array.from(root.querySelectorAll('.fg-pick')).map(btn => {
      btn.click();
      if (!btn.isConnected || btn.getAttribute('aria-pressed') !== 'true') throw Error('选中卡片被替换');
      return btn.getAttribute('aria-label');
    }));
    assert.deepEqual(names,catalog[kind].map(item => item.name));
    await dialog.getByRole('img',{name:'已选' + label + ' · ' + names.at(-1),exact:true}).waitFor();
    await button(dialog,names.at(-1)).click();
    assert.equal(await button(dialog,'确定').isDisabled(),true);
    await button(dialog,'取消').click();
  }
  await slot('相机').click();
  const wheels = page.getByRole('dialog',{name:'相机设置',exact:true});
  for (const label of ['相机','镜头','焦距','光圈']) {
    const value = wheels.getByRole('spinbutton',{name:label,exact:true});
    const max = Number(await value.getAttribute('aria-valuemax'));
    assert.ok(max > 0);
    assert.equal(await button(wheels,'上一个' + label).isDisabled(),true);
    for (let i = 1; i <= max; i++) {
      await value.press('ArrowDown');
      assert.equal(await value.getAttribute('aria-valuenow'),String(i));
    }
    assert.equal(await button(wheels,'下一个' + label).isDisabled(),true);
    assert.equal(await value.locator('.fg-wheel-track').evaluate(track => getComputedStyle(track).transitionDuration),'0.3s');
  }
  await button(wheels,'全部重置').click();
  await button(wheels,'关闭').click();
  await page.emulateMedia({reducedMotion:'reduce'});
  async function assertCreator(details) {
    const author = details.locator('dt').filter({hasText:'创作者'}).locator('+ dd');
    assert.equal(await author.innerText(),'CanvasFlow');
    assert.equal(await author.locator('.brand-orb[aria-hidden=true]').count(),1);
  }
  let dialog = await library('节奏');
  await button(dialog,catalog.rhythm[0].name).click();
  const rhythmDetail = page.getByRole('dialog',{name:'查看节奏',exact:true});
  await assertCreator(rhythmDetail);
  const rhythmKey = 'rhythm:' + catalog.rhythm[0].id;
  const rhythmEditor = await openGuideEditor(rhythmDetail,'节奏',rhythmKey);
  const rhythmBody = rhythmEditor.locator('[data-dock-prompt-key="' + rhythmKey + '"]');
  assert.equal(await rhythmBody.inputValue(),catalog.rhythm[0].prompt);
  await rhythmBody.fill('关闭前未保存的节奏');
  await button(rhythmEditor,'关闭').click();
  await button(rhythmDetail,'关闭').click();
  // Inspect the composited pixels. A video can advance its playback clock while
  // the embedded browser paints a flat grey surface in this transformed card.
  async function captureRhythmFrame(slide) {
    const image = slide.locator('.fg-thumb img');
    await image.evaluate(img => img.decode());
    const bounds = await image.boundingBox();
    const clip = {x:Math.round(bounds.x + bounds.width / 2 - 48),y:Math.round(bounds.y + bounds.height / 2 - 32),width:96,height:64};
    const png = await page.screenshot({clip});
    const contrast = await page.evaluate(async encoded => {
      const bytes = Uint8Array.from(atob(encoded),c => c.charCodeAt(0));
      const bitmap = await createImageBitmap(new Blob([bytes],{type:'image/png'}));
      const ctx = new OffscreenCanvas(bitmap.width,bitmap.height).getContext('2d');
      ctx.drawImage(bitmap,0,0);
      const {data} = ctx.getImageData(0,0,bitmap.width,bitmap.height);
      bitmap.close();
      const shades = new Set();
      for (let i=0;i<data.length;i+=4) shades.add((data[i] << 16) | (data[i+1] << 8) | data[i+2]);
      return shades.size;
    },png.toString('base64'));
    assert.ok(contrast > 20,'节奏中央预览未绘制有效画面');
    return png;
  }
  for (const [i,item] of catalog.rhythm.entries()) {
    const center = dialog.locator('.is-center');
    assert.equal(await center.getAttribute('data-id'),item.id);
    const before = await captureRhythmFrame(center);
    await delay(200);
    const after = await captureRhythmFrame(center);
    assert.ok(!before.equals(after),'节奏预览未播放 · ' + item.name);
    if (i < catalog.rhythm.length - 1) await button(dialog,'下一个').click();
  }
  await button(dialog,'取消').click();
  dialog = await library('节奏');
  await button(dialog,'下一个').click();
  assert.equal(await dialog.locator('.fg-caption strong').textContent(),catalog.rhythm[1].name);
  const area = await dialog.locator('.is-center .fg-pick').boundingBox();
  const x = area.x + area.width / 2, y = area.y + area.height / 2;
  async function dragBy(pixels) {
    await page.mouse.move(x,y); await page.mouse.down();
    await page.mouse.move(x + pixels,y,{steps:4}); await page.mouse.up();
  }
  await dragBy(45);
  assert.equal(await dialog.locator('.fg-caption strong').textContent(),catalog.rhythm[1].name);
  await dragBy(-130);
  assert.equal(await dialog.locator('.fg-caption strong').textContent(),catalog.rhythm[2].name);
  await page.mouse.wheel(-50,0);
  await dialog.locator('.fg-caption strong').filter({hasText:catalog.rhythm[1].name}).waitFor();
  assert.equal(await dialog.locator('.is-center').evaluate(node => getComputedStyle(node).transitionDuration),'0s');
  await button(dialog,'视图').click();
  await button(dialog,'宫格').click();
  assert.equal(await dialog.locator('.fg-card').count(),9);
  await button(dialog,'取消').click();
  dialog = await library('节奏');
  assert.equal(await dialog.locator('.fg-card').count(),9);
  await button(dialog,'视图').click();
  await button(dialog,'画廊').click();
  await button(dialog,'取消').click();
  dialog = await library('风格');
  await dialog.getByRole('searchbox').fill(catalog.style[0].name);
  await dialog.locator('.fg-card').first().hover();
  await button(dialog, '收藏').click();
  await dialog.getByRole('tab', { name: '我的风格' }).click();
  await button(dialog, catalog.style[0].name).waitFor();
  await dialog.locator('.fg-card').first().hover();
  await button(dialog, '查看风格').click();
  const detail = page.getByRole('dialog', {name:'查看风格', exact:true});
  await assertCreator(detail);
  const styleEditor = await openGuideEditor(detail,'风格','style:' + catalog.style[0].id);
  await button(styleEditor,'关闭').click();
  await detail.getByText(catalog.style[0].prompt, {exact:true}).waitFor();
  await button(detail, '确定').click();
  await dialog.waitFor({state:'detached'});
  await choose('风格', catalog.style[1].name);
  assert.equal(await page.locator('.film-guidance-source').count(),0);
  assert.equal(await page.locator('#canvasStage .flow-node').count(),2);
  await choose('构图', catalog.composition[0].name);
  await button(row, '清除构图').click();
  assert.equal(await page.locator('.film-guidance-source[data-film-kind=composition]').count(), 0);
  await choose('构图', catalog.composition[1].name);
  await choose('节奏', catalog.rhythm[0].name);
  await choose('配色', catalog.palette[0].name);

  await slot('相机').click();
  const camera = page.getByRole('dialog', {name:'相机设置', exact:true});
  assert.equal(await camera.getByRole('spinbutton').count(), 4);
  await button(camera, '下一个相机').click();
  assert.equal(await camera.getByRole('spinbutton', {name:'相机', exact:true}).getAttribute('aria-valuetext'), 'Sony Venice');
  await button(camera, '确认').click();
  await button(row, '清除相机').waitFor();
  const videoTitle = slot('相机');
  assert.match(await videoTitle.textContent(), /Sony Venice/);
  await videoTitle.hover();
  const tooltip = page.getByRole('tooltip');
  await tooltip.waitFor();
  assert.match(await tooltip.textContent(), /Sony Venice/);
  assert.equal(await tooltip.locator(':scope > div').count(),4);
  assert.notEqual(await tooltip.evaluate(el => getComputedStyle(el).backgroundColor),'rgba(0, 0, 0, 0)');
  await slot('节奏').hover();
  await tooltip.locator('img').waitFor();
  assert.match(await tooltip.locator('img').getAttribute('src'),/rhythm-.*\.webp$/);
  await page.mouse.move(1,1);
  await tooltip.waitFor({state:'detached'});
  await selectNode('photo');
  assert.equal(await slot('节奏').count(), 0);
  assert.equal(await page.locator('#cameraControlBtn').count(), 0);
  assert.equal(await slot('相机').count(), 1);
  await page.locator('#sidebarSettingsBtn').click();
  await page.locator('[data-settings-tab="modelRegistry"]').click();
  const specTabs = page.locator('#specRoot [data-spec-kind]');
  await specTabs.first().waitFor();
  assert.deepEqual(await specTabs.allTextContents(), ['音频规格','视频规格','图片规格']);
  for (const kind of ['video','image','audio']) {
    await page.locator('#specRoot [data-spec-kind="' + kind + '"]').click();
    assert.equal(await page.locator('#specRoot [data-spec-kind].is-active').getAttribute('data-spec-kind'),kind);
  }
  await page.locator('#settingsClose').click();
  assert.equal(await row.locator('.fg-slot.has-value').count(), 0);
  await choose('配色', catalog.palette[1].name);
  dialog = await library('配色');
  await button(dialog, '创建配色').click();
  const custom = page.getByRole('dialog', {name:'创建配色', exact:true});
  await custom.getByLabel('配色名称').fill('测试专用色板');
  await custom.getByRole('tab', {name:'自定义色板'}).click();
  await button(custom, '保存色板').click();
  await custom.waitFor({state:'detached'});
  assert.equal(await dialog.getByRole('tab', {name:'我的配色'}).getAttribute('aria-selected'), 'true');
  await button(dialog, '确定').click();
  await button(row, '配色 · 测试专用色板').waitFor();
  dialog = await library('配色');
  await dialog.getByRole('tab',{name:'我的配色'}).click();
  const customEditor = await openGuideEditor(dialog,'配色');
  assert.equal(await customEditor.locator('.is-current header strong').textContent(),'测试专用色板');
  const customPrompt = '车站海报用青铜与朱砂配色。';
  await customEditor.locator('.is-current textarea').fill(customPrompt);
  await savePrompts(customEditor,'保存修改');
  await button(customEditor,'关闭').click();
  await button(dialog,'关闭').click();
  await selectNode('video');
  assert.equal(await row.locator('.fg-slot.has-value').count(), 5);

  const changes = [
    ['风格','style:' + catalog.style[1].id,catalog.style[1].prompt,'画面沿用银盐分层颗粒。'],
    ['配色','palette:' + catalog.palette[0].id,catalog.palette[0].prompt,'高光使用暖杏色。'],
    ['构图','composition:' + catalog.composition[1].id,catalog.composition[1].prompt,'将消失点放在左下角。'],
    ['节奏',rhythmKey,catalog.rhythm[0].prompt,'连续拉镜头至远景。'],
    ['相机','camera:camera:sony_venice',null,'模拟测试机身的传感器响应。'],
  ];
  for (const [label,key,original,replacement] of changes) {
    await slot(label).click();
    const parent = page.getByRole('dialog',{name:label === '相机' ? '相机设置' : label,exact:true});
    const editor = await openGuideEditor(parent,label,key);
    const area = editor.locator('[data-dock-prompt-key="' + key + '"]');
    if (label === '相机') {
      assert.deepEqual(await editor.getByRole('tab').allTextContents(), ['相机','镜头','焦距','光圈']);
      assert.match(await area.inputValue(),/clean digital look/);
    } else {
      assert.equal(await area.inputValue(),original);
    }
    await area.fill(replacement);
    const submitted = await savePrompts(editor,'保存修改');
    assert.deepEqual(Object.keys(submitted),['filmGuidance']);
    assert.deepEqual(submitted.filmGuidance,{[key]:replacement});
    assert.equal(await area.inputValue(),replacement);
    if (label === '构图') {
      await savePrompts(editor,'恢复默认');
      assert.equal(await area.inputValue(),original);
    }
    if (label === '相机') {
      await editor.getByRole('tab',{name:'镜头',exact:true}).click();
      const lens = editor.locator('[data-dock-prompt-key="camera:lens:cooke_s4"]');
      const defaultLens = await lens.inputValue();
      const draftLens = '测试镜头柔化的散景。';
      await lens.fill(draftLens);
      await editor.getByRole('tab',{name:'焦距',exact:true}).click();
      assert.ok((await editor.locator('[data-dock-prompt-key^="camera:focal:"]').count()) > 0);
      await editor.getByRole('tab',{name:'光圈',exact:true}).click();
      assert.ok((await editor.locator('[data-dock-prompt-key^="camera:aperture:"]').count()) > 0);
      await editor.getByRole('tab',{name:'镜头',exact:true}).click();
      assert.equal(await lens.inputValue(),draftLens);
      await savePrompts(editor,'保存修改');
      await savePrompts(editor,'恢复默认');
      assert.equal(await lens.inputValue(),defaultLens);
      await editor.getByRole('tab',{name:'相机',exact:true}).click();
      assert.equal(await area.inputValue(),replacement);
    }
    await button(editor,'关闭').click();
    await button(parent,'关闭').click();
  }

  const specs = page.locator('#videoSpecSelectBtn');
  const audioOff = page.locator('[data-vspec-audio="off"]');
  await specs.click();
  await audioOff.click();
  assert.equal(await audioOff.getAttribute('aria-pressed'), 'true');
  await page.locator('#promptInput').click();

  const deadline = Date.now() + 10000;
  let saved;
  do {
    const response = await page.request.get(origin + '/api/projects/' + project.id, {headers:access.headers});
    saved = (await response.json()).project;
    if (saved.generationSettings?.audioPreferenceExplicit && saved.nodes.some(node => node.id === 'photo' && node.styleTone?.palette?.name === '测试专用色板')) break;
    await delay(100);
  } while (Date.now() < deadline);
  assert.ok(saved.nodes.some(node => node.id === 'photo' && node.styleTone?.palette?.name === '测试专用色板'));
  assert.equal(saved.generationSettings.audioPreferenceExplicit, true);
  assert.equal(saved.generationSettings.generateAudio, false);
  assert.equal(saved.nodes.length,2);
  assert.equal(saved.edges.length,0);
  const videoTone = saved.nodes.find(node => node.id === 'video').styleTone;
  assert.deepEqual(Object.fromEntries(Object.entries(videoTone).map(([kind,item]) => [kind,item.id])),
    {filmStyle:catalog.style[1].id,palette:catalog.palette[0].id,composition:catalog.composition[1].id,rhythm:catalog.rhythm[0].id});
  assert.equal(saved.nodes.find(node => node.id === 'video').filmCamera.enabled, true);
  await page.reload();
  await selectNode('video');
  await button(row, '风格 · ' + catalog.style[1].name).waitFor();
  await button(row, '配色 · ' + catalog.palette[0].name).waitFor();
  assert.match(await videoTitle.textContent(), /Sony Venice/);
  dialog = await library('风格');
  const savedStyleEditor = await openGuideEditor(dialog,'风格',changes[0][1]);
  assert.equal(await savedStyleEditor.locator('.is-current textarea').inputValue(),changes[0][3]);
  await button(savedStyleEditor,'关闭').click();
  await dialog.getByRole('tab', {name:'我的风格'}).click();
  await button(dialog, catalog.style[0].name).waitFor();
  await button(dialog, '关闭').click();

  await specs.click();
  assert.equal(await audioOff.getAttribute('aria-pressed'), 'true');
  await page.locator('#promptInput').click();
  await page.locator('#promptInput').fill('镜头跟随列车。');
  const submission = page.waitForResponse(response => new URL(response.url()).pathname === '/api/generate');
  await page.locator('#generateBtn').click();
  await submission;
  assert.equal(requests.length, 1);
  assert.equal(requests[0].body.generationSettings.audioPreferenceExplicit, true);
  assert.equal(requests[0].body.generationSettings.generateAudio, false);
  const prompt = requests[0].body.prompt;
  assert.deepEqual(requests[0].body.styleTone,Object.fromEntries(Object.entries(videoTone).map(([kind,item]) => [kind,{id:item.id}])));
  assert.equal(requests[0].body.cameraControl.camera,'sony_venice');
  assert.equal(repetitions(prompt,'镜头跟随列车。'),1);
  for (const [label,key,original,replacement] of changes) {
    const expected = label === '构图' ? original : replacement;
    assert.equal(repetitions(prompt,expected),1,key);
    assert.ok(!prompt.includes(label === '构图' ? replacement : original || 'clean digital look'),key);
  }
  assert.ok(!prompt.includes(catalog.style[0].prompt) && !prompt.includes(catalog.palette[1].prompt));
  await selectNode('photo');
  await button(row, '配色 · 测试专用色板').waitFor();
  await page.locator('#promptInput').fill('画一张车站海报。');
  const imageSubmission = page.waitForResponse(response => new URL(response.url()).pathname === '/api/ai/image-generate');
  await page.locator('#generateImageBtn').click();
  await imageSubmission;
  assert.equal(requests[1].body.styleTone.palette.id,saved.nodes.find(node => node.id === 'photo').styleTone.palette.id);
  assert.equal(requests[1].body.styleTone.rhythm,undefined);
  assert.equal(repetitions(requests[1].body.prompt,customPrompt),1);
  assert.ok(!requests[1].body.prompt.includes(changes[0][3]));
  assert.equal(requests[1].body.cameraControl,undefined);
  assert.ok(!requests[1].body.prompt.includes('clean digital look') && !requests[1].body.prompt.includes('soft highlights'));
  await selectNode('photo');
  await slot('相机').click();
  const photoCamera = page.getByRole('dialog',{name:'相机设置',exact:true});
  await button(photoCamera,'下一个相机').click();
  await button(photoCamera,'下一个相机').click();
  await button(photoCamera,'确认').click();
  await button(row,'清除相机').waitFor();
  await page.keyboard.press('Escape');
  await target('photo').click();
  await page.keyboard.press('Control+d');
  const duplicate = page.locator('#canvasStage .flow-node[data-node=image]:not([data-node-id=photo])');
  await duplicate.waitFor();
  await duplicate.locator('.node-title').click();
  await button(row,'配色 · 测试专用色板').waitFor();
  assert.match(await slot('相机').textContent(),/Arri Alexa 35/);
  await button(row,'清除相机').click();
  await button(row,'清除配色').click();
  assert.equal(await row.locator('.fg-slot.has-value').count(),0);
  assert.deepEqual(await page.evaluate(() => {
    const bridge = window.CanvasFlowFilmBridge;
    return [bridge.camera('photo').camera,bridge.camera('video').camera,bridge.get('photo').palette.name];
  }),['arri_alexa_35','sony_venice','测试专用色板']);
  assert.deepEqual(errors, []);
}

async function main() {
  const script = [
    'import os, tempfile, json, threading, sys',
    'with tempfile.TemporaryDirectory(prefix="canvasflow-guidance-") as data:',
    '    os.environ.update(CANVASFLOW_DATA_DIR=data, LOCALAPPDATA=data)',
    '    import server',
    '    server.Handler.log_message = lambda *args: None',
    '    httpd = server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler)',
    '    report = httpd.handle_error',
    '    httpd.handle_error = lambda req, addr: None if isinstance(sys.exc_info()[1], ConnectionError) else report(req, addr)',
    '    thread = threading.Thread(target=httpd.serve_forever,daemon=True); thread.start()',
    '    print(json.dumps({"origin":"http://127.0.0.1:"+str(httpd.server_port),"data":data}),flush=True)',
    '    sys.stdin.readline(); httpd.shutdown(); httpd.server_close(); thread.join()',
  ].join('\n');
  const child = spawn(path.join(root,'.runtime/python/python.exe'), ['-u','-c',script],
    {cwd:root, windowsHide:true, stdio:['pipe','pipe','inherit']});
  const exit = once(child, 'exit');
  let browser;
  try {
    let fixture;
    for await (const line of readline.createInterface({input:child.stdout})) {
      if (line.startsWith('{"origin"')) { fixture = JSON.parse(line); break; }
    }
    assert.ok(fixture);
    const access = browserAccess(root, fixture.data, fixture.origin);
    browser = await chromium.launch({executablePath:path.join(root,'.runtime/openfilm-browser/chromium_headless_shell-1228/chrome-headless-shell-win64/chrome-headless-shell.exe')});
    const page = await browser.newPage({viewport:{width:1417,height:881}, reducedMotion:'reduce'});
    page.setDefaultTimeout(10000);
    await exercise(page, fixture.origin, access);
    console.log('Film guidance browser checks passed.');
  } finally { await browser?.close(); child.stdin.end('\n'); await exit; }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
