// Run the local Agent stream with a deterministic model in a temporary workspace.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const readline = require('node:readline');
const {chromium} = require('../tools/openfilm/node_modules/.pnpm/playwright-core@1.61.1/node_modules/playwright-core');
const accessFor = require('./local-browser-access.cjs');
const root = path.resolve(__dirname, '..');
const data = fs.mkdtempSync(path.join(os.tmpdir(),'canvasflow-storyboard-'));
const errors = [];
const story = '小岚追上末班车，司机递给她一张昨天的车票。';
const shots = [
  {description:'@小岚 在 @站台 追赶末班车', duration:'7s', shotSize:'全景', lighting:'冷光', cameraMove:'跟随',
   dialogueLines:[{type:'line',roleName:'小岚',text:'等等我！'}],prompt:'站台，远处车灯',videoPrompt:'跟随奔跑的脚步'},
  {description:'司机递出一张昨天的车票', duration:'5s', shotSize:'特写', sfx:'车门声'},
];
function reply(body) {
  const results = body.messages.filter(m => m.role === 'tool').map(m => JSON.parse(m.content));
  const call = (name,args) => ({tool_calls:[{index:0,id:'call-'+results.length,type:'function',
    function:{name,arguments:JSON.stringify(args)}}]});
  if (!results.length) return call('read_canvas',{});
  assert.equal(results.at(-1).ok,true,JSON.stringify(results.at(-1)));
  if (results.length === 1) {
    const source = results[0].nodes.find(n => n.copy === story);
    assert.ok(source,'source story was readable');
    return call('create_node',{type:'script',title:'末班车分镜',shots,style:'蓝调写实',sourceNodeId:source.id,
      assets:[{kind:'character',name:'小岚',desc:'黄色外套'},{kind:'scene',name:'站台',desc:'凌晨的车站'}]});
  }
  if (results.length === 2) return call('edit_storyboard',{action:'read',nodeId:results[1].nodeId});
  assert.equal(results[2].workflow.prompts.text,'1/2 已合成');
  assert.equal(results[2].rows[0].dialogueLines[0].roleId,results[2].assets[0].id);
  return {content:'已核对两镜。'};
}
const provider = http.createServer(async (req,res) => {
  try {
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const delta = reply(JSON.parse(Buffer.concat(chunks)));
    res.writeHead(200,{'Content-Type':'text/event-stream'});
    res.end('data: '+JSON.stringify({choices:[{delta}]})+'\n\ndata: [DONE]\n\n');
  } catch (e) { errors.push(e.message); res.writeHead(500).end('fixture error'); }
});
async function main() {
  await new Promise(resolve => provider.listen(0,'127.0.0.1',resolve));
  const baseUrl = 'http://127.0.0.1:'+provider.address().port+'/v1';
  fs.writeFileSync(path.join(data,'ai-models.json'),JSON.stringify([{id:'test-brain',model:'test-brain',
    type:'i2t',name:'分镜测试',usages:['text'],authMode:'none',enabled:true,baseUrl}]));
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
      viewport:{width:1440,height:900},reducedMotion:'no-preference'});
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
    const {project} = await (await context.request.post(origin+'/api/projects',{data:{projectName:'分镜验证',
      nodes:[{id:'story',type:'prompt',title:'末班车',copy:story,left:100,top:80}],edges:[]}})).json();
    await page.goto(origin+'/?project='+project.id);
    await page.locator('#agentOrb').click();
    await page.locator('#agentInput').fill('把末班车改编为两镜，写入脚本节点');
    const node = page.locator('.flow-node[data-node=script]');
    await page.locator('#agentInput').press('Enter');
    await node.locator('.script-shot-preview .agent-text-glyph').first().waitFor();
    const delays = await node.locator('.script-shot-preview div:first-child .agent-text-glyph').evaluateAll(
      items=>items.map(el=>parseFloat(getComputedStyle(el).animationDelay)));
    assert.ok(delays.length>2 && delays[1]>delays[0]);
    await page.getByText('已核对两镜。').last().waitFor();
    let saved;
    for (let i=0;i<60;i++) {
      saved = (await (await context.request.get(origin+'/api/projects/'+project.id)).json()).project;
      if (saved.nodes.some(n=>n.type==='script') && saved.edges.length) break;
      await new Promise(resolve=>setTimeout(resolve,120));
    }
    const script = saved.nodes.find(n=>n.type==='script');
    assert.ok(saved.edges.some(e=>e.source==='story' && e.target===script.id));
    await page.reload();
    await node.waitFor();
    assert.equal(await node.getAttribute('data-script-view'),'table');
    const rows = JSON.parse(await node.getAttribute('data-shots'));
    assert.equal(rows[0].dialogueLines[0].roleId,JSON.parse(await node.getAttribute('data-script-assets'))[0].id);
    assert.deepEqual(rows.map(r=>r.description),shots.map(r=>r.description));
    await node.locator('[data-media-action="script-open"]').click();
    const panel = page.locator('#scriptPanel');
    await panel.waitFor();
    assert.equal(await panel.locator('[data-script-row]').count(),2);
    assert.match(await panel.innerText(),/等等我/);
    await panel.locator('[data-script-stage=assets]').click();
    assert.match(await panel.innerText(),/蓝调写实/);
    assert.equal(await panel.locator('[data-script-asset]').count(),2);
    await panel.locator('[data-script-stage=prompts]').click();
    assert.match(await panel.innerText(),/1\/2 已合成/);
    assert.deepEqual(errors,[]);
    console.log('PASS: Agent stream, animated preview, link, saved shots, native dialogue, assets and prompt stages after reload');
  } finally {
    await browser?.close();
    server.kill();
  }
}
main().catch(error=>{console.error(error,errors);process.exitCode=1;}).finally(()=>provider.close());
