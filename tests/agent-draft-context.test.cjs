const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../app.js'),'utf8');
const start=source.indexOf('function agentCanvasPayload(');
const end=source.indexOf('function agentApplyEffects(',start);
test('an unsaved empty canvas does not send a nonexistent project ID to Agent; saved canvas keeps its ID',()=>{
  assert.ok(start>=0 && end>start);
  const state={projectIsDraft:true,projectId:'draft-not-on-server'};
  const context=vm.createContext({state,$$:()=>[],stage:{},window:{},characterStorage:{get:()=>[]}});
  vm.runInContext(source.slice(start,end),context);
  assert.equal(vm.runInContext('agentCanvasPayload().projectId',context),'');
  state.projectIsDraft=false; state.projectId='saved-project';
  assert.equal(vm.runInContext('agentCanvasPayload().projectId',context),'saved-project');
});

test('unsaved images and large batches keep every slot, including repeated content', async () => {
  const cards = Array.from({length:9}, (_,i)=>({
    dataset:{nodeId:'node'+i,node:'image'}, querySelector:()=>null,
    previewData:'data:image/png;base64,' + String(i%8).repeat(600000)
  }));
  const uploads=[];
  const context=vm.createContext({state:{},stage:{},$$:()=>cards,window:{},characterStorage:{get:()=>[]},
    nodeImageHandles:n=>({previewMedia:'',previewData:n.previewData}),nodeLabel:()=>'',
    textNodeText:()=>'',nodeHasUsableImage:()=>true,dataUrlToFile:s=>s,
    uploadMediaFile:async (data, options)=>{
      uploads.push(data);
      assert.deepEqual(Object.keys(options.scope),['X-Workspace-Id']);
      return {url:'/media/'+uploads.length+'.png'};
    }});
  vm.runInContext(source.slice(start,end)+source.slice(source.indexOf('async function storeInlineReferences('),
    source.indexOf('async function agentRequest(')),context);
  const {images}=context.agentCanvasPayload();
  assert.deepEqual(Object.values(images),cards.map(n=>n.previewData));
  await context.storeInlineReferences([images],{'X-Workspace-Id':'w','Content-Type':'application/json'});
  assert.deepEqual(uploads,cards.slice(0,8).map(n=>n.previewData));
  assert.deepEqual(Object.values(images),cards.map((_,i)=>'/media/'+(1+i%8)+'.png'));
});
