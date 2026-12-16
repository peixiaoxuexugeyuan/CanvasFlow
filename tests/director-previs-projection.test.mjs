import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import * as T from '../vendor/three/three.module.js';

const source=fs.readFileSync(new URL('../director.js',import.meta.url),'utf8');
function block(start,end){return source.slice(source.indexOf('  function '+start+'('),source.indexOf('  function '+end+'('));}
const body=block('editorComposition','renderCameraLetterbox')+block('applyPreviewFraming','renderCamPreview')+block('renderPrevisFilm','renderExportCameraFrame');
function setup(aspect,fov,W=1200,H=650){
  const camera=new T.PerspectiveCamera(),canvas={clientWidth:W,clientHeight:H,width:W,height:H};
  const renderer={domElement:canvas,getPixelRatio:()=>1,setViewport(){},setScissorTest(){}};
  const S={renderer,camera,el:{aspectFrameLabel:{}},project:{scene:{aspectRatio:'frame'}}};
  const guide=[];
  const scope={S,ASPECT_RATIOS:[['frame',aspect]],activeCameraObj:()=>({id:'chosen'}),cameraAspect:()=>16/9,
    positionCompositionFrame:(...args)=>guide.push(...args),renderCameraScene(){},
    syncRenderCameraFromGizmo(c,obj){assert.equal(obj.id,'chosen');c.fov=fov;c.zoom=1.25;c.updateProjectionMatrix();}};
  vm.runInNewContext(body,scope);scope.renderPrevisFilm();
  return {scope,camera,guide,W,H};
}
test('adaptive through-camera view uses the whole viewport and the authored lens',()=>{
  const {camera,guide}=setup(0,68,720,840);
  assert.deepEqual(guide,[false,0,0,720,840,720]);
  assert.equal(camera.aspect,720/840);assert.equal(camera.fov,68);assert.equal(camera.zoom,1.25);
});
test('the monitor projects the same points as the fixed crop inside the full-size editor view',()=>{
  for(const ratio of [21/9,16/9,1,3/4,9/16])for(const fov of [30,50,95]){
    const {scope,camera,guide,W,H}=setup(ratio,fov);
    const w=Math.min(W-96,(H-224)*ratio),h=w/ratio;
    assert.deepEqual(guide,[true,(W-w)/2,(H-h)/2,w,h,W]);
    const monitor=camera.clone();
    monitor.aspect=scope.applyPreviewFraming(monitor,{id:'chosen'});monitor.updateProjectionMatrix();
    assert.equal(camera.fov,fov);assert.equal(camera.zoom,1.25);
    for(const v of [new T.Vector3(.2,.3,-4),new T.Vector3(-1.2,-.2,-4)]){
      const full=v.clone().project(camera),crop=v.clone().project(monitor);
      assert.ok(Math.abs(full.x*W-crop.x*w)<1e-7);
      assert.ok(Math.abs(full.y*H-crop.y*h)<1e-7);
    }
  }
});
