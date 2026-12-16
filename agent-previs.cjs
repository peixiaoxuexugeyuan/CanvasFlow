// CLI adapter for the same structured scene operations used by the interactive director.
const fs = require('node:fs');
const director = require('./director-scene-agent.js');
const animation = require('./director-animation.js');

try {
  const {project, action, operations} = JSON.parse(fs.readFileSync(0, 'utf8'));
  const scene = Object.assign({
    version:3, scene:{}, objects:[], cameras:[], activeCameraId:'',
    sequence:{fps:24, durationFrames:240}, cameraTrack:{clips:[]}, objectAnimationTracks:[]
  }, project);
  let response;
  if (action === 'schema') {
    response = {instructions:director.request({project:scene, prompt:'准备编辑当前场景',mediaOutputs:false})};
  } else if (action === 'apply') {
    const result = director.apply(scene, {operations}, animation);
    if(result.outputs.length)throw Error('请在导演台或预演台的场景助手中执行媒体输出');
    response = {project:result.project, created:result.created, changed:result.changed, operations:result.operations,
      issues:director.inspect(result.project, animation).issues,...(result.read?{scene:director.sceneContext(result.project)}:{})};
  } else {
    response = {scene:director.sceneContext(scene), issues:director.inspect(scene, animation).issues};
  }
  process.stdout.write(JSON.stringify(response));
} catch (error) {
  process.stderr.write(error.message);
  process.exitCode = 1;
}
