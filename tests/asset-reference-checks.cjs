const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

async function exerciseAssetReferences(page, origin, access) {
  const name = '参考素材库测试图';
  const data = fs.readFileSync(path.join(__dirname,'../assets/film-guidance/style.png'));
  const response = await page.request.post(origin + '/api/assets', { headers:access.headers, data:{
    name,kind:'image',data:'data:image/png;base64,' + data.toString('base64'),
  } });
  assert.ok(response.ok(),await response.text());
  const {asset} = await response.json();
  const create = await page.request.post(origin + '/api/projects', { headers:access.headers, data:{
    projectName:'素材库引用测试',zoom:0.65,nodes:[
      {id:'target',type:'image',title:'目标',left:350,top:140},
      {id:'unrelated',type:'prompt',title:'其他节点',copy:'保留',left:920,top:140},
    ],edges:[],
  } });
  const {project} = await create.json();
  await page.goto(origin + '/?project=' + project.id);
  const target = page.locator('#canvasStage [data-node-id="target"]');
  const picker = page.getByRole('button',{name:'画布参考',exact:true});
  await target.locator('.node-title').click();
  await picker.click();
  await page.locator('#assetLibraryBtn').click();
  await page.locator('#libraryManageBtn').click();
  const card = page.locator('#lmGrid [data-asset-id="' + asset.id + '"]');
  const favoriteCard = page.locator('#libraryList [data-asset-id="' + asset.id + '"]');
  await card.locator('[data-lm-fav]').click();
  await card.click();
  const added = page.locator('#canvasStage [data-preview-asset="' + asset.id + '"]');
  await added.waitFor();
  assert.equal(await card.getAttribute('aria-pressed'),'true');
  assert.equal(await picker.getAttribute('aria-pressed'),'true');
  assert.ok(await target.evaluate(el => el.classList.contains('selected')));
  const id = await added.getAttribute('data-node-id');
  const connections = () => page.evaluate(() => window.CanvasFlowConnections.getEdges().map(edge => [edge.source,edge.target]));
  assert.deepEqual(await connections(),[[id,'target']]);
  await card.click();
  assert.deepEqual(await connections(),[]);
  assert.equal(await added.count(),1);
  await page.locator('#lmCloseBtn').click();
  await favoriteCard.waitFor();
  await favoriteCard.press('Enter');
  assert.deepEqual(await connections(),[[id,'target']]);
  assert.equal(await added.count(),1);
  assert.equal(await page.locator('#canvasStage .flow-node').count(),3);
  await page.keyboard.press('Escape');
  await page.locator('#undoBtn').click();
  assert.deepEqual(await connections(),[]);
  await page.locator('#undoBtn').click();
  assert.deepEqual(await connections(),[[id,'target']]);
  await page.locator('#undoBtn').click();
  assert.deepEqual(await connections(),[]);
  assert.equal(await page.locator('#canvasStage .flow-node').count(),2);

  // A legacy library row may need an async detail fetch. Navigate in the same
  // document while it is pending so the old picker still receives the response.
  const next = await page.request.post(origin + '/api/projects',{headers:access.headers,data:{
    projectName:'切换后的项目',nodes:[{id:'other-target',type:'image',title:'其他目标',left:200,top:100}],edges:[],
  }});
  const nextId = (await next.json()).project.id;
  await page.route(origin + '/api/assets',route => route.fulfill({json:{assets:[
    {id:asset.id,kind:'image',name,hasPreview:false},
  ]}}));
  let release;
  const waiting = new Promise(resolve => { release = resolve; });
  await page.route(origin + '/api/assets/' + asset.id,async route => {
    await waiting;
    await route.fulfill({json:{asset}});
  });
  await page.locator('#libraryCollapseBtn').click();
  await target.locator('.node-title').click();
  await picker.click();
  if (await page.locator('#assetLibraryBtn').getAttribute('aria-pressed') !== 'true') {
    await page.locator('#assetLibraryBtn').click();
  }
  const loaded = page.waitForResponse(r => new URL(r.url()).pathname === '/api/assets');
  await page.locator('#libraryManageBtn').click();
  await loaded;
  await card.waitFor();
  const requested = page.waitForRequest(origin + '/api/assets/' + asset.id);
  await card.click();
  await requested;
  await page.locator('#lmCloseBtn').click();
  await page.locator('button[data-view="projects"]').click();
  await page.locator('.project-card[data-project-id="' + nextId + '"]').click();
  await page.locator('#canvasStage [data-node-id="other-target"]').waitFor();
  const finished = page.waitForResponse(origin + '/api/assets/' + asset.id);
  release();
  await (await finished).finished();
  await page.evaluate(() => new Promise(requestAnimationFrame));
  assert.equal(await page.locator('#canvasStage .flow-node').count(),1);
  assert.deepEqual(await connections(),[]);
}

module.exports = {exerciseAssetReferences};
