const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
const item={id:'community-example',name:'同名技能',description:'完整包',category:'角色设计',type:'图片',author:'实际作者',contentHash:'a'.repeat(64),fileCount:2,primarySkillFilePath:'SKILL.md'};
const files=[{path:'SKILL.md',content:'主文档 [参考](references/camera.md)'},{path:'references/camera.md',content:'完整参考'}];
const identity={scope:'favorites',account:{id:'account-a',name:'A'},sessionId:'session-a'};
function boot(){
  let response={schemaVersion:1,skills:[{...item}],syncedAt:1000};const requests=[];
  const context=vm.createContext({window:new EventTarget(),Event,URL,AbortSignal,fetch:async(url,options)=>{requests.push({url,options});if(response instanceof Error)throw response;const value=typeof response==='function'?await response(url,options):response;
    return {ok:!value.message,status:value.message?403:200,json:async()=>structuredClone(value.scope===false?value:{...identity,...value})};}});
  for(const name of ['agent-community-skills.js','agent-public-skills.js'])vm.runInContext(fs.readFileSync(path.join(__dirname,'..',name),'utf8'),context);
  return {window:context.window,module:context.window.CanvasFlowCommunitySkills,loader:context.window.CanvasFlowPublicSkills,requests,set:v=>response=v};
}
test('mirrors deduplicate without modifying private Skills or built-in content',async()=>{
  const t=boot();t.set({schemaVersion:1,skills:[item,{...item,id:'app-hub-film-shot',origin:'application',appId:'hub-film-shot'}]});
  await t.module.sync();
  const local=[{id:'hub-film-shot',title:'旧标题',prompt:'本地正文'},{id:'private-one',title:'同名技能',owned:true,prompt:'私有正文'}];
  const merged=t.module.merge(local);
  assert.equal(merged.length,3);assert.equal(merged[0].id,item.id);
  assert.equal(merged.find(s=>s.id==='hub-film-shot').prompt,'本地正文');
  assert.equal(merged.find(s=>s.owned),local[1]);
  assert.equal(merged[0].cat,'专业影视');assert.equal(merged[0].author,'实际作者');
});
test('full reference content reaches the existing public loader and never posts private data',async()=>{
  const t=boot();await t.module.sync();const skill=t.module.merge([])[0];
  t.set({skill:{...item,files}});
  await Promise.all([t.loader.load(skill),t.loader.load(skill)]);
  assert.equal(t.requests.length,2);
  assert.equal(skill.details.files.length,2);for(const file of files)assert.ok(skill.prompt.includes(file.content));
  for(const req of t.requests){assert.ok(req.url.startsWith('/api/agent/community-skills'));assert.equal(req.options.body,undefined);}
});
test('changed versions discard old documents and successful removal clears only remote entries',async()=>{
  const t=boot();await t.module.sync();const old=t.module.merge([])[0];
  t.set({skill:{...item,files}});await t.module.load(old);
  t.set({schemaVersion:1,skills:[{...item,contentHash:'b'.repeat(64)}]});await t.module.sync(true);
  const current=t.module.merge([])[0];assert.notEqual(current,old);assert.equal(current.prompt,'');
  t.set({schemaVersion:1,skills:[]});await t.module.sync(true);
  assert.equal(t.module.merge([{id:'local'}]).length,1);
});
test('offline and legacy public catalogs discard remote entries and report failure',async()=>{
  const t=boot();await t.module.sync();t.set(Error('offline'));
  assert.equal((await t.module.sync(true)).stale,true);assert.equal(t.module.merge([]).length,0);
  t.set({scope:false,skills:[item]});assert.match((await t.module.sync(true)).error,/当前账号/);
  assert.equal(t.module.merge([]).length,0);
});
test('withdrawn or incomplete packages cannot execute stale instructions',async()=>{
  const t=boot();await t.module.sync();const skill=t.module.merge([])[0];
  t.set({skill:{...item,files}});await t.module.load(skill);
  t.set({message:'已下架'});await assert.rejects(t.loader.load(skill),/已下架/);
  assert.equal(skill.prompt,'');assert.equal(skill.details.files,undefined);
  t.set({schemaVersion:1,skills:[item]});await t.module.sync(true);
  const updated=t.module.merge([])[0];t.set({skill:{...item,primarySkillFilePath:'missing.md',files}});
  await assert.rejects(t.module.load(updated),/不完整/);
});

test('switching accounts invalidates pending requests for identical Skill IDs and versions',async()=>{
  const t=boot();await t.module.sync();const old=t.module.merge([])[0];
  let delayed;
  t.set(()=>new Promise(resolve=>{delayed=resolve;}));
  const detail=t.module.load(old);
  const ownerB={account:{id:'b',name:'B'},sessionId:'b'};
  t.set({...ownerB,skills:[item]});await t.module.sync(true);
  const replacement=t.module.merge([])[0];
  delayed({...identity,skill:{...item,files}});
  await assert.rejects(detail,/已更改/);
  assert.equal(old.prompt,'');assert.notEqual(replacement,old);
  assert.equal(t.module.current(old),false);assert.equal(t.module.current(replacement),true);
});
test('session changes use a local endpoint and never retain passwords in status',async()=>{
  const t=boot();let signedIn=false,lastBody;
  t.set((url,options)=>{
    if(url.includes('/community-session/login')){
      lastBody=JSON.parse(options.body);
      signedIn=true;
    }else if(url.includes('/community-session/logout')){
      assert.equal(JSON.parse(options.body).sessionId,'session-a');signedIn=false;
    }
    return signedIn?{...identity,skills:[item]}:{scope:'favorites',account:null,sessionId:'',skills:[]};
  });
  await t.module.sync();
  assert.equal(t.module.merge([]).length,0);
  await t.module.login('a@example.invalid','fixture');
  assert.deepEqual(lastBody,{email:'a@example.invalid',password:'fixture',sessionId:''});
  assert.ok(t.module.status().account);assert.ok(!JSON.stringify(t.module.status()).includes('fixture'));
  const saved=t.module.merge([])[0];await t.module.logout();
  assert.equal(t.module.status().account,null);assert.equal(t.module.current(saved),false);
  assert.ok(t.requests.every(req=>req.url.startsWith('/api/agent/community-')));
});
