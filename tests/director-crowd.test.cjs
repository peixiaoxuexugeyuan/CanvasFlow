const A=require('../director-animation.js');
const C=require('../director-crowd.js');
const assert=require('node:assert/strict');const {test}=require('node:test');
test('mixed scene memberships survive round trips and drop removed, duplicate and unsupported members',()=>{
 const project=JSON.parse(JSON.stringify({
  objects:[{id:'empty',kind:'empty'},{id:'cam',kind:'camera'},{id:'prop',kind:'geometry'},{id:'crowd',kind:'group'}],
  sceneGroups:[{id:'keep',name:'分组1',memberIds:['empty','cam','prop','cam','old','crowd']},{id:'gone',memberIds:['cam','old']}],
 }));
 C.migrate(project,{});
 assert.deepEqual(project.sceneGroups,[{id:'keep',name:'分组1',memberIds:['empty','cam','prop']}]);
 project.objects=project.objects.filter(o=>o.id==='empty');
 C.pruneSceneGroups(project);assert.deepEqual(project.sceneGroups,[]);
});
test('Crowd tool creates one group and independently addressable members',()=>{const p={objects:[{id:'camera',kind:'camera',transform:{position:[0,1.6,10]}}],characterTracks:[],objectAnimationTracks:[]};let n=0;const x=C.create(p,{rows:3,columns:3,spacing:1.2},()=>`id-${++n}`,[0,1.6,10]);assert.equal(x.members.length,9);assert.equal(new Set(x.members.map(o=>o.id)).size,9);assert.equal(x.members.filter(o=>o.parentId===x.group.id).length,9);assert.deepEqual(x.members.map(o=>o.transform.position),[[-1.2,0,-1.2],[0,0,-1.2],[1.2,0,-1.2],[-1.2,0,0],[0,0,0],[1.2,0,0],[-1.2,0,1.2],[0,0,1.2],[1.2,0,1.2]]);});
test('crowd descendants and inherited lock/visibility are deterministic',()=>{const p={objects:[{id:'g',kind:'group'},{id:'a',kind:'character',parentId:'g'},{id:'b',kind:'character',parentId:'a'}]};assert.deepEqual([...C.descendants(p,'g')].sort(),['a','b','g']);p.objects[0].locked=true;assert.equal(C.inherited(p,'b','locked'),true);p.objects[0].visible=false;assert.equal(C.inherited(p,'b','visible'),false);});
test('crowd migration converts the old shared 3x3 object only once',()=>{const p={objects:[{id:'old',kind:'character',name:'群众 (3x3)',crowd:'3x3',bodyType:'sam',transform:{position:[0,0,0],rotation:[0,0,0],scale:[1,1,1]}}],characterTracks:[{characterId:'old',clips:[]}],objectAnimationTracks:[]};C.migrate(p,{sam:1.03});assert.equal(p.objects[0].kind,'group');assert.equal(p.objects.filter(o=>o.parentId==='old').length,9);const before=JSON.stringify(p);C.migrate(p,{sam:1.03});assert.equal(JSON.stringify(p),before);});
test('new crowd defaults share the production standing reference and independent controls',()=>{const fs=require('node:fs');const presets=JSON.parse(fs.readFileSync('director.js','utf8').split('const POSE_PRESETS = ')[1].split(';')[0]);const stand=presets.find(p=>p.id==='stand');let n=0;const x=C.create({objects:[]},{rows:2,columns:2,spacing:1.2},()=>`stand-${++n}`);for(const o of x.members){assert.equal(o.poseName,'站立');assert.deepEqual(o.poseControls,{...stand.controls,_rigAxes:3});}x.members[0].poseControls['leftElbow.bend']=50;assert.equal(x.members[1].poseControls['leftElbow.bend'],15);});
