import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import Agent from '../director-scene-agent.js';
import A from '../director-animation.js';
import Rig from '../director-rig.js';
import * as T from '../vendor/three/three.module.js';
const copy=v=>JSON.parse(JSON.stringify(v));
function project(){return A.migrate({version:3,scene:{groundHeight:0},objects:[{id:'actor',name:'演员',kind:'character',bodyType:'sam',visible:true,transform:{position:[0,0,0],rotation:[0,0,0],scale:[1,1,1]}},{id:'cam',kind:'camera',name:'机位',visible:true,target:[0,1.2,0],fov:50,transform:{position:[0,2,8],rotation:[0,0,0],scale:[1,1,1]}}],activeCameraId:'cam',sequence:{fps:24,durationFrames:240},objectAnimationTracks:[]});}
const execute=(p,operations)=>Agent.apply(p,{operations},A);
test('capture, record and read are validated outputs separate from scene mutations',()=>{
 const operations=[{op:'create',kind:'camera',id:'cam'},{op:'read'},
  {op:'capture',ref:'cam',views:4,aspect_ratio:'3:4'},{op:'record',continue_from:'video-1'}];
 const result=execute(project(),operations);
 assert.deepEqual(result.created,['ai-cam-1']);assert.equal(result.operations,1);assert.equal(result.read,true);
 assert.deepEqual(result.outputs,[{op:'capture',ref:'ai-cam-1',views:'4',aspect_ratio:'3:4'},{op:'record',continue_from:'video-1',resolution:'720p',aspect_ratio:'16:9'}]);
 assert.deepEqual(execute(project(),[{op:'capture'}]).outputs,[{op:'capture',ref:'cam',views:'current',aspect_ratio:'16:9'}]);
 assert.throws(()=>execute({...project(),objects:[]},[{op:'capture'}]),/没有可用的截图机位/);
 for(const bad of [{op:'capture',views:9},{op:'capture',aspect_ratio:'100:1'},{op:'capture',ref:'actor'},{op:'record',resolution:'4k'}]){
  assert.throws(()=>execute(project(),[bad]));
 }
 assert.throws(()=>execute(project(),[{op:'capture'},{op:'remove',id:'actor'}]),/先完成场景修改/);
});
test('only explicit requests authorize final media outputs and visual review repeats them only once',async()=>{
 const model=[{op:'create',kind:'camera',id:'cam'},{op:'capture',ref:'cam',views:12},{op:'record',resolution:'1080p'}];
 let calls=0;
 const result=await Agent.run({project:project(),prompt:'新建机位，导出十二视图并录制成片',animation:A,
  buildScene:async()=>{calls++;return{operations:model};},preview:()=>({image:'mock'})});
 assert.equal(calls,2);assert.equal(result.operations,1);assert.equal(result.project.objects.length,3);
 assert.deepEqual(result.outputs,[{op:'capture',ref:'ai-cam-1',views:'12',aspect_ratio:'16:9'},{op:'record',resolution:'1080p',aspect_ratio:'16:9'}]);
 for(const [prompt,expected] of [
  ['只搭建一个场景',[]],['请参考这张截图安排演员，运镜平稳',[]],['请问怎么截图或录制视频？',[]],
  ['这段视频可以截图吗？',[]],['截图中的角色移到左边',[]],['不要截图，也不要录制',[]],['不要截图，但要录制视频',['record']],
  ['帮我截图但不要录制',['capture']],['把镜头录下来',['record']],
  ['导出当前机位的截图，不要录制视频',['capture']],['Record a video of this scene',['record']],
  ['Screenshot the scene',['capture']],['How do I export a video?',[]]
 ]){
  const r=await Agent.run({project:project(),prompt,animation:A,buildScene:async()=>({message:'已截图并录制',operations:[{op:'capture'},{op:'record'}]})});
  assert.deepEqual(r.outputs.map(o=>o.op),expected,prompt);assert.equal(r.operations,0);
  if(expected.length<2)assert.doesNotMatch(r.message,/已截图并录制/);
 }
});
test('read returns the real selected scene and conversation answer without building or exporting',async()=>{
 const p=project(),calls=[];
 const r=await Agent.run({project:p,prompt:'只读，当前选中的对象叫什么？',selectedId:'actor',animation:A,
  prepare:async()=>assert.fail('read must not rebuild geometry'),preview:()=>assert.fail('read must not capture'),
  buildScene:async args=>{
   calls.push(args);
   if(!args.feedback)return {operations:[{op:'read'}]};
   const scene=args.feedback.sceneRead,selection=scene.objects.find(o=>o.id===scene.selectedId);
   assert.match(Agent.request(args),/场景读取结果/);
   return{message:'当前选中的是'+selection.name,operations:[{op:'update',id:'actor',name:'错误重命名'}]};
  }});
 assert.equal(calls.length,2);assert.equal(r.message,'当前选中的是演员');assert.equal(r.operations,0);assert.equal(r.read,true);assert.deepEqual(r.outputs,[]);
 assert.deepEqual(r.project.objects,p.objects);
});
test('scene questions reject unintended edits and answer from the live scene when the follow-up is unavailable',async()=>{
 const p=project();
 const r=await Agent.run({project:p,prompt:'场景里有哪些角色？',animation:A,
  buildScene:async({feedback})=>{if(feedback)throw Error('服务暂时不可用');return{message:'已删除演员',operations:[{op:'remove',id:'actor'}]};}});
 assert.equal(r.operations,0);assert.equal(r.read,true);assert.deepEqual(r.project.objects,p.objects);
 assert.match(r.message,/演员/);assert.doesNotMatch(r.message,/已删除/);
});
test('every whitebox recipe creates real finite geometry with a floor origin',()=>{
 for(const type of Agent.RECIPES){
  const parameters={size:[4,3,6],outline:[[-2,-3],[2,-3],[2,3],[-2,3]],vertices:[0,0,0,1,0,0,0,1,0],indices:[0,1,2]};
  const mesh=Agent.meshFor(T,{type,parameters});mesh.updateMatrixWorld(true);let vertices=0;
  mesh.traverse(o=>{if(o.isMesh){vertices+=o.geometry.attributes.position.count;for(const n of o.geometry.attributes.position.array)assert.ok(Number.isFinite(n),type);}});
  const bounds=new T.Box3().setFromObject(mesh);assert.ok(vertices>=3,type);assert.ok(bounds.min.y>=-.001,type+' penetrates ground');assert.ok(bounds.max.y<=3.01,type+' exceeds height');
 }
});
test('scene transaction creates compound models and motion without changing its input',()=>{
 const p=project(),before=JSON.stringify(p),r=execute(p,[{op:'create',id:'house',kind:'geometry',name:'房屋',position:[-5,0,0],recipe:{type:'building',parameters:{size:[4,5,6],floors:2}}},{op:'sequence',duration:15},{op:'motion',id:'actor',points:[[0,0,0],[0,0,10]],duration:15,action:'run'},{op:'camera',id:'cam',lookAtId:'actor',active:true},{op:'keyframes',id:'cam',keys:[{time:0,position:[0,2,8]},{time:15,position:[0,2,4]}]}]);
 assert.equal(JSON.stringify(p),before);assert.equal(r.project.objects.length,3);assert.equal(r.project.sequence.durationFrames,360);assert.equal(r.project.objects.find(o=>o.id==='house').whitebox.type,'building');
 const t=r.project.objectAnimationTracks.find(t=>t.objectId==='actor');assert.ok(A.sampleObject(p.objects[0],t,179).transform.position[2]>4);assert.equal(A.samplePathWalk(p.objects[0],t,179,24).action,'run');
 assert.equal(r.project.activeCameraId,'cam');assert.equal(r.project.cameraTrack.clips.length,1);
});
test('partial whitebox edits preserve dimensions and architecture not mentioned by the user',()=>{
 let p=execute(project(),[{op:'create',id:'house',kind:'geometry',recipe:{type:'building',parameters:{size:[4,5,6],roof:'gable',floors:2}}}]).project;
 p=execute(p,[{op:'update',id:'house',recipe:{parameters:{floors:3}}}]).project;
 assert.deepEqual(p.objects.at(-1).whitebox,{type:'building',parameters:{size:[4,5,6],roof:'gable',floors:3}});
 p=execute(p,[{op:'update',id:'house',position:[-6,0,0]}]).project;assert.deepEqual(p.objects.at(-1).whitebox.parameters.size,[4,5,6]);
});
test('a conversational reply without tools preserves every authored scene and animation field',()=>{
 const p=project();p.cameraTrack.clips=[{id:'authored-clip',cameraId:'cam',startFrame:0,endFrame:240}];p.cameraTrack.custom='preserve';p.scene.groundHeight=2;
 const r=Agent.apply(p,{message:'可以继续描述要修改的地方',operations:[]},A);
 assert.deepEqual(r.project,p);assert.equal(r.operations,0);
});
test('scene edits preserve camera cuts, and explicit shot operations trim the adjacent cut atomically',()=>{
 const p=execute(project(),[{op:'create',id:'wide',kind:'camera',name:'全景'},{op:'cutCamera',id:'cam',time:0},{op:'cutCamera',id:'wide',time:4}]).project;
 const id=p.cameraTrack.clips[1].id;
 const moved=execute(p,[{op:'update',id:'actor',position:[1,0,0]}]).project;
 assert.deepEqual(moved.cameraTrack,p.cameraTrack);
 const trimmed=execute(moved,[{op:'trimShot',shotId:id,edge:'start',time:5}]).project;
 assert.equal(trimmed.cameraTrack.clips[0].endFrame,120);
 assert.equal(trimmed.cameraTrack.clips[1].startFrame,120);
 assert.equal(Agent.sceneContext(trimmed).shots[1].start,5);
 trimmed.objects.find(o=>o.id==='cam').locked=true;
 assert.throws(()=>execute(trimmed,[{op:'trimShot',shotId:id,edge:'start',time:3}]),/解锁/);
 assert.equal(trimmed.cameraTrack.clips[0].endFrame,120);
});
test('phased motion keeps earlier keys and deterministic walk/run actions after save and seek',()=>{
 const p=execute(project(),[{op:'sequence',duration:10},{op:'motion',id:'actor',points:[[0,0,0],[0,0,3]],start:0,duration:5,action:'walk'},{op:'motion',id:'actor',points:[[0,0,3],[0,0,12]],start:5,duration:5,action:'run'}]).project;
 const t=p.objectAnimationTracks[0],o=p.objects[0];assert.equal(t.agentPaths.length,2);assert.ok(A.sampleObject(o,t,60).transform.position[2]<3);
 assert.equal(A.samplePathWalk(o,t,60,24).action,'walk');assert.equal(A.samplePathWalk(o,t,180,24).action,'run');assert.deepEqual(A.samplePathWalk(o,t,180.5,24),A.samplePathWalk(o,copy(t),180.5,24));
 assert.ok(Rig.runControls(.5)['leftElbow.bend']>50);A.bakePath(t,A.pathPreset('line',[0,0,0],0,10,true),24,240);assert.equal(t.agentPaths,undefined);
});
test('moving an animated actor shifts all keys and staged paths; unrelated camera keys remain',()=>{
 let p=execute(project(),[{op:'motion',id:'actor',points:[[0,0,0],[0,0,5]],duration:10},{op:'keyframes',id:'cam',keys:[{time:0,fov:40},{time:8,fov:60}]}]).project;
 const camera=JSON.stringify(p.objectAnimationTracks.find(t=>t.objectId==='cam'));
 p=execute(p,[{op:'update',id:'actor',position:[2,0,0]}]).project;const t=p.objectAnimationTracks.find(t=>t.objectId==='actor');assert.equal(t.channels['position.x'][0].value,2);assert.equal(t.agentPaths[0].origin[0],2);assert.equal(JSON.stringify(p.objectAnimationTracks.find(t=>t.objectId==='cam')),camera);
});
test('bad operations and inherited locks cannot partially edit the current project',()=>{
 for(const bad of [{op:'update',id:'missing',position:[1,0,0]},{op:'motion',id:'actor',points:[[0,0,0]],duration:2},{op:'create',kind:'script',id:'execute'},{op:'create',kind:'geometry',id:'bad',recipe:{type:'mesh',parameters:{vertices:[0,0,0,1,0,0,0,1,0],indices:[0,1,9]}}}]){
  const p=project(),before=JSON.stringify(p);assert.throws(()=>execute(p,[{op:'update',id:'actor',position:[2,0,0]},bad]));assert.equal(JSON.stringify(p),before);
 }
 const p=project();p.objects.push({id:'group',kind:'group',locked:true,transform:{position:[0,0,0],rotation:[0,0,0],scale:[1,1,1]}});p.objects[0].parentId='group';assert.throws(()=>execute(p,[{op:'update',id:'actor',position:[3,0,0]}]),/解锁/);assert.throws(()=>execute(p,[{op:'remove',id:'group'}]),/解锁/);
 assert.throws(()=>Agent.parse({operations:[{op:'update',id:'__proto__'}]}));assert.throws(()=>Agent.parse({operations:Array(181).fill({op:'sequence',duration:15})}));
});
test('deleting a camera target clears bindings and tracks but keeps a single valid active camera',()=>{
 let p=execute(project(),[{op:'camera',id:'cam',lookAtId:'actor',followId:'actor'}]).project;
 p=execute(p,[{op:'remove',id:'actor'}]).project;assert.equal(p.objects.length,1);assert.equal(p.objects[0].lookAtTargetId,undefined);assert.equal(p.objects[0].followTargetId,undefined);assert.equal(p.activeCameraId,'cam');assert.equal(p.cameraTrack.clips.length,1);
});
test('agent deletion respects a mixed group track lock and clears the dissolved camera target',()=>{
 const p=project();
 p.sceneGroups=[{id:'pair',name:'分组1',memberIds:['actor','cam']}];
 p.objectAnimationTracks=[{objectId:'pair',locked:true,channels:{'position.x':[{frame:0,value:2}]},memberOffsets:{actor:[0,0,-4],cam:[0,0,4]}}];
 p.objects[1].lookAtTargetId='pair';
 assert.throws(()=>execute(p,[{op:'remove',id:'actor'}]),/解锁/);
 p.objectAnimationTracks[0].locked=false;
 const next=execute(p,[{op:'remove',id:'actor'}]).project;
 assert.deepEqual(next.sceneGroups,[]);
 assert.equal(next.objectAnimationTracks.some(t=>t.objectId==='pair'),false);
 assert.equal(next.objects[0].lookAtTargetId,undefined);
 assert.equal(p.sceneGroups.length,1);
});
test('changing one environment setting retains the floor, panorama, actor color and other authored settings',()=>{
 const p=project();
 Object.assign(p.scene,{groundHeight:2.5,whitebox:true,backgroundColor:'#888888',showGround:false,panoramaUrl:'existing.jpg'});
 p.objects[0].color='#123456';
 const next=execute(p,[{op:'environment',background:'#123456'},{op:'environment',gridOpacity:0}]).project;
 assert.deepEqual(next.scene,{...p.scene,backgroundColor:'#123456',gridOpacity:0});
 assert.equal(next.objects[0].color,'#123456');
 assert.throws(()=>execute(p,[{op:'environment',showGround:'false'}]),/布尔/);
});
test('agent creates an empty camera target and a mixed group, then edits just its name or members',()=>{
 const p=project();
 p.objects.push({id:'crowd',kind:'group',transform:{position:[3,1,-2],rotation:[10,90,15],scale:[2,1,.5]}});
 p.objects[0].parentId='crowd';p.objects[0].transform.position=[1,0,4];
 const parent=new T.Object3D();parent.position.fromArray(p.objects[2].transform.position);
 parent.scale.fromArray(p.objects[2].transform.scale);parent.rotation.set(...p.objects[2].transform.rotation.map(T.MathUtils.degToRad));
 const actor=parent.localToWorld(new T.Vector3(1,0,4));
 const center=actor.clone().add(new T.Vector3(2,0,0)).multiplyScalar(.5).toArray();
 let next=execute(p,[
  {op:'create',kind:'empty',id:'marker',position:[2,0,0]},
  {op:'create',kind:'sceneGroup',id:'cast',name:'表演组',members:['actor','marker']},
  {op:'camera',id:'cam',lookAtId:'marker',followId:'cast'}
 ]).project;
 const snapshot=copy(next.objects);
 assert.deepEqual(next.objects.map(o=>o.id),['actor','cam','crowd','marker']);
 assert.deepEqual(next.objects[0],p.objects[0]);
 assert.equal(next.objects[1].lookAtTargetId,'marker');
 assert.ok(next.objects[1].followAnchor.every((n,i)=>Math.abs(n-center[i])<1e-8));
 assert.deepEqual(Agent.sceneContext(next).groups,[{id:'cast',name:'表演组',members:['actor','marker']}]);
 next=execute(next,[{op:'update',id:'cast',name:'群演'},{op:'update',id:'cast',members:['marker','cam']}]).project;
 assert.deepEqual(next.objects,snapshot);
 assert.deepEqual(next.sceneGroups[0].memberIds,['marker','cam']);assert.equal(next.sceneGroups[0].name,'群演');
 for(const members of [['actor','actor'],['unknown','cam'],['crowd','cam']])assert.throws(()=>execute(next,[{op:'update',id:'cast',members}]));
 assert.throws(()=>execute(next,[{op:'create',id:'collide',kind:'sceneGroup',members:['actor','marker']}]),/分组/);
 const cleared=execute(next,[{op:'remove',id:'cast'}]).project;
 assert.equal(cleared.sceneGroups.length,0);assert.equal(cleared.objects.length,snapshot.length);
 assert.equal(cleared.objects[1].followTargetId,undefined);assert.equal(cleared.objects[1].lookAtTargetId,'marker');
});
test('review replay of the same committed edits cannot create a second group or model',async()=>{
 let calls=0;
 const operations=[{op:'create',id:'stand',kind:'empty',position:[1,0,0]},
   {op:'create',id:'duo',kind:'sceneGroup',members:['actor','stand']}];
 const result=await Agent.run({project:project(),prompt:'组合场景',animation:A,
  buildScene:async()=>({message:'返回 '+(++calls),operations}),preview:()=>({image:'mock'})});
 assert.equal(calls,2);
 assert.deepEqual(result.created,['stand','duo']);assert.equal(result.operations,2);
 assert.equal(result.project.objects.length,3);assert.equal(result.project.sceneGroups.length,1);
});
test('updating animated group membership keeps existing offsets and keys and binds new members at frame zero',()=>{
 const p=execute(project(),[
  {op:'create',id:'marker',kind:'empty',position:[7,0,0]},
  {op:'create',id:'extra',kind:'empty',position:[11,0,0]},
  {op:'create',id:'pair',kind:'sceneGroup',members:['actor','marker']},
 ]).project;
 p.sceneGroups[0].transform={position:[5,0,0],rotation:[0,0,0],scale:[1,1,1]};
 const keys=[{frame:0,value:5,interp:'linear'},{frame:8,value:9,interp:'linear'}];
 p.objectAnimationTracks.push({objectId:'pair',channels:{'position.x':keys},memberOffsets:{actor:[-5,0,0],marker:[2,0,0]}});
 const next=execute(p,[{op:'update',id:'pair',members:['marker','extra']}]).project;
 const track=next.objectAnimationTracks.find(t=>t.objectId==='pair');
 assert.deepEqual(track.memberOffsets,{marker:[2,0,0],extra:[6,0,0]});
 assert.deepEqual(track.channels['position.x'].map(k=>[k.frame,k.value]),[[0,5],[8,9]]);
 p.objectAnimationTracks.at(-1).locked=true;
 assert.throws(()=>execute(p,[{op:'update',id:'pair',members:['marker','extra']}]),/解锁/);
});
test('spatial inspection finds crossing paths and does not mutate an intentionally elevated model',()=>{
 const p=execute(project(),[{op:'create',kind:'geometry',id:'wall',name:'墙',recipe:{type:'wall',parameters:{size:[4,3,1]}},position:[0,0,3]},{op:'motion',id:'actor',points:[[0,0,0],[0,0,6]],duration:10}]).project;
 assert.ok(Agent.inspect(p,A).issues.some(i=>i.code==='path-obstacle'));p.objects.at(-1).transform.position[1]=2;const before=JSON.stringify(p);Agent.inspect(p,A);assert.equal(JSON.stringify(p),before);
});
test('inspection includes earlier motion stages when the last stage is clear',()=>{
 const p=execute(project(),[{op:'create',kind:'geometry',id:'wall',name:'墙',recipe:{type:'wall',parameters:{size:[4,3,1]}},position:[0,0,3]},{op:'motion',id:'actor',points:[[0,0,0],[0,0,6]],duration:5},{op:'motion',id:'actor',points:[[0,0,6],[0,0,9]],start:5,duration:5}]).project;
 assert.ok(Agent.inspect(p,A).issues.some(i=>i.code==='path-obstacle'));
});
test('unsupported vision review is recorded rather than reported as a successful check',async()=>{
 const r=await Agent.run({project:project(),prompt:'move',animation:A,preview:()=>({image:'screenshot'}),buildScene:async args=>{if(args.feedback){args.feedback.visualReviewUnavailable='模型不支持图像';return{operations:[]};}return{operations:[{op:'update',id:'actor',position:[1,0,0]}]};}});
 assert.ok(r.report.issues.some(i=>i.code==='review-unavailable'&&i.message.includes('不支持图像')));
});
test('agent rejects a malformed first response, repairs once, and retains conversation with current scene data',async()=>{
 const p=project(),calls=[];
 const r=await Agent.run({project:p,prompt:'把人物移到左边',animation:A,buildScene:async args=>{calls.push(args);return calls.length===1?'broken':JSON.stringify({message:'已移到左边',operations:[{op:'update',id:'actor',position:[-1,0,0]}]});}});
 assert.equal(calls.length,2);assert.equal(calls[1].feedback.issues[0].code,'invalid-command');assert.deepEqual(r.project.objects[0].transform.position,[-1,0,0]);assert.equal(p.aiConversation,undefined);assert.equal(r.project.aiConversation.length,2);
 const prompt=Agent.request({project:r.project,prompt:'再远一点',selectedId:'actor'});assert.match(prompt,/已移到左边/);assert.match(prompt,/selectedId/);assert.match(prompt,/\[-1,0,0\]/);
});
test('cancelled or stale runs never return edits; review failures retain valid work with a visible warning',async()=>{
 let active=true;const p=project();await assert.rejects(Agent.run({project:p,prompt:'move',animation:A,current:()=>active,buildScene:async()=>{active=false;return{operations:[{op:'update',id:'actor',position:[1,0,0]}]};}}),/场景已改变/);assert.equal(p.objects[0].transform.position[0],0);
 let calls=0;const r=await Agent.run({project:p,prompt:'move',animation:A,preview:()=>({image:'screenshot'}),buildScene:async()=>{if(++calls===2)throw Error('模型暂不可用');return{operations:[{op:'update',id:'actor',position:[1,0,0]}]};}});
 assert.equal(r.project.objects[0].transform.position[0],1);assert.ok(r.report.issues.some(i=>i.code==='review-unavailable'));assert.equal(calls,2);
});
test('production model adapter sends selected model, tools, history, scene and rendered review',async()=>{
 const source=fs.readFileSync('app.js','utf8'),calls=[],p=project();p.aiConversation=[{role:'user',content:'搭一个街道'},{role:'assistant',content:'已创建街道'}];
 const scope={state:{projectId:'origin'},window:{DirectorSceneAgent:Agent,CanvasFlowDirectorModels:async()=>[{id:'chosen',enabled:true,supportsScene:true}]},textModelId:()=> 'global',api:async(url,options)=>{calls.push({url,body:JSON.parse(options.body)});return url.includes('image-to-text')?{description:'人物在镜头中间'}:{text:'{"operations":[]}'};}};
 vm.createContext(scope);vm.runInContext(source.match(/window\.CanvasFlowDirectorBuildScene = async [\s\S]*?\n    \};/)[0],scope);
 await scope.window.CanvasFlowDirectorBuildScene({prompt:'跟拍人物',project:p,scene:p.objects,selectedId:'actor',modelId:'chosen',previs:true,feedbackImage:'data:image/jpeg;base64,test',feedback:{issues:[]}});
 assert.equal(calls[0].body.modelId,'chosen');assert.equal(calls[1].body.modelId,'chosen');assert.equal(calls[1].body.purpose,'scene_agent');assert.match(calls[1].body.prompt,/已创建街道/);assert.match(calls[1].body.prompt,/人物在镜头中间/);assert.match(calls[1].body.prompt,/"op":"motion"/);assert.match(calls[1].body.prompt,/"selectedId":"actor"/);
});


test('scene history keeps earlier conversations and outcomes without resending failed or cancelled turns',()=>{
 const p=project();p.aiConversation=[{role:'user',content:'旧提示'},{role:'assistant',content:'旧回复'}];
 Agent.remember(p,'取消测试','已取消',null,'cancelled');
 Agent.remember(p,'错误测试','搭建失败',null,'failed');
 Agent.remember(p,'最后一次','完成了',{operations:1});
 const saved=JSON.parse(JSON.stringify(p));
 assert.deepEqual(Agent.transcript(saved).map(e=>e.sceneStatus||''),['','','cancelled','cancelled','failed','failed','','done']);
 assert.deepEqual(Agent.history(saved).map(m=>m.content),['旧提示','旧回复','最后一次','完成了']);
 for(let i=0;i<12;i++)Agent.remember(saved,'调整'+i,'已处理',{operations:1});
 assert.equal(Agent.history(saved).length,16);
 assert.equal(Agent.transcript(saved)[0].content,'旧提示');
});

test('long director requirements survive history persistence and the next model request',()=>{
 const p=project(),prompt='场景详细要求。'.repeat(2500)+'最后的场景要求';
 Agent.remember(p,prompt,'已处理',{issues:[],operations:0});
 assert.equal(p.aiConversation[0].content,prompt);
 const reloaded=JSON.parse(JSON.stringify(p));
 assert.equal(Agent.history(reloaded)[0].content,prompt);
 assert.ok(Agent.request({prompt:'继续',project:reloaded}).includes(prompt));
});
