const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

async function checkDockChipStyles(page, context) {
  await page.mouse.move(1, 1);
  const themes = await page.locator('#promptDock').evaluate(dock => {
    const root = document.documentElement;
    const previous = root.classList.contains('light');
    try {
      return [false, true].map(light => {
        root.classList.toggle('light', light);
        return Array.from(dock.querySelectorAll('.dock-chips .dock-chip'))
          .filter(button => button.getClientRects().length)
          .map(button => {
            const style = getComputedStyle(button);
            button.getAnimations().forEach(animation => animation.finish());
            const {height, borderRadius, paddingInline, fontSize, fontWeight, backgroundColor, color} = style;
            return {name:button.textContent.trim(), style:{height,borderRadius,paddingInline,fontSize,fontWeight,backgroundColor,color}};
          });
      });
    } finally {
      root.classList.toggle('light', previous);
    }
  });
  for (const buttons of themes) {
    const reference = buttons.find(button => button.name === '预设提示词').style;
    for (const button of buttons) assert.deepEqual(button.style, reference, context + ' ' + button.name);
  }
  assert.notEqual(themes[0][0].style.backgroundColor, themes[1][0].style.backgroundColor, context);
}

async function checkPromptToolTargets(page, type, layout) {
  const ids = ['emotionBtn', 'promptPresetBtn'];
  if (type === 'model') ids.unshift('cameraMoveSelectBtn');
  for (const id of ids) {
    const geometry = await page.locator('#' + id).evaluate(button => {
      const {x, y, width, height} = button.getBoundingClientRect();
      const label = button.querySelector('#cameraMoveLabel')?.textContent;
      const hit = [3, width / 2, width - 3].every(dx =>
        button.contains(document.elementFromPoint(x + dx, y + height / 2)));
      return {width, height, label, hit};
    });
    const context = type + ' ' + layout + ' ' + id + ' at ' + page.viewportSize().width + 'px';
    assert.ok(geometry.width > 0 && geometry.height > 0 && geometry.hit, context + ' must be fully clickable');
    if (geometry.label === '运镜') assert.ok(geometry.width < 96, context + ' must fit the two-character label');
  }
}

async function exerciseExpandedDock(page, origin, access) {
  const types = ['prompt', 'image', 'model', 'audio'];
  const upload = await page.request.post(origin + '/api/media', {headers:{
    ...access.headers, 'Content-Type':'image/png', 'X-Media-Type':'image/png', 'X-Media-Name':'reference.png',
  }, data:fs.readFileSync(path.join(__dirname,'../assets/film-guidance/style.png'))});
  assert.ok(upload.ok());
  const media = (await upload.json()).media.url;
  const recording = await page.request.post(origin + '/api/media', {headers:{
    ...access.headers, 'Content-Type':'audio/mpeg', 'X-Media-Type':'audio/mpeg', 'X-Media-Name':'voice.mp3',
  },data:fs.readFileSync(path.join(__dirname,'../assets/role-studio/voices/young.mp3'))});
  assert.ok(recording.ok());
  const audioUrl = (await recording.json()).media.url;
  const result = await page.request.post(origin + '/api/projects', {headers:access.headers, data:{
    projectName:'展开输入框测试', zoom:.55, edges:[{id:'linked',source:'source',target:'rich'}],
    // Give the floating toolbars room above this row of adjacent card titles.
    nodes:[...types.map((type, index) => ({id:type, type, title:type, left:80 + 420 * index, top:170})),
      {id:'source',type:'image',title:'参考图',previewMedia:media,left:80,top:565},
      {id:'recording',type:'audio',title:'配音素材',audioUrl,trackId:'fixture-recording',left:1250,top:565},
      {id:'rich',type:'image',title:'带引用的图片',left:600,top:565,mediaPrompt:'参考 @图片1 之后',
        mediaPromptMentions:[{nodeId:'source',type:'image',index:1,start:3,end:7}]},
    ],
  }});
  assert.ok(result.ok());
  const {project} = await result.json();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === '/api/ai/translate') {
      return route.fulfill({json:{text:'Translated draft', direction:'zh->en'}});
    }
    if (url.pathname === '/api/ai/models') return route.fulfill({json:{models:{
      tts:[{id:'fixture-speech',model:'seed-audio-1.0',name:'测试配音',audioWorkflow:{modes:['speech'],referenceLimit:1},
        audioControls:require('../audio-model-controls.json')['seed-audio-1.0']}],
    }}});
    return route.continue();
  });
  const originalViewport = page.viewportSize();
  await page.setViewportSize({width:1096, height:881});
  await page.goto(origin + '/?project=' + project.id);
  const node = type => page.locator('.flow-node[data-node-id="' + type + '"] .node-title');
  const frame = page.locator('.dock-expanded-frame');
  const editor = page.locator('#promptInput');
  const toggle = page.locator('#dockExpandEditBtn');
  await node('prompt').click();
  await editor.fill('保留当前草稿');
  let receiveTranslation;
  const delayedTranslation = new Promise(resolve => { receiveTranslation = resolve; });
  await page.route('**/api/ai/translate', route => receiveTranslation(route), {times:1});
  await page.locator('#translatePromptBtn').click();
  const delayed = await delayedTranslation;
  await node('image').click();
  await editor.fill('保留当前草稿');
  await delayed.fulfill({json:{text:'Late translation', direction:'zh->en'}});
  await page.waitForFunction(() => !document.querySelector('#translatePromptBtn').disabled);
  assert.equal(await editor.inputValue(), '保留当前草稿');
  for (const type of types) {
    if (type === 'audio') {
      await page.setViewportSize(originalViewport);
      // These fixture nodes overlap. Select the audio card before exercising its exterior title.
      await page.locator('.flow-node[data-node-id="audio"] .audio-media-preview').click({position:{x:75,y:60}});
    }
    await node(type).click();
    await toggle.waitFor();
    assert.equal(await toggle.getAttribute('title'), '展开输入框');
    await checkDockChipStyles(page, type + ' dock');
    if (type !== 'audio') await checkPromptToolTargets(page, type, 'dock');
    const translate = page.getByRole('button',{name:'翻译提示词（中英互译）',exact:true});
    await translate.locator('svg').waitFor();
    await editor.fill('翻译测试');
    await translate.click();
    await page.waitForFunction(() => document.querySelector('#promptInput').value === 'Translated draft');
    await editor.fill(type + ' 草稿');
    await editor.evaluate(input => input.setSelectionRange(1, 3));
    await toggle.click();
    await frame.waitFor();
    assert.equal(await frame.locator('#promptInput').count(), 1);
    await checkDockChipStyles(page, type + ' expanded');
    if (type !== 'audio') {
      await checkPromptToolTargets(page, type, 'expanded');
      await page.setViewportSize({width:550, height:700});
      await checkPromptToolTargets(page, type, 'expanded');
      await page.setViewportSize({width:1096, height:881});
    }
    assert.equal(await editor.evaluate(input => document.activeElement === input), true);
    assert.deepEqual(await editor.evaluate(input => [input.selectionStart,input.selectionEnd]), [1,3]);
    const rect = await frame.boundingBox();
    assert.equal(rect.width, 800);
    assert.equal(rect.height, 600);
    const inputBox = await editor.boundingBox();
    assert.ok(inputBox.height > 300, type + ' input fills expanded editor');
    await editor.fill(type + ' 修改后');
    if (type === 'audio') {
      await frame.locator('#audioModelSelectBtn').click();
      const modelChoices = page.locator('#choiceMenu .choice-option');
      await modelChoices.first().waitFor();
      assert.deepEqual(await modelChoices.locator('.choice-opt-name').allTextContents(), ['测试配音']);
      await modelChoices.first().click();
      const submitted = page.waitForRequest(req =>
        req.method() === 'POST' && new URL(req.url()).pathname === '/api/ai/tts');
      await page.route('**/api/ai/tts', route =>
        route.fulfill({status:422,json:{error:'测试已捕获音频请求'}}), {times:1});
      await frame.locator('#generateAudioBtn').click();
      assert.equal((await submitted).postDataJSON().modelId, 'fixture-speech');
      const language = frame.locator('[data-audio-param="language"]');
      await language.click();
      await page.locator('#audioParameterMenu').waitFor();
      await page.keyboard.press('Escape');
      assert.ok(await frame.isVisible());
      await editor.focus();
      await editor.press('End');
      await page.keyboard.insertText('@');
      const choices = page.getByRole('dialog',{name:'引用素材'});
      await choices.getByRole('button',{name:/音频/}).click();
      await choices.getByRole('button',{name:/配音素材/}).click();
      const rich = frame.locator('.pm-rich:not([hidden])');
      await rich.locator('.pm-chip').waitFor();
      await toggle.click();
      await toggle.click();
      assert.equal(await rich.locator('.pm-chip').count(),1);
      assert.ok(await rich.evaluate(el => el === document.activeElement));
      await rich.press('ControlOrMeta+a');
      await rich.press('Backspace');
      assert.equal(await editor.inputValue(),'');
      await page.context().grantPermissions(['clipboard-read','clipboard-write'],{origin});
      await page.evaluate(() => navigator.clipboard.writeText('@'));
      await editor.focus();
      await editor.press('ControlOrMeta+v');
      await choices.waitFor();
      await page.keyboard.press('Escape');
      assert.ok(await frame.isVisible());
      await editor.fill(type + ' 修改后');
    }
    if (type === 'image') {
      await frame.locator('#imageAspectSelectBtn').click();
      const settings = page.locator('.image-settings-popover');
      await settings.waitFor();
      assert.ok(await settings.evaluate(el => {
        const r = el.getBoundingClientRect();
        return el.contains(document.elementFromPoint(r.x + r.width / 2,r.y + r.height / 2));
      }));
      await page.keyboard.press('Escape');
      await settings.waitFor({state:'detached'});
      assert.ok(await frame.isVisible());
    }
    if (type === 'prompt') {
      const corner = frame.locator('[data-edge="se"]');
      await corner.hover();
      await page.mouse.down();
      await page.mouse.move(rect.x + rect.width + 38, rect.y + rect.height + 22);
      await page.mouse.up();
      const resized = await frame.boundingBox();
      assert.ok(resized.width > 850 && resized.height > 630);
      assert.ok(Math.abs(resized.x + resized.width / 2 - rect.x - rect.width / 2) < 1);
    }
    if (type === 'model') {
      const motion = '从极远景缓慢推进到人物面部特写再环绕';
      await page.evaluate(name => localStorage.setItem('canvasflow:camera-motion-custom',
        JSON.stringify([{id:'custom-motion-test', name, prompt:'推动镜头'}])), motion);
      await frame.locator('#cameraMoveSelectBtn').click();
      const gallery = page.getByRole('dialog', {name:'运镜广场'});
      await gallery.getByRole('tab', {name:'我的运镜'}).click();
      await gallery.locator('[data-motion-id="custom-motion-test"]').click();
      assert.equal(await frame.locator('#cameraMoveLabel').textContent(), motion);
      await checkPromptToolTargets(page, type, 'expanded with selected motion');
      await page.setViewportSize({width:550, height:700});
      await checkPromptToolTargets(page, type, 'expanded with selected motion');
      await page.setViewportSize({width:1096, height:881});
      await editor.fill(type + ' 修改后');
      const advanced = frame.getByRole('button', {name:'高级参数', exact:true});
      assert.ok(await advanced.locator('use').evaluate(icon => icon.getBBox().width > 0));
      await advanced.click();
      const settings = frame.getByRole('region', {name:'视频高级参数'});
      assert.equal(await advanced.getAttribute('aria-expanded'), 'true');
      await settings.getByLabel('随机种子').fill('1234');
      await settings.getByRole('button', {name:'高', exact:true}).click();
      await settings.getByLabel('负面提示词').fill('避免水印');
      await page.keyboard.press('Escape');
      assert.equal(await advanced.getAttribute('aria-expanded'), 'false');
      assert.ok(await frame.isVisible());
      await page.mouse.click(5,5);
    }
    else if (type === 'audio') await page.keyboard.press('Escape');
    else await toggle.click();
    await frame.waitFor({state:'detached'});
    assert.equal(await editor.inputValue(), type + ' 修改后');
    if (type === 'model') {
      await checkPromptToolTargets(page, type, 'dock with selected motion');
      const advanced = page.getByRole('button', {name:'高级参数', exact:true});
      await advanced.click();
      const settings = page.getByRole('region', {name:'视频高级参数'});
      assert.equal(await settings.getByLabel('随机种子').inputValue(), '1234');
      assert.equal(await settings.locator('[data-motion].active').textContent(), '高');
      assert.equal(await settings.getByLabel('负面提示词').inputValue(), '避免水印');
      await advanced.click();
      assert.equal(await advanced.getAttribute('aria-expanded'), 'false');
    }
    if (type === 'audio') {
      await page.emulateMedia({reducedMotion:'no-preference'});
      for (const open of [true,false]) {
        const transition = await toggle.evaluate((button, opening) => {
          const dock = document.querySelector('#promptDock');
          const bounds = el => {
            const {x,y,width,height} = el.getBoundingClientRect();
            return [x,y,width,height];
          };
          const previous = bounds(dock);
          button.click();
          const surface = opening ? dock.parentElement : dock;
          const motion = surface.getAnimations().find(a => a.id === 'expand-input');
          if (!motion) return null;
          motion.pause();
          motion.currentTime = 0;
          const first = bounds(surface);
          motion.currentTime = 100;
          const middle = bounds(surface);
          motion.finish();
          return {duration:motion.effect.getTiming().duration,previous,first,middle,last:bounds(surface)};
        },open);
        assert.ok(transition, 'audio editor animates on ' + (open ? 'opening' : 'closing'));
        assert.equal(transition.duration,500);
        transition.first.forEach((value,i) => assert.ok(Math.abs(value - transition.previous[i]) < 1,
          'audio transition starts at the previous bounds'));
        const heights = [transition.first[3],transition.middle[3],transition.last[3]];
        assert.ok(open ? heights[0] < heights[1] && heights[1] < heights[2]
          : heights[0] > heights[1] && heights[1] > heights[2]);
      }
      await page.emulateMedia({reducedMotion:'reduce'});
      await toggle.click();
      assert.equal(await frame.evaluate(el => el.getAnimations().some(a => a.id === 'expand-input')),false);
      await toggle.click();
      assert.equal(await page.locator('#promptDock').evaluate(el => el.getAnimations().some(a => a.id === 'expand-input')),false);
    }
  }
  await node('prompt').click();
  await toggle.click();
  assert.ok((await frame.boundingBox()).width > 850);
  await page.setViewportSize({width:620,height:480});
  const narrow = await frame.boundingBox();
  assert.ok(narrow.width <= 559 && narrow.height <= 432);
  await toggle.click();
  await frame.waitFor({state:'detached'});
  await page.setViewportSize({width:1417,height:881});
  const projectUrl = origin + '/api/projects/' + project.id;
  async function hasSavedSize() {
    const response = await page.request.get(projectUrl,{headers:access.headers});
    return (await response.json()).project.nodes.find(n => n.id === 'prompt').expandedGeneratorWidth > 850;
  }
  const deadline = Date.now() + 10000;
  while (!await hasSavedSize() && Date.now() < deadline) await new Promise(resolve => setTimeout(resolve,100));
  assert.ok(await hasSavedSize(), 'resized dimensions reached the project store');
  await page.reload();
  await node('rich').click();
  const rich = page.locator('.pm-rich:not([hidden])');
  await rich.waitFor();
  await rich.evaluate(el => {
    el.focus();
    const text = el.lastChild;
    getSelection().setBaseAndExtent(text, 1, text, 2);
  });
  await toggle.click();
  assert.equal(await rich.evaluate(el => document.activeElement === el && getSelection().toString() === '之'), true);
  assert.ok((await rich.boundingBox()).height > 300);
  await rich.locator('.pm-chip').click();
  await page.getByRole('dialog',{name:'引用素材'}).waitFor();
  await page.keyboard.press('Escape');
  assert.ok(await frame.isVisible());
  await toggle.click();
  await frame.waitFor({state:'detached'});
  assert.equal(await rich.locator('.pm-chip').count(), 1);
  await node('prompt').click();
  await page.emulateMedia({reducedMotion:'no-preference'});
  await toggle.click();
  const timing = await frame.evaluate(async el => {
    const opening = el.getAnimations().find(a => a.id === 'expand-input');
    if (!opening) return 0;
    const duration = opening.effect.getTiming().duration;
    await opening.finished;
    return duration;
  });
  assert.equal(timing,500);
  assert.ok((await frame.boundingBox()).width > 850, 'node resize survives a project reload');
  await toggle.click();
  await page.emulateMedia({reducedMotion:'reduce'});
  assert.deepEqual(errors,[]);
}

module.exports = {exerciseExpandedDock};
