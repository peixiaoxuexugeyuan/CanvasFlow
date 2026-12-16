import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import {createRequire} from 'node:module';
import * as T from '../vendor/three/three.module.js';
import * as SkeletonUtils from '../vendor/three/addons/utils/SkeletonUtils.js';
import Rig from '../director-rig.js';
import {loadRig} from './rig-fixture.mjs';
const A=createRequire(import.meta.url)('../director-animation.js');
const Crowd=createRequire(import.meta.url)('../director-crowd.js');
const source=fs.readFileSync(new URL('../director.js',import.meta.url),'utf8');
const transform=(position=[0,0,0],rotation=[0,0,0])=>({position,rotation,scale:[1,1,1]});
const camera=()=>({id:'cam',kind:'camera',name:'机位',target:[0,1.2,0],fov:50,targetMode:'manual',transform:transform([0,2.2,10])});
const actor=(id='actor')=>({id,kind:'character',transform:transform()});
const close=(a,b)=>assert.ok(new T.Vector3(...a).distanceTo(new T.Vector3(...b))<1e-7,`${a} ≠ ${b}`);
function setup(objects=[camera(),actor()]){
 const S={three:T,scene:new T.Scene(),envRoot:new T.Group(),sceneObjects:new Map(),sampledObjects:new Map(),rigs:new Map(),el:{inspector:{querySelector:()=>null,querySelectorAll:()=>[]}},project:{objects,cameras:[],cameraTrack:{clips:[]},scene:{},sequence:{fps:30},objectAnimationTracks:[]},selectedId:'cam',playhead:0};
 S.scene.add(S.envRoot);
 const timeline={trackOf:id=>S.project.objectAnimationTracks.find(t=>t.objectId===id),sampled:obj=>A.sampleObject(obj,timeline.trackOf(obj.id),S.playhead||0),edit(obj,label){const t=timeline.trackOf(obj.id);for(const ch of A.GROUPS[{'旋转':'rotation','注视坐标':'target'}[label]]||[])if(t?.channels[ch]?.length)A.putKey(t,ch,S.playhead||0,A.read(obj,ch));}};
 const scope={S,timeline,Animation:A,Rig,POSE_PRESETS:[{controls:{}}],Crowd,applyPoseControls(){},updateCameraFrustum(){},syncObjectGizmo(){},pushUndo(){},pushUndoLite(){},persist(){},renderInspector(){},refreshTracks(){},refreshTree(){},toast(){},round3:v=>Math.round(v*1000)/1000};
 for(const name of ['orientCameraGizmo','syncRenderCameraFromGizmo','applyTransform','cameraTargetPoint','cameraFollowDelta','resolveCameraBindings','cameraInspectorValue','shiftCameraPosition','freezeCameraDirection','prepareCameraManualRotation','changeCameraBinding','groupRestPose','sceneGroupTarget','sampleSceneGroups','sampleAtFrame','activeCameraObj','duplicateObject','detachCameraTargets','removeObject','onAxisInput']){
  const body=source.match(new RegExp('  function '+name+'\\([^)]*\\) \\{[\\s\\S]*?\\n  \\}'))?.[0];assert.ok(body,name);vm.runInNewContext(body,scope);
 }
 scope.selectObject=id=>{S.selectedId=id;};
 for(const obj of objects){const mesh=new T.Group();S.sceneObjects.set(obj.id,mesh);(S.sceneObjects.get(obj.parentId)||S.envRoot).add(mesh);}
 scope.sampleAtFrame(0);
 const bind=(kind,value)=>scope.changeCameraBinding({dataset:{dtCameraBinding:kind},value});
 const sample=f=>{S.playhead=f;scope.sampleAtFrame(f);return S.sampledObjects.get('cam');};
 const render=()=>{const c=new T.PerspectiveCamera();scope.syncRenderCameraFromGizmo(c,S.project.objects.find(o=>o.id==='cam'));return c;};
 return {S,scope,bind,sample,render,cam:objects.find(o=>o.id==='cam')};
}
function motion(s,id='actor',end=[4,0,0]){
 const track={objectId:id,channels:{}};s.S.project.objectAnimationTracks.push(track);
 for(const [i,ch] of A.GROUPS.position.entries()){A.putKey(track,ch,0,0);A.putKey(track,ch,30,end[i]);}
 A.putKey(track,'rotation.y',0,0);A.putKey(track,'rotation.y',30,90);return track;
}
test('third-person binding preserves framing and follows current sampled target regardless of object order',()=>{
 const s=setup();motion(s);s.sample(15);const before=s.render().position.toArray();s.bind('follow','actor');close(s.render().position.toArray(),before);
 const base=JSON.stringify(s.cam);close(s.sample(30).transform.position,[2,2.2,10]);close(s.sample(7.5).transform.position,[-1,2.2,10]);
 assert.equal(JSON.stringify(s.cam),base,'sampling must never rewrite authored offsets');
});
test('follow and gaze are independent: gaze alone leaves camera position fixed',()=>{
 const s=setup();motion(s);s.bind('look','actor');s.sample(30);const c=s.render();close(c.position.toArray(),[0,2.2,10]);
 close(c.getWorldDirection(new T.Vector3()).toArray(),new T.Vector3(4,1.2,0).sub(c.position).normalize().toArray());
 s.bind('follow','actor');s.sample(0);close(s.render().position.toArray(),[-4,2.2,10]);
 close(s.render().getWorldDirection(new T.Vector3()).toArray(),new T.Vector3(0,1.2,0).sub(s.render().position).normalize().toArray());
});
test('camera can follow one character while gazing at another',()=>{
 const b=actor('b');b.transform.position=[-2,0,5];const s=setup([camera(),actor(),b]);motion(s);s.bind('follow','actor');s.bind('look','b');s.sample(30);
 const c=s.render();close(c.position.toArray(),[4,2.2,10]);close(c.getWorldDirection(new T.Vector3()).toArray(),new T.Vector3(-2,1.2,5).sub(c.position).normalize().toArray());
});
test('first-person camera follows root rotation and 1.2 m eye offset',()=>{
 const s=setup();motion(s);s.bind('follow','actor');s.bind('view','firstPerson');s.sample(30);
 close(s.render().position.toArray(),[4,1.2,0]);close(s.render().getWorldDirection(new T.Vector3()).toArray(),[1,0,0]);
 s.bind('follow','');const c=s.render();close(c.position.toArray(),[4,1.2,0]);close(c.getWorldDirection(new T.Vector3()).toArray(),[1,0,0]);
});
test('manual rotation and manual coordinates retain current optical direction when switching modes',()=>{
 const s=setup();s.cam.transform.rotation=[15,23,19];s.sample(0);const before=s.render().getWorldDirection(new T.Vector3()).toArray();
 s.bind('look','__rotation__');close(s.render().getWorldDirection(new T.Vector3()).toArray(),before);
 s.bind('look','');close(s.render().getWorldDirection(new T.Vector3()).toArray(),before);
});
test('disabling follow freezes visible position without destroying existing camera path motion',()=>{
 const s=setup();motion(s);const t=motion(s,'cam',[2,2.2,10]);t.path={version:2,origin:[0,0,0]};
 s.sample(0);s.bind('follow','actor');s.sample(15);const p=s.render().position.toArray();s.bind('follow','');close(s.render().position.toArray(),p);
 close(s.sample(30).transform.position,[4,2.2,10]);assert.equal(t.path.origin[0],2);
});
test('group parents and scene transforms are respected in follow offsets and gaze points',()=>{
 const group={id:'group',kind:'group',transform:transform([3,0,-2],[0,30,0])};const a=actor();a.parentId='group';const s=setup([group,camera(),a]);
 s.S.envRoot.rotation.y=.4;s.S.envRoot.scale.setScalar(2);s.scope.sampleAtFrame(0);s.bind('follow','actor');const before=s.render().position.clone();
 a.transform.position=[2,0,0];s.scope.sampleAtFrame(0);
 const delta=new T.Vector3(2,0,0).applyAxisAngle(new T.Vector3(0,1,0),Math.PI/6+.4).multiplyScalar(2);
 close(s.render().position.toArray(),before.add(delta).toArray());
 s.bind('look','actor');const p=s.scope.cameraTargetPoint(s.cam,'actor',true),world=s.S.envRoot.localToWorld(new T.Vector3(...p));
 const root=s.S.sceneObjects.get('actor').getWorldPosition(new T.Vector3());close(world.toArray(),root.add(new T.Vector3(0,1.2,0)).toArray());
});
test('binding fields persist across JSON migration and seek produces same optical pose',()=>{
 const s=setup();motion(s);s.bind('follow','actor');s.bind('look','actor');s.sample(12.25);const p=s.render().position.toArray(),d=s.render().getWorldDirection(new T.Vector3()).toArray();
 const restored=A.migrate(JSON.parse(JSON.stringify(s.S.project))),r=setup(restored.objects);r.S.project.objectAnimationTracks=restored.objectAnimationTracks;r.sample(12.25);
 close(r.render().position.toArray(),p);close(r.render().getWorldDirection(new T.Vector3()).toArray(),d);
});
test('gaze and manual mode transitions remain optically correct under nonuniform camera-parent scale',()=>{
 const group={id:'group',kind:'group',transform:{...transform([2,0,0],[0,35,15]),scale:[2,3,.7]}};
 const cam=camera();cam.parentId='group';const s=setup([group,cam,actor()]);s.bind('look','actor');
 const c=s.render(),target=s.S.sceneObjects.get('actor').getWorldPosition(new T.Vector3()).add(new T.Vector3(0,1.2,0));
 const direction=target.sub(c.position).normalize().toArray();close(c.getWorldDirection(new T.Vector3()).toArray(),direction);
 s.bind('look','__rotation__');close(s.render().getWorldDirection(new T.Vector3()).toArray(),direction);
 s.bind('look','');close(s.render().getWorldDirection(new T.Vector3()).toArray(),direction);
});
test('editing follow offset at a nonzero frame applies exactly once, including when bound mid-motion',()=>{
 const s=setup();motion(s);s.sample(15);s.bind('follow','actor');s.sample(30);
 s.scope.onAxisInput({dataset:{dtAxis:'X',dtProp:'位置'},value:'3'});
 close(s.render().position.toArray(),[7,2.2,10]);assert.equal(s.cam.followOffset[0],3);
 assert.equal(s.scope.cameraInspectorValue(s.cam).transform.position[0],3);
});
test('switching a legacy camera with rotation keys to manual rotation converts the old offset convention',()=>{
 const s=setup(),t={objectId:'cam',channels:{}};s.S.project.objectAnimationTracks.push(t);
 A.putKey(t,'rotation.y',0,0);A.putKey(t,'rotation.y',30,90);
 s.sample(30);const expected=s.render().getWorldDirection(new T.Vector3()).toArray();s.sample(0);s.bind('look','__rotation__');
 s.sample(30);close(s.render().getWorldDirection(new T.Vector3()).toArray(),expected);
});
test('deleting a bound target clears both bindings and keeps current camera pose finite',()=>{
 const s=setup();motion(s);s.bind('follow','actor');s.bind('look','actor');s.sample(21);const c=s.render(),p=c.position.toArray(),d=c.getWorldDirection(new T.Vector3()).toArray();
 s.scope.removeObject('actor');close(s.render().position.toArray(),p);close(s.render().getWorldDirection(new T.Vector3()).toArray(),d);
 assert.equal(s.cam.followTargetId,undefined);assert.equal(s.cam.lookAtTargetId,undefined);assert.equal(s.cam.targetMode,'rotation');
});
test('deleting a first-person target cannot reactivate unrelated authored camera rotation keys',()=>{
 const s=setup();motion(s);const track={objectId:'cam',channels:{}};s.S.project.objectAnimationTracks.push(track);
 A.putKey(track,'rotation.y',0,0);A.putKey(track,'rotation.y',30,60);
 s.bind('follow','actor');s.bind('view','firstPerson');s.sample(21);const before=s.render().getWorldDirection(new T.Vector3()).toArray();
 s.scope.removeObject('actor');close(s.render().getWorldDirection(new T.Vector3()).toArray(),before);
});

test('removing a group respects inherited and animation locks without recording a partial deletion',()=>{
 const group={id:'group',kind:'group',transform:transform()};
 const child={...actor(),parentId:group.id};
 const s=setup([group,child,camera()]);
 let undos=0,saves=0;s.scope.pushUndo=()=>undos++;s.scope.persist=()=>saves++;
 const track=motion(s);
 group.locked=true;s.scope.removeObject(child.id);
 group.locked=false;child.locked=true;s.scope.removeObject(group.id);
 child.locked=false;track.locked=true;s.scope.removeObject(group.id);
 track.locked=false;s.S.readOnly=true;s.scope.removeObject(group.id);
 s.S.readOnly=false;s.S.recording=true;s.scope.removeObject(group.id);
 s.S.recording=false;s.scope.removeObject('missing');
 assert.equal(undos,0);assert.equal(saves,0);assert.equal(s.S.project.objects.length,3);
 assert.ok(s.S.sceneObjects.has(child.id));assert.ok(s.S.project.objectAnimationTracks.includes(track));
 s.S.selectedId=child.id;s.scope.removeObject(group.id);
 assert.deepEqual(Array.from(s.S.project.objects,o=>o.id),['cam']);
 assert.equal(s.S.project.objectAnimationTracks.length,0);assert.equal(s.S.sceneObjects.has(child.id),false);
 assert.equal(s.S.sampledObjects.has(child.id),false);
 assert.equal(s.S.selectedId,'');assert.equal(undos,1);assert.equal(saves,1);
});

test('removing the active camera persists a valid replacement or the empty camera state',()=>{
 const other={...camera(),id:'cam2'};const s=setup([camera(),other,actor()]);
 s.S.project.cameras=[{id:'cam'},{id:'cam2'}];
 s.S.project.cameraTrack.clips=[{cameraId:'cam'},{cameraId:'cam2'}];
 s.S.project.activeCameraId='cam';s.S.previewCameraId='cam';
 const saved=[];s.scope.persist=()=>saved.push([s.S.project.activeCameraId,s.S.previewCameraId]);
 s.scope.removeObject('cam');
 assert.deepEqual(Array.from(s.S.project.cameras,c=>c.id),['cam2']);
 assert.deepEqual(Array.from(s.S.project.cameraTrack.clips,c=>c.cameraId),['cam2']);
 s.scope.removeObject('cam2');
 assert.deepEqual(saved,[['cam2','cam2'],['','']]);
});

test('copies keep the sampled pose and camera bindings while owning editable data and no source animation',()=>{
 const group={id:'group',kind:'group',transform:transform()};
 const source={...actor(),parentId:'group',name:'角色甲',poseControls:{'body.offsetY':0.2}};
 const prop={id:'box',name:'道具',kind:'geometry',transform:transform(),whitebox:{parameters:{width:2}}};
 const s=setup([group,source,camera(),prop]);const created=[];
 s.scope.uid=prefix=>prefix+'-'+created.length;
 s.scope.createSceneObject=obj=>{created.push(obj);const mesh=new T.Group();s.S.sceneObjects.set(obj.id,mesh);(s.S.sceneObjects.get(obj.parentId)||s.S.envRoot).add(mesh);};
 motion(s);s.sample(15);s.bind('follow','actor');s.bind('look','actor');
 const before=s.render().position.toArray();
 const cameraCopy=s.scope.duplicateObject('cam');
 assert.equal(cameraCopy.followTargetId,source.id);assert.equal(cameraCopy.lookAtTargetId,source.id);
 close(s.S.sceneObjects.get(cameraCopy.id).position.toArray(),[before[0]+0.5,before[1],before[2]]);
 assert.equal(s.S.project.cameras.at(-1).id,cameraCopy.id);assert.notEqual(cameraCopy.target,s.cam.target);
 const actorCopy=s.scope.duplicateObject('actor');
 assert.equal(actorCopy.parentId,'group');assert.equal(actorCopy.transform.position[0],2.8);
 assert.equal(s.S.selectedId,actorCopy.id);assert.equal(s.S.project.objectAnimationTracks.some(t=>t.objectId===actorCopy.id),false);
 actorCopy.poseControls['body.offsetY']=7;assert.equal(source.poseControls['body.offsetY'],0.2);
 const propCopy=s.scope.duplicateObject('box');
 assert.equal(propCopy.transform.position[0],0.5);propCopy.whitebox.parameters.width=4;assert.equal(prop.whitebox.parameters.width,2);
 s.S.readOnly=true;s.scope.duplicateObject('box');s.S.readOnly=false;s.S.recording=true;s.scope.duplicateObject('box');
 s.S.recording=false;s.scope.duplicateObject('group');s.scope.duplicateObject('missing');
 assert.equal(created.length,3);
});

test('mixed group keys preserve spacing in scene coordinates, nested parents, member animation and bound-camera aim',()=>{
 const parent={id:'crowd',kind:'group',transform:transform([3,0,1],[0,90,0])};
 const aim={id:'point',kind:'empty',transform:transform([1,0,2])};
 const s=setup([parent,{...actor(),parentId:'crowd'},aim,camera()]);
 s.S.envRoot.scale.setScalar(3);s.scope.defaultTransform=transform;s.sample(0);
 s.bind('look','point');
 const group={id:'mixed',name:'Mixed',memberIds:['actor','point','cam']};s.S.project.sceneGroups=[group];
 const rest=s.scope.groupRestPose(group);s.scope.sceneGroupTarget('mixed');
 const track={objectId:'mixed',memberOffsets:rest.offsets,channels:{}};
 const native=motion(s);s.S.project.objectAnimationTracks.push(track);
 A.putKey(track,'position.x',0,rest.center[0]);A.putKey(track,'position.x',30,rest.center[0]+6);
 const baseline=JSON.stringify(s.S.project.objects);
 const point=id=>s.S.envRoot.worldToLocal(s.S.sceneObjects.get(id).getWorldPosition(new T.Vector3())).toArray();
 s.sample(0);const initial=group.memberIds.map(point);
 s.sample(7.5);group.memberIds.forEach((id,index)=>close(point(id),initial[index].map((v,i)=>v+(i===0?1.5:0))));
 assert.equal(s.S.sampledObjects.get('actor').transform.rotation[1],22.5);
 const lens=s.render(),target=s.S.sceneObjects.get('point').getWorldPosition(new T.Vector3());
 close(lens.getWorldDirection(new T.Vector3()).toArray(),target.sub(lens.position).normalize().toArray());
 assert.equal(JSON.stringify(s.S.project.objects),baseline);
 track.muted=true;s.sample(30);close(s.S.sceneObjects.get('actor').position.toArray(),[4,0,0]);assert.ok(native.channels['position.x'].length);
});

test('a camera follows and aims at an animated group center and freezes when the group dissolves',()=>{
 const prop={id:'box',kind:'geometry',transform:transform([2,0,0])};
 const s=setup([actor(),prop,camera()]);s.scope.defaultTransform=transform;
 const group={id:'formation',memberIds:['actor','box']};s.S.project.sceneGroups=[group];s.scope.sceneGroupTarget(group.id);
 const track={objectId:group.id,channels:{},memberOffsets:s.scope.groupRestPose(group).offsets};
 A.putKey(track,'position.x',0,1);A.putKey(track,'position.x',30,4);s.S.project.objectAnimationTracks.push(track);
 s.sample(0);s.bind('follow',group.id);s.bind('look',group.id);const initial=s.render().position.toArray();
 s.sample(20);const lens=s.render(),target=new T.Vector3(3,0,0);
 close(lens.position.toArray(),[initial[0]+2,initial[1],initial[2]]);
 close(lens.getWorldDirection(new T.Vector3()).toArray(),target.sub(lens.position).normalize().toArray());
 s.scope.removeObject('box');assert.equal(s.S.project.sceneGroups.length,0);assert.equal(s.S.project.objectAnimationTracks.length,0);
 assert.equal(s.cam.followTargetId,undefined);assert.equal(s.cam.lookAtTargetId,undefined);
 close(s.render().position.toArray(),lens.position.toArray());
 close(s.render().getWorldDirection(new T.Vector3()).toArray(),lens.getWorldDirection(new T.Vector3()).toArray());
});

test('group speed animates untracked characters while authored character tracks and non-character members retain their own poses',async()=>{
 const walker=actor('walker'),posed=actor('posed'),prop={id:'prop',kind:'geometry',transform:transform()};
 walker.poseControls={'leftHip.pitch':12,'rightHip.pitch':5};
 const s=setup([walker,posed,prop,camera()]);s.scope.defaultTransform=transform;
 const cloned=Rig.cloneActor(T,SkeletonUtils.clone,await loadRig('assets3d/models/sam-male.glb'),{bodyType:'sam'});
 const bone=cloned.rig.bones.get('L_Thigh');
 cloned.rig.apply(walker.poseControls);const authored=bone.quaternion.toArray();
 const poses=new Map();
 s.scope.applyPoseControls=(obj,controls)=>{poses.set(obj.id,controls);if(obj.id===walker.id)cloned.rig.apply(controls);};
 s.S.rigs.set(walker.id,cloned.rig);
 const group={id:'formation',memberIds:[walker.id,posed.id,prop.id,'cam']};s.S.project.sceneGroups=[group];
 s.scope.sceneGroupTarget(group.id);s.S.project.sequence.durationFrames=121;
 const track={objectId:group.id,channels:{},memberOffsets:s.scope.groupRestPose(group).offsets};
 const actorTrack={objectId:posed.id,channels:{}};
 A.putKey(actorTrack,'pose.head.yaw',0,25);s.S.project.objectAnimationTracks.push(track,actorTrack);
 const start=group.transform.position[0];
 A.putKey(track,'position.x',0,start);A.putKey(track,'position.x',30,start+8);A.putKey(track,'position.x',120,start+8);
 const frame=A.exportPlan(s.S.project.sequence,[0,120],60).frameAt(15);
 s.sample(frame);const sample=bone.quaternion.toArray();
 assert.notDeepEqual(sample,authored);assert.equal(poses.get(walker.id)['leftHip.pitch'],Rig.walkControls(frame/30)['leftHip.pitch']);
 assert.equal(poses.get(posed.id)['head.yaw'],25);assert.equal(poses.get(posed.id)['leftHip.pitch'],undefined);
 assert.equal(poses.has(prop.id),false);assert.equal(poses.has('cam'),false);
 s.sample(100);assert.deepEqual(bone.quaternion.toArray(),authored);
 s.S.recording=true;s.sample(2);s.sample(frame);assert.deepEqual(bone.quaternion.toArray(),sample,'out-of-order fractional export samples match preview');
 const path=A.pathPreset('line',[0,0,0],0,2,true);A.bakePath(track,path,30,121);
 s.sample(frame);assert.deepEqual(bone.quaternion.toArray(),sample,'baked paths share the same walking phase as manual keys');
 track.muted=true;s.sample(frame);assert.deepEqual(bone.quaternion.toArray(),authored);
 track.muted=false;track.channels={};A.putKey(track,'position.x',0,start);A.putKey(track,'position.x',30,start+.04);
 s.sample(frame);assert.deepEqual(bone.quaternion.toArray(),authored,'movement below 0.05 m/s does not march');
});
