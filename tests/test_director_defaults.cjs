// Execute production project constructors and migration with rendering dependencies stubbed.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const acorn=require('../tools/release/node_modules/acorn');
const source=fs.readFileSync(path.join(__dirname,'../director.js'),'utf8');
const tree=acorn.parse(source,{ecmaVersion:'latest'}),functions={};
function walk(node){
  if(!node||typeof node!=='object')return;
  if(node.type==='FunctionDeclaration'&&['defaultProject','migrateProject','migrateCameraAspects'].includes(node.id.name))functions[node.id.name]=source.slice(node.start,node.end);
  if(node.type==='VariableDeclaration'&&node.declarations.some(d=>d.id.name==='ASPECT_RATIOS'))functions.ratios=source.slice(node.start,node.end);
  for(const value of Object.values(node))if(Array.isArray(value))value.forEach(walk);else if(value&&typeof value==='object')walk(value);
}
walk(tree);
const scope={FPS:24,DEFAULT_DURATION:240,Crowd:null,Rig:null,Animation:{migrate:p=>p}};
vm.createContext(scope);vm.runInContext(Object.values(functions).join('\n'),scope);
assert.equal(scope.defaultProject().scene.aspectRatio,'自适应');
assert.equal(scope.migrateProject(null).scene.aspectRatio,'自适应');
for(const ratio of ['自适应','21:9','16:9','4:3','1:1','3:4','9:16']){
  const saved={version:3,scene:{aspectRatio:ratio},objects:[],cameras:[]};
  assert.equal(scope.migrateProject(saved).scene.aspectRatio,ratio);
}
assert.equal(scope.migrateProject({objects:[],cameras:[],scene:{}}).scene.aspectRatio,'自适应');
const partial=scope.migrateProject({version:3,scene:{}});
assert.ok(Array.isArray(partial.objects));assert.ok(Array.isArray(partial.cameras));
assert.equal(scope.defaultProject().scene.scale,3);
assert.equal(scope.defaultProject().scene.backgroundColor,'#060608');
assert.equal(partial.scene.scale,1);
const groundStyle=scene=>[
  scene.groundSize,scene.gridSize,scene.groundColor,scene.gridColor,
  scene.groundOpacity,scene.gridOpacity,scene.showGroundAxes,
];
const restoredStyle=[200,200,'#535353','#262626',1,0.6,true];
assert.deepEqual(groundStyle(scope.defaultProject().scene),restoredStyle);
assert.deepEqual(groundStyle(partial.scene),[200,200,'#232323','#262626',0.45,0.6,true]);
const compact={groundSize:40,gridSize:20,groundColor:'#0d1829',gridColor:'#1e4d6a',groundOpacity:0.4,gridOpacity:0.8};
const restored=scope.migrateProject({scene:{...compact,scale:3,backgroundColor:'#060608',groundHeight:0.45}});
assert.deepEqual(groundStyle(restored.scene),restoredStyle);
assert.equal(restored.scene.scale,3);
assert.equal(restored.scene.groundHeight,0.45);
assert.equal(restored.scene.backgroundColor,'#060608');
assert.deepEqual(groundStyle(scope.migrateProject(restored).scene),restoredStyle);
const tinted=scope.migrateProject({scene:{...compact,gridColor:'#566b70',gridOpacity:0.25,groundOpacity:0.5}});
assert.deepEqual(groundStyle(tinted.scene),[200,200,'#535353','#566b70',0.5,0.25,true]);
const custom=scope.migrateProject({objects:[],cameras:[],scene:{backgroundColor:'#363634',gridColor:'#167088',scale:1.5,showGround:false}});
assert.equal(custom.scene.backgroundColor,'#363634');assert.equal(custom.scene.gridColor,'#167088');assert.equal(custom.scene.scale,1.5);assert.equal(custom.scene.showGround,false);
console.log('Director defaults, aspect and saved environment verified.');
