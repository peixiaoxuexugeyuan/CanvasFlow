const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {chromium} = require('../tools/openfilm/node_modules/.pnpm/playwright-core@1.61.1/node_modules/playwright-core');

const root = path.resolve(__dirname, '..');
const zoom = .33;
const videoUrl = pathToFileURL(path.join(root, 'tools/openfilm/node_modules/openfilm/library/transitions/wipe/preview.mp4')).href;
const graph = {
  id:'toolbar-stacking', projectName:'Toolbar stacking', zoom, panX:0, panY:0, edges:[], groups:[],
  nodes:[
    {id:'photo', type:'image', left:1260, top:830, previewData:'data:image/webp;base64,' + readFileSync(path.join(root, '_relight_presets/rembrandt.webp')).toString('base64')},
    {id:'clip', type:'model', left:1850, top:700, jobStatus:'completed', videoUrl},
    ...Array.from({length:59}, (_, i)=>({id:'note-'+i, type:'prompt', left:i===0 ? 540 : 2500 + i*15, top:300})),
  ],
};

async function clickWithOverlap(target) {
  const card = target.page().locator('[data-node-id=note-58]');
  const initialPosition = await card.evaluate(el=>({left:el.style.left, top:el.style.top}));
  const overlap = await target.evaluate(button=>{
    const card = document.querySelector('[data-node-id=note-58]');
    const stage = document.querySelector('#canvasStage');
    const rect = button.getBoundingClientRect();
    const scale = new DOMMatrixReadOnly(getComputedStyle(stage).transform).a;
    const stageRect = stage.getBoundingClientRect();
    const x = rect.x+rect.width/2, y = rect.y+rect.height/2;
    card.style.left = ((x-stageRect.left)/scale - card.offsetWidth/2)+'px';
    card.style.top = ((y-stageRect.top)/scale - card.offsetHeight/2)+'px';
    const hits = document.elementsFromPoint(x,y);
    return {scale, obscurerPresent:hits.some(el=>card.contains(el)), buttonOnTop:button.contains(hits[0])};
  });
  try {
    assert.equal(overlap.scale,zoom);
    assert.ok(overlap.obscurerPresent,'the test node lies directly under the target button');
    assert.ok(overlap.buttonOnTop,'the overlapping node must not intercept the button');
    await target.click();
  } finally {
    await card.evaluate((el, position)=>Object.assign(el.style, position), initialPosition);
  }
}

async function assertAboveCanvasControls(panel) {
  const layers = await panel.evaluate(el => {
    const controls = ['#canvasMiniMap', '.canvas-toolbar-left #roleLibraryBtn'].map(selector => document.querySelector(selector));
    return controls.map(control => {
      const r = control.getBoundingClientRect();
      const x = r.x + r.width / 2, y = r.y + r.height / 2;
      const parent = el.offsetParent.getBoundingClientRect();
      const {left, top} = el.style;
      el.style.left = (x - parent.x - el.offsetWidth / 2) + 'px';
      el.style.top = (y - parent.y - el.offsetHeight / 2) + 'px';
      const hits = document.elementsFromPoint(x, y);
      Object.assign(el.style, {left, top});
      return el.contains(hits[0]) && hits.some(hit => control.contains(hit));
    });
  });
  assert.deepEqual(layers, [true, true], 'editor is above minimap and canvas toolbar');
}

function orbFrame(orb) {
  return orb.evaluate(canvas => new Promise(resolve => {
    requestAnimationFrame(() => requestAnimationFrame(() => resolve(canvas.toDataURL())));
  }));
}

async function settledOrbFrame(orb) {
  let previous = await orbFrame(orb);
  for (let i = 0; i < 90; i++) {
    const current = await orbFrame(orb);
    if (current === previous) return current;
    previous = current;
  }
  throw new Error('The lighting preview did not settle');
}

async function exerciseLightOrb(page, light) {
  const orb = light.locator('.relight__canvas');
  const stage = page.locator('#canvasStage');
  const transform = () => stage.evaluate(el => getComputedStyle(el).transform);
  const initialTransform = await transform();
  const apply = light.locator('[data-rl-apply]');
  const mainFront = light.locator('[data-rl-dir=front]');
  const rim = light.locator('[data-rl-rim]');
  const frame = await orb.boundingBox();
  const x = fraction => frame.x + frame.width * fraction;
  const y = fraction => frame.y + frame.height * fraction;
  for (const view of ['perspective', 'front']) {
    await light.locator('[data-rl-reset]').click();
    await light.locator(`[data-rl-view=${view}]`).click();
    await settledOrbFrame(orb);
    // The corner lies inside the square canvas, outside the spherical shell.
    await page.mouse.move(x(.08), y(.08));
    await page.mouse.down();
    await page.mouse.move(x(.18), y(.1), {steps:4});
    await page.mouse.up();
    assert.ok(await apply.isDisabled(), 'a drag starting outside the sphere must be ignored');

    // Grab an empty point on the shell, deliberately away from either light.
    await page.mouse.move(x(.53), y(.40));
    const beforePress = await orbFrame(orb);
    await page.mouse.down();
    assert.ok((await orbFrame(orb)) === beforePress, 'pressing an empty point must not teleport the lamp');
    assert.ok(await mainFront.evaluate(el => el.classList.contains('is-active')), 'a press must preserve the original direction');
    const seen = new Set();
    for (let step = 1; step <= 8; step++) {
      await page.mouse.move(x(.53) + step * 2, y(.40) - step);
      seen.add(await orbFrame(orb));
    }
    assert.ok(seen.size >= 6, `${view}: 8 distinct pointer positions produced only ${seen.size} preview frames`);
    const readMain = () => light.locator('[data-rl-main-controls] input[type=number]').evaluateAll(inputs => inputs.map(input => input.valueAsNumber));
    const angles = await readMain();
    assert.ok(angles.some(value => value !== 0 && value % 45 !== 0), 'a small drag must allow intermediate angles');
    const held = await orbFrame(orb);
    await page.mouse.up();
    const settled = await settledOrbFrame(orb);
    assert.deepEqual(await readMain(), angles, 'release retains the freely chosen angles');
    assert.ok(held === settled, 'releasing the pointer does not move the light to a preset');
    assert.equal(await light.locator('[data-rl-dir].is-active').count(), 0);
    await page.mouse.move(x(.3), y(.2));
    assert.ok((await orbFrame(orb)) === settled, 'hover after release must not move the light');
    assert.ok(await light.locator('[data-rl-stage]:not(.is-inactive)').isVisible(), `${view} light drag activates the scene`);
    assert.ok(await apply.isDisabled(), 'standalone preview has no configured image models');
    await page.mouse.move(x(.5), y(.4));
    await page.mouse.down();
    await page.mouse.move(x(1.1), y(.5), {steps:5});
    const outside = await orbFrame(orb);
    await page.mouse.move(x(1.1), y(.1), {steps:5});
    assert.ok((await orbFrame(orb)) !== outside, 'the captured drag continues outside the preview');
    await page.mouse.up();
    assert.equal(await transform(), initialTransform, 'dragging the preview must not pan the canvas');
  }
  await light.locator('[data-rl-reset]').click();
  await rim.click();
  Object.assign(frame, await orb.boundingBox());
  await settledOrbFrame(orb);
  // In the default perspective view the rear light projects to (147, 80) in a 200px preview.
  await page.mouse.move(x(.735), y(.4));
  await page.mouse.down();
  const before = await orbFrame(orb);
  await page.mouse.move(x(.58), y(.55), {steps:8});
  assert.ok((await orbFrame(orb)) !== before, 'dragging the rim handle changes the preview');
  await page.mouse.up();
  assert.ok(await mainFront.evaluate(el => el.classList.contains('is-active')), 'rim drag must leave the main light in front');
  assert.equal(await rim.getAttribute('aria-checked'), 'true');
  assert.notEqual(await light.locator('[data-rl-rim-num=rimYaw]').inputValue(), '0');
  assert.equal(await transform(), initialTransform);
  await light.locator('[data-rl-reset]').click();
}

async function exercise(page, theme) {
  await page.route(/^https?:/, route => route.abort());
  await page.addInitScript(({graph,theme})=>{
    // Headless Shell has no on-device speech recognition service.
    delete window.SpeechRecognition;
    delete window.webkitSpeechRecognition;
    localStorage.setItem('canvasflow-theme', theme);
    localStorage.setItem('canvasflow-projects', JSON.stringify([graph]));
    localStorage.setItem('canvasflow-startup-animation', JSON.stringify({enabled:false}));
  }, {graph,theme});
  const url = pathToFileURL(path.join(root,'index.html'));
  url.searchParams.set('project', graph.id);
  await page.goto(url.href);
  const toolbar = page.locator('#nodeQuickToolbar');
  const photo = page.locator('[data-node-id=photo]');
  await photo.locator('.media-preview').click();
  await toolbar.waitFor();
  await toolbar.locator('[data-quick-tool=multi-angle]').click();
  const angle = page.locator('#multiAngleEditor');
  await assertAboveCanvasControls(angle);
  await clickWithOverlap(angle.locator('[data-ma-yaw]'));
  await angle.locator('[data-ma-close]').click();
  await toolbar.locator('[data-quick-tool=relight]').click();
  const light = page.locator('#relightEditor');
  await light.waitFor();
  assert.equal(Math.round((await light.boundingBox()).width), 458);
  await assertAboveCanvasControls(light);
  await exerciseLightOrb(page, light);
  await clickWithOverlap(light.getByRole('button', {name:'左侧', exact:true}));
  await light.locator('[data-rl-brightness]').press('ArrowRight');
  assert.notEqual(await light.locator('[data-rl-brightness-num]').inputValue(), '50');
  await light.locator('[data-rl-color-trigger]').click();
  const colorHex = light.locator('[data-rl-cp-hex]');
  const orb = light.locator('.relight__canvas');
  const neutral = await settledOrbFrame(orb);
  await colorHex.fill('#FF4400');
  await colorHex.press('Enter');
  assert.equal(await light.locator('[data-rl-cp-hue]').inputValue(), '16');
  assert.notEqual(await settledOrbFrame(orb), neutral, 'editing the light color updates the orb');
  await page.keyboard.press('Escape');
  await light.locator('[data-rl-rim]').click();
  assert.equal(await light.locator('[data-rl-rim]').getAttribute('aria-checked'), 'true');
  await light.locator('[data-rl-view=front]').click();
  await light.locator('[data-rl-smart]').click();
  assert.equal(Math.round((await light.boundingBox()).width), 762);
  assert.equal(await light.locator('[data-rl-preset]').count(), 8);
  await light.locator('[data-rl-preset]').first().click();
  assert.ok(await light.locator('[data-rl-apply]').isDisabled());
  await light.locator('[data-rl-reset]').click();
  assert.ok(await light.locator('[data-rl-apply]').isDisabled());
  await light.locator('[data-rl-close]').click();
  const more = toolbar.locator('[data-quick-tool=nine-grid]');
  assert.ok(await more.isEnabled());
  await clickWithOverlap(more);
  const item = page.locator('#nineGridMenu [role=menuitem]').first();
  await item.waitFor();
  assert.ok(await item.evaluate(el=>{const r=el.getBoundingClientRect();return el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));}));
  await more.click();
  await page.waitForSelector('#nineGridMenu',{state:'hidden'});
  await toolbar.locator('[data-quick-tool=preview]').click();
  const preview = page.locator('.image-lightbox-backdrop');
  await preview.waitFor();
  assert.ok(await more.evaluate(el=>{const r=el.getBoundingClientRect();return !!document.elementFromPoint(r.x+r.width/2,r.y+r.height/2).closest('.image-lightbox-backdrop');}));
  await page.keyboard.press('Escape');
  await preview.waitFor({state:'hidden'});
  await toolbar.locator('[data-quick-tool=rotate]').click();
  const exitTransform = page.locator('#ftvTransformToolbar [data-transform-exit]');
  await exitTransform.waitFor();
  await clickWithOverlap(exitTransform);
  await exitTransform.waitFor({state:'hidden'});
  if (!await photo.evaluate(node => node.classList.contains('selected'))) await photo.locator('.node-title').click();
  await page.locator('[data-node-id=note-0] .node-title').click({modifiers:['Alt']});
  assert.ok(await toolbar.isHidden(),'multi-selection hides the single-node toolbar');
  await page.keyboard.press('Control+g');
  const ungroup = page.locator('#groupToolbar [data-group-tool=ungroup]');
  await ungroup.waitFor();
  await clickWithOverlap(ungroup);
  await ungroup.waitFor({state:'hidden'});
  await page.locator('[data-node-id=clip] .node-title').click();
  const videoPreview = toolbar.locator('[data-quick-tool=video-preview]');
  await videoPreview.waitFor();
  assert.ok(await videoPreview.isEnabled());
  await clickWithOverlap(videoPreview);
  const videoDialog = page.getByRole('dialog', {name:'视频节点放大预览'});
  await videoDialog.waitFor();
  assert.equal(await videoDialog.locator('video').getAttribute('src'), videoUrl);
  await videoDialog.getByRole('button', {name:'关闭视频预览'}).click();
  await videoDialog.waitFor({state:'hidden'});
  const edgesBefore = await page.evaluate(() => window.CanvasFlowConnections.getEdges());
  await photo.locator('.node-title').click();
  await toolbar.locator('[data-quick-tool=relight]').click();
  await light.getByRole('button', {name:'顶部', exact:true}).click();
  assert.ok(await light.locator('footer [data-rl-model]').isDisabled());
  assert.ok(await light.locator('[data-rl-apply]').isDisabled());
  assert.deepEqual(await page.evaluate(() => window.CanvasFlowConnections.getEdges()), edgesBefore);
  await light.locator('[data-rl-close]').click();
}

(async()=>{
  const browser = await chromium.launch({executablePath:path.join(root,'.runtime/openfilm-browser/chromium_headless_shell-1228/chrome-headless-shell-win64/chrome-headless-shell.exe')});
  try {
    for (const theme of ['dark','light']) {
      const page = await browser.newPage({viewport:{width:1417,height:881},reducedMotion:'reduce'});
      try { await exercise(page,theme); } finally { await page.close(); }
    }
    console.log('Relight orb gestures, editor stacking, node toolbars and previews passed at 33% in both themes.');
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
