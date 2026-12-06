const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

async function exerciseImageReplacement(page, origin, access) {
  const headers = access.headers;
  const dir = path.join(__dirname,'../assets/film-guidance');
  async function upload(file) {
    const response = await page.request.post(origin + '/api/media', {headers:{
      ...headers,'Content-Type':'image/png','X-Media-Type':'image/png','X-Media-Name':file,
    },data:fs.readFileSync(path.join(dir,file))});
    assert.ok(response.ok(),await response.text());
    return (await response.json()).media.url;
  }
  const before = await upload('style.png');
  const historyUrl = await upload('camera.png');
  const historyJob = {id:'history-test-output',kind:'image',status:'completed',imageUrl:historyUrl,prompt:'历史画面'};
  const edges = [{id:'link',source:'replace',target:'reference'}];
  const created = await page.request.post(origin + '/api/projects', {headers,data:{
    projectName:'原位替换图片',zoom:.55,nodes:[
      {id:'replace',type:'image',title:'原图',left:80,top:100,previewMedia:before},
      {id:'reference',type:'image',title:'下游',left:720,top:100},
      {id:'multiple',type:'image',title:'多图',left:80,top:700,previewMedia:before,
        imageResults:[{url:before,name:'结果一'},{url:historyUrl,name:'结果二'}]},
    ],edges,
  }});
  assert.ok(created.ok());
  const {project} = await created.json();
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === '/api/ai/models') return route.fulfill({json:{models:{
      t2i:[{id:'test-image',name:'测试图片',model:'test-image'}],
    }}});
    if (url.pathname === '/api/ai/image-generate') return route.fulfill({status:422,json:{error:'仅验证引用'}});
    if (url.pathname === '/api/jobs' && url.searchParams.get('kind') === 'image'
        && url.searchParams.get('status') === 'completed' && !url.searchParams.has('projectId')) {
      return route.fulfill({json:{jobs:[historyJob]}});
    }
    return route.continue();
  });
  await page.goto(origin + '/?project=' + project.id);
  const node = id => page.locator('.flow-node[data-node-id="' + id + '"]');
  const source = node('replace');
  const trigger = source.locator('.media-replace-trigger');
  const menu = page.locator('.image-replace-menu');
  async function verifySavedReplacement(expectedUrl) {
    const deadline = Date.now() + 10000;
    let snapshot;
    do {
      const read = await page.request.get(origin + '/api/projects/' + project.id,{headers});
      snapshot = (await read.json()).project;
      if (snapshot.nodes.find(n => n.id === 'replace').previewMedia === expectedUrl) break;
      await new Promise(resolve => setTimeout(resolve,100));
    } while (Date.now() < deadline);
    assert.equal(snapshot.nodes.find(n => n.id === 'replace').previewMedia,expectedUrl);
    assert.equal(snapshot.nodes.length,3);
    assert.deepEqual(snapshot.edges.map(e => [e.source,e.target]),[['replace','reference']]);
    await page.reload();
    await source.waitFor();
    assert.equal(await source.getAttribute('data-preview-media'),expectedUrl);
  }
  for (const id of ['multiple','reference']) {
    await node(id).locator('.node-title').click();
    assert.equal(await node(id).locator('.media-replace-trigger:visible').count(),0);
  }
  await source.locator('.node-title').click();
  await trigger.click();
  const local = menu.getByRole('menuitem',{name:'本地上传'});
  const recent = menu.getByRole('menuitem',{name:'选择生成历史'});
  assert.ok(await local.isVisible() && await recent.isVisible());
  await page.keyboard.press('Escape');
  await menu.waitFor({state:'hidden'});
  assert.equal(await source.getAttribute('data-preview-media'),before);
  async function chooseFile(file) {
    await trigger.click();
    const [chooser] = await Promise.all([page.waitForEvent('filechooser'),local.click()]);
    await chooser.setFiles(file);
  }
  await chooseFile([]);
  assert.equal(await source.getAttribute('data-preview-media'),before);
  await chooseFile({name:'invalid.txt',mimeType:'text/plain',buffer:Buffer.from('不是图片')});
  assert.equal(await source.getAttribute('data-preview-media'),before);
  await chooseFile(path.join(dir,'palette.png'));
  await page.waitForFunction(previous => {
    const url = document.querySelector('[data-node-id="replace"]').dataset.previewMedia;
    return url && url.startsWith('/media/') && url !== previous;
  },before);
  const uploadedUrl = await source.getAttribute('data-preview-media');
  const bytes = await page.request.get(origin + uploadedUrl,{headers});
  assert.deepEqual(await bytes.body(),fs.readFileSync(path.join(dir,'palette.png')));
  await verifySavedReplacement(uploadedUrl);
  await source.locator('.node-title').click();
  await trigger.click();
  await recent.click();
  const picker = page.locator('.ftv-history-picker');
  await picker.locator('[data-history-picker-close]').click();
  assert.equal(await source.getAttribute('data-preview-media'),uploadedUrl);
  await trigger.click();
  await recent.click();
  await picker.locator('[data-history-picker-pick="' + historyJob.id + '"]').click();
  await page.waitForFunction(url => document.querySelector('[data-node-id="replace"]').dataset.previewMedia === url,historyUrl);
  await verifySavedReplacement(historyUrl);
  await node('reference').locator('.node-title').click();
  await page.locator('#promptInput').fill('使用替换后的图片');
  const [request] = await Promise.all([page.waitForRequest(origin + '/api/ai/image-generate'),
    page.locator('#generateImageBtn').click()]);
  assert.deepEqual(request.postDataJSON().referenceImages,[historyUrl]);
}

module.exports = {exerciseImageReplacement};
