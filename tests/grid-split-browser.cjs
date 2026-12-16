// Run against an isolated local server and generated image, without any user data.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const readline = require('node:readline');
const {chromium} = require('../tools/openfilm/node_modules/.pnpm/playwright-core@1.61.1/node_modules/playwright-core');
const accessFor = require('./local-browser-access.cjs');
const root = path.resolve(__dirname, '..');
const data = fs.mkdtempSync(path.join(os.tmpdir(),'canvasflow-grid-'));
const errors = [];
async function main() {
  const server = spawn(path.join(root,'.runtime/python/python.exe'),['-u','server.py','0'],{
    cwd:root,env:{...process.env,CANVASFLOW_DATA_DIR:data,LOCALAPPDATA:data,PYTHONUTF8:'1'},
    windowsHide:true,stdio:['ignore','pipe','inherit']});
  let browser;
  try {
    let origin;
    for await (const line of readline.createInterface({input:server.stdout})) {
      const match = line.match(/running at (http:\/\/127\.0\.0\.1:\d+)/);
      if (match) {origin = match[1]; break;}
    }
    assert.ok(origin);
    browser = await chromium.launch({executablePath:path.join(root,
      '.runtime/openfilm-browser/chromium_headless_shell-1228/chrome-headless-shell-win64/chrome-headless-shell.exe')});
    const context = await browser.newContext({extraHTTPHeaders:accessFor(root,data,origin).headers,
      viewport:{width:1096,height:889},reducedMotion:'no-preference'});
    await context.addInitScript(expected => {
      if (location.origin !== expected) return;
      // Headless Shell exposes the speech API but has no speech service.
      delete window.SpeechRecognition;
      delete window.webkitSpeechRecognition;
      localStorage.setItem('canvasflow-startup-animation','{"enabled":false}');
    },origin);
    const page = await context.newPage();
    page.setDefaultTimeout(10000);
    page.on('pageerror',e => errors.push(e.message));
    await page.route('**/*',route => {
      const url = new URL(route.request().url());
      if (url.origin !== origin) return route.abort();
      if (url.pathname === '/api/agent/community-skills') return route.fulfill({json:{skills:[]}});
      return route.continue();
    });
    const png = await page.evaluate(() => {
      const canvas = document.createElement('canvas');
      canvas.width = 3203;
      canvas.height = 1441;
      const ctx = canvas.getContext('2d');
      const gradient = ctx.createLinearGradient(0,0,canvas.width,canvas.height);
      gradient.addColorStop(0,'#1ca9cb');
      gradient.addColorStop(.5,'#6652d1');
      gradient.addColorStop(1,'#ef9344');
      ctx.fillStyle = gradient;
      ctx.fillRect(0,0,canvas.width,canvas.height);
      ctx.fillStyle = '#fff';
      ctx.font = 'bold 440px sans-serif';
      ctx.fillText('CanvasFlow',250,830);
      return canvas.toDataURL().split(',')[1];
    });
    const {media} = await (await context.request.post(origin+'/api/media',{
      data:Buffer.from(png,'base64'),headers:{'Content-Type':'image/png','X-Media-Type':'image/png','X-Media-Name':'grid.png'},
    })).json();
    const {project} = await (await context.request.post(origin+'/api/projects',{data:{projectName:'宫格切分验证',
      nodes:[{id:'grid-source',type:'image',title:'测试原图',left:120,top:260,previewMedia:media.url,mediaRatio:1441/3203},
        {id:'occupied',type:'image',title:'已有节点',left:3100,top:300}],edges:[]}})).json();
    const capture = async name => {
      if (process.env.GRID_SCREENSHOTS) await page.screenshot({path:path.join(process.env.GRID_SCREENSHOTS,name+'.png')});
    };
    let uploads = 0;
    page.on('request',req=>{if (req.method()==='POST' && req.url()===origin+'/api/media') uploads++;});
    await page.goto(origin+'/?project='+project.id);
    const source = page.locator('.image-node[data-node-id="grid-source"]');
    const button = page.locator('#nodeQuickToolbar [data-quick-tool="grid-split"]');
    const pop = page.locator('.grid-split-popover');
    const pieces = page.locator('.image-node[data-group-id]');
    const drafts = page.locator('.grid-split-drafts');
    for (const [rows,cols] of [[2,2],[2,5],[8,8]]) {
      uploads = 0;
      const total = rows*cols;
      await source.click();
      await button.hover();
      await pop.waitFor();
      assert.equal(await pop.locator('[data-grid-cell]').count(),64);
      const item = pop.locator(rows === 2 && cols === 2 ? '[data-grid-preset="2x2"]' :
        '[data-grid-cell][aria-label="'+rows+'×'+cols+'"]');
      await item.hover();
      await source.locator('.grid-split-overlay').waitFor();
      assert.equal(await pop.locator('.is-on').count(),total);
      assert.equal(await pop.locator('output').textContent(),rows+' × '+cols);
      if (total === 64) {
        await page.waitForFunction(()=>getComputedStyle(document.querySelector('.grid-split-cell.is-on')).backgroundColor==='rgb(10, 132, 255)');
        await capture('grid-panel');
      }
      await item.click();
      await drafts.waitFor();
      if (total === 64) {
        await page.waitForFunction(()=>document.querySelector('.grid-split-draft')?.getAnimations()
          .some(a=>a.currentTime > 150 && a.currentTime < 400));
        assert.equal(await drafts.locator('path').count(),64);
        const transforms = await drafts.locator('.grid-split-draft').evaluateAll(nodes=>nodes.map(n=>getComputedStyle(n).transform));
        assert.ok(new Set(transforms).size>2);
        await capture('grid-flight');
      }
      await drafts.waitFor({state:'detached',timeout:25000});
      assert.equal(await pieces.count(),total,await page.locator('#toastText').textContent());
      await page.waitForFunction(n=>window.CanvasFlowConnections.getEdges().length===n,total);
      assert.equal(uploads,total);
      if (total !== 64) {
        await page.keyboard.press('Control+z');
        await pieces.first().waitFor({state:'detached'});
        assert.equal(await source.count(),1);
        assert.equal(await page.locator('.group-frame').count(),0);
      }
      console.log('PASS',rows,cols,'grid, preview, edges, media');
    }
    await capture('grid-landing');
    assert.ok(await pieces.evaluateAll(nodes => {
      const viewport = document.querySelector('#canvasWrap').getBoundingClientRect();
      const obstacle = document.querySelector('.image-node[data-node-id="occupied"]').getBoundingClientRect();
      if (document.querySelector('.image-node[data-node-id="grid-source"]').getBoundingClientRect().left < viewport.left) return false;
      return nodes.every(node=>{
        const rect = node.getBoundingClientRect();
        return rect.left >= Math.max(obstacle.right,viewport.left) && rect.right <= viewport.right
          && rect.top >= viewport.top && rect.bottom <= viewport.bottom;
      });
    }), 'the source and 64 results fit inside the canvas without overlapping another node');
    await page.waitForFunction(async id => {
      const res = await fetch('/api/projects/'+id);
      const {project} = await res.json();
      return project?.nodes?.length===66 && project.edges.length===64;
    },project.id);
    await page.reload();
    await pieces.nth(63).waitFor();
    assert.equal(await page.locator('.group-frame').count(),1);
    assert.equal(await page.evaluate(()=>window.CanvasFlowConnections.getEdges().length),64);
    const kept = await pieces.evaluateAll(async nodes => {
      const load = async node => {
        const img = new Image();
        img.src = node.dataset.previewMedia;
        await img.decode();
        return img;
      };
      const src = await load(document.querySelector('.image-node[data-node-id="grid-source"]'));
      const canvas = document.createElement('canvas');
      canvas.width = src.width;
      canvas.height = src.height;
      const ctx = canvas.getContext('2d');
      ctx.drawImage(src,0,0);
      const before = canvas.toDataURL();
      ctx.clearRect(0,0,src.width,src.height);
      let y = 0;
      for (let i = 0; i < 8; i++) {
        let x = 0, height = 0;
        for (const node of nodes.slice(8*i,8*i+8)) {
          const img = await load(node);
          ctx.drawImage(img,x,y);
          x += img.width;
          height = img.height;
        }
        if (x !== src.width) return false;
        y += height;
      }
      return y === src.height && canvas.toDataURL() === before;
    });
    assert.ok(kept, 'reassembling the saved PNGs must reproduce every pixel');
    assert.deepEqual(errors,[]);
    console.log('PASS: reload, 64 links, one group, all pixels match');
  } catch (e) {
    const page = browser?.contexts()[0]?.pages()[0];
    if (page && process.env.GRID_SCREENSHOTS) await page.screenshot({path:path.join(process.env.GRID_SCREENSHOTS,'grid-error.png')});
    throw e;
  } finally {
    await browser?.close();
    server.kill();
  }
}
main().catch(error=>{console.error(error,errors);process.exitCode=1;});
