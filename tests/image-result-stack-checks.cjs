const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

async function exerciseImageResultStack(page, origin, access) {
  const headers = access.headers;
  const media = [];
  for (const name of ['style','palette','composition','camera']) {
    const file = name + '.png';
    const response = await page.request.post(origin + '/api/media', {headers:{
      ...headers, 'Content-Type':'image/png', 'X-Media-Type':'image/png', 'X-Media-Name':file,
    },data:fs.readFileSync(path.join(__dirname,'../assets/film-guidance',file))});
    assert.ok(response.ok(), await response.text());
    media.push((await response.json()).media.url);
  }
  const created = await page.request.post(origin + '/api/projects', {headers,data:{
    projectName:'图片结果叠放测试', zoom:.65, nodes:[
      {id:'stack',type:'image',title:'多图节点',left:80,top:120,imageHistory:'["removed-asset"]'},
      {id:'consumer',type:'image',title:'使用封面作为参考',left:650,top:120},
    ],edges:[{id:'reference',source:'stack',target:'consumer'}],
  }});
  assert.ok(created.ok());
  const {project} = await created.json();
  assert.deepEqual(project.nodes.find(node => node.id === 'stack').imageHistory,['removed-asset']);
  const jobs = new Map();
  let submitted = [], failIndex = -1;
  await page.route('**/*', route => {
    const {origin:targetOrigin,pathname} = new URL(route.request().url());
    if (targetOrigin !== origin) return route.abort();
    if (pathname === '/api/ai/models') return route.fulfill({json:{models:{
      t2i:[{id:'test-image',name:'多图测试模型',model:'test-image'}],
    }}});
    if (pathname === '/api/ai/image-generate') {
      const body = route.request().postDataJSON();
      const index = submitted.push(body) - 1;
      const id = 'test-image-' + (jobs.size + 1);
      jobs.set(id, {id,projectId:project.id,outputId:body.outputId,kind:'image',prompt:body.prompt,
        status:index === failIndex ? 'failed' : 'completed', imageUrl:media[index], error:'测试单张生成失败'});
      return route.fulfill({json:{jobId:id}});
    }
    if (pathname === '/api/jobs') return route.fulfill({json:{jobs:[...jobs.values()].reverse()}});
    if (pathname.startsWith('/api/jobs/test-image-')) {
      return route.fulfill({json:{job:jobs.get(pathname.split('/').pop())}});
    }
    return route.continue();
  });
  const errors = [];
  page.on('pageerror',e => errors.push(e.message));
  await page.goto(origin + '/?project=' + project.id);
  const stack = page.locator('.flow-node[data-node-id="stack"]');
  const consumer = page.locator('.flow-node[data-node-id="consumer"]');
  const badge = stack.locator('.image-stack-toggle');
  const deck = stack.locator('.image-stack-deck.is-expanded');
  const cards = deck.locator('.image-stack-option');
  const card = position => deck.locator('.image-stack-option[data-position="' + position + '"]');
  async function generate(node, count, prompt) {
    await node.locator('.node-title').click();
    await page.locator('#imageAspectSelectBtn').click();
    await page.locator('[data-image-count="' + count + '"]').click();
    await page.locator('#imageAspectSelectBtn').click();
    await page.locator('#promptInput').fill(prompt);
    await page.locator('#generateImageBtn').click();
    await page.waitForFunction(() => !document.querySelector('.flow-node .media-preview.generating')
      && !document.querySelector('#generateImageBtn').disabled, null, {timeout:18000});
    assert.equal(await page.locator('#generateImageBtn').textContent(),'↑','image send restores its arrow after a request');
  }
  async function waitForSavedStack(expected) {
    const deadline = Date.now() + 10000;
    do {
      const read = await page.request.get(origin + '/api/projects/' + project.id, {headers});
      const {project:saved} = await read.json();
      const node = saved.nodes.find(n => n.id === 'stack');
      if (node.previewMedia === expected[0] && node.imageResults?.length === expected.length) {
        assert.deepEqual(node.imageResults.map(result => result.url),expected);
        assert.equal(saved.nodes.length, 2);
        assert.equal(saved.groups?.length || 0, 0);
        return;
      }
      await new Promise(resolve => setTimeout(resolve,100));
    } while (Date.now() < deadline);
    assert.fail('The project did not persist the result stack and selected cover');
  }
  for (const count of [2,4]) {
    submitted = [];
    await generate(stack,count,'生成 ' + count + ' 张图片');
    await badge.filter({hasText:new RegExp(count + '\\s*张')}).waitFor({timeout:15000});
    assert.equal(submitted.length,count);
    assert.ok(submitted.every(body => body.outputId === 'stack' && body.projectId === project.id));
    const folded = await stack.locator('.image-media-preview').boundingBox();
    await badge.click();
    assert.equal(await cards.count(),count);
    const boxes = [];
    for (let position = 0; position < count; position++) {
      const item = card(position);
      const src = await item.locator('img').evaluate(async image => {
        await image.decode();
        return image.getAttribute('src');
      });
      assert.equal(src,media[position]);
      const box = await item.boundingBox();
      assert.ok(Math.abs(box.width - folded.width) < 4 && Math.abs(box.height - folded.height) < 4,
        'Every unfolded image should be the size of the original preview');
      boxes.push(box);
    }
    const right = count === 2 ? boxes[1] : boxes[3];
    assert.ok(Math.abs(right.y - boxes[0].y) < 2 && right.x >= boxes[0].x + boxes[0].width - 1);
    if (count === 4) {
      assert.ok(Math.abs(boxes[1].x - boxes[0].x) < 2 && boxes[1].y + boxes[1].height <= boxes[0].y + 1);
      assert.ok(Math.abs(boxes[2].x - right.x) < 2 && Math.abs(boxes[2].y - boxes[1].y) < 2);
    }
    assert.equal(await badge.getAttribute('aria-expanded'),'true');
    await page.keyboard.press('Escape');
    assert.equal(await cards.count(),0);
    assert.equal(await badge.getAttribute('aria-expanded'),'false');
  }
  await badge.click();
  await card(3).hover();
  const [download] = await Promise.all([
    page.waitForEvent('download'), card(3).locator('.image-stack-download').click(),
  ]);
  assert.deepEqual(fs.readFileSync(await download.path()),
    fs.readFileSync(path.join(__dirname,'../assets/film-guidance/camera.png')));
  await card(3).locator('.image-stack-primary').click();
  assert.equal(await badge.getAttribute('aria-expanded'),'true');
  const swapped = [media[3],media[1],media[2],media[0]];
  await waitForSavedStack(swapped);
  await badge.click();
  await page.reload();
  await badge.waitFor();
  assert.match(await badge.textContent(),/4\s*张/);
  assert.equal(await stack.getAttribute('data-preview-media'),media[3]);
  await badge.click();
  for (let position = 0; position < swapped.length; position++) {
    assert.equal(await card(position).locator('img').getAttribute('src'),swapped[position]);
  }
  await badge.click();
  await stack.locator('.node-title').click();
  const historyButton = stack.getByRole('button',{name:'节点历史'});
  await historyButton.click();
  const history = page.getByRole('dialog',{name:'节点历史'});
  const version = history.locator('button').filter({has:page.locator('img[src="' + media[2] + '"]')});
  await version.click();
  const restored = [media[2],media[1],media[3],media[0]];
  await waitForSavedStack(restored);
  await page.reload();
  await stack.locator('.node-title').click();
  await historyButton.click();
  const available = history.locator('.image-history-thumb');
  await available.first().waitFor();
  assert.equal(await available.count(),6,'one missing asset should leave all six generated versions usable');
  assert.equal(await history.locator('[aria-current="true"] img').getAttribute('src'),media[2]);
  await page.keyboard.press('Escape');
  submitted = [];
  await generate(consumer,1,'使用当前封面');
  await page.waitForFunction(() => document.querySelector('[data-node-id="consumer"]').dataset.generated === 'true');
  assert.deepEqual(submitted[0].referenceImages,[media[2]]);

  await stack.locator('.node-title').click();
  await historyButton.click();
  const duplicateVersions = history.locator('.image-history-thumb').filter({has:page.locator('img[src="' + media[0] + '"]')});
  await duplicateVersions.first().waitFor();
  assert.equal(await duplicateVersions.count(),2);
  await duplicateVersions.first().click();
  const sharedCover = [media[0],media[1],media[3],media[2]];
  await waitForSavedStack(sharedCover);
  const firstAsset = await stack.getAttribute('data-preview-asset');
  await historyButton.click();
  await duplicateVersions.last().click();
  assert.notEqual(await stack.getAttribute('data-preview-asset'),firstAsset);
  await waitForSavedStack(sharedCover);

  submitted = [];
  failIndex = 2;
  await generate(stack,4,'第三张模拟失败');
  await page.waitForFunction(() => document.querySelector('#toastText').textContent.includes('失败'),null,{timeout:15000});
  assert.equal(submitted.length,3);
  assert.match(await badge.textContent(),/2\s*张/);
  await waitForSavedStack(media.slice(0,2));
  assert.deepEqual(errors,[]);
}

module.exports = {exerciseImageResultStack};
