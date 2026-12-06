const assert = require('node:assert/strict');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const readline = require('node:readline');
const {chromium} = require('../tools/openfilm/node_modules/.pnpm/playwright-core@1.61.1/node_modules/playwright-core');
const browserAccess = require('./local-browser-access.cjs');
const root = path.resolve(__dirname, '..');

async function exercise(page, origin, headers) {
  const node = {id:'note', type:'prompt', title:'小站', copy:'凌晨，小站的管理员提着一盏灯。\n站台上有一列空车。', left:60, top:170};
  const result = await page.request.post(origin+'/api/projects', {headers, data:{projectName:'节点工具测试',nodes:[node],edges:[]}});
  assert.ok(result.ok());
  const {project} = await result.json();
  const calls = [], errors = [];
  const creationPrompt = '基于我的输入，继续创作关键锚点素材和视频。';
  const savedSession = {id:'test-session-4',title:'锚点素材视频创作',projectId:project.id};
  const plan = {title:'锚点素材制作计划',steps:['为小站生成角色肖像']};
  const legacyError = '调用语言模型失败：URLError: <urlopen error [SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol (_ssl.c:1010)>';
  const tlsError = '调用语言模型失败：TLS 连接提前中断，无法确认服务商是否收到本轮请求。';
  let release, hold = false;
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) return route.abort();
    switch (url.pathname) {
      case '/api/agent/sessions':
        if (calls.length >= 4) return route.fulfill({json:{sessions:[savedSession]}});
        return route.fulfill({json:{sessions:[]}});
      case '/api/agent/sessions/test-session-4':
        return route.fulfill({json:{session:{...savedSession,messages:[
          {role:'user',content:calls[3].message},
          {role:'assistant',tool_calls:[{id:'make-plan',function:{name:'propose_plan',arguments:JSON.stringify(plan)}}]},
          {role:'tool',tool_call_id:'make-plan',content:JSON.stringify({ok:true})},
        ]}}});
      case '/api/agent/community-skills': return route.fulfill({json:{skills:[], count:0}});
      case '/api/agent/quote': return route.fulfill({json:{quote:{canAfford:true,amount:0,requiredBalance:0}}});
      case '/api/agent/chat': {
        calls.push(route.request().postDataJSON());
        if (hold) await new Promise(resolve => { release = resolve; });
        const id = calls.at(-1).sessionId || 'test-session-'+calls.length;
        let reply = [{type:'text',delta:'已收到'}];
        if (calls.length === 4) reply = [{type:'plan',plan},{type:'error',message:legacyError}];
        if (calls.length === 5) reply = [{type:'error',message:tlsError}];
        const events = [{type:'session',sessionId:id},...reply,{type:'done',sessionId:id}];
        return route.fulfill({contentType:'text/event-stream',body:events.map(e=>'data: '+JSON.stringify(e)+'\n\n').join('')});
      }
      default:
        if (url.pathname.startsWith('/api/ai/') && route.request().method()==='POST' || url.pathname==='/api/generate') {
          errors.push('unexpected model request '+url.pathname);
          return route.abort();
        }
        return route.continue();
    }
  });
  await page.addInitScript(()=>localStorage.setItem('canvasflow-startup-animation', JSON.stringify({enabled:false})));
  await page.goto(origin+'/?project='+project.id);
  const toolbar = page.locator('#nodeQuickToolbar');
  const owner = page.locator('[data-node-id=note] .node-title');
  const toggle = toolbar.getByRole('button',{name:'生成角色图'});
  await owner.click();
  await toggle.click();
  const menu = page.getByRole('menu',{name:'选择生成图片类型'});
  assert.deepEqual(await menu.getByRole('menuitem').allTextContents(),['生成角色图','生成场景图','生成道具图']);
  await page.keyboard.press('Escape');
  assert.ok(await menu.isHidden());
  assert.equal(calls.length,0);
  for (const [index, label] of ['生成角色图','生成场景图','生成道具图','全能创作'].entries()) {
    hold = index === 0;
    const sent = page.waitForRequest(r => r.url()===origin+'/api/agent/chat');
    if (index < 3) {
      await toggle.click();
      await menu.getByRole('menuitem',{name:label}).click();
    } else {
      await toolbar.getByRole('button',{name:label}).click();
    }
    const payload = (await sent).postDataJSON();
    const input = page.locator('#agentInput');
    await page.locator('#agentDrawer').waitFor();
    if (hold) {
      await page.locator('#agentCloseBtn').click();
      await toolbar.getByRole('button',{name:'全能创作'}).click();
      assert.ok(await input.isDisabled());
      assert.equal(calls.length,1);
      release();
      hold = false;
    }
    await page.waitForFunction(()=>!document.getElementById('agentInput').disabled);
    assert.equal(calls.length,index+1);
    assert.equal(payload.anchorNodeId,node.id);
    assert.equal(payload.canvas.projectId,project.id);
    assert.equal(payload.mode,'allround');
    assert.equal(payload.genMode,'manual');
    assert.ok(!payload.sessionId);
    assert.ok(payload.message.includes(index===3 ? '关键锚点素材和视频' : label.slice(2)));
    const reference = JSON.parse(payload.message.split('来源文本节点：\n')[1]);
    assert.equal(reference.id,node.id);
    assert.equal(reference.text,node.copy);
    assert.equal(reference.title,node.title);
    const bubble = page.locator('.agent-msg-user .agent-bubble');
    if (index === 3) {
      assert.equal(payload.message.split('\n\n')[0], creationPrompt);
      assert.equal(await bubble.locator(':scope > :first-child.agent-node-reference').textContent(), node.title);
      assert.equal(await bubble.textContent(), node.title+' '+creationPrompt);
    } else {
      assert.equal(await bubble.innerText(), label+' · @'+node.title);
    }
    if (index!==3) await page.locator('#agentCloseBtn').click();
  }
  const resume = page.getByRole('button',{name:'继续对话',exact:true});
  const log = page.locator('#agentMessages');
  await resume.waitFor();
  assert.ok((await log.textContent()).includes(plan.title));
  assert.ok((await log.textContent()).includes('TLS 连接中断'));
  assert.ok(!(await log.textContent()).includes('URLError'));
  const input = page.locator('#agentInput');
  await input.fill('我的草稿');
  await resume.click();
  assert.equal(await input.inputValue(),'我的草稿');
  assert.equal(calls.length,4);
  await input.fill('');
  const followup = page.waitForRequest(r=>r.url()===origin+'/api/agent/chat');
  await resume.click();
  const resumed = (await followup).postDataJSON();
  assert.equal(resumed.sessionId,savedSession.id);
  assert.ok(resumed.message.includes('继续未完成的步骤'));
  assert.ok(!resumed.message.includes(creationPrompt));
  await page.waitForFunction(()=>!document.getElementById('agentInput').disabled);
  assert.ok((await log.textContent()).includes(tlsError));
  assert.ok(await resume.isVisible());
  await page.getByRole('button',{name:'历史对话'}).click();
  await page.getByRole('button',{name:savedSession.title,exact:true}).click();
  await page.locator('#agentSessions').waitFor({state:'hidden'});
  const restored = page.locator('.agent-msg-user .agent-bubble');
  assert.equal(await restored.locator('.agent-node-reference').textContent(),node.title);
  assert.equal(await restored.textContent(), node.title+' '+creationPrompt);
  assert.ok((await log.textContent()).includes(plan.title));
  await resume.waitFor();
  assert.equal(calls.length,5);
  const fromHistory = page.waitForRequest(r=>r.url()===origin+'/api/agent/chat');
  await resume.click();
  assert.equal((await fromHistory).postDataJSON().sessionId,savedSession.id);
  await page.waitForFunction(()=>!document.getElementById('agentInput').disabled);
  assert.ok(await resume.isHidden());
  await page.locator('#agentCloseBtn').click();
  const copy = page.locator('[data-node-id=note] .node-copy');
  const save = toolbar.getByRole('button',{name:'保存为预设提示词'});
  async function editBody(text) {
    await copy.dblclick();
    await copy.fill(text);
    await copy.press('Control+Enter');
  }
  await editBody('字'.repeat(5001));
  assert.ok(await save.isDisabled());
  assert.equal(await save.getAttribute('title'),'文本内容超过5000字，不支持保存为预设');
  const validPrompt = '字'.repeat(4999)+'🌱';
  await editBody(validPrompt);
  assert.ok(await save.isEnabled());
  const put = page.waitForResponse(r=>r.url()===origin+'/api/projects/'+project.id && r.request().method()==='PUT'
    && r.request().postDataJSON().nodes?.some(n=>n.id===node.id && n.promptPresetBaseline?.hash));
  await save.click();
  assert.ok(await save.isDisabled());
  assert.equal(await save.getAttribute('title'),'提示词已保存');
  assert.ok((await put).ok());
  // Removing the shelf isolates the baseline restored from the project on disk.
  await page.evaluate(()=>Object.keys(localStorage).filter(k=>k.startsWith('canvasflow.prompt-library.v1:')).forEach(k=>localStorage.removeItem(k)));
  await page.reload();
  await owner.click();
  assert.equal(await copy.textContent(),validPrompt);
  assert.ok(await save.isDisabled());
  assert.equal(await save.getAttribute('title'),'提示词已保存');
  await editBody(node.copy);
  assert.ok(await save.isEnabled());
  const hideSidebar = page.getByRole('button',{name:'隐藏侧边栏'});
  if (await hideSidebar.isVisible()) await hideSidebar.click();
  await page.setViewportSize({width:390,height:844});
  await owner.click();
  assert.ok(await toggle.locator('span').isHidden());
  await toggle.click();
  const box = await menu.boundingBox();
  assert.ok(box.x >= 0 && box.x+box.width <= 390);
  await page.keyboard.press('Escape');
  assert.deepEqual(errors,[]);
}

async function exerciseProjectSwitch(page,origin,headers) {
  const create=async (name,id)=>{
    const response=await page.request.post(origin+'/api/projects',{headers,data:{projectName:name,nodes:[{id,type:'prompt',title:name,copy:name,left:50,top:50}],edges:[]}});
    assert.equal(response.ok(),true);
    return (await response.json()).project;
  };
  const source=await create('原画布','original-note'),target=await create('目标画布','target-note');
  const workspaceId=(await (await page.request.get(origin+'/api/projects',{headers})).json()).workspaceId;
  const requests=[];
  await page.route('**/api/agent/chat',async route=>{
    requests.push(route.request().postDataJSON());
    const targetProject={id:target.id,name:target.projectName,workspaceId,canEdit:true};
    const events=requests.length===1?[
      {type:'session',sessionId:'old-project-session'},
      {type:'tool_call',id:'go',name:'open_canvas_project',args:{projectId:target.id}},
      {type:'tool_result',id:'go',name:'open_canvas_project',ok:true,summary:target.projectName,effects:[],openProject:targetProject},
      {type:'done',sessionId:'old-project-session'},
    ]:[{type:'text',delta:'目标画布核验完成'},{type:'done',sessionId:'new-project-session'}];
    await route.fulfill({contentType:'text/event-stream',body:events.map(e=>'data: '+JSON.stringify(e)+'\n\n').join('')});
  });
  await page.goto(origin+'/?project='+source.id);
  await page.locator('[data-node-id="original-note"]').waitFor();
  await page.locator('#agentOrb').click();
  const send=async text=>{await page.locator('#agentInput').fill(text);await page.locator('#agentInput').press('Enter');};
  await send('打开目标画布');
  const link=page.getByRole('button',{name:'打开画布 · 目标画布'});
  await link.waitFor();
  assert.equal(new URL(page.url()).searchParams.get('project'),source.id);
  await link.click();
  await page.locator('[data-node-id="target-note"]').waitFor();
  assert.equal(new URL(page.url()).searchParams.get('project'),target.id);
  if(!await page.locator('#agentInput').isVisible())await page.locator('#agentOrb').click();
  await send('读取目标画布');
  await page.getByText('目标画布核验完成',{exact:true}).last().waitFor();
  assert.equal(requests.length,2);
  assert.equal(requests[0].canvas.projectId,source.id);
  assert.equal(requests[1].canvas.projectId,target.id);
  assert.notEqual(requests[1].sessionId,'old-project-session');
  const saved=(await (await page.request.get(origin+'/api/projects/'+source.id,{headers})).json()).project;
  assert.deepEqual(saved.nodes.map(n=>n.id),['original-note']);
}

async function main() {
  const fixture = [
    'import sys,os,tempfile,json,threading',
    'with tempfile.TemporaryDirectory(prefix="cf-text-agent-") as data:',
    '    os.environ.update(CANVASFLOW_DATA_DIR=data, LOCALAPPDATA=data)',
    '    import server',
    '    server.Handler.log_message=lambda *args: None',
    '    with server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler) as http:',
    '        threading.Thread(target=http.serve_forever,daemon=True).start()',
    '        print(json.dumps(dict(origin="http://127.0.0.1:"+str(http.server_port),data=data)),flush=True)',
    '        sys.stdin.readline();http.shutdown()',
  ].join('\n');
  const child = spawn(path.join(root,'.runtime/python/python.exe'),['-u','-c',fixture],{cwd:root,windowsHide:true,stdio:['pipe','pipe','inherit']});
  const exit = once(child,'exit');
  let browser;
  try {
    const output = readline.createInterface({input:child.stdout});
    for await (const line of output) {
      if (!line.startsWith('{"origin"')) continue;
      const {origin,data} = JSON.parse(line);
      const {headers} = browserAccess(root,data,origin);
      browser = await chromium.launch({executablePath:path.join(root,'.runtime/openfilm-browser/chromium_headless_shell-1228/chrome-headless-shell-win64/chrome-headless-shell.exe')});
      const page = await browser.newPage({extraHTTPHeaders:headers,viewport:{width:1417,height:881},reducedMotion:'reduce'});
      page.setDefaultTimeout(7000);
      await exercise(page,origin,headers);
      await exerciseProjectSwitch(page,origin,headers);
      console.log('Text-node Agent actions, project switch, fresh conversation, followup and busy guard passed.');
      return;
    }
    throw Error('Isolated server did not start');
  } finally { await browser?.close(); child.stdin.end('\n'); await exit; }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
