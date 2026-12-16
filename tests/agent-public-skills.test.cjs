const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const {createHash}=require('node:crypto');
const root=path.join(__dirname,'..');
const base=path.join(root,'assets/agent-skills/catalog');
const manifest=JSON.parse(fs.readFileSync(path.join(base,'manifest.json'),'utf8'));
function boot(fetch){
  const c=vm.createContext({window:{},fetch,URL,Map,Set});
  for(const file of ['agent-skill-catalog.js','agent-public-skills.js','agent-skill-details.js','agent-hub.js'])vm.runInContext(fs.readFileSync(path.join(root,file),'utf8'),c);
  return c.window;
}
test('every public document matches its provenance hash and local bundle, including case-sensitive paths',()=>{
  let count=0,bytes=0;
  for(const skill of manifest.skills){
    const dir=path.join(base,skill.templateUuid),bundle=JSON.parse(fs.readFileSync(path.join(dir,'bundle.bin'),'utf8'));
    assert.equal(bundle.files.length,skill.files.length);
    assert.ok(bundle.files.some(f=>f.path===bundle.primarySkillFilePath));
    for(const file of skill.files){
      const raw=fs.readFileSync(path.join(dir,'files',file.diskPath));
      assert.equal(raw.length,file.bytes);bytes+=raw.length;count++;
      assert.equal(createHash('sha256').update(raw).digest('hex'),file.sha256);
      assert.equal(raw.toString('utf8'),bundle.files.find(f=>f.path===file.path).content);
    }
  }
  assert.equal(count,2460);assert.equal(bytes,manifest.summary.contentBytes);
  assert.equal(manifest.skills.length,844);assert.equal(manifest.unavailable.length,811);
});
test('catalog merges old cards without duplicating templates or changing saved favorite IDs',()=>{
  const w=boot(()=>assert.fail('metadata must not fetch content'));
  const skills=w.CanvasFlowAgentHub.presets;
  const ids=skills.map(s=>s.details?.templateUuid).filter(Boolean);
  assert.equal(new Set(ids).size,ids.length);
  assert.equal(skills.filter(s=>s.bundleUrl&&!s.creationRoute).length,844);
  assert.equal(skills.find(s=>s.details?.templateUuid==='574f2608cf4a430eb5b1546dd60bcb29').id,'hub-film-shot');
  assert.equal(skills.find(s=>s.id==='hub-shot-remix').bundleUrl,undefined);
});
test('lazy load includes exact main and reference files, deduplicates requests and uses local URLs',async()=>{
  let calls=0;
  const w=boot(async url=>{calls++;assert.match(url,/^assets\/agent-skills\/catalog\/[a-f0-9]+\/bundle.bin$/);return {ok:true,json:async()=>JSON.parse(fs.readFileSync(path.join(root,url),'utf8'))};});
  const skill=w.CanvasFlowAgentHub.presets.find(s=>s.id==='hub-film-shot');
  assert.equal(skill.prompt,'');assert.equal(calls,0);
  await Promise.all([w.CanvasFlowPublicSkills.load(skill),w.CanvasFlowPublicSkills.load(skill)]);
  assert.equal(calls,1);assert.equal(skill.details.files.length,3);
  for(const f of skill.details.files)assert.ok(skill.prompt.includes(f.content));
  await w.CanvasFlowPublicSkills.load(skill);assert.equal(calls,1);
});
test('built-in creation routes expose the packaged instructions in the Hub and keep stable skill tokens',async()=>{
  const w=boot(async url=>({ok:true,json:async()=>JSON.parse(fs.readFileSync(path.join(root,url),'utf8'))}));
  const routes=w.CanvasFlowAgentHub.presets.filter(s=>s.creationRoute);
  const release=fs.readFileSync(path.join(root,'tools/release/files.txt'),'utf8').split(/\r?\n/);
  assert.deepEqual(Array.from(routes,s=>s.id),['canvasflow-use','canvasflow-to-treatment','canvasflow-blender-live-action','music-driven-product-ad']);
  for(const s of routes){
    assert.equal(s.id,s.tokenName);
    assert.ok(release.includes(s.bundleUrl));
    await w.CanvasFlowPublicSkills.load(s);
    assert.equal(s.prompt,s.details.files.find(f=>f.path===s.details.primarySkillFilePath).content);
    assert.ok(s.prompt.length>150);
  }
  for(const s of routes.slice(1))assert.ok(routes[0].prompt.includes(s.id));
});
test('failed bundles remain retryable and cannot masquerade as another skill',async()=>{
  let calls=0;
  const w=boot(async url=>({ok:true,json:async()=>{calls++;return calls===1?{templateUuid:'wrong',files:[]}:JSON.parse(fs.readFileSync(path.join(root,url),'utf8'));}}));
  const skill=w.CanvasFlowAgentHub.presets.find(s=>s.bundleUrl);
  await assert.rejects(w.CanvasFlowPublicSkills.load(skill),/不完整/);
  assert.equal(skill.documentsLoaded,false);assert.equal(skill.prompt,'');
  await w.CanvasFlowPublicSkills.load(skill);assert.equal(skill.documentsLoaded,true);assert.equal(calls,2);
});
test('stable ID tokens resolve the selected skill even when titles collide',()=>{
  const source=fs.readFileSync(path.join(root,'app.js'),'utf8');
  const start=source.indexOf('const AGENT_SKILL_TOKEN_RE'),end=source.indexOf('function agentRenderHighlight()',start);
  const items=[{id:'catalog-one',title:'同名技能'},{id:'catalog-two',title:'同名技能'}];
  const c=vm.createContext({agentAllSkills:()=>items,window:{}});vm.runInContext(source.slice(start,end),c);
  assert.equal(vm.runInContext("agentReferencedSkills('[[技能:catalog-two]]')[0].id",c),'catalog-two');
  assert.equal(vm.runInContext("agentReferencedSkills('[[技能:同名技能]]')[0].id",c),'catalog-one');
});

test('saved catalog favorites and project tokens resolve by immutable template or built-in route',()=>{
  const source=fs.readFileSync(path.join(root,'app.js'),'utf8');
  const items=boot(()=>assert.fail('no network')).CanvasFlowAgentHub.presets;
  const item=items.find(s=>s.bundleUrl && !s.creationRoute && s.id.startsWith('catalog-'));
  const old='archived-'+item.details.templateUuid,route='archived-to-treatment';
  const c=vm.createContext({agentAllSkills:()=>items,agentState:{favSkills:[old,item.id,route]},window:{}});
  vm.runInContext(source.slice(source.indexOf('const AGENT_SKILL_TOKEN_RE'),source.indexOf('function agentRenderHighlight()')),c);
  assert.deepEqual(Array.from(vm.runInContext('agentFavoriteIds()',c)),[item.id,'canvasflow-to-treatment']);
  assert.equal(vm.runInContext('agentSkillForToken('+JSON.stringify(old)+').id',c),item.id);
});

test('app stars are explicit, persistent and isolated by community account',()=>{
  const source=fs.readFileSync(path.join(root,'app.js'),'utf8');
  const uuid='a'.repeat(32), obsolete='community-'+uuid;
  const local={id:'local-skill',title:'我的技能',owned:true,details:{templateUuid:uuid}};
  const mirror={id:'catalog-mirror',title:'镜像',inCommunity:true};
  const remote={id:'community-owned',title:'远程技能',communityId:'community-owned'};
  const skills=[local,mirror,remote], legacy=[local.id,mirror.id,obsolete,remote.id];
  const storage=new Map([['canvasflow-agent-skill-fav',JSON.stringify(legacy)]]);
  let account='first', changeCount=0;
  const localStorage={
    getItem:key=>storage.get(key)??null,
    setItem:(key,value)=>storage.set(key,value),
    removeItem:key=>storage.delete(key),
  };
  function openApp(){
    const window={
      CanvasFlowCommunitySkills:{status:()=>({account:account&&{id:account}})},
      dispatchEvent:event=>{assert.equal(event.type,'canvasflow:skill-favorites-changed');changeCount++;},
    };
    const ctx=vm.createContext({agentAllSkills:()=>skills,agentState:{},window,localStorage,Event});
    vm.runInContext(source.slice(source.indexOf('const AGENT_SKILL_TOKEN_RE'),source.indexOf('function agentRenderHighlight()')),ctx);
    vm.runInContext(source.slice(source.indexOf('function agentToggleFavSkill('),source.indexOf('function agentUseSkill(')),ctx);
    vm.runInContext('agentState.favSkills=agentReadLocalFavorites()',ctx);
    return expr=>vm.runInContext(expr,ctx);
  }
  let app=openApp();
  const ids=()=>Array.from(app('agentFavoriteIds()'));
  assert.deepEqual(ids(),[local.id]);
  assert.equal(app('agentSkillForToken('+JSON.stringify(obsolete)+')'),undefined);
  app('agentToggleFavSkill("community-owned")');
  assert.deepEqual(ids(),[local.id,remote.id]);
  app('agentToggleFavSkill("catalog-mirror")');
  assert.deepEqual(ids(),[local.id,mirror.id,remote.id]);
  assert.deepEqual(JSON.parse(localStorage.getItem('canvasflow-agent-skill-fav')),legacy);
  app=openApp();
  assert.deepEqual(ids(),[local.id,mirror.id,remote.id]);
  account='second';
  assert.deepEqual(ids(),[local.id]);
  app('agentToggleFavSkill("community-owned")');
  assert.deepEqual(ids(),[local.id,remote.id]);
  account=null;
  assert.deepEqual(ids(),[local.id]);
  account='first';
  assert.deepEqual(ids(),[local.id,mirror.id,remote.id]);
  skills.pop();
  app('favoriteCache=undefined');
  assert.deepEqual(ids(),[local.id,mirror.id]);
  app('agentToggleFavSkill("catalog-mirror")');
  assert.deepEqual(ids(),[local.id]);
  assert.equal(changeCount,4);
  skills.push(remote);
  app('favoriteCache=undefined');
  assert.deepEqual(ids(),[local.id,remote.id]);

  const otherTab=openApp();
  otherTab('agentToggleFavSkill("community-owned")');
  const removedKey='canvasflow-agent-community-star:first:'+remote.id;
  app('agentFavoriteStorageChanged({key:'+JSON.stringify(removedKey)+',storageArea:localStorage})');
  assert.deepEqual(ids(),[local.id]);
  assert.equal(changeCount,6);
  account='second';
  assert.deepEqual(ids(),[local.id,remote.id]);
});
