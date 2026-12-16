const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const acorn = require('../tools/release/node_modules/acorn');
const root = path.join(__dirname, '..');
const source = fs.readFileSync(path.join(root, 'app.js'), 'utf8');
const catalog = JSON.parse(fs.readFileSync(path.join(root,'upstream-model-contracts.json'),'utf8'));
const wanted = new Set(['createStudioVideoAdapter', 'modelDefaultSettings', 'currentModelContract', 'specRowValues',
  'videoHasDuration','videoDurationSeconds','contractControlOptions','VIDEO_GEN_MODES','VIDEO_INPUT_SOURCE_KEYS','CAMERA_MOTION_PRESETS',
  'VIDEO_DURATION_MIN','VIDEO_DURATION_MAX','isKnownReferenceMode','normalizeReferenceMode','VIDEO_GEN_MODE_BY_KEY',
  'FRAMES_MODE_SHORT_LABEL','DEFAULT_VIDEO_GEN_MODE','nodeGenerationProfile','findSourceGenerationModel',
  'sourceVideoMode','sourceGenerationPlan','elementVideoPlan','collectVideoReferenceImages','promptWithMediaReferences','boundMediaRequirements',
  'videoGenModeOptions','videoModelNeedsSourceVideo']);
const blocks = [];
function visit(node) {
  if (!node || typeof node !== 'object') return;
  if (node.type === 'FunctionDeclaration' && wanted.has(node.id.name)) blocks.push(source.slice(node.start,node.end));
  if (node.type === 'VariableDeclarator' && wanted.has(node.id.name)) blocks.push('const '+source.slice(node.start,node.end)+';');
  for (const value of Object.values(node)) if (Array.isArray(value)) value.forEach(visit); else if (value && typeof value === 'object') visit(value);
}
visit(acorn.parse(source,{ecmaVersion:'latest'}));
function modelContext(name, overrides = {}, provider = {}, customRows = []) {
  const doc = catalog[name] || {};
  const semantic = {aspect_ratio:'aspectRatio', n:'count', generate_audio:'generateAudio'};
  const rows = (doc.params || []).filter(p => p.name !== 'prompt' && p.type !== 'upload').map(p => ({
    key:semantic[p.name] || p.name, field:p.name, label:p.label, options:p.options || [], default:p.options?.[0]?.value
  }));
  rows.push(...customRows);
  const model = {id:name,model:name,mediaGenerate:!!doc.params, ...overrides};
  const state = {modelContracts:{[name]:{...doc,providerContract:provider}}};
  const context = vm.createContext({state,specRowsFor:()=>rows,readCameraCustom:()=>[],
    resolvePromptTokens:text=>text.replace('[[运镜:镜头前推]]','镜头向前推进')});
  vm.runInContext(blocks.join('\n'),context);
  return {context,model};
}
function adapter(...args) {
  const {context,model} = modelContext(...args);
  return context.createStudioVideoAdapter(model);
}
function json(value) {return JSON.parse(JSON.stringify(value));}
const item = (kind,url) => ({kind,url});
const frameRefs = {firstFrame:[item('image','/media/open.png')],lastFrame:[item('image','/media/end.png')]};

test('missing reference specs keep all reference modes available before attaching media', () => {
  for (const contract of [null, {}, {providerContract:{apiReferenceModes:[]}},
    {params:[{name:'resolution',type:'select'}],providerContract:{resolutions:['720P']}}]) {
    const {context,model} = modelContext('custom-video');
    context.state.modelContracts[model.id] = contract;
    context.currentVideoModelEntry = () => model;
    context.videoReferenceInputs = () => ({images:0,videos:0,audios:0});
    const studio = context.createStudioVideoAdapter(model);
    for (const mode of ['image2video','video2video','audio2video','mixed2video']) {
      assert.ok(context.videoGenModeOptions().some(option => option.value === mode && !option.disabled), mode);
      assert.equal(studio.normalize({referenceMode:mode}).referenceMode, mode);
    }
    const settings = studio.normalize({referenceMode:'mixed2video'});
    const refs = {};
    for (const slot of studio.references(settings)) {
      assert.equal(slot.max, Infinity);
      const kind = slot.kinds[0];
      refs[slot.key] = Array.from({length:12}, (_,i) => item(kind,'https://example.org/'+kind+i));
    }
    assert.equal(studio.validate(settings,refs,'动作参考'), '');
    const body = studio.payload(settings,refs,'动作参考');
    for (const [kind,field] of [['image','referenceImages'],['video','sourceVideos'],['audio','sourceAudios']]) {
      assert.deepEqual(json(body[field]), refs[kind+'Refs'].map(ref => ref.url));
    }
  }
});

test('canvas video binds reversed image mentions to actual files in attachment order', async () => {
  const {context,model} = modelContext('seedance-2.5-guanfang');
  const names = ['Alpha','Beta'];
  const images = names.map(name => ({dataset:{node:'image',nodeId:name}}));
  const prompt = '使用@Beta的人物和@Alpha的服装';
  const mentions = ['Beta','Alpha'].map(nodeId => {
    const start = prompt.indexOf('@' + nodeId);
    return {nodeId, type:'image', start, end:start + nodeId.length + 1};
  });
  const node = {dataset:{nodeId:'result',mediaPromptMentions:JSON.stringify(mentions)}};
  Object.assign(context, {
    window:{CanvasFlowConnections:{getEdges:() => names.map(source => ({source,target:'result'}))}},
    $$:() => images, nodeImageHandles:node => ({previewAsset:node.dataset.nodeId}),
    fetchAssetData:async asset => 'https://media.invalid/' + asset.toLowerCase() + '.png',
    activeReferences:() => [], roleInputsForGeneration:() => [],
  });
  const slots = new Map();
  const photos = await context.collectVideoReferenceImages(node,'image2video',slots);
  const text = context.promptWithMediaReferences(node,prompt,false,slots);
  const a = context.createStudioVideoAdapter(model);
  const settings = a.normalize({referenceMode:'image2video'});
  const refs = {[a.references(settings).find(s => s.kinds.includes('image')).key]:photos.map(url => item('image',url))};
  const result = {prompt:text, ...a.payload(settings,refs,text)};
  assert.equal(result.prompt,'使用图片 2的人物和图片 1的服装');
  assert.deepEqual(json(result.referenceImages),['https://media.invalid/alpha.png','https://media.invalid/beta.png']);
  assert.deepEqual(json(context.boundMediaRequirements(node,slots)),{image:2});
  slots.clear();
  const single = await context.collectVideoReferenceImages(node,'singleImage2video',slots,true);
  assert.deepEqual(json(single),json(photos));
  assert.equal(context.promptWithMediaReferences(node,prompt,false,slots),text);
});

test('element replacement preserves 30 ordered images and uses the editing mode on Seedance', () => {
  const {context,model} = modelContext('seedance-2.5-guanfang');
  const plan = context.elementVideoPlan(model,'replace');
  assert.equal(plan.settings.referenceMode,'videoEdit2video');
  assert.deepEqual([plan.minVideoSeconds,plan.maxVideoSeconds],[2,30]);
  const images = Array.from({length:30}, (_,i) => item('image','/media/' + i + '.png'));
  const refs = {[plan.image.key]:images,[plan.video.key]:[item('video','https://example.org/clip.mp4')]};
  assert.equal(plan.adapter.validate(plan.settings,refs,'用@图片30替换@视频1的主体'),'');
  const body = plan.adapter.payload(plan.settings,refs,'替换');
  assert.deepEqual(json(body.referenceImages), images.map(image => image.url));
  assert.deepEqual(json(body.sourceVideos), ['https://example.org/clip.mp4']);
  assert.equal(context.elementVideoPlan(model,'motion').settings.referenceMode,'mixed2video');
});

test('element editor routes dedicated and reference-only models by actual media slots', () => {
  for (const [name, supported, unsupported] of [
    ['kling-motion-control-v3','motion','replace'], ['wan2.2-animate-mix','replace','motion'],
  ]) {
    const {context,model} = modelContext(name);
    const plan = context.elementVideoPlan(model,supported);
    assert.equal(plan.image.max,Infinity);
    assert.deepEqual([plan.minVideoSeconds,plan.maxVideoSeconds], name === 'kling-motion-control-v3' ? [3,30] : [null,null]);
    assert.equal(context.elementVideoPlan(model,unsupported),null);
  }
  for (const name of ['video-enhance','kling-avatar-image2video']) {
    const {context,model} = modelContext(name);
    assert.equal(context.elementVideoPlan(model,'replace'),null);
  }
});

test('Seedance frame order, motion expansion and required inputs agree with the video node',()=>{
  const a=adapter('seedance-2.5-guanfang');
  const settings=a.normalize({referenceMode:'frames2video',cameraMove:'镜头前推'});
  assert.deepEqual(json(a.references(settings).map(s=>s.key)),['firstFrame','lastFrame','extraImages']);
  assert.equal(a.validate(settings,{firstFrame:frameRefs.firstFrame},'推近'),'');
  const extra = a.payload(settings,{...frameRefs,extraImages:[item('image','/media/third.png')]});
  assert.deepEqual(json(extra.referenceImages),['/media/open.png','/media/end.png','/media/third.png']);
  const body=a.payload(settings,{...frameRefs,videoRefs:[item('video','https://example.com/old.mp4')]},'拍摄');
  assert.deepEqual(json(body.referenceImages),['/media/open.png','/media/end.png']);
  assert.deepEqual(json(body.sourceVideos),[]);
  assert.equal(body.generationSettings.modelOptions.mode,'shouweizhen');
  assert.equal(body.prompt,'拍摄 镜头向前推进');
});
test('imported video settings retain local model identity, duration, audio, and first-frame-only slots', () => {
  const local = {id:'local-video', name:'2.0'};
  const sound = {key:'generateAudio', field:'generate_audio', label:'生成音频', options:[], default:true};
  const studio = adapter('seedance-2.0-guanfang', {id:'seedance-2.0-guanfang'}, {}, [sound]);
  const ctx = vm.createContext({state:{videoModels:[{id:'other',name:'2.5'},local]},
    videoReferenceInputs:() => ({images:1}), createStudioVideoAdapter:() => studio});
  vm.runInContext(blocks.join('\n'),ctx);
  ctx.createStudioVideoAdapter = () => studio;
  const profile = {model:'2.0', mode:'首尾帧', specs:['16:9','720P','5s','1个'], audio:false, firstFrameOnly:true};
  const node = {dataset:{generationProfile:JSON.stringify(profile)}};
  const plan = ctx.sourceGenerationPlan(node,false);
  assert.equal(plan.error,undefined);
  assert.equal(plan.model.id,'local-video');
  const body = plan.adapter.payload(plan.settings,{firstFrame:[item('image','/media/first.png')]},'原文');
  assert.equal(body.generationSettings.referenceMode,'singleImage2video');
  assert.equal(body.generationSettings.duration,'5');
  assert.equal(body.generationSettings.generateAudio,false);
  assert.deepEqual(Array.from(body.referenceImages),['/media/first.png']);
  assert.equal(body.generationSettings.resolution.toLowerCase(),'720p');
  node.dataset.generationProfile=JSON.stringify({...profile,specs:['16:9','720P','98s','1个']});
  assert.match(ctx.sourceGenerationPlan(node,false).error,/不支持原/);
  node.dataset.generationProfile=JSON.stringify({...profile,useWorkspace:true});
  assert.equal(ctx.sourceGenerationPlan(node,false),null);
});
test('mixed mode supports all three media types and preserves local audio handles',async()=>{
  const a=adapter('seedance-2.5-guanfang');
  const settings=a.normalize({referenceMode:'mixed2video'});
  const refs={imageRefs:[item('image','/media/a.png'),item('image','/media/b.png')],
    videoRefs:[item('video','https://example.com/ref.mp4')],audioRefs:[item('audio','/media/a.wav')]};
  assert.equal(a.validate(settings,refs,'舞蹈'),'');
  const body=a.payload(settings,refs,'舞蹈');
  assert.equal(body.generationSettings.modelOptions.mode,'cankaosheng');
  assert.equal(body.referenceImages.length,2);
  assert.equal(body.sourceVideos[0],'https://example.com/ref.mp4');
  assert.equal(body.sourceAudios[0],'/media/a.wav');
  assert.match(a.validate(settings,{...refs,videoRefs:[item('video','/media/private.mp4')]},'舞蹈'),/直链/);
  const more = {...refs,audioRefs:Array(11).fill(refs.audioRefs[0])};
  assert.equal(a.validate(settings,more,'舞蹈'),'');
  assert.equal(a.payload(settings,more).sourceAudios.length,11);
});
test('avatar and video enhancement expose required media roles and their actual options',()=>{
  const avatar=adapter('kling-avatar-image2video'), settings=avatar.normalize({'option.mode':'pro'});
  assert.equal(settings.referenceMode,'mixed2video');
  assert.equal(avatar.validate(settings,{imageRefs:[item('image','/media/a.png')]},'说话'),'');
  assert.equal(avatar.payload(settings,{}).generationSettings.modelOptions.mode,'pro');
  assert.equal(settings.duration,undefined);
  const enhance=adapter('video-enhance'), defaults=enhance.normalize({});
  assert.equal(enhance.references(defaults)[0].kinds[0],'video');
  assert.equal(defaults.duration,undefined);
  assert.ok(!enhance.fields[0].options.some(option=>option.value==='text2video'));
});
test('Wan mixed references accept all declared slots without relaxing first/last frames', () => {
  const a = adapter('wan3.0');
  const settings = a.normalize({referenceMode:'mixed2video'});
  const refs = {};
  for (const [kind, count] of [['image',10], ['video',5], ['audio',5]]) {
    refs[kind+'Refs'] = Array.from({length:count}, (_,i)=>item(kind,'https://example.org/'+kind+i));
  }
  assert.equal(a.validate(settings, refs, '镜头'), '');
  const body = a.payload(settings, refs, '镜头');
  assert.deepEqual([body.referenceImages.length, body.sourceVideos.length, body.sourceAudios.length], [10,5,5]);
  assert.equal(a.validate(settings, {...refs,imageRefs:[...refs.imageRefs,refs.imageRefs[0]]}, '镜头'), '');
  assert.deepEqual(Array.from(a.references({...settings, referenceMode:'frames2video'}),x=>x.max), [1,1,Infinity]);
  const tool = adapter('video-enhance'), opts = tool.normalize({});
  assert.equal(tool.validate(opts, {videoRefs:[item('video','https://example.org/in.mp4')]}, ''), '');
  assert.equal(tool.validate(opts, {}, ''), '');
});

test('all 27 clip lengths survive workflow resolution, mode, and catalog restrictions',()=>{
  const a=adapter('workflow',{videoProfile:'sanyuan-video'},{apiReferenceModes:['text2video','image2video','mixed2video','audio2video'],
    max_image:2,max_audio:1,max_video:0,durationOptions:[5,10,15],maxByResolution:{'1080P横':10},
    resolutions:['720P横','1080P横'],defaultResolution:'720P横'});
  const s=a.normalize({resolution:'1080P横',duration:'15',referenceMode:'frames2video'});
  assert.equal(s.referenceMode,'text2video');
  assert.equal(s.duration, '15');
  const duration = a.fieldsFor(s).find(field => field.key === 'duration');
  assert.deepEqual([duration.inputType, duration.min, duration.max, duration.step], ['number', 4, 30, 1]);
  for (const resolution of ['720P横', '1080P横']) {
    for (let seconds = 4; seconds <= 30; seconds++) {
      const settings = a.normalize({...s, resolution, duration:seconds + ' 秒'});
      assert.equal(settings.duration, String(seconds));
      assert.equal(a.payload(settings,{},'拍摄').generationSettings.duration, String(seconds));
      assert.equal(a.restoreLegacy({generationSettings:{duration:seconds + ' 秒'}}).settings.duration, String(seconds));
    }
  }
  assert.deepEqual(json(a.references({...s,referenceMode:'mixed2video'}).map(slot=>slot.kinds[0])),['image','video','audio']);
});
test('legacy protocols offer first/last frames only when the adapter sends both to the upstream',()=>{
  for(const [protocol,model,frames] of [['openai-video','basic',false],['kling','basic',true],
    ['dashscope','wan-kf2v-model',true],['dashscope','wan-i2v-model',false]]){
    const a=adapter(model,{videoProtocol:protocol});
    assert.equal(a.fields[0].options.some(o=>o.value==='frames2video'),frames);
  }
});

test('duration is restored to whole seconds and seeds obey canvas integer bounds',()=>{
  const editor=adapter('vidu-jieshuoman'), settings=editor.normalize({duration:'16.75'});
  assert.equal(settings.duration,'17');
  assert.equal(editor.fieldsFor(settings).find(f=>f.key==='duration').step,1);
  const legacy=adapter('basic',{videoProtocol:'kling'}), seed=legacy.normalize({seed:'1000000000'});
  assert.match(legacy.validate(seed,{},'拍摄'),/种子/);
  assert.equal(legacy.validate({...seed,seed:'0'}, {},'拍摄'),'');
});

test('each video request asks for exactly one result and respects the audio default',()=>{
  const a=adapter('registered',{}, {}, [
    {key:'count',label:'数量',field:'n',options:[{value:1},{value:4}],default:1},
    {key:'generateAudio',label:'生成音频',field:'generate_audio',options:[{value:'true'},{value:'false'}],default:'false'}
  ]);
  const settings=a.normalize({count:'4'});
  assert.equal(a.submissionCount(settings),4);
  assert.equal(a.payload(settings,{}).generationSettings.generateCount,1);
  assert.equal(a.payload(settings,{}).generationSettings.generateAudio,false);
});

test('legacy re-use recovers durations, declared model options, frame positions and advanced fields',()=>{
  const a=adapter('seedance-2.5-guanfang');
  const history=a.restoreLegacy({generationSettings:{referenceMode:'首尾帧',duration:'8 秒',modelOptions:{web_search:'true'}},
    referenceImages:['data:image/png;base64,xxx','/media/last.png']});
  assert.equal(history.settings.referenceMode,'frames2video');
  assert.equal(history.settings.duration,'8');
  assert.equal(history.settings['option.web_search'],'true');
  assert.deepEqual(json(history.refs.firstFrame),[]);
  assert.equal(history.refs.lastFrame[0].url,'/media/last.png');
  const legacy=adapter('classic',{videoProtocol:'kling'}, {}, [
    {key:'count',field:'n',options:[{value:1},{value:4}],default:1}
  ]).restoreLegacy({generationSettings:{videoMode:'image-to-video',generateCount:4},
    advancedSettings:{seed:0,negativePrompt:'模糊'}});
  assert.equal(legacy.settings.referenceMode,'singleImage2video');
  assert.equal(legacy.settings.count,'4');
  assert.equal(legacy.settings.seed,0);
  assert.equal(legacy.settings.negativePrompt,'模糊');
});

test('the provider with an upload endpoint accepts local reference videos and external links',()=>{
  const a=adapter('upload-capable',{videoProfile:'zhongheng-video'}, {max_image:2,max_video:1,max_audio:1});
  const settings=a.normalize({referenceMode:'mixed2video'});
  const slot=a.references(settings).find(s=>s.key==='videoRefs');
  assert.equal(slot.urlOnly,false);
  assert.equal(slot.allowLink,true);
  assert.equal(slot.max,Infinity);
  assert.equal(a.validate(settings,{videoRefs:[item('video','/media/ref.webm')]},'舞蹈'),'');
  assert.equal(a.payload(settings,{videoRefs:[item('video','/media/ref.webm')]}).sourceVideos[0],'/media/ref.webm');
});

test('vo3.1 translates the selected canvas mode to its generation_type parameter',()=>{
  const a=adapter('vo3.1'), s=a.normalize({referenceMode:'frames2video'});
  assert.equal(s.referenceMode,'frames2video');
  assert.equal(a.payload(s,frameRefs).generationSettings.modelOptions.generation_type,'FIRST&LAST');
  assert.ok(!a.fieldsFor(s).some(f=>f.key==='option.generation_type'));
  assert.equal(a.payload(a.normalize({referenceMode:'text2video'}),{}).generationSettings.modelOptions.generation_type,'TEXT');
});
test('Seedance per-second frame defaults select an eligible channel and supported reference subtype',()=>{
  const a=adapter('seedance-2.5-guanfang-anmiao');
  const settings=a.normalize({referenceMode:'frames2video',resolution:'480p'});
  assert.equal(settings.resolution,'480p');
  assert.ok(a.fieldsFor(settings).find(f=>f.key==='resolution').options.some(o=>o.value==='480p'));
  assert.ok(!a.fields[0].options.some(o=>o.value==='videoEdit2video'));
});
test('Vidu Q4 can submit audio without inferring an image requirement from the catalog',()=>{
  const a=adapter('viduq4-preview');
  assert.ok(!a.fields[0].options.some(o=>['text2video','audio2video'].includes(o.value)));
  const settings=a.normalize({referenceMode:'mixed2video'});
  assert.equal(a.validate(settings,{audioRefs:[item('audio','/media/ref.mp3')]},'演出'),'');
  assert.equal(adapter('happyhorse-r2v').fields[0].default,'image2video');
});

