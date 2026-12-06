const assert = require('node:assert/strict');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {chromium} = require('../tools/openfilm/node_modules/.pnpm/playwright-core@1.61.1/node_modules/playwright-core');

const root = path.resolve(__dirname, '..');
const targetText = '保留这条导演笔记。';
const graph = {
  id: 'prompt-library-fixture', projectName: '提示词库回归', zoom: .65, panX: 0, panY: 0, groups: [],
  nodes: [
    {id:'target', type:'prompt', title:'目标脚本', titleCustom:true, copy:targetText, left:640, top:220},
    {id:'prior', type:'prompt', title:'已有参考', copy:'现有文本', left:50, top:100},
  ],
  edges: [{id:'existing', source:'prior', target:'target'}],
};

async function exercise(page, theme) {
  await page.route(/^https?:/, route => route.abort());
  await page.addInitScript(({graph,theme}) => {
    if (!localStorage.getItem('canvasflow-projects')) localStorage.setItem('canvasflow-projects', JSON.stringify([graph]));
    localStorage.setItem('canvasflow-theme', theme);
    localStorage.setItem('canvasflow-startup-animation', JSON.stringify({enabled:false}));
    // Capture clipboard output locally; the test never modifies the OS clipboard.
    Object.defineProperty(navigator, 'clipboard', {value:{writeText:async text => { window.copiedPrompt = text; }}});
  }, {graph,theme});
  const url = pathToFileURL(path.join(root,'index.html'));
  url.searchParams.set('project', graph.id);
  await page.goto(url.href);
  const target = page.locator('#canvasStage [data-node-id=target]');
  const library = page.getByRole('dialog', {name:'提示词库', exact:true});
  const editor = page.locator('.cpl-editor');
  const preview = page.locator('.cpl-preview');
  const cards = library.getByRole('article');
  const entry = page.locator('#promptLibraryBtn');
  const more = parent => parent.getByRole('button', {name:'更多操作'});
  const button = (parent,name) => parent.getByRole('button', {name, exact:true});
  const menu = (parent,name) => parent.getByRole('menuitem', {name, exact:true});
  const tab = name => library.getByRole('tab', {name,exact:true});
  const card = name => cards.filter({has:page.getByText(name, {exact:true})});
  const edges = () => page.evaluate(() => window.CanvasFlowConnections.getEdges());
  async function open() {
    await target.locator('.node-title').click();
    await entry.click();
    await library.waitFor();
  }

  await open();
  assert.ok(await entry.evaluate(el =>
    el.previousElementSibling.querySelector('[data-dock-tool="canvas-reference"]') !== null
    && Boolean(el.compareDocumentPosition(document.querySelector('#promptPresetBtn')) & Node.DOCUMENT_POSITION_FOLLOWING)));
  assert.equal(await tab('官方提示词库').getAttribute('aria-selected'), 'true');
  const originalCount = await cards.count();
  assert.ok(originalCount >= 2);
  const search = library.getByRole('searchbox');
  const presetTitle = '白模素材参考提示词';
  await search.fill(presetTitle);
  assert.equal(await cards.count(),1);
  const result = card(presetTitle);
  const presetText = await result.locator('.cpl-excerpt').textContent();
  await more(result).click();
  assert.deepEqual(await library.getByRole('menuitem').allTextContents(), ['复制','编辑','查看','保存为我的','添加到画布']);
  await menu(library,'复制').click();
  assert.equal(await page.evaluate(() => window.copiedPrompt),presetText);

  await search.fill('');
  await button(library,'视图管理').click();
  const density = library.getByRole('slider',{name:'视图密度'});
  const gridWidth = () => library.locator('.cpl-grid').evaluate(el => getComputedStyle(el).gridTemplateColumns.split(' ').length);
  await density.press('Home');
  const sparse = await gridWidth();
  await density.press('End');
  assert.ok(await gridWidth() > sparse);
  await page.keyboard.press('Escape');
  await result.hover();
  await button(result,'查看').click();
  assert.equal(await preview.locator('.cpl-detail-text').textContent(),presetText);
  await more(preview).click();
  assert.deepEqual(await preview.getByRole('menuitem').allTextContents(), ['复制','编辑','保存为我的']);
  await menu(preview,'保存为我的').click();
  await preview.waitFor({state:'hidden'});
  await result.hover();
  await button(result,'查看').click();
  await button(preview,'下一个提示词').click();
  assert.notEqual(await preview.locator('.cpl-detail-text').textContent(),presetText);
  await preview.press('ArrowLeft');
  assert.equal(await preview.locator('.cpl-detail-text').textContent(),presetText);
  await button(preview,'添加到画布').click();
  await library.waitFor({state:'hidden'});
  const source = page.locator('#canvasStage .flow-node').filter({hasText:presetText});
  await source.waitFor();
  const sourceId = await source.getAttribute('data-node-id');
  assert.equal(await source.getAttribute('data-node'),'prompt');
  assert.equal(await source.locator('.node-copy').textContent(),presetText);
  assert.equal(await source.locator('.node-title').innerText(),presetTitle);
  assert.equal(await target.locator('.node-copy').textContent(),targetText);
  const linkedTexts = page.locator('#dockRefs .dock-ref.is-text');
  await linkedTexts.first().waitFor();
  assert.ok((await linkedTexts.evaluateAll(refs => refs.map(ref => ref.title)))
    .some(title => title.includes(presetText)), 'the destination immediately displays the new upstream text reference');
  const connectedEdges = await edges();
  assert.deepEqual(connectedEdges.filter(e => e.id === 'existing'), graph.edges);
  assert.deepEqual(connectedEdges.map(e => [e.source,e.target]).sort(), [['prior','target'],[sourceId,'target']].sort());
  await page.locator('#undoBtn').click();
  await source.waitFor({state:'detached'});
  assert.deepEqual(await edges(),graph.edges);
  await page.locator('#redoBtn').click();
  await source.waitFor();
  assert.deepEqual(await edges(),connectedEdges);

  await open();
  await tab('最近使用').click();
  assert.equal(await cards.count(),1);
  assert.ok(await card(presetTitle).isVisible());
  await tab('我的提示词库').click();
  await more(card(presetTitle)).click();
  await menu(library,'编辑').click();
  assert.ok(await button(editor,'保存').isDisabled());
  await editor.getByRole('textbox').first().fill('长'.repeat(21));
  assert.ok(await button(editor,'保存').isDisabled());
  await editor.getByRole('textbox').first().fill('本地副本');
  const edited = '柔和侧光。\n保持演员的动作连续。';
  await editor.locator('textarea').fill('字'.repeat(5001));
  assert.ok(await button(editor,'保存').isDisabled());
  await editor.locator('textarea').fill(edited);
  await button(editor,'保存').click();
  assert.equal(await card('本地副本').locator('.cpl-excerpt').textContent(),edited);
  await more(card('本地副本')).click();
  await menu(library,'创建副本').click();
  assert.equal(await card('本地副本 - 副本').locator('.cpl-excerpt').textContent(),edited);
  await tab('官方提示词库').click();
  assert.equal(await result.locator('.cpl-excerpt').textContent(),presetText);
  await more(result).click();
  await menu(library,'编辑').click();
  await editor.getByRole('textbox').first().fill('白模改写');
  await button(editor,'保存为我的').click();
  await tab('我的提示词库').click();
  assert.equal(await card('白模改写').locator('.cpl-excerpt').textContent(),presetText);
  await more(card('白模改写')).click();
  page.once('dialog', dialog => dialog.accept());
  await menu(library,'删除').click();
  assert.equal(await card('白模改写').count(),0);
  await tab('官方提示词库').click();
  const batch = library.locator('.cpl-batch');
  const batchTitles = ['真实物理运动','深度视频参考'];
  const select = name => button(card(name),'选择提示词：' + name);
  await select(batchTitles[0]).click();
  assert.equal(await select(batchTitles[0]).getAttribute('aria-pressed'),'true');
  await batch.getByRole('checkbox', {name:'全选提示词'}).click();
  assert.equal(await cards.locator('button[aria-pressed=true]').count(),originalCount);
  await button(batch,'取消选择提示词').click();
  assert.equal(await cards.locator('button[aria-pressed=true]').count(),0);
  for (const title of batchTitles) await select(title).click();
  const beforeBatch = await edges();
  assert.deepEqual(beforeBatch,connectedEdges,'selecting a card does not modify the canvas');
  await button(batch,'添加到画布').click();
  await library.waitFor({state:'hidden'});
  const added = await page.locator('#canvasStage .flow-node').evaluateAll((nodes,titles) => nodes
    .filter(node => titles.includes(node.querySelector('.node-title')?.textContent))
    .map(node => node.dataset.nodeId), batchTitles);
  assert.equal(added.length,2);
  const afterBatch = await edges();
  const addedEdges = afterBatch.filter(link => added.includes(link.source));
  assert.deepEqual(addedEdges.map(link => link.source).sort(),added.sort());
  assert.ok(addedEdges.every(link => link.target === 'target'));
  assert.deepEqual(afterBatch.filter(link => !added.includes(link.source)),beforeBatch);
  assert.equal(await target.locator('.node-copy').textContent(),targetText);
  await page.locator('#undoBtn').click();
  assert.deepEqual(await edges(),beforeBatch);
  for (const id of added) await page.locator('[data-node-id="'+id+'"]').waitFor({state:'detached'});
  await page.locator('#redoBtn').click();
  assert.deepEqual(await edges(),afterBatch);
  await open();
  await tab('最近使用').click();
  for (const title of batchTitles) assert.ok(await card(title).isVisible());
  await button(library,'关闭提示词库').click();

  await target.locator('.node-title').click();
  const saveNode = page.locator('#nodeQuickToolbar [data-quick-tool="save-prompt-preset"]');
  await saveNode.click();
  await page.locator('#nodeQuickToolbar [data-quick-tool="save-prompt-preset"]:disabled').waitFor();
  assert.ok(await editor.isHidden());
  await page.reload();
  await target.locator('.node-title').click();
  assert.ok(await saveNode.isDisabled(),'saving the same node body stays disabled after reload');
  await open();
  await tab('我的提示词库').click();
  assert.equal(await card('目标脚本').locator('.cpl-excerpt').textContent(),targetText);
  assert.equal(await card('本地副本').locator('.cpl-excerpt').textContent(),edited);
  await button(library,'视图管理').click();
  assert.equal(await density.inputValue(),'5');
  await page.keyboard.press('Escape');
  const personal = card('本地副本');
  await personal.hover();
  await button(personal,'添加到画布').click();
  await library.waitFor({state:'hidden'});
  const personalSource = page.locator('#canvasStage .flow-node').filter({hasText:'本地副本'});
  assert.equal(await personalSource.locator('.node-copy').textContent(),edited);
  const personalId = await personalSource.getAttribute('data-node-id');
  assert.ok((await edges()).some(edge => edge.source === personalId && edge.target === 'target'));
}

(async () => {
  const browser = await chromium.launch({executablePath:path.join(root,'.runtime/openfilm-browser/chromium_headless_shell-1228/chrome-headless-shell-win64/chrome-headless-shell.exe')});
  try {
    for (const theme of ['dark','light']) {
      const page = await browser.newPage({viewport:{width:theme === 'dark' ? 1417 : 1096,height:881}, reducedMotion:'reduce'});
      page.setDefaultTimeout(4500);
      try { await exercise(page,theme); } finally { await page.close(); }
    }
    console.log('Prompt library, saved presets, canvas links and undo/redo passed in dark and light themes.');
  } finally { await browser.close(); }
})().catch(error => {console.error(error); process.exitCode=1;});
