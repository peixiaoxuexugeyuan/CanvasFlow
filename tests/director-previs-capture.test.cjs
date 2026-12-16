const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync('director.js','utf8');
const captureStart = source.indexOf('  function viewportCaptureRect(');
const captureEnd = source.indexOf('  function toggleFullscreen()', captureStart);
assert.ok(captureStart >= 0 && captureEnd > captureStart, 'Could not locate capture functions');
const body = source.slice(source.indexOf('  function editorComposition('),source.indexOf('  function renderEditorViewport('))+source.slice(captureStart,captureEnd);
function setup(mode='camera',previs=true){
 const calls=[],draws=[],canvas={width:1200,height:800},S={viewMode:mode,previs:{active:previs},renderer:{domElement:canvas,setViewport(){},setScissorTest(){}},scene:{},camera:{updateProjectionMatrix(){}},rigs:new Map(),nodeEl:{},project:{objects:[],scene:{aspectRatio:mode==='camera'?'自适应':'21:9',showLabels:false}}};
 let result;const scope={S,syncViewportSize(){},ASPECT_RATIOS:[['21:9',21/9],['自适应',0]],activeCameraObj:()=>({id:'main'}),syncRenderCameraFromGizmo(){},cameraAspect:()=>9/16,renderCameraLetterbox:()=>calls.push('camera'),renderCameraScene:()=>calls.push('scene'),document:{createElement:()=>({width:0,height:0,getContext:()=>({drawImage:(...args)=>draws.push(args)}),toDataURL:()=> 'data:image/png;base64,test'})},window:{CanvasFlowDirectorSnapshot:async value=>{result=value;}},toast(){}};
 vm.runInNewContext(body,scope);return{scope,calls,draws,get result(){return result;}};
}
test('portrait camera screenshots and exit covers render the camera letterbox before cropping',async()=>{
 const x=setup();const cover=x.scope.captureNodePreview();assert.deepEqual(x.calls,['camera']);assert.equal(cover.width,450);assert.equal(cover.height,800);assert.deepEqual(x.draws[0].slice(1),[375,0,450,800,0,0,450,800]);
 await x.scope.captureViewport();assert.deepEqual(x.calls,['camera','camera']);assert.equal(x.result.width/x.result.height,9/16);
});
test('both entries capture the project framing shown in the unified director viewport',async()=>{
 const x=setup('director');await x.scope.captureViewport();assert.deepEqual(x.calls,['scene']);assert.equal(x.result.width,1104);assert.equal(x.result.height,473);
 assert.equal(x.scope.captureNodePreview().width,1104);
 const y=setup('director',false);await y.scope.captureViewport();assert.equal(y.result.width,1104);assert.equal(y.result.height,473);
});
test('a fixed scene frame captures the visible crop even when the selected camera has a different native ratio',async()=>{
 const x=setup();x.scope.S.project.scene.aspectRatio='21:9';
 await x.scope.captureViewport();assert.deepEqual(x.calls,['scene']);
 assert.equal(x.result.width,1104);assert.equal(x.result.height,473);
 assert.equal(x.draws[0][1],48);assert.equal(x.draws[0][3],1104);
});

test('film cover and PNG sample the same scheduled or explicitly monitored camera as the screen',async()=>{
 const x=setup(),selection=[],renders=[];
 x.scope.S.previs.mode='film';x.scope.S.playhead=48;
 x.scope.activeCameraObj=(frame,solo)=>{selection.push([frame,solo]);return solo||'scheduled';};
 x.scope.cameraAspect=id=>id==='solo'?1:9/16;
 x.scope.renderCameraLetterbox=id=>renders.push(id);
 assert.equal(x.scope.captureNodePreview().width,450);
 x.scope.S.previsCameraOverride='solo';
 await x.scope.captureViewport();
 assert.equal(x.result.width,800);
 assert.deepEqual(renders,['scheduled','solo']);assert.deepEqual(selection,[[48,undefined],[48,'solo']]);
});
