// Exercise both new-scene entry points against an isolated app, without user projects or model calls.
const assert = require('node:assert/strict');
const {once} = require('node:events');
const {realpathSync} = require('node:fs');
const {createRequire} = require('node:module');
const path = require('node:path');
const {createInterface} = require('node:readline');
const {spawn} = require('node:child_process');
const root = path.resolve(__dirname, '..');
process.env.PLAYWRIGHT_BROWSERS_PATH = path.join(root, '.runtime/openfilm-browser');
const {chromium} = createRequire(realpathSync(path.join(root, 'tools/openfilm/node_modules/openfilm/package.json')))('playwright-core');

async function checkPrevis(page) {
  const modal = page.locator('.director-modal.open.is-previs');
  await modal.locator('.pv-camera-host canvas').waitFor();
  assert.equal(await modal.getByRole('button', {name:/Blender/}).count(), 1);
  await modal.locator('.pv-header-right').getByRole('button', {name:'Blender 建模', exact:true}).click();
  const blender = page.getByRole('dialog', {name:'Blender 本地建模', exact:true});
  await blender.waitFor();
  await blender.getByRole('button', {name:'关闭 Blender 建模'}).click();
  await blender.waitFor({state:'detached'});
  const camera = await modal.locator('[data-pv-camera-picker]').inputValue();
  assert.ok(camera, 'preview still has an active camera');
  assert.equal(await modal.locator('.pv-selection-token').isHidden(), true, 'do not attach the default camera to the prompt');
  await modal.locator('[data-pv-assets]').click();
  assert.equal(await modal.getByRole('treeitem', {selected:true}).count(), 0, 'no initial editing selection');
  await modal.locator(`[data-pv-object="${camera}"]`).click();
  assert.equal(await modal.getByRole('treeitem', {selected:true}).count(), 1);
  assert.equal(await modal.locator('.pv-selection-token').isVisible(), true, 'camera can still be selected manually');
}

async function main() {
  const fixture = spawn(path.join(root, '.runtime/python/python.exe'), ['-u', '-c', [
    'import os, sys, tempfile, threading',
    'with tempfile.TemporaryDirectory(prefix="cf-director-selection-") as data:',
    '    os.environ.update(CANVASFLOW_DATA_DIR=data, LOCALAPPDATA=data)',
    '    import server',
    '    server.Handler.log_message = lambda *args: None',
    '    with server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler) as http:',
    '        worker = threading.Thread(target=http.serve_forever, daemon=True); worker.start()',
    '        print(http.local_access.browser_url(f"http://127.0.0.1:{http.server_port}"), flush=True)',
    '        sys.stdin.readline(); http.shutdown(); worker.join()',
  ].join('\n')], {cwd:root, windowsHide:true, stdio:['pipe','pipe','inherit']});
  const closed = once(fixture, 'exit');
  let browser;
  try {
    let link;
    for await (const line of createInterface({input:fixture.stdout})) if (line.startsWith('http://127.0.0.1:')) { link = new URL(line); break; }
    assert.ok(link, 'the isolated app started');
    browser = await chromium.launch({args:['--enable-unsafe-swiftshader']});
    const page = await browser.newPage({viewport:{width:1440,height:920}, reducedMotion:'reduce'});
    await page.route(/^https?:/, route => new URL(route.request().url()).origin === link.origin ? route.continue() : route.abort());
    await page.addInitScript(() => localStorage.setItem('canvasflow-startup-animation', JSON.stringify({enabled:false})));
    await page.goto(link.href);
    await page.waitForURL(link.origin + '/');

    await page.locator('#addNodeBtn').click();
    await page.locator('[data-add="director"]').click();
    await page.getByRole('button', {name:'打开导演台', exact:true}).click();
    await page.waitForFunction(() => window.CanvasFlowDirector?.sceneStatus().project?.objects.some(o => o.kind === 'camera'));
    await page.locator('[data-dock-previs]').click();
    await checkPrevis(page);
    // Deliberate selection should survive returning to the director and entering previs again.
    await page.locator('.pv-header-right [data-pv-back]').click();
    await page.locator('[data-dock-previs]').click();
    assert.equal(await page.locator('.pv-selection-token').isVisible(), true);
    const disposal = await page.evaluate(() => {
      const materials = new Set();
      window.__poseDebug.S.scene.traverse(node => {
        for (const material of [].concat(node.material || [])) materials.add(material);
      });
      const renderListeners = () => [...materials].reduce((count, material) => {
        return count + (material._listeners?.dispose || []).filter(fn => fn.name === 'onMaterialDispose').length;
      }, 0);
      const before = renderListeners();
      CanvasFlowDirector.close();
      return {before, after:renderListeners()};
    });
    assert.ok(disposal.before > 0, 'scene materials were rendered');
    assert.equal(disposal.after, 0, 'scene materials release all closed renderers');
    await page.locator('.director-modal').waitFor({state:'detached'});

    await page.locator('[data-view="box3d"]').click();
    await page.getByRole('button', {name:'新建空白 3D-BOX'}).click();
    await checkPrevis(page);
    const modal = page.locator('.director-modal.open.is-previs');
    for (const [asset, name] of [['character:sam', '角色B'], ['camera', '机位02']]) {
      await modal.getByRole('button', {name:'添加到场景', exact:true}).click();
      await modal.locator(`[data-library-add="${asset}"]`).click();
      await modal.locator('.pv-selection-chip').filter({hasText:name}).waitFor();
      assert.match(await modal.getByRole('treeitem', {selected:true}).innerText(), new RegExp(name));
    }
    const projectUrl = page.url();
    await modal.getByRole('button', {name:'截取当前视窗', exact:true}).click();
    const still = page.locator('#canvasStage .image-node[data-source-director-id]');
    await still.waitFor({state:'attached'});
    const nodeId = await still.getAttribute('data-node-id');
    await modal.locator('.pv-header-right [data-pv-back]').click();
    await page.locator('.b3-projects [data-open]').first().waitFor();

    // Load the project with the same session and no cached canvas or inline image.
    await page.evaluate(() => {
      localStorage.removeItem('canvasflow-project');
      localStorage.removeItem('canvasflow-projects');
    });
    await page.goto(projectUrl);
    const restored = page.locator(`#canvasStage .image-node[data-node-id="${nodeId}"]`);
    await restored.waitFor({state:'attached'});
    const media = await restored.getAttribute('data-preview-media');
    assert.match(media || '', /^\/media\//, 'director screenshots retain a durable media reference');
    const pixels = await page.evaluate(async url => {
      const picture = new Image();
      picture.src = url;
      await picture.decode();
      return [picture.naturalWidth, picture.naturalHeight];
    }, media);
    assert.ok(pixels.every(value => value > 0));
    console.log('New director and 3D-BOX: no initial selection; preview, manual selection and adding assets verified.');
  } finally {
    await browser?.close(); fixture.stdin.end(); await closed;
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
