const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const readline = require('node:readline');
const {chromium} = require('../tools/openfilm/node_modules/.pnpm/playwright-core@1.61.1/node_modules/playwright-core');
const browserAccess = require('./local-browser-access.cjs');

const root = path.resolve(__dirname, '..');
const button = (parent, name) => parent.getByRole('button', {name, exact:true});

async function checkMentionTypography(page, target) {
  const input = page.locator('#promptInput');
  const rich = page.locator('.pm-rich:visible');
  const toggle = page.locator('#dockExpandEditBtn');
  const typography = el => {
    const {fontFamily,fontSize,fontWeight,lineHeight} = getComputedStyle(el);
    return {fontFamily,fontSize,fontWeight,lineHeight};
  };
  await input.press('ControlOrMeta+End');
  await input.press('@');
  await page.getByRole('dialog',{name:'引用素材'}).getByRole('button',{name:'来源图片',exact:true}).click();
  for (const layout of ['收起','展开']) {
    if (layout === '展开') await toggle.click();
    const plain = await input.evaluate(typography);
    const body = await rich.evaluate(typography);
    const chip = await rich.locator('.pm-label').evaluate(typography);
    assert.deepEqual(body,plain,target + ' ' + layout + ' — inserting a mention preserves the prompt typography');
    for (const key of ['fontFamily','fontSize','fontWeight']) {
      assert.equal(chip[key],plain[key],target + ' ' + layout + ' — reference label ' + key);
    }
  }
  await toggle.click();
  await rich.press('ControlOrMeta+End');
  await rich.press('Backspace');
}

async function exercise(page, origin, access) {
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  async function uploadAsset(assetPath,mime) {
    const data = fs.readFileSync(path.join(root,'assets',assetPath));
    const upload = await page.request.post(origin + '/api/media', {headers:{
      ...access.headers, 'Content-Type':mime, 'X-Media-Type':mime, 'X-Media-Name':path.basename(assetPath),
    }, data});
    assert.ok(upload.ok(), await upload.text());
    return (await upload.json()).media.url;
  }
  const referenceUrl = await uploadAsset('film-guidance/style.png','image/png');
  const secondUrl = await uploadAsset('film-guidance/palette.png','image/png');
  const audioUrl = await uploadAsset('role-studio/voices/young.mp3','audio/mpeg');
  const videoUrl = await uploadAsset('film-guidance/rhythm-01.webm','video/webm');
  const create = await page.request.post(origin + '/api/projects', {headers:access.headers, data:{
    projectName:'画布参考测试', zoom:0.52, groups:[{id:'samples',name:'样本组'}],
    nodes:[
      {id:'source',type:'image',title:'来源图片',groupId:'samples',previewMedia:referenceUrl,left:80,top:90},
      {id:'second',type:'image',title:'另一张图',groupId:'samples',previewMedia:secondUrl,left:600,top:90},
      {id:'note',type:'prompt',title:'文本',copy:'雪中车站',left:1100,top:90},
      {id:'image',type:'image',title:'待生成图片',left:80,top:490},
      {id:'video',type:'model',title:'待生成视频',left:600,top:490},
      {id:'audio',type:'audio',title:'参考声音',audioUrl,trackId:'test-track',left:1100,top:490},
      {id:'clip',type:'output',title:'参考片段',videoUrl,jobStatus:'completed',left:80,top:1000},
      {id:'caption',type:'prompt',title:'场景说明',copy:'天色已晚',left:600,top:1000},
    ], edges:[],
  }});
  assert.ok(create.ok());
  const {project} = await create.json();
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === '/api/ai/models') return route.fulfill({json:{models:{
      video:[
        {id:'fixture-video',model:'fixture-video',name:'测试视频',videoLocalReferences:true},
        {id:'url-video',model:'url-video',name:'远程参考模型',videoLocalReferences:false},
      ],
      t2i:[{id:'fixture-image',model:'fixture-image',name:'测试图片'}],
      i2t:[{id:'fixture-text',model:'fixture-text',name:'测试图文模型'}],
    }}});
    if (url.pathname === '/api/ai/text-models') return route.fulfill({json:{models:[
      {id:'fixture-text',name:'测试图文模型'}, {id:'text-only',name:'纯文本模型'},
    ]}});
    if (url.pathname === '/api/ai/text-generate') return route.fulfill({json:{text:'雪中车站'}});
    if (url.pathname === '/api/model-specs') return route.fulfill({json:{specs:{},contracts:{}}});
    if (['/api/generate','/api/ai/image-generate'].includes(url.pathname)) {
      return route.fulfill({status:422,json:{error:'隔离测试已捕获请求'}});
    }
    return route.continue();
  });
  await page.addInitScript(() => localStorage.setItem('canvasflow-startup-animation','{"enabled":false}'));
  await page.goto(access.link);
  await page.waitForURL(origin + '/');
  await page.goto(origin + '/?project=' + project.id);

  const node = id => page.locator('#canvasStage [data-node-id="' + id + '"]');
  const entry = button(page.locator('#promptDock'), '画布参考');
  const edges = () => page.evaluate(() => window.CanvasFlowConnections.getEdges().map(({source,target}) => [source,target]));
  const pick = id => node(id).getByRole('button',{name:/^(选择|取消选择)\s/});
  const group = page.locator('.group-frame[data-group-id="samples"]').getByRole('button',{name:/^(选择整组|取消整组选择)/});
  const picked = async target => (await edges()).filter(([,id]) => id === target).map(([source]) => source);
  const banner = page.locator('.canvas-ref-banner');
  const exit = button(banner,'退出');
  await node('note').locator('.node-title').click();
  const selectTextModel = async id => {
    await page.locator('#textModelSelectBtn').click();
    await page.locator('[data-text-model="' + id + '"]').click();
  };
  await selectTextModel('text-only');
  await entry.click();
  assert.equal(await pick('source').getAttribute('aria-disabled'),'true');
  assert.equal(await pick('caption').getAttribute('aria-disabled'),'false');
  await exit.click();
  await selectTextModel('fixture-text');
  await page.locator('#promptInput').fill('描述参考图片里的车站');
  await entry.click();
  assert.equal(await pick('note').count(),0);
  for (const id of ['clip','audio']) assert.equal(await pick(id).getAttribute('aria-disabled'),'true');
  await pick('source').click();
  await pick('caption').click();
  await exit.click();
  assert.deepEqual(await picked('note'),['source','caption']);
  assert.equal(await page.locator('#dockRefs .dock-ref.is-linked').count(),2);
  const textSend = page.locator('#generateTextBtn');
  await page.locator('#promptInput').fill('');
  assert.ok(await textSend.isEnabled(),'upstream text enables the send button without a local prompt');
  await page.locator('#promptInput').fill('描述参考图片里的车站');
  for (const expanded of [false,true]) {
    if (expanded) await page.locator('#dockExpandEditBtn').click();
    const clicks = await page.locator('#promptInput').evaluate(input => {
      const dock = input.closest('#promptDock'), send = dock.querySelector('#generateTextBtn');
      const observed = [];
      const record = event => { observed.push(event.target.id); event.stopImmediatePropagation(); };
      const key = extra => input.dispatchEvent(new KeyboardEvent('keydown',{
        bubbles:true,cancelable:true,key:'Enter',metaKey:true,...extra
      }));
      dock.addEventListener('click',record,true);
      try {
        key({isComposing:true});
        key({repeat:true});
        send.disabled = true;
        key({});
        send.disabled = false;
        key({});
        return observed;
      } finally {
        dock.removeEventListener('click',record,true);
      }
    });
    assert.deepEqual(clicks,['generateTextBtn'],'Only a fresh submit with an enabled button dispatches');
    if (expanded) await page.locator('#dockExpandEditBtn').click();
  }
  const textRequest = page.waitForRequest(req => new URL(req.url()).pathname === '/api/ai/text-generate' && req.method() === 'POST');
  await page.locator('#promptInput').press('Control+Enter');
  const generated = (await textRequest).postDataJSON();
  assert.equal(generated.modelId,'fixture-text');
  assert.match(generated.prompt,/天色已晚/);
  assert.match(generated.prompt,/描述参考图片里的车站/);
  assert.deepEqual(generated.referenceImages,[referenceUrl]);
  await entry.click();
  await pick('source').click();
  await pick('caption').click();
  await exit.click();
  await node('image').locator('.node-title').click();
  const imageSend = page.locator('#generateImageBtn');
  assert.ok(await imageSend.isDisabled());
  await page.locator('#dockToolboxBtn').click();
  await page.locator('[data-preset-scene="storyboard_canvas_skill"]').click();
  assert.equal(await page.locator('#promptInput').inputValue(),'');
  assert.ok(await imageSend.isEnabled(),'a bound image preset enables send without a local prompt');
  await page.locator('#promptInput').press('Backspace');
  assert.ok(await imageSend.isDisabled(),'removing the only preset disables send again');
  for (const target of ['image','video']) {
    await node(target).locator('.node-title').click();
    await entry.waitFor();
    const draft = '车站上空的云随风移动。';
    await page.locator('#promptInput').fill(draft);
    const firstTools = await page.locator('#promptDock .dock-chips [data-dock-tool]:visible').evaluateAll(
      buttons => buttons.slice(0,3).map(button => button.dataset.dockTool));
    assert.deepEqual(firstTools,['reference','canvas-reference']);
    assert.equal(await page.locator('#promptDock [data-dock-tool="marker"]').count(), 0);
    await entry.click();
    await page.getByText('从画布或资产管理选择参考',{exact:true}).waitFor();
    await page.keyboard.press('Escape');
    assert.ok(!(await edges()).some(([,id]) => id === target), 'Cancel must leave the graph untouched');
    await entry.click();
    assert.equal(await pick(target).count(),0,'The destination cannot reference itself');
    if (target === 'image') assert.equal(await pick('audio').getAttribute('aria-disabled'),'true');
    await pick('source').click();
    assert.deepEqual(await picked(target),['source']);
    await pick('source').click();
    assert.deepEqual(await picked(target),[]);
    // Group borders remain clickable when their center is occupied by a member node.
    await group.click({position:{x:8,y:8}});
    assert.deepEqual((await picked(target)).sort(),['second','source']);
    await group.click({position:{x:8,y:8}});
    assert.deepEqual(await picked(target),[]);
    if (target === 'image') {
      // Leave visible canvas above the group so the drag starts on the stage at any header height.
      const pan=await group.evaluate(el=>{
        const wrap=document.querySelector('#canvasWrap');
        const dy=Math.max(0,wrap.getBoundingClientRect().top+60-el.getBoundingClientRect().top);
        wrap.dispatchEvent(new WheelEvent('wheel',{deltaY:-dy,bubbles:true,cancelable:true}));
        return dy;
      });
      const [frame,first,last] = await Promise.all([group.boundingBox(),node('source').boundingBox(),node('second').boundingBox()]);
      const dragOverImages = async () => {
        await page.mouse.move(first.x + first.width / 2,frame.y - 8);
        await page.mouse.down();
        await page.mouse.move(last.x + last.width / 2,last.y + 24,{steps:8});
      };
      await dragOverImages();
      const marquee = page.locator('#canvasWrap .marquee-box');
      assert.equal(await marquee.isVisible(),true);
      assert.equal(await page.evaluate(() => window.getSelection().toString()),'','A canvas marquee must not select page text');
      await page.locator('#canvasWrap').evaluate(wrap => {
        wrap.addEventListener('pointermove', event => wrap.releasePointerCapture(event.pointerId), {once:true});
      });
      // Chromium dispatches lostpointercapture before the next pointer event.
      await page.mouse.move(last.x + last.width / 2 + 6,last.y + 24,{steps:2});
      assert.equal(await marquee.count(),0,'Losing capture removes the marquee before release');
      await page.mouse.up();
      assert.deepEqual(await picked(target),[],'An interrupted marquee adds no references');
      await dragOverImages();
      await page.mouse.up();
      assert.deepEqual(await picked(target),['source','second'],'Marquee selects both real nodes as references');
      await page.locator('#canvasWrap').evaluate((wrap,dy)=>wrap.dispatchEvent(new WheelEvent('wheel',{deltaY:dy,bubbles:true,cancelable:true})),pan);
    } else {
      await pick('source').click();
      await pick('second').click();
    }
    if (target === 'image') {
      await page.keyboard.press('Escape');
    } else {
      await pick('audio').click();
      await page.locator('#assetManagerBtn').click();
      const asset = page.locator('#assetPanel [data-asset-locate="source"]');
      await asset.click();
      assert.deepEqual(await picked(target),['second','audio']);
      await asset.click();
      await page.locator('#assetPanel [data-asset-locate="clip"]').click();
      await page.locator('#assetPanelClose').click();
      await exit.click();
    }
    await banner.waitFor({state:'detached'});
    await entry.waitFor();
    const expected = target === 'image' ? ['source','second'] : ['second','audio','source','clip'];
    assert.deepEqual(await picked(target),expected,'Exiting keeps the references in selection order');
    assert.equal(await page.locator('#dockRefs .dock-ref.is-linked').count(),expected.length);
    if (target === 'image') {
      await page.locator('#undoBtn').click();
      assert.deepEqual(await picked(target),[],'A single undo removes the entire marquee selection');
      await page.locator('#redoBtn').click();
      assert.deepEqual(await picked(target),expected);
      await node(target).locator('.node-title').click();
    } else {
      assert.equal(await page.locator('#dockRefs .dock-ref.is-audio').count(),1);
    }
    assert.equal(await page.locator('#promptInput').inputValue(),draft,'Keep the original destination and its prompt');
    await checkMentionTypography(page,target);
    assert.equal(await page.locator('#promptInput').inputValue(),draft);
    const endpoint = target === 'image' ? '/api/ai/image-generate' : '/api/generate';
    const posted = page.waitForRequest(req => new URL(req.url()).pathname === endpoint && req.method() === 'POST');
    await page.locator('#promptInput').press('Control+Enter');
    const body = (await posted).postDataJSON();
    assert.ok(body.prompt.includes(draft));
    assert.deepEqual(body.referenceImages,target === 'image' ? [referenceUrl,secondUrl] : [secondUrl,referenceUrl]);
    if (target === 'video') {
      assert.deepEqual(body.sourceAudios,[audioUrl]);
      assert.deepEqual(body.sourceVideos,[videoUrl]);
    }
  }
  await page.reload();
  await node('source').waitFor();
  assert.deepEqual((await edges()).sort(),[['audio','video'],['clip','video'],['second','image'],['second','video'],['source','image'],['source','video']]);
  await node('video').locator('.node-title').click();
  await page.locator('#promptInput').fill('');
  await entry.click();
  for (const id of ['source','second','audio','note']) await pick(id).click();
  await page.locator('#assetManagerBtn').click();
  await page.locator('#assetPanel [data-asset-locate="clip"]').click();
  await page.locator('#assetPanelClose').click();
  await button(banner,'返回节点').click();
  await banner.waitFor({state:'detached'});
  assert.deepEqual(await picked('video'),['note']);
  assert.ok(await page.locator('#generateBtn').isEnabled(),'An upstream text node supplies the prompt');
  const textOnly = page.waitForRequest(req => new URL(req.url()).pathname === '/api/generate' && req.method() === 'POST');
  await page.locator('#generateBtn').click();
  const textBody = (await textOnly).postDataJSON();
  assert.ok(textBody.prompt.includes('雪中车站'));
  assert.deepEqual(textBody.referenceImages,[]);
  assert.deepEqual(textBody.sourceAudios,[]);
  assert.deepEqual(textBody.sourceVideos,[]);
  async function selectVideoModel(id) {
    await page.locator('#modelSelectBtn').click();
    await page.locator('#choiceMenu [data-choice-group="model"][data-choice-value="' + id + '"]').click();
  }
  await selectVideoModel('url-video');
  const refsMenu = page.getByRole('dialog',{name:'引用素材'});
  await page.locator('#promptInput').press('@');
  await refsMenu.locator('[data-category="video"]').hover();
  await refsMenu.getByRole('button',{name:'参考片段',exact:true}).waitFor();
  await page.keyboard.press('Escape');
  await page.locator('#promptInput').fill('');
  await entry.click();
  assert.equal(await pick('clip').getAttribute('aria-disabled'),'false');
  await page.locator('#assetManagerBtn').click();
  await page.locator('#assetPanel [data-asset-locate="clip"]').click();
  await page.locator('#assetPanelClose').click();
  await exit.click();
  assert.deepEqual(await picked('video'),['note','clip']);
  const videoRequests = [];
  const trackVideoRequest = req => {
    if (new URL(req.url()).pathname === '/api/generate' && req.method() === 'POST') videoRequests.push(req);
  };
  page.on('request',trackVideoRequest);
  // A canvas reference without a prompt badge must also survive a blocked submission.
  await page.locator('#generateBtn').click();
  await page.locator('#toastText').filter({hasText:/无法读取本地参考视频.*参考片段/}).waitFor();
  assert.equal(videoRequests.length,0);
  assert.deepEqual(await picked('video'),['note','clip']);
  await page.locator('#promptInput').press('@');
  await refsMenu.getByRole('button',{name:'参考片段',exact:true}).click();
  assert.equal(await page.locator('.pm-rich:visible .pm-chip').getAttribute('data-id'),'clip');
  await selectVideoModel('fixture-video');
  const available = page.waitForRequest(req => new URL(req.url()).pathname === '/api/generate' && req.method() === 'POST');
  await page.locator('#generateBtn').click();
  const availableBody = (await available).postDataJSON();
  assert.deepEqual(availableBody.sourceVideos,[videoUrl]);
  assert.match(availableBody.prompt,/视频\s*1/);
  assert.equal(videoRequests.length,1);
  page.off('request',trackVideoRequest);
  // Cite the second connected image first and keep both identities through edits and reload.
  await node('image').locator('.node-title').click();
  await page.locator('#promptInput').fill('');
  await page.locator('#promptInput').press('@');
  const menu = page.getByRole('dialog',{name:'引用素材'});
  await menu.getByRole('button',{name:'另一张图',exact:true}).click();
  const rich = page.locator('.pm-rich:visible');
  await rich.waitFor();
  await page.keyboard.insertText('身高155cm，');
  await page.keyboard.type('@');
  await menu.getByRole('searchbox').fill('来源');
  await menu.getByRole('button',{name:'来源图片',exact:true}).click();
  await page.keyboard.insertText('身高170cm。');
  const sentence = '图片 2身高155cm，图片 1身高170cm。';
  assert.equal(await page.locator('#promptInput').inputValue(),sentence);
  assert.deepEqual(await rich.locator('.pm-chip').evaluateAll(b => b.map(el => el.dataset.id)),['second','source']);
  assert.equal(await rich.locator('.pm-chip img').count(),2);
  const cited = page.waitForRequest(req => new URL(req.url()).pathname === '/api/ai/image-generate' && req.method() === 'POST');
  await page.locator('#generateImageBtn').click();
  const citationBody = (await cited).postDataJSON();
  assert.ok(citationBody.prompt.includes(sentence));
  assert.deepEqual(citationBody.referenceImages,[referenceUrl,secondUrl]);
  await page.reload();
  await node('image').locator('.node-title').click();
  assert.deepEqual(await rich.locator('.pm-chip').evaluateAll(b => b.map(el => el.dataset.id)),['second','source']);
  await entry.click();
  await pick('source').click();
  await exit.click();
  assert.deepEqual(await rich.locator('.pm-chip').allTextContents(),['图片 1']);
  await rich.press('Home');
  await rich.press('Delete');
  assert.equal(await page.locator('#promptInput').inputValue(),'身高155cm，身高170cm。');
  await page.locator('#promptInput').press('@');
  await menu.locator('[data-category="image"]').hover();
  await menu.locator('.pm-submenu').getByRole('button',{name:'来源图片',exact:true}).click();
  assert.deepEqual(await picked('image'),['second','source']);
  assert.deepEqual(await rich.locator('.pm-chip').allTextContents(),['图片 2']);
  const clipboard = await rich.evaluate(editor => {
    const range = document.createRange();
    range.selectNode(editor.querySelector('.pm-chip'));
    getSelection().removeAllRanges(); getSelection().addRange(range);
    const clipboardData = new DataTransfer();
    editor.dispatchEvent(new ClipboardEvent('copy',{bubbles:true,cancelable:true,clipboardData}));
    return Object.fromEntries(clipboardData.types.map(type => [type,clipboardData.getData(type)]));
  });
  assert.ok(clipboard['application/x-canvasflow-prompt-references']);
  await rich.press('End');
  await rich.evaluate((editor,values) => {
    const clipboardData = new DataTransfer();
    Object.entries(values).forEach(([type,value]) => clipboardData.setData(type,value));
    editor.dispatchEvent(new ClipboardEvent('paste',{bubbles:true,cancelable:true,clipboardData}));
  },clipboard);
  assert.deepEqual(await rich.locator('.pm-chip').evaluateAll(b => b.map(el => el.dataset.id)),['source','source']);
  assert.deepEqual(errors,[]);
}

async function main() {
  const data = fs.mkdtempSync(path.join(os.tmpdir(),'canvas-reference-'));
  const child = spawn(path.join(root,'.runtime/python/python.exe'), ['-u','-c',[
    'import server, threading, sys',
    'server.Handler.log_message = lambda *args: None',
    'httpd = server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler)',
    'report = httpd.handle_error',
    'httpd.handle_error = lambda req, addr: None if isinstance(sys.exc_info()[1], ConnectionError) else report(req, addr)',
    'thread = threading.Thread(target=httpd.serve_forever,daemon=True); thread.start()',
    'print("http://127.0.0.1:"+str(httpd.server_port),flush=True)',
    'sys.stdin.readline(); httpd.shutdown(); httpd.server_close(); thread.join()',
  ].join('\n')], {cwd:root, env:{...process.env,CANVASFLOW_DATA_DIR:data,LOCALAPPDATA:data},
    windowsHide:true,stdio:['pipe','pipe','inherit']});
  const exit = once(child,'exit');
  let browser;
  try {
    let origin;
    for await (const line of readline.createInterface({input:child.stdout})) {
      if (line.startsWith('http://127.0.0.1:')) { origin = line; break; }
    }
    assert.ok(origin);
    browser = await chromium.launch({executablePath:path.join(root,'.runtime/openfilm-browser/chromium_headless_shell-1228/chrome-headless-shell-win64/chrome-headless-shell.exe')});
    const context = await browser.newContext({viewport:{width:1417,height:881},reducedMotion:'reduce'});
    const page = await context.newPage();
    page.setDefaultTimeout(7000);
    const access = browserAccess(root,data,origin);
    await exercise(page,origin,access);
    await require('./asset-reference-checks.cjs').exerciseAssetReferences(page,origin,access);
    const stackPage = await context.newPage();
    stackPage.setDefaultTimeout(8000);
    await require('./image-result-stack-checks.cjs').exerciseImageResultStack(stackPage,origin,access);
    await stackPage.close();
    const replacePage = await context.newPage();
    replacePage.setDefaultTimeout(8000);
    await require('./image-replacement-checks.cjs').exerciseImageReplacement(replacePage,origin,access);
    await replacePage.close();
    const mediaReplacePage = await context.newPage();
    mediaReplacePage.setDefaultTimeout(8000);
    await require('./audio-video-replacement-checks.cjs').exerciseMediaReplacement(mediaReplacePage,origin,access);
    await mediaReplacePage.close();
    const expandedPage = await context.newPage();
    await require('./expanded-dock-checks.cjs').exerciseExpandedDock(expandedPage,origin,access);
    const audioPage = await context.newPage();
    audioPage.setDefaultTimeout(7000);
    await require('./audio-editor-defaults.cjs').exerciseAudioEditorDefaults(audioPage,origin,access);
    const scriptPage = await context.newPage();
    scriptPage.setDefaultTimeout(8000);
    await require('./script-starter-checks.cjs').exerciseScriptStarter(scriptPage,origin,access);
    await scriptPage.close();
    const outputPage = await context.newPage();
    await require('./script-output-readiness-checks.cjs').exerciseScriptOutputReadiness(outputPage,origin,access);
    await outputPage.close();
    console.log('Canvas reference browser checks passed.');
  } finally {
    await browser?.close();
    child.stdin.end('\n');
    await exit;
    fs.rmSync(data,{recursive:true,force:true});
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
