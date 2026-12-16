/* Reviewed community packages are data, never scripts. Private Skills stay local. */
(() => {
  'use strict';
  const origin='https://skill.zzzapi.xyz', endpoint='/api/agent/community-skills';
  const pending=new Map(), objects=new Map();
  let catalog=[], request=null, generation=0;
  const sessionEndpoint='/api/agent/community-session';
  const changeEvent='canvasflow:community-skills-changed';
  const sessionSignal='canvasflow:community-session-changed';
  let state={account:null,sessionId:'',count:0,added:0,syncedAt:0,stale:false,error:''};
  const text=value=>typeof value==='string'?value:'';
  const categories={'角色设计':'专业影视','场景概念':'专业影视','短片故事':'短剧漫剧','音乐视觉':'音乐MV','通用工具':'通用技能'};
  function coverUrl(value){
    if(!text(value))return '';
    if(/^data:image\/(png|jpeg|webp);base64,[a-z0-9+/=]+$/i.test(text(value)))return value;
    try{const u=new URL(value,origin+'/');return u.protocol==='https:'&&!u.username&&!u.password?u.href:'';}catch{return '';}
  }
  async function read(url,body){
    const response=await fetch(url,{credentials:'same-origin',cache:'no-store',signal:AbortSignal.timeout(22000),
      ...(body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})});
    const data=await response.json();
    if(!response.ok)throw Object.assign(Error(data.message||'社区技能同步失败，请稍后重试'),{status:response.status});
    return data;
  }
  function metadata(item){
    return {description:text(item.description),useScenario:text(item.scenario),inputType:text(item.usage),outputContent:text(item.output),
      primarySkillFilePath:item.primarySkillFilePath,version:text(item.version),sourceUrl:origin+'/#skill/'+encodeURIComponent(item.id)};
  }
  function convert(item){
    let skill=objects.get(item.id);
    if(!skill||skill.communityHash!==item.contentHash){
      skill={id:item.id,tokenName:item.id,title:item.name,desc:text(item.description),cat:categories[item.category]||text(item.category)||'通用技能',
        kind:text(item.type)||'技能',cover:coverUrl(item.cover),icon:'wand',communityId:item.id,communityHash:item.contentHash,
        author:text(item.author)||'社区创作者',fileCount:item.fileCount,details:metadata(item),prompt:'',documentsLoaded:false};
      objects.set(item.id,skill);
    }
    return skill;
  }
  function merge(base){
    const ids=new Set(base.map(s=>s.id));
    const builtIns=base.filter(s=>!s.owned);
    const builtInIds=new Set(builtIns.map(s=>s.id));
    const templates=new Map(builtIns.filter(s=>s.details?.templateUuid).map(s=>[s.details.templateUuid,s.id]));
    const linked=new Set();const extra=[];
    for(const item of catalog){
      // Only application-origin mirrors may link to a built-in ID; user metadata cannot shadow one.
      const appId=item.origin==='application'&&text(item.appId);
      if(appId&&builtInIds.has(appId)){linked.add(appId);continue;}
      if(appId&&templates.has(item.provenance?.templateUuid)){linked.add(templates.get(item.provenance.templateUuid));continue;}
      if(!ids.has(item.id)){extra.push(convert(item));ids.add(item.id);}
    }
    for(const skill of base)skill.inCommunity=linked.has(skill.id);
    state.added=extra.length;
    // New community content stays discoverable before the large built-in catalog.
    return extra.concat(base);
  }
  function forget(skill){
    skill.prompt='';
    delete skill.details.files;
    skill.documentsLoaded=false;
    objects.delete(skill.id);
    pending.delete(skill.id);
  }
  function clearCatalog(){
    for(const skill of objects.values())forget(skill);
    pending.clear();
    catalog=[];
    state={...state,count:0,added:0,syncedAt:0};
  }
  function notify(){window.dispatchEvent(new Event(changeEvent));}
  function validSession(data){
    return data && typeof data.sessionId==='string' && (data.account===null ||
      (data.sessionId && typeof data.account?.id==='string' && data.account.id));
  }
  function sameSession(data){
    return state.sessionId===data.sessionId && state.account?.id===data.account?.id;
  }
  function sync(force=false){
    if(request)return request;
    const version=generation;
    const work=(async()=>{
      try{
        const data=await read(endpoint+(force?'?refresh=1':''));
        if(version!==generation)return {...state};
        if(data.scope!=='favorites'||!validSession(data)||!Array.isArray(data.skills)||(!data.account&&data.skills.length)||
            data.skills.some(s=>!s||!/^(community|app)-[a-z0-9_-]{1,100}$/i.test(s.id)||!s.name||!s.contentHash||!s.fileCount))
          throw Error('社区服务未返回当前账号的收藏列表，请更新服务后重试。');
        const accountChanged=!sameSession(data);
        const changed=accountChanged||JSON.stringify(catalog)!==JSON.stringify(data.skills)||state.stale;
        if(accountChanged)clearCatalog();
        const current=new Map(data.skills.map(s=>[s.id,s.contentHash]));
        for(const [id,skill] of objects)if(current.get(id)!==skill.communityHash)forget(skill);
        catalog=data.skills;
        state={...state,account:data.account,sessionId:data.sessionId,count:catalog.length,syncedAt:data.syncedAt,stale:false,error:''};
        if(changed)notify();
      }catch(error){
        if(version!==generation)return {...state};
        clearCatalog();
        state={...state,stale:true,error:error.message||'无法读取社区收藏'};
        notify();
        try{
          const info=await read(sessionEndpoint);
          if(version===generation && validSession(info) && !sameSession(info)){
            state={...state,account:info.account,sessionId:info.sessionId};
            notify();
          }
        }catch{}
      }
      return {...state};
    })();
    request=work;
    return work.finally(()=>{if(request===work)request=null;});
  }
  function forgetSession(){
    generation++;
    request=null;
    clearCatalog();
    state={...state,account:null,sessionId:'',stale:false,error:''};
    notify();
  }
  async function changeSession(action,body){
    const sessionId=state.sessionId;
    forgetSession();
    const version=generation;
    try{
      const result=await read(sessionEndpoint+'/'+action,{...body,sessionId});
      if(version!==generation)return {...state};
      if(!validSession(result))throw Error('社区服务未返回登录状态，请重试。');
      // Invalidate any read started while the login or logout was pending.
      forgetSession();
      state={...state,account:result.account,sessionId:result.sessionId};
      try{localStorage.setItem(sessionSignal,crypto.randomUUID());}catch{}
      if(action==='login')return sync(true);
      notify();
      return {...state};
    }catch(error){
      if(version===generation)await sync(true);
      throw error;
    }
  }
  window.addEventListener('storage',event=>{
    if(event.key===sessionSignal){forgetSession();void sync(true);}
  });
  async function load(skill){
    if(!skill?.communityId)return skill;
    if(!state.account||objects.get(skill.id)!==skill)throw Error('请重新同步当前账号的社区收藏。');
    if(pending.has(skill.id))return pending.get(skill.id);
    const work=(async()=>{
      let data;
      try{data=await read(endpoint+'/'+encodeURIComponent(skill.communityId)+'?sessionId='+encodeURIComponent(state.sessionId));}
      catch(error){
        if(objects.get(skill.id)===skill){
          if(error.status===401||error.status===409){forgetSession();void sync(true);}
          else{
            generation++;
            request=null;
            forget(skill);
            catalog=catalog.filter(item=>item.id!==skill.id);state={...state,count:catalog.length};notify();
          }
        }
        throw error;
      }
      if(objects.get(skill.id)!==skill)throw Error('社区收藏已更改，请重新选择 Skill。');
      if(data.scope!=='favorites'||!validSession(data)||!sameSession(data)){
        forgetSession();void sync(true);throw Error('社区账号已更改，请重新选择 Skill。');
      }
      const body=data.skill;
      if(!body||body.id!==skill.communityId||!Array.isArray(body.files)||!body.files.length||
        !body.files.every(f=>typeof f.path==='string'&&typeof f.content==='string'&&f.content.trim())||
        !body.files.some(f=>f.path===body.primarySkillFilePath))throw Error('社区技能文件不完整，请重新同步');
      skill.details={...metadata(body),files:body.files};
      skill.title=body.name;skill.desc=text(body.description);skill.communityHash=body.contentHash;
      const entry=catalog.find(s=>s.id===body.id);
      if(entry){const {files,...current}=body;Object.assign(entry,current,{fileCount:files.length});}
      skill.prompt='在 CanvasFlow 中使用此技能，按实际可用工具执行；缺少的能力、素材和引用文件需要明确说明。\n\n'+body.files.map(f=>`文件：${f.path}\n${f.content}`).join('\n\n');
      skill.documentsLoaded=true;
      return skill;
    })();
    pending.set(skill.id,work);
    try{return await work;}finally{if(pending.get(skill.id)===work)pending.delete(skill.id);}
  }
  window.CanvasFlowCommunitySkills={sync,merge,load,current:skill=>objects.get(skill.id)===skill,status:()=>({...state}),
    login:(email,password)=>changeSession('login',{email,password}),logout:()=>changeSession('logout',{})};
})();
