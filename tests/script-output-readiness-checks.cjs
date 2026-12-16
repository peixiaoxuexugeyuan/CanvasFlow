const assert = require('node:assert/strict');

async function exerciseScriptOutputReadiness(page, origin, access) {
  const shots = [
    {id:'still',duration:'5s',description:'车站远景',prompt:'雪中的站台'},
    {id:'motion',duration:'6s',description:'列车进站',videoPrompt:'跟随列车缓慢推进'},
    {id:'complete',duration:'5s',description:'合上车门',prompt:'关闭的门',videoPrompt:'推近车窗'},
    {id:'empty',duration:'5s',description:'站内灯光'},
  ];
  const result = await page.request.post(origin + '/api/projects', {headers:access.headers,data:{
    projectName:'分镜输出检查',nodes:[{id:'script-output',type:'script',title:'测试脚本',left:420,top:180,shots:JSON.stringify(shots)}],
  }});
  assert.ok(result.ok());
  const {project} = await result.json();
  await page.route('**/api/ai/models', route => route.fulfill({json:{models:{
    video:[{id:'script-video',model:'script-video',name:'分镜测试'}],
  }}}));
  await page.goto(origin + '/?project=' + project.id, {waitUntil:'domcontentloaded'});
  const node = page.locator('.script-node[data-node-id="script-output"]');
  await node.waitFor({state:'visible'});
  const panel = page.locator('#scriptPanel');
  const float = page.locator('#scriptFloatBar');
  const storedShots = () => node.evaluate(el => JSON.parse(el.dataset.shots));
  await node.locator('.node-title').click();
  await float.locator('[data-script-storyboard]').click();
  const batch = page.locator('.script-batch-layer');
  const selection = () => batch.locator('[data-batch-check]').evaluateAll(boxes =>
    boxes.map(box => [box.dataset.batchCheck,box.disabled,box.checked]));
  assert.deepEqual(await selection(), [
    ['still',false,true], ['motion',true,false], ['complete',false,true], ['empty',true,false],
  ]);
  await batch.locator('[data-batch-all]').click();
  assert.ok((await selection()).every(row => !row[2]));
  await batch.locator('[data-batch-all]').click();
  assert.equal((await selection()).filter(row => row[2]).length, 2);
  await batch.locator('[data-batch-close]').first().click();
  await float.locator('[data-script-batch-video]').click();
  assert.deepEqual(await selection(), [
    ['still',true,false], ['motion',false,true], ['complete',false,true], ['empty',true,false],
  ]);
  await batch.locator('[data-batch-close]').first().click();
  await node.locator('[data-media-action="script-open"]').click();
  await panel.locator('[data-script-stage="prompts"]').click();
  assert.match(await panel.locator('.script-prompt-foot').innerText(), /1\/4 已合成/);
  await panel.locator('[data-script-next]').click();
  const synth = page.locator('.script-synth-layer');
  assert.deepEqual(await synth.locator('[data-synth-check]:checked').evaluateAll(boxes => boxes.map(box => box.dataset.synthCheck)),
    ['still','motion','empty']);
  assert.ok(await synth.locator('[data-synth-warn]').isVisible());
  await synth.locator('[data-synth-cancel]').click();
  const complete = panel.locator('[data-script-row="complete"]');
  await complete.locator('[data-script-cell-open="duration"]').click();
  await page.locator('.script-popover__save').click();
  assert.equal((await storedShots())[2].videoPrompt, shots[2].videoPrompt);
  assert.equal((await storedShots())[2].prompt, shots[2].prompt);
  for (const id of ['complete','motion']) {
    await panel.locator('[data-script-row="'+id+'"] [data-script-cell-open="description"]').click();
    await page.locator('.script-popover__input').fill('换一个拍摄角度');
    await page.locator('.script-popover__save').click();
    const edited = (await storedShots()).find(row => row.id === id);
    assert.equal(edited.prompt,'');
    assert.equal(edited.videoPrompt,'');
  }
  await panel.locator('[data-script-close]').click();
  await node.locator('.node-title').click();
  assert.ok(await float.locator('[data-script-storyboard]').isEnabled());
  assert.ok(await float.locator('[data-script-batch-video]').isDisabled());

  // Hold the motion request open so the test can edit the table between replies.
  let held, signal;
  let waiting = new Promise(resolve => { signal = resolve; });
  await page.route('**/api/ai/text-generate', route => {
    if (route.request().postDataJSON().presetScene === 'script_prompt_image') {
      return route.fulfill({status:503,json:{error:'模型暂停'}});
    }
    held = route;
    signal();
  });
  await node.locator('[data-media-action="script-open"]').click();
  const compose = async () => {
    await panel.locator('[data-script-prompt-open="still"]').click();
    await Promise.all([
      page.waitForRequest(req => req.url().endsWith('/api/ai/text-generate') && req.postDataJSON().presetScene === 'script_prompt_video'),
      page.locator('[data-prompt-compose]').click(),
    ]);
    await waiting;
  };
  await compose();
  await held.fulfill({json:{text:'沿站台前进'}});
  await page.locator('#toastText').filter({hasText:'失败 1 条'}).waitFor();
  assert.equal((await storedShots())[0].prompt, shots[0].prompt);
  assert.equal((await storedShots())[0].videoPrompt, '沿站台前进');

  waiting = new Promise(resolve => { signal = resolve; });
  await compose();
  await panel.locator('[data-script-row="still"] [data-script-cell-open="description"]').click();
  await page.locator('.script-popover__input').fill('改为从车厢内向外拍');
  await page.locator('.script-popover__save').click();
  await panel.locator('[data-script-add]').click();
  await held.fulfill({json:{text:'旧镜头的运动'}});
  await page.locator('#toastText').filter({hasText:'跳过 1 条'}).waitFor();
  const edited = await storedShots();
  assert.equal(edited.length,5);
  assert.equal(edited[0].description,'改为从车厢内向外拍');
  assert.equal(edited[0].videoPrompt,'');
}

module.exports = {exerciseScriptOutputReadiness};
