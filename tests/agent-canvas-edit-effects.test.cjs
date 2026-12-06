const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../app.js'),'utf8');
const start=source.indexOf('    function agentApplyStoryboard(');
const helpers=source.slice(start,source.indexOf('    function agentApplyImageEffect(',start));

function fixture(){
  const nodes=new Map(['script','ref','video'].map(id=>[id,{dataset:{nodeId:id,node:id},style:{}}]));
  const notices=[],state={groups:[]},script=nodes.get('script');
  const ui={state, GROUP_COLORS:['#262626'],scriptPanelCtx:null,agentFindNode:id=>nodes.get(id),
    scriptShots:node=>JSON.parse(node.dataset.shots||'[]'),setScriptShots:(node,rows)=>{node.dataset.shots=JSON.stringify(rows);},
    groupMembers:id=>[...nodes.values()].filter(n=>n.dataset.groupId===id),
    remember(){},updateScriptShotCount(){},syncNodeOverlays(){},pruneGroups(){},renderGroups(){},showToast:t=>notices.push(t)};
  vm.runInNewContext(helpers,ui);
  return {ui,state,script,nodes,notices};
}

test('native storyboard edits preserve unrelated rows, resist a concurrent edit, and replay without duplicates',()=>{
  const {ui,script,notices}=fixture();
  const a={id:'s1',description:'车站',duration:'5s'},b={id:'s2',description:'电车'};
  const effect={nodeId:'script',changes:[{id:'s1',before:null,after:a},{id:'s2',before:null,after:b}]};
  assert.equal(ui.agentApplyStoryboard(effect),true);
  assert.equal(ui.agentApplyStoryboard(effect),false);
  const userEdited={...a,description:'用户手动编辑'};
  script.dataset.shots=JSON.stringify([userEdited,b]);
  const update={nodeId:'script',changes:[{id:'s2',before:b,after:null},{id:'s1',before:a,after:{...a,description:'旧版本的修改'}}]};
  assert.equal(ui.agentApplyStoryboard(update),false);
  assert.equal(notices.length,1);
  assert.deepEqual(JSON.parse(script.dataset.shots),[userEdited,b]);
});

test('group replay, rename conflicts and disband keep native nodes and custom group properties',()=>{
  const {ui,state,nodes,notices}=fixture();
  const after={id:'g',name:'镜头'};
  const create={groupId:'g',before:null,after,members:{script:{before:'',after:'g'},ref:{before:'',after:'g'}}};
  assert.equal(ui.agentApplyGroup(create),true);
  assert.equal(ui.agentApplyGroup(create),false);
  assert.equal(nodes.get('ref').dataset.groupId,'g');
  state.groups[0].color='#123456';
  const update={groupId:'g',before:after,after:{id:'g',name:'新镜头'},members:{script:{before:'g',after:'g'},ref:{before:'g',after:'g'}}};
  assert.equal(ui.agentApplyGroup(update),true);
  assert.equal(state.groups[0].color,'#123456');
  state.groups[0].name='手动改名';
  const remove={groupId:'g',before:update.after,after:null,members:{script:{before:'g',after:''},ref:{before:'g',after:''}}};
  assert.equal(ui.agentApplyGroup(remove),false);
  assert.equal(notices.length,1);
  remove.before={id:'g',name:'手动改名'};
  assert.equal(ui.agentApplyGroup(remove),true);
  assert.equal(state.groups.length,0);
  assert.equal(nodes.get('ref').dataset.groupId,undefined);
});

