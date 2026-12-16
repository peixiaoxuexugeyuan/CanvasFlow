// Isolated local browser regression; community and AI responses are fixtures, no public writes.
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {spawn}=require('node:child_process');
const {chromium}=require('../tools/openfilm/node_modules/.pnpm/playwright-core@1.61.1/node_modules/playwright-core');
const root=path.resolve(__dirname,'..'),data=fs.mkdtempSync(path.join(os.tmpdir(),'canvasflow-community-check-'));
const port=5198,origin=`http://127.0.0.1:${port}`,endpoint='/api/agent/community-skills';
const server=spawn(path.join(root,'.runtime/python/python.exe'),['server.py',String(port)],{cwd:root,env:{...process.env,CANVASFLOW_DATA_DIR:data,LOCALAPPDATA:data},windowsHide:true,stdio:'ignore'});

const wait=ms=>new Promise(r=>setTimeout(r,ms));let browser;
(async()=>{
  for(let i=0;i<60;i++){try{if((await fetch(origin)).ok)break;}catch{}await wait(250);}
  browser=await chromium.launch({executablePath:path.join(root,'.runtime/openfilm-browser/chromium_headless_shell-1228/chrome-headless-shell-win64/chrome-headless-shell.exe'),headless:true});
  const context=await browser.newContext({viewport:{width:1092,height:871},reducedMotion:'reduce'});
  await context.addInitScript(()=>localStorage.setItem('canvasflow-startup-animation',JSON.stringify({enabled:false})));
  const page=await context.newPage(),errors=[],messages=[];
  page.on('pageerror',e=>errors.push(e.message));
  const item={id:'community-browser-test',name:'社区镜头测试',description:'完整多文件技能包',type:'视频',category:'专业影视',author:'测试创作者',contentHash:'a'.repeat(64),fileCount:2,primarySkillFilePath:'SKILL.md',scenario:'测试场景',usage:'提供镜头要求',output:'分镜表'};
  const mirror={...item,id:'app-hub-film-shot',appId:'hub-film-shot',origin:'application',name:'AI电影镜头设计师'};
  async function checkHubSkills(expectedNames,tab='Skill'){
    const home=page.locator('#contentView .cah-library');
    await home.getByRole('tab',{name:tab,exact:true}).click();
    const labels=expectedNames.map(name=>'查看技能：'+name).sort();
    const cardLabels=surface=>surface.locator('.cah-card-open').evaluateAll(cards=>cards.map(c=>c.getAttribute('aria-label')).sort());
    assert.deepEqual(await cardLabels(home),labels,'Home '+tab);
    await page.getByRole('button',{name:'Skill',exact:true}).click();
    const picker=page.locator('.cah-popover-skill');
    await picker.getByRole('tab',{name:tab==='Skill'?'通用':tab,exact:true}).click();
    assert.equal(await picker.locator('.cah-pop-list button').count(),expectedNames.length,'Quick picker '+tab);
    for(const name of expectedNames)assert.equal(await picker.locator('.cah-pop-list button').filter({hasText:name}).count(),1);
    await picker.getByRole('button',{name:'全部',exact:true}).click();
    const library=page.getByRole('dialog',{name:'全部 Skill'});
    await library.getByRole('tab',{name:tab,exact:true}).click();
    assert.deepEqual(await cardLabels(library),labels,'Full picker '+tab);
    await library.getByRole('button',{name:'关闭全部 Skill'}).click();
  }
  const files=[{path:'SKILL.md',content:'# 社区镜头测试\n[镜头参考](references/camera.md)'},{path:'references/camera.md',content:'完整参考正文：保持空间轴线。'}];
  let items=[mirror,item],offline=false,withdrawn=false,version='a',account=null,sessionId='',loginCount=0;
  const envelope=()=>({scope:'favorites',account,sessionId});
  const communityWrites=[];
  let finishBootstrap,bootstrapStarted;
  const started=new Promise(resolve=>{bootstrapStarted=resolve;});
  const resumeStartup=new Promise(resolve=>{finishBootstrap=resolve;});
  await context.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url());
    if(req.method()!=='GET'&&(url.hostname==='skill.zzzapi.xyz'||url.pathname.startsWith(endpoint)||url.pathname.startsWith('/api/me/favorites')))communityWrites.push(req.method()+' '+url.pathname);
    if(url.origin!==origin)return route.abort();
    if(url.pathname==='/api/local/bootstrap'){bootstrapStarted();await resumeStartup;return route.continue();}
    if(url.pathname==='/api/agent/community-session/login'){
      const body=req.postDataJSON();assert.equal(body.sessionId,sessionId);
      const name=body.email.split('@')[0];
      account={id:'fixture-'+name,name};sessionId='session-'+(++loginCount);
      return route.fulfill({json:envelope()});
    }
    if(url.pathname==='/api/agent/community-session/logout'){
      assert.equal(req.postDataJSON().sessionId,sessionId);account=null;sessionId='';return route.fulfill({json:envelope()});
    }
    if(url.pathname==='/api/agent/community-session')return route.fulfill({json:envelope()});
    if(url.pathname===endpoint)return route.fulfill({status:offline?502:200,json:offline?{message:'社区暂时无法连接，本地技能仍可使用'}:{...envelope(),schemaVersion:1,skills:account?items:[],count:account?items.length:0,syncedAt:Date.now()/1000}});
    if(url.pathname===endpoint+'/'+item.id)return route.fulfill({status:withdrawn?404:200,json:withdrawn?{message:'该社区 Skill 已下架'}:{...envelope(),skill:{...item,contentHash:version.repeat(64),files:files.map((f,i)=>i?{...f,content:f.content+' 版本'+version}:f)}}});
    if(url.pathname==='/api/agent/models')return route.fulfill({json:{models:[{id:'test-text',name:'测试文本模型',model:'test-text',type:'text',enabled:true,hasKey:true}],autoPick:{text:'test-text'}}});
    if(url.pathname==='/api/agent/quote')return route.fulfill({json:{quote:{canAfford:true,requiredBalance:0,amount:0,items:[]}}});
    if(url.pathname==='/api/agent/chat'){messages.push(req.postDataJSON());return route.fulfill({contentType:'text/event-stream',body:'data: '+JSON.stringify({type:'text',delta:'已收到完整文档'})+'\n\ndata: '+JSON.stringify({type:'done'})+'\n\n'});}
    return route.continue();
  });
  await page.goto(require('./local-browser-access.cjs')(root,data,origin).link);
  await page.waitForURL(origin+'/',{waitUntil:'domcontentloaded'});await started;
  await page.locator('[data-view="agent-hub"]').click();
  await page.locator('.cah-community-status').filter({hasText:'登录后同步社区收藏'}).waitFor();
  await checkHubSkills([]);
  await page.getByRole('button',{name:'登录社区',exact:true}).click();
  const login=page.getByRole('dialog',{name:'登录 Skill 社区'});
  await login.getByLabel('社区邮箱').fill('a@example.invalid');
  finishBootstrap();
  await page.waitForFunction(()=>document.querySelector('#saveStatus')?.textContent==='添加节点后自动保存');
  assert.equal(await login.getByLabel('社区邮箱').inputValue(),'a@example.invalid','Startup must keep the latest navigation and open login form');
  await login.getByLabel('密码').fill('test-only');
  await login.getByRole('button',{name:'登录并同步收藏'}).click();
  await page.locator('.cah-community-status').filter({hasText:'已同步 2'}).waitFor();
  await checkHubSkills([item.name,mirror.name]);
  await checkHubSkills([],'收藏');
  await page.locator('.cah-tabs').getByRole('tab',{name:'Skill',exact:true}).click();
  await page.locator('.cah-categories').getByRole('button',{name:'社区',exact:true}).click();
  assert.equal(await page.locator('.cah-card').count(),2,'Mirror and built-in share one card');
  assert.match(await page.locator('.cah-card').first().innerText(),/测试创作者/);
  await page.getByRole('button',{name:'收藏：'+mirror.name,exact:true}).click();
  await page.getByRole('button',{name:'查看技能：社区镜头测试',exact:true}).click();
  await page.locator('.cah-dialog').waitFor();
  assert.equal(await page.locator('.cah-file-select option').count(),2);
  await page.getByRole('combobox',{name:'选择 Skill 文件'}).selectOption({label:'references/camera.md'});
  assert.match(await page.locator('.cah-file-content').innerText(),/保持空间轴线/);
  await page.getByRole('button',{name:'收藏技能',exact:true}).click();
  assert.equal(await page.getByRole('button',{name:'取消收藏技能',exact:true}).getAttribute('aria-pressed'),'true');
  await page.getByRole('button',{name:'关闭技能详情',exact:true}).click();
  await checkHubSkills([item.name,mirror.name],'收藏');
  await page.getByRole('button',{name:'取消收藏：'+mirror.name,exact:true}).click();
  await checkHubSkills([item.name],'收藏');
  await checkHubSkills([item.name,mirror.name]);

  // A local star survives a reload; the very same remote skill starts unstarred for B.
  await page.reload();
  await page.locator('[data-view="agent-hub"]').click();
  await page.locator('.cah-community-status').filter({hasText:'a · 已同步 2'}).waitFor();
  await checkHubSkills([item.name],'收藏');
  const secondTab=await context.newPage();
  await secondTab.goto(origin);
  await secondTab.locator('[data-view="agent-hub"]').click();
  await secondTab.locator('.cah-community-status').filter({hasText:'a · 已同步 2'}).waitFor();
  await secondTab.getByRole('button',{name:'收藏：'+mirror.name,exact:true}).click();
  const firstTabStar=page.getByRole('button',{name:'取消收藏：'+mirror.name,exact:true});
  await firstTabStar.waitFor({state:'visible'});
  await firstTabStar.click();
  await secondTab.getByRole('button',{name:'收藏：'+mirror.name,exact:true}).waitFor({state:'visible'});
  await secondTab.close();
  async function switchAccount(name) {
    await page.getByRole('button',{name:'退出社区账号'}).click();
    await page.getByRole('button',{name:'登录社区',exact:true}).click();
    await login.getByLabel('社区邮箱').fill(name+'@example.invalid');
    await login.getByLabel('密码').fill('test-only');
    await login.getByRole('button',{name:'登录并同步收藏'}).click();
    await page.locator('.cah-community-status').filter({hasText:name+' · 已同步 2'}).waitFor();
  }
  await switchAccount('b');
  await checkHubSkills([item.name,mirror.name]);
  await checkHubSkills([],'收藏');
  await page.locator('.cah-tabs').getByRole('tab',{name:'Skill',exact:true}).click();
  await page.getByRole('button',{name:'收藏：'+mirror.name,exact:true}).click();
  await checkHubSkills([mirror.name],'收藏');
  await switchAccount('a');
  await checkHubSkills([item.name],'收藏');

  offline=true;await page.getByRole('button',{name:'同步收藏',exact:true}).click();
  await page.locator('.cah-community-status').filter({hasText:'无法连接'}).waitFor();
  assert.equal(await page.locator('.cah-card').count(),0,'Unavailable authorization removes remote entries');
  await checkHubSkills([]);
  await checkHubSkills([],'收藏');
  offline=false;await page.getByRole('button',{name:'同步收藏',exact:true}).click();
  await page.locator('.cah-community-status').filter({hasText:'已同步 2'}).waitFor();
  await page.getByRole('button',{name:'查看技能：社区镜头测试',exact:true}).click();
  await page.getByRole('button',{name:'添加 Skill',exact:true}).click();
  // A new published version between catalog and send must reach expansion, not an empty prompt.
  version='b';
  await page.getByRole('textbox',{name:'描述你的创作灵感'}).fill('拍摄一个雨夜镜头');
  await page.getByRole('button',{name:'开始工作流',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('#agentDrawer')&&!document.querySelector('#agentDrawer').hidden);
  for(let i=0;i<80&&!messages.length;i++)await wait(100);
  assert.equal(messages.length,1);assert.match(messages[0].message,/完整参考正文/);assert.match(messages[0].message,/版本b/);
  assert.ok(!messages[0].message.includes('[[技能:'));assert.ok(messages[0].canvas.projectId);
  await page.waitForFunction(()=>!document.querySelector('#agentInput').disabled);
  // The canvas chat also resolves unloaded tokens and checks publication again before each send.
  await page.locator('#agentInput').fill('[[技能:community-browser-test]] 再试一个镜头');
  await page.locator('#agentInput').press('Enter');
  for(let i=0;i<80&&messages.length<2;i++)await wait(100);
  assert.equal(messages.length,2);assert.match(messages[1].message,/完整参考正文/);
  await page.waitForFunction(()=>!document.querySelector('#agentInput').disabled);
  withdrawn=true;
  await page.locator('#agentInput').fill('[[技能:community-browser-test]] 不应发送');
  await page.locator('#agentInput').press('Enter');
  await page.getByText('该社区 Skill 已下架',{exact:true}).waitFor();
  assert.equal(messages.length,2);
  const showSidebar=page.getByRole('button',{name:'显示侧边栏',exact:true});
  if(await showSidebar.isVisible())await showSidebar.click();
  await page.locator('[data-view="agent-hub"]').click();
  await page.locator('.cah-tabs').getByRole('tab',{name:'收藏',exact:true}).click();
  await page.locator('.cah-categories').getByRole('button',{name:'社区',exact:true}).click();
  items=[mirror];await page.getByRole('button',{name:'同步收藏',exact:true}).click();
  await page.locator('.cah-community-status').filter({hasText:'已同步 1'}).waitFor();
  await checkHubSkills([mirror.name]);
  await checkHubSkills([],'收藏');
  items=[];await page.getByRole('button',{name:'同步收藏',exact:true}).click();
  await page.locator('.cah-community-status').filter({hasText:'已同步 0'}).waitFor();
  await checkHubSkills([]);
  await page.getByRole('button',{name:'退出社区账号'}).click();
  await page.getByRole('button',{name:'登录社区',exact:true}).waitFor();
  assert.equal(await page.locator('.cah-card').count(),0);
  await checkHubSkills([]);
  items=[{...item,id:'community-second',name:'第二账号的收藏'}];
  await page.getByRole('button',{name:'登录社区',exact:true}).click();
  await login.getByLabel('社区邮箱').fill('b@example.invalid');
  await login.getByLabel('密码').fill('test-only');
  await login.getByRole('button',{name:'登录并同步收藏'}).click();
  await page.locator('.cah-community-status').filter({hasText:'b · 已同步 1'}).waitFor();
  assert.equal(await page.locator('.cah-card').count(),1);
  assert.match(await page.locator('.cah-card').innerText(),/第二账号的收藏/);
  assert.deepEqual(communityWrites,[],'App stars never write to website favorites');
  await page.setViewportSize({width:390,height:844});
  assert.ok(await page.locator('.cah-library-head').evaluate(e=>e.scrollWidth<=e.clientWidth+1));
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({ok:true,checks:['navigation before bootstrap','home and both pickers distinguish synchronized skills from local stars','no default skills for guests, failures or empty favorites','mirror dedup','local stars survive reload and account switches','account isolation for the same item','local star removal leaves the synced item intact','no writes to community favorites','community filtering','actual author','all reference documents','offline revocation','version change before send','new canvas auto-send','canvas chat integration','withdrawal blocks execution','mobile controls']}));
})().catch(e=>{console.error(e);process.exitCode=1;}).finally(async()=>{
  await browser?.close();
  if(server.exitCode===null&&server.signalCode===null){
    const stopped=new Promise(resolve=>server.once('exit',resolve));server.kill();await stopped;
  }
  const directory=fs.realpathSync(data),parent=fs.realpathSync(os.tmpdir());
  if(path.dirname(directory)===parent&&path.basename(directory).startsWith('canvasflow-community-check-'))
    fs.rmSync(directory,{recursive:true,force:true,maxRetries:4,retryDelay:100});
});
