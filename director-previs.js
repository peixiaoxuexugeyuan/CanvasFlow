/* Previsualization workspace shares the director's scene, camera and animation clock. */
(function () {
'use strict';
const SPEEDS=[.25,.5,.75,1,1.25,1.5,2];
function timecode(seconds){const n=Math.max(0,Math.floor(seconds));return String(Math.floor(n/60)).padStart(2,'0')+':'+String(n%60).padStart(2,'0');}
function frameAt(x,rect,frames){return Math.max(0,Math.min(frames-1,Math.round((x-rect.left)/Math.max(1,rect.width)*frames)));}
function tickStep(seconds,width){const ideal=seconds/Math.max(2,width/110);return [.1,.2,.5,1,2,5,10,20,30,60,120,300,600].find(n=>n>=ideal)||Math.ceil(ideal/600)*600;}
window.DirectorPrevisMath={timecode,frameAt,tickStep,SPEEDS};
window.createDirectorPrevis=function(h){
 const {S,esc,ICONS}=h,shell=S.el.shell.querySelector('.director-shell'),modal=S.el.shell,dock=S.el.dock,form=dock.querySelector('form'),input=form.querySelector('[data-dock-prompt]');
 let active=false,mode='scene',dragCleanup=null,zoom=1,lastLayout='',lastUi='';
 if(!document.querySelector('link[data-director-previs]')){const css=document.createElement('link');css.rel='stylesheet';css.href='director-previs.css?v=20261208-toolbar-alignment';css.dataset.directorPrevis='';document.head.appendChild(css);}
 const icon=path=>'<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">'+path+'</svg>';

 const controls=document.createElement('header');controls.className='pv-header';controls.hidden=true;
 controls.innerHTML=`<div class="pv-header-left"><details class="pv-project-menu"><summary aria-label="导演台项目菜单"><b>◩</b><span data-pv-title>3D预演台</span><span>⌄</span></summary><div class="pv-menu"><button data-pv-back>返回画布</button><button data-pv-save>保存场景</button><button data-pv-close>关闭工作区</button></div></details><button data-pv-timeline aria-label="关闭时间轴" title="关闭时间轴">${icon('<circle cx="12" cy="13" r="8"/><path d="M12 9v4l3 2M9 2h6"/>')}</button><button data-pv-shot aria-label="截取当前视窗" title="截取当前视窗">${ICONS.photoCam}</button><details class="pv-aspect-menu"><summary aria-label="项目画幅比" title="项目画幅比">${ICONS.frameRatio}</summary><div class="pv-menu"><label>机位画面画幅比例<select data-pv-aspect aria-label="预演机位画幅比例">${h.aspects.map(([name])=>`<option value="${esc(name)}">${esc(name)}</option>`).join('')}</select></label></div></details><div class="pv-history"><button data-pv-undo aria-label="撤销" title="撤销 Ctrl+Z">↶</button><button data-pv-redo aria-label="重做" title="重做 Ctrl+Shift+Z">↷</button></div></div><div class="pv-modes"></div><div class="pv-header-right"><button data-pv-tree aria-label="展开场景对象" title="场景对象">${ICONS.panelLeft}</button><button data-pv-inspector aria-label="展开参数面板" title="参数面板">${ICONS.panelRight}</button><details class="pv-export-menu"><summary aria-label="预演台导出">${ICONS.upload}导出</summary><div class="pv-menu"><label>帧率<select data-pv-export-fps aria-label="预演导出帧率"><option value="30">30 帧/秒</option><option value="60">60 帧/秒</option></select></label><button data-pv-export>导出视频到画布</button><button data-pv-shot>截图到画布</button></div></details><button data-pv-back aria-label="返回3D导演台" title="返回3D导演台">↩</button></div>`;
 shell.appendChild(controls);
 const themeToggle=document.getElementById('themeToggleBtn');
 if(themeToggle){
  const switchTheme=document.createElement('button');
  switchTheme.type='button';switchTheme.textContent='切换深浅主题';
  switchTheme.onclick=()=>themeToggle.click();
  controls.querySelector('[data-pv-close]').before(switchTheme);
 }
 const blenderEntry=document.createElement('button');blenderEntry.type='button';blenderEntry.textContent='Blender 建模';blenderEntry.setAttribute('aria-label','Blender 建模');blenderEntry.onclick=()=>h.openBlender?.();controls.querySelector('.pv-header-right').prepend(blenderEntry);
 const preview=document.createElement('section');preview.className='pv-camera-preview';preview.hidden=true;
 preview.innerHTML=`<header><span data-pv-camera-name>主机位</span><button data-pv-preview-play aria-label="播放机位预览">${ICONS.play}</button><button data-pv-mode="film" aria-label="在机位视角中打开预览">${ICONS.fullscreen}</button></header><div class="pv-camera-host"></div>`;
 S.el.holder.parentElement.appendChild(preview);
 const footer=document.createElement('footer');footer.className='pv-timeline';footer.hidden=true;
 footer.innerHTML=`<div class="pv-transport"><div><button data-pv-play aria-label="播放预演">${ICONS.play}</button><select data-pv-speed aria-label="播放速度">${SPEEDS.map(n=>`<option value="${n}" ${n===1?'selected':''}>${n}x</option>`).join('')}</select><button data-pv-loop aria-label="循环播放预演" title="循环播放">${icon('<path d="m17 2 4 4-4 4M3 11V8a2 2 0 0 1 2-2h16M7 22l-4-4 4-4m14-1v3a2 2 0 0 1-2 2H3"/>')}</button></div><button data-pv-duration title="调整预演时长"><span data-pv-time>00:00 / 00:10</span></button><label class="pv-zoom"><input type="range" min="1" max="4" value="1" step=".1" data-pv-zoom aria-label="预演时间轴缩放"></label></div><div class="pv-timeline-scroll"><div class="pv-ruler" role="slider" tabindex="0" aria-label="预演播放进度" aria-valuemin="0" aria-valuemax="10" aria-valuenow="0"><div class="pv-ticks"></div><div class="pv-shot-track" aria-label="镜头片段"></div><div class="pv-playhead"><span>0.0s</span></div></div></div>`;
 shell.appendChild(footer);
 const viewSwitch=shell.querySelector('.dt-mode-dock');
 controls.querySelector('.pv-modes').replaceWith(viewSwitch);

 const scenePanel=controls.querySelector('[data-pv-tree]'),inspectorPanel=controls.querySelector('[data-pv-inspector]');
 scenePanel.title=scenePanel.ariaLabel='场景列表';inspectorPanel.title=inspectorPanel.ariaLabel='对象参数';
 const setNarrowPanel=which=>{
  modal.classList.toggle('pv-tree-open',which==='tree');
  modal.classList.toggle('pv-inspector-open',which==='inspector');
  scenePanel.setAttribute('aria-expanded',String(which==='tree'));
  inspectorPanel.setAttribute('aria-expanded',String(which==='inspector'));
 };
 setNarrowPanel('');

 const assetsToggle=document.createElement('button');assetsToggle.dataset.pvAssets='';assetsToggle.innerHTML=ICONS.panelRight;assetsToggle.setAttribute('aria-label','展开项目资产');controls.querySelector('.pv-header-right').prepend(assetsToggle);
 const assets=document.createElement('aside');assets.className='pv-assets';assets.hidden=true;assets.setAttribute('aria-label','场景检查器');
 assets.innerHTML=`<div class="pv-assets-resize" role="separator" tabindex="0" aria-label="调整项目资产栏宽度" aria-orientation="vertical"></div><header>▱ 项目资产<details><summary aria-label="添加到场景">＋</summary><div class="pv-menu"><button data-pv-add="camera">摄像机</button><button data-pv-add="character">角色</button><button data-pv-add="box">立方体</button><button data-pv-add="sphere">球体</button><button data-pv-add="cylinder">圆柱体</button></div></details></header><div class="pv-scene-group-area"></div><div class="pv-asset-tree" role="tree" aria-label="场景元素"></div><div class="pv-tree-resize" role="separator" tabindex="0" aria-label="调整项目资产列表高度" aria-orientation="horizontal"></div><section class="pv-asset-fields"><div class="pv-asset-empty">选中一个元素或机位，调整其状态</div>${['位置','缩放','旋转'].map(prop=>`<div class="pv-transform-field"><label>${prop}${prop==='缩放'?'<button data-pv-scale-link aria-label="等比例缩放" aria-pressed="true">♧</button>':''}</label><div class="pv-axes">${['X','Y','Z'].map(axis=>`<label><button type="button" data-pv-axis-handle title="左右拖动或滚轮调整 ${axis} 轴；Shift 精细调整" aria-label="拖动调整${prop} ${axis}">${axis}</button><input type="number" data-no-scrub step="0.001" ${prop==='缩放'?'min="0.001"':''} data-pv-prop="${prop}" data-pv-axis="${axis}" aria-label="资产${prop} ${axis}"></label>`).join('')}</div></div>`).join('')}<button class="pv-state" data-pv-state>◇ 状态</button><div class="pv-transform-tools" role="toolbar" aria-label="调整模型"><button data-pv-transform="translate" title="移动 G">↔</button><button data-pv-transform="rotate" title="旋转 R">⟳</button><button data-pv-transform="scale" title="缩放 S">⤢</button></div></section>`;
 const dimensions=document.createElement('div');dimensions.className='pv-whitebox-dimensions';dimensions.hidden=true;dimensions.innerHTML='<label>白模尺寸（米）</label><div class="pv-axes">'+['宽','高','深'].map((name,i)=>'<label>'+name+'<input type="number" data-no-scrub min="0.02" max="200" step="0.01" data-pv-whitebox-size="'+i+'" aria-label="白模'+['宽度','高度','深度'][i]+'"></label>').join('')+'</div>';assets.querySelector('.pv-asset-fields').insertBefore(dimensions,assets.querySelector('[data-pv-state]'));
 const addButton=document.createElement('button');addButton.type='button';addButton.className='pv-add-assets';addButton.textContent='＋';addButton.setAttribute('aria-label','添加到场景');assets.querySelector('header details').replaceWith(addButton);
 shell.appendChild(assets);let assetsOpen=false,treeKey='',scaleLinked=true,exportKind='video',resizeCleanup=null;
 let monitorsOpen=false,lastMonitor=0,assetDialog=null,objectMenu=null,editingAsset='';
 const monitorsToggle=document.createElement('button');monitorsToggle.type='button';monitorsToggle.dataset.pvMonitors='';monitorsToggle.innerHTML=ICONS.panelLeft;monitorsToggle.setAttribute('aria-label','展开监视器');monitorsToggle.setAttribute('aria-expanded','false');monitorsToggle.title='展开监视器';
 const navigation=document.createElement('div');navigation.className='pv-project-navigation';controls.querySelector('.pv-project-menu').before(navigation);navigation.append(controls.querySelector('.pv-project-menu'),monitorsToggle);
 const monitors=document.createElement('aside');monitors.className='pv-monitors';monitors.hidden=true;monitors.setAttribute('aria-label','监视器');
 monitors.innerHTML=`<div class="pv-monitor-scroll"><h3>${ICONS.videoCam}监视器</h3><button type="button" class="pv-monitor-card" data-monitor-top><canvas width="224" height="126"></canvas><span>俯视图</span></button><div class="pv-monitor-list"></div></div><div class="pv-monitor-resize" role="separator" aria-orientation="vertical" aria-label="调整监视器宽度" tabindex="0"></div>`;shell.appendChild(monitors);
 const monitorGrip=monitors.querySelector('.pv-monitor-resize');
 const widthKey='canvasflow-previs-monitor-width:'+String(S.nodeEl?.dataset.nodeId||'local');
 let preferredWidth=240,dragWidth=null;
 try{const saved=Number(localStorage.getItem(widthKey));if(saved>=240&&saved<=400)preferredWidth=saved;}catch{}
 function sizeMonitors(value,commit){
  const max=Math.max(160,Math.min(400,Math.floor(shell.clientWidth*(window.innerWidth<=640?.8:.48))));
  const min=Math.min(240,max),width=Math.max(min,Math.min(max,Math.round(value)));
  shell.style.setProperty('--pv-monitor-width',width+'px');
  monitorGrip.setAttribute('aria-valuemin',String(min));monitorGrip.setAttribute('aria-valuemax',String(max));monitorGrip.setAttribute('aria-valuenow',String(width));
  if(commit){preferredWidth=width;try{localStorage.setItem(widthKey,String(width));}catch{}}
 }
 function cancelMonitorDrag(){
  if(!dragWidth)return;
  const id=dragWidth.id;dragWidth=null;
  if(monitorGrip.hasPointerCapture(id))monitorGrip.releasePointerCapture(id);
  sizeMonitors(preferredWidth,false);
 }
 monitorGrip.onpointerdown=e=>{
  if(e.button!==0||dragWidth)return;
  e.preventDefault();monitorGrip.focus({preventScroll:true});monitorGrip.setPointerCapture(e.pointerId);
  dragWidth={id:e.pointerId,x:e.clientX,width:monitors.getBoundingClientRect().width};
 };
 monitorGrip.onpointermove=e=>{if(dragWidth?.id===e.pointerId)sizeMonitors(dragWidth.width+e.clientX-dragWidth.x,false);};
 monitorGrip.onpointerup=e=>{
  if(dragWidth?.id!==e.pointerId)return;
  const width=dragWidth.width+e.clientX-dragWidth.x;dragWidth=null;
  monitorGrip.releasePointerCapture(e.pointerId);sizeMonitors(width,true);
 };
 monitorGrip.onlostpointercapture=monitorGrip.onpointercancel=cancelMonitorDrag;
 monitorGrip.onkeydown=e=>{
  if(e.key==='Escape'&&dragWidth){e.preventDefault();e.stopPropagation();cancelMonitorDrag();return;}
  if(dragWidth)return;
  const step={Home:0,End:Infinity,ArrowLeft:monitors.clientWidth-10,ArrowRight:monitors.clientWidth+10}[e.key];
  if(step===undefined)return;e.preventDefault();e.stopPropagation();sizeMonitors(step,true);
 };
 const monitorList=monitors.querySelector('.pv-monitor-list'),topCard=monitors.querySelector('[data-monitor-top]'),topCanvas=topCard.querySelector('canvas');
 const monitorCards=new Map();
 let topReturnPose=null,monitorCursor=0;
 function restoreSceneView(){if(topReturnPose){h.topView(topReturnPose);topReturnPose=null;}}
 function monitorViewId(){
  return mode==='film'?(S.previsCameraOverride||h.activeCameraObj(S.playhead)?.id):null;
 }
 const monitorImages=new WeakMap();
 function syncMonitors(cam){
  if(performance.now()-lastMonitor<=250&&monitors.inert===!!S.recording)return;
  lastMonitor=performance.now();
  const cameras=S.project.objects.filter(o=>o.kind==='camera');
  const viewId=monitorViewId();
  const cameraIds=new Set(cameras.map(o=>o.id));
  for(const [id,entry] of monitorCards){if(!cameraIds.has(id)){entry.row.remove();monitorCards.delete(id);}}
  for(const [index,obj] of cameras.entries()){
   let entry=monitorCards.get(obj.id);
   if(!entry){
    const row=document.createElement('div');row.className='pv-monitor-camera';row.dataset.monitorId=obj.id;
    row.innerHTML=`<button type="button" class="pv-monitor-card" data-monitor-camera><canvas width="224" height="126"></canvas><span data-monitor-name></span></button><div class="pv-monitor-actions"><button type="button" data-monitor-focus aria-label="定位机位" title="定位机位">${ICONS.focus||'◎'}</button><button type="button" data-monitor-enter aria-label="进入机位视角" title="进入机位视角">⛶</button><button type="button" class="pv-monitor-play" aria-label="播放监视器机位">${ICONS.play}</button></div>`;
    entry={row,canvas:row.querySelector('canvas'),card:row.querySelector('[data-monitor-camera]'),name:row.querySelector('[data-monitor-name]'),enter:row.querySelector('[data-monitor-enter]'),play:row.querySelector('.pv-monitor-play')};monitorCards.set(obj.id,entry);
   }
   if(monitorList.children[index]!==entry.row)monitorList.insertBefore(entry.row,monitorList.children[index]||null);
   const name=obj.name||'机位 '+(index+1),selected=(viewId||cam?.id)===obj.id,entered=viewId===obj.id,playing=selected&&S.playing;
   entry.play.hidden=!selected;
   if(entry.name.textContent!==name){entry.name.textContent=name;entry.card.ariaLabel='选择'+name;}
   if(entry.row.dataset.selected!==String(selected)){entry.row.dataset.selected=String(selected);entry.card.setAttribute('aria-pressed',String(selected));}
   if(entry.enter.getAttribute('aria-pressed')!==String(entered)){entry.enter.setAttribute('aria-pressed',String(entered));entry.enter.title=entry.enter.ariaLabel=entered?'退出机位视角':'进入机位视角';}
   if(entry.play.dataset.playing!==String(playing)){entry.play.dataset.playing=String(playing);entry.play.innerHTML=playing?ICONS.pause:ICONS.play;entry.play.ariaLabel=playing?'暂停监视器机位':'播放监视器机位';}
  }
  const topLabel=topReturnPose?'返回 3D 视图':'查看俯视图';
  if(topCard.ariaLabel!==topLabel){topCard.ariaLabel=topCard.title=topLabel;topCard.querySelector('span').textContent=topReturnPose?'3D 视图':'俯视图';topCard.setAttribute('aria-pressed',String(!!topReturnPose));}
  monitors.inert=!!S.recording;
  if(S.recording)return;
  const panel=monitors.querySelector('.pv-monitor-scroll').getBoundingClientRect();
  const visible=element=>{const rect=element.getBoundingClientRect();return rect.bottom>panel.top&&rect.top<panel.bottom;};
  const cameraFrames=cameras.filter(obj=>visible(monitorCards.get(obj.id).canvas));
  const batch=[];
  for(let i=0;i<Math.min(2,cameraFrames.length);i++){const camera=cameraFrames[(monitorCursor+i)%cameraFrames.length];batch.push({camera,canvas:monitorCards.get(camera.id).canvas});}
  monitorCursor=cameraFrames.length?(monitorCursor+batch.length)%cameraFrames.length:0;
  // Each monitor has an independent camera. Orbiting the director camera leaves its image valid.
  const stamp=[S.sampleSerial,viewId,Math.floor(lastMonitor/3000)].join(':');
  const topStamp=stamp+JSON.stringify(topReturnPose);
  const top=visible(topCanvas)&&monitorImages.get(topCanvas)!==topStamp?topCanvas:null;
  const changed=batch.filter(frame=>monitorImages.get(frame.canvas)!==stamp);
  if(top||changed.length){
   h.renderMonitors?.(top,changed,topReturnPose);
   if(top)monitorImages.set(top,topStamp);
   for(const frame of changed)monitorImages.set(frame.canvas,stamp);
  }
 }
 function setMonitors(on){monitorsOpen=!!on;monitors.hidden=!active||!monitorsOpen;modal.classList.toggle('pv-monitors-open',active&&monitorsOpen);monitorsToggle.setAttribute('aria-expanded',String(monitorsOpen));monitorsToggle.ariaLabel=monitorsToggle.title=monitorsOpen?'收起监视器':'展开监视器';lastMonitor=0;lastLayout='';}
 monitorsToggle.onclick=()=>{cancelMonitorDrag();sizeMonitors(preferredWidth,false);setMonitors(!monitorsOpen);};
 topCard.onclick=()=>{if(S.recording)return;setMode('scene');if(topReturnPose)restoreSceneView();else topReturnPose=h.topView();lastMonitor=0;update();};
 monitorList.addEventListener('click',event=>{
  const row=event.target.closest('[data-monitor-id]');if(!row||S.recording)return;
  const id=row.dataset.monitorId,same=h.activeCameraObj()?.id===id,entered=monitorViewId()===id;
  const wasPlaying=same&&S.playing;
  if(!same||!event.target.closest('.pv-monitor-play'))h.setPlaying(false);
  h.selectObject(id);
  if(event.target.closest('[data-monitor-focus]')){setMode('scene');restoreSceneView();h.focusAsset(id);}
  if(event.target.closest('[data-monitor-enter]'))setMode(entered?'scene':'film',entered?null:id);
  if(event.target.closest('.pv-monitor-play'))h.setPlaying(!wasPlaying);
  lastMonitor=0;update();
 });
 monitorList.addEventListener('dblclick',event=>{const row=event.target.closest('[data-monitor-id]');if(row&&!S.recording&&event.target.closest('[data-monitor-camera]'))setMode('film',row.dataset.monitorId);});
 const assetCatalog=[['camera','摄像机','camera'],...['sam','female','muscular','slim','broad','child','teen','chibi'].map((type,i)=>['character:'+type,['标准男性','标准女性','健壮男性','纤细体型','宽肩体型','儿童','少年','卡通体型'][i],'character']),...['box','sphere','cylinder','cone','torus','pyramid'].map((type,i)=>[type,['立方体','球体','圆柱体','圆锥体','圆环','棱锥'][i],'basic']),...['building','road','wall','room','stairs','bridge','tree','car','table','chair'].map((type,i)=>[type,['房屋','道路','墙','房间','台阶','桥梁','树木','车辆','桌子','椅子'][i],'whitebox'])];
 function closeAssetDialog(){assetDialog?.remove();assetDialog=null;addButton.focus();}
 function openAssetDialog(){
  if(S.recording||assetDialog)return;closeMenus();closeObjectMenu();h.setPlaying(false);let category='all',records={assets:[],favorites:[]},loading=true,loadError='',request=0;
  const layer=document.createElement('div');layer.className='pv-asset-library-layer';assetDialog=layer;
  layer.innerHTML='<section class="pv-asset-library" role="dialog" aria-modal="true" aria-label="添加资产"><header><nav role="tablist" aria-label="资产分类">'+[['all','全部资产'],['whitebox','白模场景'],['basic','基础形状'],['character','角色'],['camera','摄像机'],['favorites','我的收藏'],['mine','我的资产']].map(([key,label])=>'<button role="tab" data-asset-category="'+key+'" aria-selected="'+(key==='all')+'">'+label+'</button>').join('')+'</nav><button data-asset-close aria-label="关闭添加资产">×</button></header><div class="pv-library-actions"><input type="search" placeholder="搜索资产" aria-label="搜索资产"><button data-asset-save>保存选中模型</button><button data-asset-import>导入模型</button></div><div class="pv-asset-library-grid"></div><p class="pv-library-status" role="status"></p></section>';modal.appendChild(layer);
  const search=layer.querySelector('input'),grid=layer.querySelector('.pv-asset-library-grid'),status=layer.querySelector('[role=status]');
  const paint=()=>{if(assetDialog!==layer)return;const query=search.value.trim().toLowerCase(),personal=['favorites','mine'].includes(category);status.textContent=personal?(loading?'正在加载…':loadError):'';
   layer.querySelector('[data-asset-save]').disabled=!S.project.objects.some(o=>o.id===S.selectedId&&['geometry','character','camera'].includes(o.kind));
   if(personal){const list=(category==='mine'?records.assets:records.favorites).filter(a=>(a.name+' '+a.description).toLowerCase().includes(query));grid.innerHTML=list.map(a=>'<article class="pv-library-card pv-personal-card"><button data-stored-add="'+esc(a.id)+'" '+(!a.object?'disabled':'')+'><span class="pv-library-art">'+(a.thumbnail?'<img src="'+esc(a.thumbnail)+'" alt="'+esc(a.name)+'" loading="lazy">':'<span class="pv-model-no-preview">'+(a.object?'3D 模型':'风格预设')+'</span>')+'</span><span>'+esc(a.name)+'</span></button><small title="'+esc(a.description||'')+'">'+esc(a.description||(a.object?'3D 资产':'风格预设无法作为 3D 实体添加'))+'</small><div class="pv-personal-actions">'+(category==='mine'?'<button data-asset-edit="'+esc(a.id)+'">编辑资料</button>':'<button data-unfavorite="'+esc(a.id)+'">取消收藏</button>')+'</div></article>').join('')||'<p class="pv-library-empty">'+(loading?'正在加载…':loadError?'加载失败，请重新打开资产库':category==='mine'?'导入模型或保存选中模型，会显示在这里':'收藏的本地模型会显示在这里')+'</p>';
   }else{const list=assetCatalog.filter(([type,name,kind])=>(category==='all'||category===kind)&&(name.toLowerCase().includes(query)||type.includes(query)));grid.innerHTML=list.map(([type,name,kind])=>'<button class="pv-library-card" data-library-add="'+type+'"><span class="pv-library-art is-'+kind+'"><img src="/assets3d/previews/'+type.replace(':','-')+'.png" alt="'+name+'预览" loading="lazy"></span><span>'+name+'</span><small>'+({'basic':'基础形状','whitebox':'参数化白模','camera':'场景机位','character':'SAM 素体'}[kind])+'</small></button>').join('')||'<p class="pv-library-empty">没有匹配的资产</p>';}
  };
  const reload=async()=>{const serial=++request;loading=true;try{if(!window.CanvasFlowDirectorAssets)throw Error('请从本地项目画布打开资产库');const data=await window.CanvasFlowDirectorAssets();if(assetDialog!==layer||serial!==request)return;records=data;loadError='';}catch(error){if(assetDialog!==layer||serial!==request)return;loadError=error.message;}loading=false;if(['favorites','mine'].includes(category))paint();};
  layer.reload=reload;paint();reload();search.oninput=paint;
  function edit(asset){const panel=document.createElement('form');panel.className='pv-asset-edit';panel.setAttribute('aria-label','编辑模型资料');panel.innerHTML='<h3>编辑模型资料</h3><label>预览图片<input type="file" accept=".png,.jpg,.jpeg,.webp" aria-label="模型预览图片"></label><img alt="模型预览"><label>名称<input name="name" maxlength="120" required aria-label="模型名称"></label><label>描述<textarea name="description" maxlength="1000" aria-label="模型描述"></textarea></label><p role="status"></p><div><button type="button" data-edit-cancel>取消</button><button type="submit">保存</button></div>';layer.querySelector('section').appendChild(panel);let thumbnail=asset.thumbnail||'',imageSerial=0;panel.querySelector('[name=name]').value=asset.name;panel.querySelector('textarea').value=asset.description||'';panel.querySelector('img').src=thumbnail;panel.querySelector('[data-edit-cancel]').onclick=()=>{imageSerial++;panel.remove();};
   panel.querySelector('[type=file]').onchange=async e=>{const file=e.target.files[0],serial=++imageSerial;if(!file)return;const message=panel.querySelector('[role=status]'),save=panel.querySelector('[type=submit]');save.disabled=true;try{await window.CanvasFlowFileFormats.validate(file,'cover');if(file.size>15*1024*1024)throw Error('请选择小于 15 MB 的 PNG、JPEG 或 WebP 图片');const bitmap=await createImageBitmap(file);const canvas=document.createElement('canvas'),ratio=Math.min(1,512/Math.max(bitmap.width,bitmap.height));canvas.width=Math.max(1,Math.round(bitmap.width*ratio));canvas.height=Math.max(1,Math.round(bitmap.height*ratio));canvas.getContext('2d').drawImage(bitmap,0,0,canvas.width,canvas.height);bitmap.close();if(!panel.isConnected||serial!==imageSerial)return;thumbnail=canvas.toDataURL('image/png');panel.querySelector('img').src=thumbnail;message.textContent='';}catch(error){message.textContent=error.message;}finally{if(serial===imageSerial)save.disabled=false;}};
   panel.onsubmit=async e=>{e.preventDefault();const save=panel.querySelector('[type=submit]');if(save.disabled)return;save.disabled=true;try{await window.CanvasFlowDirectorEditAsset(asset.id,{name:panel.elements.name.value.trim(),description:panel.elements.description.value,thumbnail});panel.remove();await reload();h.toast('模型资料已保存');}catch(error){panel.querySelector('[role=status]').textContent=error.message;save.disabled=false;}};panel.querySelector('[name=name]').focus();
  }
  layer.addEventListener('click',async e=>{if(e.target===layer||e.target.closest('[data-asset-close]')){closeAssetDialog();return;}const tab=e.target.closest('[data-asset-category]');if(tab){category=tab.dataset.assetCategory;layer.querySelectorAll('[role=tab]').forEach(b=>b.setAttribute('aria-selected',String(b===tab)));paint();return;}const b=e.target.closest('button');if(!b||b.disabled||e.target.closest('.pv-asset-edit'))return;try{if(b.matches('[data-asset-import]')){h.importAsset?.();return;}if(b.matches('[data-asset-save]')){b.disabled=true;await h.saveSelectedAsset?.();category='mine';layer.querySelectorAll('[role=tab]').forEach(t=>t.setAttribute('aria-selected',String(t.dataset.assetCategory===category)));await reload();return;}
    if(b.dataset.libraryAdd){const [kind,body]=b.dataset.libraryAdd.split(':');h.addAsset?.(kind,body);closeAssetDialog();updateAssets();return;}
    if(b.dataset.assetEdit){edit(records.assets.find(a=>a.id===b.dataset.assetEdit));return;}
    if(b.dataset.assetShare){b.disabled=true;const shared=await window.CanvasFlowDirectorShareAsset(b.dataset.assetShare);if(!shared){b.disabled=false;return;}await reload();h.toast('已发布到项目分享的模型分享');return;}
    if(b.dataset.unfavorite){b.disabled=true;await window.CanvasFlowDirectorFavoriteModel(b.dataset.unfavorite,false);await reload();return;}
    if(b.dataset.storedAdd){const a=[...records.assets,...records.favorites].find(a=>a.id===b.dataset.storedAdd);b.disabled=true;await h.addStoredAsset?.(a);if(assetDialog===layer)closeAssetDialog();updateAssets();}
   }catch(error){h.toast(error.message);if(b.isConnected)b.disabled=false;}});
  layer.addEventListener('keydown',e=>{e.stopPropagation();if(e.key==='Escape'){e.preventDefault();const editor=layer.querySelector('.pv-asset-edit');if(editor)editor.remove();else closeAssetDialog();}if(e.key==='Tab'){const panel=layer.querySelector('.pv-asset-edit')||layer,items=[...panel.querySelectorAll('button:not(:disabled),input:not(:disabled),textarea')].filter(el=>el.getClientRects().length),i=items.indexOf(document.activeElement);if(items.length){e.preventDefault();items[(i+(e.shiftKey?-1:1)+items.length)%items.length]?.focus();}}});search.focus();
 }
 const assetsChanged=()=>assetDialog?.reload?.();window.addEventListener('canvasflow:3d-assets-changed',assetsChanged);
 addButton.onclick=openAssetDialog;
 function closeObjectMenu(){objectMenu?.remove();objectMenu=null;}
 function renameAsset(id){
  const obj=S.project.objects.find(o=>o.id===id);if(!obj||S.recording)return;if(h.isLocked?.(id)){h.toast('请先解锁对象');return;}
  editingAsset=id;const row=[...assets.querySelectorAll('[data-pv-object]')].find(b=>b.dataset.pvObject===id);if(!row)return;
  const field=document.createElement('input');field.className='pv-asset-rename';field.value=obj.name;field.maxLength=80;field.setAttribute('aria-label','资产名称');row.replaceWith(field);field.focus();field.select();let done=false;
  const finish=save=>{if(done)return;done=true;editingAsset='';if(save&&field.value.trim())h.renameAsset?.(id,field.value.trim());treeKey='';updateAssets();};
  field.addEventListener('blur',()=>finish(true));field.addEventListener('keydown',e=>{e.stopPropagation();if(e.key==='Enter'){e.preventDefault();finish(true);}if(e.key==='Escape'){e.preventDefault();finish(false);}});
 }
 function openObjectMenu(id,anchor,x,y,{scene=false}={}){
  if(S.recording||S.readOnly)return;
  const same=!scene&&objectMenu?.dataset.objectId===id;
  closeObjectMenu();
  if(same)return;
  const obj=S.project.objects.find(o=>o.id===id);
  if(!obj)return;
  const selected=scene&&S.sceneSelection?.has(id)?[...S.sceneSelection]:[id];
  const locked=selected.some(key=>h.isLocked?.(key));
  const canCopy=!['group','empty'].includes(obj.kind);
  const visible=h.isVisible?.(id)??(obj.visible!==false);
  const menu=document.createElement('div');
  objectMenu=menu;menu.className='pv-object-menu'+(scene?' pv-scene-context':'');menu.dataset.objectId=id;
  menu.setAttribute('role','menu');menu.setAttribute('aria-label',obj.name+(scene?'场景操作':'资产操作'));
  const item=(action,label,{disabled=false,art='',danger=false}={})=>
    '<button type="button" role="menuitem" data-object-action="'+action+'" '+(disabled?'disabled ':'')+(danger?'class="is-danger"':'')+'>'+art+'<span>'+label+'</span></button>';
  const visibility=item('visible',visible?'隐藏':'显示',{art:scene?(visible?ICONS.eye:ICONS.eyeOff):''});
  const remove=item('remove','删除',{disabled:locked,danger:true,art:scene?icon('<path d="M5 7h14m-10 0V4h6v3m2 0-1 13H8L7 7m4 3v6m2-6v6"/>'):''});
  if(scene){
    menu.innerHTML=item('group','打组',{disabled:!S.sceneMulti||!!S.sceneGroupId||selected.length<2,art:ICONS.frameRatio})
      +visibility+item('lock',obj.locked?'解锁':'锁定',{disabled:h.parentLocked?.(id),art:ICONS.lock})
      +item('duplicate','创建副本',{disabled:!canCopy,art:icon('<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>')})+remove;
  }else{
    menu.innerHTML=(canCopy?item('duplicate','复制对象'):'')+item('rename','编辑名称',{disabled:locked})
      +item('focus','快速定位')+visibility+remove;
  }
  modal.appendChild(menu);
  const r=anchor.getBoundingClientRect();
  menu.style.left=Math.max(8,Math.min(window.innerWidth-menu.offsetWidth-8,x??r.left))+'px';
  menu.style.top=Math.max(8,Math.min(window.innerHeight-menu.offsetHeight-8,y??r.bottom+3))+'px';
  const restoreFocus=()=>scene?h.focusTreeRow?.(id):anchor.focus();
  const actions={
    duplicate:()=>h.duplicateAsset?.(id),
    rename:()=>renameAsset(id),
    focus:()=>{setMode('scene');h.focusAsset?.(id);},
    group:()=>h.handleSceneGroupButton?.({dataset:{sceneAction:'group'}}),
    visible:()=>h.setObjectFlag?.(id,'visible'),
    lock:()=>h.setObjectFlag?.(id,'locked'),
    remove:()=>h.removeAsset?.(selected)
  };
  menu.addEventListener('click',e=>{
    const option=e.target.closest('[data-object-action]:not(:disabled)');
    if(!option)return;
    closeObjectMenu();
    actions[option.dataset.objectAction]?.();
    updateAssets();
    if(scene&&option.dataset.objectAction!=='remove')restoreFocus();
  });
  menu.addEventListener('keydown',e=>{
    e.stopPropagation();
    if(e.key==='Escape'){e.preventDefault();closeObjectMenu();restoreFocus();return;}
    if(e.key==='Tab'){closeObjectMenu();restoreFocus();return;}
    if(['ArrowDown','ArrowUp','Home','End'].includes(e.key)){
      e.preventDefault();
      const items=[...menu.querySelectorAll('button:not(:disabled)')];
      const i=items.indexOf(document.activeElement);
      const next=e.key==='Home'?0:e.key==='End'?items.length-1:(i+(e.key==='ArrowDown'?1:-1)+items.length)%items.length;
      items[next]?.focus();
    }
  });
  menu.querySelector('button:not(:disabled)')?.focus();
 }
 assets.addEventListener('dblclick',e=>{const b=e.target.closest('[data-pv-object]');if(b)renameAsset(b.dataset.pvObject);});
 assets.addEventListener('contextmenu',e=>{const row=e.target.closest('.pv-asset-item'),b=row?.querySelector('[data-pv-object]');if(b){e.preventDefault();openObjectMenu(b.dataset.pvObject,b,e.clientX,e.clientY);}});
 const collapsed=new Set();
 const cameraPicker=document.createElement('select');cameraPicker.dataset.pvCameraPicker='';cameraPicker.setAttribute('aria-label','筛选预览机位');preview.querySelector('[data-pv-camera-name]').replaceWith(cameraPicker);
 const exportMenu=controls.querySelector('.pv-export-menu .pv-menu');exportMenu.className='pv-export-card';
 exportMenu.innerHTML=`<h3 data-pv-export-title>3D预演台</h3><nav aria-label="导出类型">${[['video','视频'],['image','图片'],['asset','3D 资产']].map(([kind,label])=>`<button data-pv-export-kind="${kind}" aria-pressed="${kind==='video'}">${label}</button>`).join('')}</nav><div class="pv-export-row" data-pv-quality><span>导出画质</span><b>高清</b></div><label class="pv-export-row"><span>格式</span><select data-pv-format aria-label="导出格式"><option value="mp4">MP4</option><option value="webm">WebM</option></select></label><div class="pv-export-row" data-pv-resolution-row><span>分辨率</span><b data-pv-resolution></b></div><label class="pv-export-row" data-pv-fps-row><span>帧率</span><select data-pv-export-fps aria-label="预演导出帧率"><option value="30">30 帧/秒</option><option value="60">60 帧/秒</option></select></label><footer><button data-pv-download>↓ 下载</button><button data-pv-generate>✦ 去画布生成</button></footer>`;
 // Keep native focus/keyboard support while giving the OS menu an explicit dark palette.
 footer.querySelector('[data-pv-speed]').style.colorScheme='dark';
 const editor=document.createElement('div');editor.className='pv-prompt-editor';form.insertBefore(editor,input);editor.appendChild(input);
 const token=document.createElement('span');token.className='pv-selection-token';token.hidden=true;editor.prepend(token);
 const chip=document.createElement('button');chip.type='button';chip.className='pv-selection-chip';chip.hidden=true;chip.setAttribute('aria-label','描述如何调整选中对象');token.appendChild(chip);
 const removeSelection=document.createElement('button');removeSelection.type='button';removeSelection.className='pv-selection-remove';removeSelection.textContent='×';removeSelection.setAttribute('aria-label','移除对象标签');removeSelection.title='移除对象标签';token.appendChild(removeSelection);
 removeSelection.onclick=()=>{if(S.recording)return;h.selectObject('');updateAssets();form.classList.add('is-expanded');input.focus();};
 chip.onclick=()=>{form.classList.add('is-expanded');input.focus();};
 const scrollToken=()=>{token.style.transform=`translateY(${-input.scrollTop}px)`;};input.addEventListener('scroll',scrollToken);
 const focusComposer=e=>{if(!active||e.target.closest('button,summary,select,input,textarea,.dt-dock-reference,.pv-attachment-menu'))return;form.classList.add('is-expanded');input.focus();};form.addEventListener('click',focusComposer);
 const send=form.querySelector('[data-dock-send]');
 const projectMenu=controls.querySelector('.pv-project-menu .pv-menu');
 const composerTools=document.createElement('div');composerTools.className='pv-project-model';
 const modelLabel=document.createElement('span');modelLabel.textContent='场景调度模型';composerTools.appendChild(modelLabel);
 projectMenu.prepend(composerTools);
 const pathMenu=document.createElement('button');pathMenu.type='button';pathMenu.className='pv-path-menu';pathMenu.setAttribute('aria-label','标注运镜轨迹');pathMenu.title='标注运镜轨迹';pathMenu.textContent='标注运镜轨迹';projectMenu.appendChild(pathMenu);
 pathMenu.addEventListener('click',()=>{projectMenu.closest('details').open=false;});
 let annotation=null;
 pathMenu.onclick=()=>{if(!active||S.recording||annotation)return;closeMenus();h.setPlaying(false);h.renderFrame?.();form.querySelector('.pv-attachment-menu')?.remove();const project=S.project,epoch=S.animationEpoch,token={cancelled:false};modal.classList.add('pv-annotating');try{annotation=window.createDirectorAnnotation({host:S.el.holder.parentElement,source:S.renderer.domElement,onScenePick:mode==='scene'?h.pickAnnotationObject:null,onComplete:async file=>{if(S.project!==project||S.animationEpoch!==epoch||!S.open)return;await h.setReference(file,()=>!token.cancelled);},onClose:()=>{token.cancelled=true;annotation=null;modal.classList.remove('pv-annotating');if(active&&S.open)input.focus();},onError:error=>h.toast(error.message)});}catch(error){modal.classList.remove('pv-annotating');h.toast('无法打开标注：'+error.message);}};
 const modelSelect=document.createElement('select');modelSelect.dataset.pvModel='';modelSelect.setAttribute('aria-label','场景调度模型');modelSelect.innerHTML='<option value="">选择模型</option>';composerTools.appendChild(modelSelect);
 let availableModels=[],modelLoad=0;
 async function loadModels(){
  if(S.backgroundScene)return;
  const request=++modelLoad;modelSelect.disabled=true;updateChoices();
  try{const models=await window.CanvasFlowDirectorModels?.();if(request!==modelLoad||!S.open)return;availableModels=models||[];modelSelect.innerHTML=(S.requirePrevisModel?'<option value="">选择模型</option>':'<option value="">项目文本模型</option>')+availableModels.map(m=>`<option value="${esc(m.id)}" ${!m.enabled||!m.supportsScene?'disabled':''}>${esc(m.name)}${!m.enabled?' · 未启用':!m.supportsScene?' · 非文本模型':''}</option>`).join('');const savedId=S.previsModelId||localStorage.getItem('canvasflow-previs-model')||'';modelSelect.value=availableModels.some(m=>m.id===savedId&&m.enabled&&m.supportsScene)?savedId:'';S.previsModelId=modelSelect.value;modelSelect.title=availableModels.length?'选择场景调度模型':'请在偏好设置 · 预演台模型设置中勾选模型';}
  catch(error){modelSelect.innerHTML='<option value="">模型读取失败</option>';h.toast(error.message);}
  finally{if(request===modelLoad){modelSelect.disabled=false;updateChoices();}}
 }
 modelSelect.onchange=()=>{S.previsModelId=modelSelect.value;localStorage.setItem('canvasflow-previs-model',modelSelect.value);};
 setTimeout(loadModels,0);
 const modelsChanged=()=>{if(S.open)loadModels();};window.addEventListener('canvasflow:models-changed',modelsChanged);window.addEventListener('canvasflow:previs-models-changed',modelsChanged);
 function updateComposer(){pathMenu.disabled=!!S.recording;}
 function setAssets(on){if(!on)axisCleanup?.();assetsOpen=!!on;assets.hidden=!active||!assetsOpen||mode!=='scene';modal.classList.toggle('pv-assets-open',active&&assetsOpen&&mode==='scene');assetsToggle.setAttribute('aria-label',assetsOpen?'收起项目资产':'展开项目资产');assetsToggle.setAttribute('aria-expanded',String(assetsOpen));updateAssets();}
 function updateAssets(){
  if(!active)return;const objects=S.project.objects,selected=objects.find(o=>o.id===S.selectedId),locked=!selected||S.recording||h.isLocked?.(selected.id);
  const signature=JSON.stringify(objects.map(o=>[o.id,o.name,o.parentId,o.kind,o.visible,o.locked]))+'|'+S.selectedId+'|'+JSON.stringify([S.sceneMulti,S.sceneGroupId,[...(S.sceneSelection||[])],S.project.sceneGroups,[...collapsed]]);
  if(signature!==treeKey&&!editingAsset){treeKey=signature;assets.querySelector('.pv-scene-group-area').innerHTML=h.sceneGroupControls?.()||'';const rows=[],seen=new Set();function row(o,depth){if(seen.has(o.id))return;seen.add(o.id);const children=objects.filter(c=>c.parentId===o.id),group=children.length>0;rows.push(`<div role="treeitem" aria-level="${depth+1}" aria-selected="${o.id===S.selectedId||!!S.sceneSelection?.has(o.id)}" ${group?`aria-expanded="${!collapsed.has(o.id)}"`:''} class="pv-asset-item" style="--depth:${depth}"><button data-pv-branch="${esc(o.id)}" ${!group?'disabled':''} aria-label="${collapsed.has(o.id)?'展开':'收起'} ${esc(o.name)}">${group?(collapsed.has(o.id)?'›':'⌄'):''}</button><button data-pv-object="${esc(o.id)}"><span>${o.kind==='camera'?'▣':o.kind==='character'?'♙':'◇'}</span><span>${esc(o.name)}</span></button><button data-pv-visible="${esc(o.id)}" aria-label="${o.visible===false?'显示':'隐藏'} ${esc(o.name)}">${o.visible===false?'◌':'◉'}</button><button data-pv-lock="${esc(o.id)}" aria-label="${o.locked?'解锁':'锁定'} ${esc(o.name)}">${o.locked?'▣':'·'}</button></div>`);if(!collapsed.has(o.id))children.forEach(c=>row(c,depth+1));}objects.filter(o=>!o.parentId||!objects.some(p=>p.id===o.parentId)).forEach(o=>row(o,0));assets.querySelector('.pv-asset-tree').innerHTML=rows.join('');
   for(const row of assets.querySelectorAll('.pv-asset-item')){const id=row.querySelector('[data-pv-object]').dataset.pvObject,obj=objects.find(o=>o.id===id),actions=document.createElement('div');actions.className='pv-row-actions';actions.setAttribute('role','toolbar');actions.ariaLabel=obj.name+'资产操作';for(const old of row.querySelectorAll('[data-pv-visible],[data-pv-lock]'))old.remove();for(const [key,label,img] of [['visible',obj.visible===false?'显示':'隐藏',obj.visible===false?'eye-off':'eye'],['lock',obj.locked?'解锁':'锁定',obj.locked?'lock':'unlock'],['rename','编辑名称','rename'],['focus','快速定位','focus'],['duplicate','复制对象','duplicate'],['remove','删除','trash']]){if(key==='duplicate'&&['group','empty'].includes(obj.kind))continue;const b=document.createElement('button');b.type='button';b.dataset['pv'+key[0].toUpperCase()+key.slice(1)]=id;b.ariaLabel=b.title=label+' '+obj.name;b.innerHTML='<span class="pv-action-icon" style="--icon:url(/assets3d/ui/'+img+'.svg)"></span>';b.disabled=h.isLocked?.(id)&&['rename','remove'].includes(key);actions.appendChild(b);}row.appendChild(actions);}
   cameraPicker.innerHTML=objects.filter(o=>o.kind==='camera').map(o=>`<option value="${esc(o.id)}">${esc(o.name)}</option>`).join('')||'<option value="">未添加机位</option>';
  }
  cameraPicker.value=h.activeCameraObj()?.id||'';cameraPicker.disabled=S.recording||!h.activeCameraObj();
  token.hidden=chip.hidden=!selected;removeSelection.disabled=!!S.recording;const chipLabel=selected?'▧ '+selected.name:'';if(chip.textContent!==chipLabel)chip.textContent=chipLabel;chip.title=selected?.name||'';removeSelection.title=selected?'移除 '+selected.name+' 对象标签':'移除对象标签';form.classList.toggle('has-selection',!!selected);editor.style.setProperty('--pv-token-width',selected?Math.ceil(token.getBoundingClientRect().width+7)+'px':'0px');
  const hint=S.project.aiConversation?.length?'继续补充描述':'描述想搭建的场景';if(input.placeholder!==hint){input.placeholder=hint;input.setAttribute('aria-label',hint);}send.title=send.ariaLabel=form.classList.contains('is-generating')?'正在生成场景':'生成场景';const attach=form.querySelector('[data-dock-attach]');attach.title='添加参考图片';attach.setAttribute('aria-label','添加参考图片');
  if(!assetsOpen)return;
  assets.querySelector('.pv-asset-empty').hidden=!!selected;assets.querySelectorAll('.pv-transform-field,.pv-state,.pv-transform-tools').forEach(e=>e.hidden=!selected);
  const sampled=selected&&h.sampleObject?.(selected);for(const el of assets.querySelectorAll('input[data-pv-axis]')){el.disabled=!!locked;el.previousElementSibling.disabled=!!locked;if(document.activeElement!==el&&axisDragging!==el){const key={'位置':'position','旋转':'rotation','缩放':'scale'}[el.dataset.pvProp];el.value=selected?Number((sampled||selected).transform[key][['X','Y','Z'].indexOf(el.dataset.pvAxis)].toFixed(3)):0;}}
  assets.querySelector('[data-pv-state]').disabled=!!locked;assets.querySelector('[data-pv-state]').classList.toggle('is-keyed',!!selected&&h.hasState?.());
  assets.querySelectorAll('[data-pv-transform]').forEach(b=>{b.disabled=!!locked;b.setAttribute('aria-pressed',String(S.transformControl?.getMode()===b.dataset.pvTransform));});
  dimensions.hidden=!selected?.whitebox;for(const el of dimensions.querySelectorAll('input')){el.disabled=!!locked;if(document.activeElement!==el)el.value=selected?.whitebox?.parameters.size[Number(el.dataset.pvWhiteboxSize)]||1;}
 }
 function updateExport(){
  const cam=h.activeCameraObj(),sizes=h.exportSize?.(exportKind)||[0,0];exportMenu.querySelector('[data-pv-export-title]').textContent=S.nodeEl?.querySelector('.node-title,h3')?.textContent||S.project.name||'3D预演台';
  exportMenu.querySelectorAll('[data-pv-export-kind]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.pvExportKind===exportKind)));
  const format=exportMenu.querySelector('[data-pv-format]');if(format.dataset.kind!==exportKind){format.dataset.kind=exportKind;format.innerHTML=exportKind==='video'?'<option value="mp4">MP4</option><option value="webm">WebM</option>':exportKind==='image'?'<option value="png">PNG</option>':'<option value="glb">GLB</option>';}
  format.disabled=exportKind!=='video'||S.recording;exportMenu.querySelector('[data-pv-quality]').hidden=exportKind!=='video';exportMenu.querySelector('[data-pv-fps-row]').hidden=exportKind!=='video';exportMenu.querySelector('[data-pv-resolution-row]').hidden=exportKind==='asset';exportMenu.querySelector('[data-pv-resolution]').textContent=sizes.join(' × ');
  exportMenu.querySelector('[data-pv-generate]').hidden=exportKind==='asset';for(const b of exportMenu.querySelectorAll('[data-pv-download],[data-pv-generate]'))b.disabled=S.recording||(exportKind==='video'&&!cam);
 }
 const toFilm=document.createElement('button');toFilm.type='button';toFilm.textContent='送到成片工作台';toFilm.onclick=()=>{if(exportKind!=='video'){h.toast?.('请选择视频导出');return;}void exportResult('film');};exportMenu.querySelector('footer').append(toFilm);
 async function exportResult(destination){if(S.recording)return;closeMenus();if(exportKind==='video')await h.toggleRecording({destination,shotSequence:true,format:exportMenu.querySelector('[data-pv-format]').value});else if(exportKind==='image')await h.captureViewport({destination});else await h.exportAsset?.();}
 assets.addEventListener('click',e=>{const b=e.target.closest('button');if(!b||S.recording)return;const d=b.dataset;if(d.sceneAction||d.sceneGroup){h.handleSceneGroupButton?.(b);updateAssets();return;}if(d.pvObject){h.setPlaying(false);h.selectSceneMember(d.pvObject,e.ctrlKey||e.metaKey||e.shiftKey);}if(d.pvBranch){collapsed.has(d.pvBranch)?collapsed.delete(d.pvBranch):collapsed.add(d.pvBranch);}if(d.pvVisible)h.setObjectFlag?.(d.pvVisible,'visible');if(d.pvLock)h.setObjectFlag?.(d.pvLock,'locked');if(d.pvDuplicate)h.duplicateAsset?.(d.pvDuplicate);if(d.pvRename){renameAsset(d.pvRename);return;}if(d.pvFocus){setMode('scene');h.focusAsset?.(d.pvFocus);}if(d.pvRemove)h.removeAsset?.(d.pvRemove);if(d.pvState!==undefined)h.keyState?.();if(d.pvScaleLink!==undefined){scaleLinked=!scaleLinked;b.setAttribute('aria-pressed',String(scaleLinked));b.textContent=scaleLinked?'♧':'♧̸';}if(d.pvTransform)h.setTransformMode?.(d.pvTransform);updateAssets();});
 assets.addEventListener('focusin',e=>{if(e.target.matches('input[data-pv-axis],input[data-pv-whitebox-size]'))h.beginTransform?.();});assets.addEventListener('focusout',e=>{if(e.target.matches('input[data-pv-axis],input[data-pv-whitebox-size]'))h.endTransform?.();});
 assets.addEventListener('input',e=>{const el=e.target;if(!Number.isFinite(el.valueAsNumber)||!el.checkValidity())return;if(el.matches('input[data-pv-whitebox-size]'))h.editWhiteboxSize?.(Number(el.dataset.pvWhiteboxSize),el.valueAsNumber);else if(el.matches('input[data-pv-axis]'))h.editTransform?.(el.dataset.pvProp,el.dataset.pvAxis,el.valueAsNumber,scaleLinked);else return;updateAssets();});
 let axisDragging=null,axisCleanup=null;
 assets.addEventListener('wheel',e=>{
  const handle=e.target.closest('[data-pv-axis-handle]');if(!handle||handle.disabled||S.recording||S.readOnly||h.isLocked?.(S.selectedId))return;
  const field=handle.nextElementSibling;if(!field||field.disabled||field.readOnly||!Number.isFinite(field.valueAsNumber))return;
  const steps=window.CanvasFlowScrub?.wheelSteps(e,handle);if(!steps)return;
  const step=field.dataset.pvProp==='旋转'?.1:field.dataset.pvProp==='缩放'?.005:.01;
  let value=field.valueAsNumber+steps*step*(e.shiftKey?.1:1);if(field.dataset.pvProp==='缩放')value=Math.max(.001,value);
  h.beginTransform?.();try{field.value=Number(value.toFixed(3));h.editTransform?.(field.dataset.pvProp,field.dataset.pvAxis,field.valueAsNumber,scaleLinked);}finally{h.endTransform?.();}updateAssets();
 },{passive:false});
 assets.addEventListener('pointerdown',e=>{const handle=e.target.closest('[data-pv-axis-handle]');if(!handle||e.button!==0||handle.disabled)return;const field=handle.nextElementSibling;if(field.disabled||!Number.isFinite(field.valueAsNumber))return;e.preventDefault();axisCleanup?.();document.activeElement?.blur();h.beginTransform?.();axisDragging=field;const id=S.selectedId,pointer=e.pointerId,start=e.clientX,initial=field.valueAsNumber,step=field.dataset.pvProp==='旋转'?.1:field.dataset.pvProp==='缩放'?.005:.01;let last=start,value=initial;handle.setPointerCapture(pointer);document.documentElement.classList.add('pv-axis-dragging');
  const move=ev=>{if(ev.pointerId!==pointer)return;if(S.selectedId!==id||S.recording||h.isLocked?.(id)){done();return;}ev.preventDefault();value+=(ev.clientX-last)*step*(ev.shiftKey?.1:1);last=ev.clientX;if(field.dataset.pvProp==='缩放')value=Math.max(.001,value);field.value=Number(value.toFixed(3));h.editTransform?.(field.dataset.pvProp,field.dataset.pvAxis,field.valueAsNumber,scaleLinked);updateAssets();};
  const done=ev=>{if(ev&&ev.pointerId!==undefined&&ev.pointerId!==pointer)return;axisCleanup?.();};axisCleanup=()=>{window.removeEventListener('pointermove',move);window.removeEventListener('pointerup',done);window.removeEventListener('pointercancel',done);window.removeEventListener('blur',done);handle.removeEventListener('lostpointercapture',done);axisCleanup=null;axisDragging=null;if(handle.hasPointerCapture(pointer))handle.releasePointerCapture(pointer);document.documentElement.classList.remove('pv-axis-dragging');h.endTransform?.();updateAssets();};window.addEventListener('pointermove',move,{passive:false});window.addEventListener('pointerup',done);window.addEventListener('pointercancel',done);window.addEventListener('blur',done);handle.addEventListener('lostpointercapture',done);
 });
 cameraPicker.onchange=()=>{if(S.recording)return;h.setPlaying(false);h.selectObject(cameraPicker.value);h.renderFrame?.();lastUi='';update();};
 assetsToggle.onclick=()=>setAssets(!assetsOpen);
 exportMenu.addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;if(b.dataset.pvExportKind){exportKind=b.dataset.pvExportKind;updateExport();}if(b.dataset.pvDownload!==undefined)exportResult('download');if(b.dataset.pvGenerate!==undefined)exportResult('canvas');});
 function resizeSeparator(el,dimension){const set=value=>{if(dimension==='width')shell.style.setProperty('--pv-assets-width',Math.max(220,Math.min(Math.min(420,shell.clientWidth*.48),value))+'px');else assets.style.setProperty('--pv-tree-height',Math.max(100,Math.min(assets.clientHeight-310,value))+'px');};el.addEventListener('pointerdown',e=>{if(e.button!==0)return;e.preventDefault();resizeCleanup?.();const rect=assets.getBoundingClientRect(),move=ev=>set(dimension==='width'?rect.right-ev.clientX:ev.clientY-rect.top-100);const done=()=>resizeCleanup?.();resizeCleanup=()=>{window.removeEventListener('pointermove',move);window.removeEventListener('pointerup',done);window.removeEventListener('pointercancel',done);resizeCleanup=null;};window.addEventListener('pointermove',move);window.addEventListener('pointerup',done);window.addEventListener('pointercancel',done);});el.addEventListener('keydown',e=>{const keys=dimension==='width'?['ArrowLeft','ArrowRight']:['ArrowUp','ArrowDown'];if(!keys.includes(e.key))return;e.preventDefault();set((dimension==='width'?assets.clientWidth:assets.querySelector('.pv-asset-tree').clientHeight)+(e.key===keys[0]?(dimension==='width'?10:-10):(dimension==='width'?-10:10)));});}
 resizeSeparator(assets.querySelector('.pv-assets-resize'),'width');resizeSeparator(assets.querySelector('.pv-tree-resize'),'height');
 const choiceControls=[],choiceLayer=document.createElement('div');choiceLayer.className='pv-choice-popover';choiceLayer.hidden=true;choiceLayer.setAttribute('role','listbox');modal.appendChild(choiceLayer);let currentChoice=null;
 function closeChoice(){form.classList.remove('has-popup');choiceLayer.hidden=true;if(currentChoice)currentChoice.trigger.setAttribute('aria-expanded','false');currentChoice=null;}
 function customChoice(select){
  const trigger=document.createElement('button');trigger.type='button';trigger.className='pv-choice-trigger';trigger.setAttribute('role','combobox');trigger.setAttribute('aria-haspopup','listbox');trigger.setAttribute('aria-expanded','false');trigger.setAttribute('aria-label',select.getAttribute('aria-label'));select.hidden=true;select.after(trigger);
  const label=document.createElement('span'),chevron=document.createElement('span');chevron.className='pv-choice-chevron';chevron.textContent='⌄';trigger.append(label,chevron);
  const choice={select,trigger,label};choiceControls.push(choice);
  const open=()=>{if(trigger.disabled)return;const same=currentChoice===choice&&!choiceLayer.hidden;closeChoice();if(same)return;currentChoice=choice;if(form.contains(select))form.classList.add('has-popup');trigger.setAttribute('aria-expanded','true');choiceLayer.setAttribute('aria-label',trigger.getAttribute('aria-label'));choiceLayer.innerHTML=[...select.options].map(o=>`<button type="button" role="option" aria-selected="${o.selected}" data-choice-value="${esc(o.value)}" ${o.disabled?'disabled':''}><span>${esc(o.textContent)}</span><span>${o.selected?'✓':''}</span></button>`).join('');choiceLayer.hidden=false;const r=trigger.getBoundingClientRect(),width=Math.max(150,Math.min(260,r.width)),height=Math.min(280,select.options.length*36+12);choiceLayer.style.width=width+'px';choiceLayer.style.left=Math.max(8,Math.min(window.innerWidth-width-8,r.right-width))+'px';choiceLayer.style.top=(r.bottom+height+8>window.innerHeight?Math.max(8,r.top-height-6):r.bottom+6)+'px';choiceLayer.querySelector('[aria-selected=true]')?.focus();};
  trigger.onclick=open;trigger.addEventListener('keydown',e=>{if(['ArrowDown','ArrowUp','Home','End'].includes(e.key)){e.preventDefault();open();const rows=[...choiceLayer.querySelectorAll('button:not(:disabled)')];(e.key==='End'?rows.at(-1):rows[0])?.focus();}});
 }
 // The render loop must retain the pointer target between press and release.
 function updateChoices(){for(const {select,trigger,label} of choiceControls){trigger.disabled=select.disabled;trigger.title=select.title||select.getAttribute('aria-label');const text=select.selectedOptions[0]?.textContent||'未添加机位';if(label.textContent!==text)label.textContent=text;}}
 choiceLayer.addEventListener('click',e=>{const option=e.target.closest('[data-choice-value]');if(!option||!currentChoice)return;const {select,trigger}=currentChoice;select.value=option.dataset.choiceValue;select.dispatchEvent(new Event('change',{bubbles:true}));closeChoice();updateChoices();trigger.focus();});
 choiceLayer.addEventListener('keydown',e=>{const rows=[...choiceLayer.querySelectorAll('button:not(:disabled)')],i=rows.indexOf(document.activeElement);if(e.key==='Escape'){e.preventDefault();e.stopPropagation();const trigger=currentChoice?.trigger;closeChoice();trigger?.focus();}if(['ArrowDown','ArrowUp','Home','End'].includes(e.key)){e.preventDefault();e.stopPropagation();rows[e.key==='Home'?0:e.key==='End'?rows.length-1:(i+(e.key==='ArrowDown'?1:-1)+rows.length)%rows.length]?.focus();}if(e.key==='Tab')closeChoice();});
 [cameraPicker,exportMenu.querySelector('[data-pv-format]'),exportMenu.querySelector('[data-pv-export-fps]'),footer.querySelector('[data-pv-speed]'),controls.querySelector('[data-pv-aspect]'),modelSelect].forEach(customChoice);
 const sharePopup={close(){},toggle(){},dispose(){},open:false};
 const button=(q)=>controls.querySelector(q)||footer.querySelector(q)||preview.querySelector(q);
 function duration(){return S.project.sequence.durationFrames/S.project.sequence.fps;}
 function closeMenus(){sharePopup.close();closeChoice();controls.querySelectorAll('details[open]').forEach(e=>e.open=false);}
 function setMode(next,cameraOverride=''){
  if(!active||S.recording)return;
  if(next==='film'&&!h.activeCameraObj()){h.toast('请先添加一个机位');return;}
  if(next==='film'){
    restoreSceneView();
    const cameras=S.project.objects.filter(o=>o.kind==='camera');
    const camera=[cameraOverride,S.selectedId,S.project.activeCameraId].map(id=>cameras.find(o=>o.id===id)).find(Boolean)||cameras[0];
    h.selectObject(camera.id);
    S.previsCameraOverride=S.playing&&!cameraOverride?'':camera.id;
  }else{
    if(mode==='film'&&S.project.objects.some(o=>o.id===S.selectedId&&o.kind==='camera'))h.selectObject('');
  }
  axisCleanup?.();mode=next==='film'?'film':'scene';modal.classList.toggle('pv-film',mode==='film');
  controls.querySelectorAll('[data-pv-mode]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.pvMode===mode)));
  h.switchMode(mode==='film'?'camera':'director');
  if(mode==='scene')S.previsCameraOverride='';
  // Editing overlays are optional in composition and excluded from the finished view.
  if(mode==='film')setNarrowPanel('');
  preview.hidden=mode!=='scene';setAssets(assetsOpen);setMonitors(monitorsOpen);assetsToggle.hidden=mode==='film';lastLayout='';h.renderFrame?.();update();
 }
 function setPreviewTimeline(open){
  modal.classList.toggle('pv-timeline-hidden',!open);
  const toggle=button('[data-pv-timeline]');
  toggle.setAttribute('aria-expanded',String(open));
  toggle.ariaLabel=toggle.title=open?'关闭预演时间轴':'打开预演时间轴';
  if(open)h.setTimelineOpen(false);
  lastLayout='';
 }
 function activate(){
  if(active||!S.renderer)return;
  active=true;S.workspace='director';
  modal.classList.add('is-previs','dt-unified');
  controls.hidden=footer.hidden=false;
  setPreviewTimeline(false);
  setMode('scene');
 }
 function setAspect(value){const cam=h.activeCameraObj();if(!cam||S.recording)return;if(h.isLocked?.(cam.id)){h.toast('机位已锁定');return;}if(cam.id!==S.selectedId)h.selectObject(cam.id);h.setCameraAspect(value);lastLayout='';update();}
 function click(e){
  const t=e.target.closest('[data-pv-back],[data-pv-close],[data-pv-save],[data-pv-mode],[data-pv-play],[data-pv-preview-play],[data-pv-timeline],[data-pv-tree],[data-pv-inspector],[data-pv-undo],[data-pv-redo],[data-pv-shot],[data-pv-export],[data-pv-share],[data-pv-camera],[data-pv-loop],[data-pv-duration]');if(!t)return;
  const d=t.dataset;
  if(S.recording){if(d.pvExport!==undefined)h.toggleRecording();return;}
  if(d.pvBack!==undefined){h.close();return;}
  if(d.pvClose!==undefined){h.close();return;}
  if(d.pvSave!==undefined){h.persist(true);h.toast('场景已保存');}
  if(d.pvMode)setMode(d.pvMode);
  if(d.pvPlay!==undefined||d.pvPreviewPlay!==undefined)h.setPlaying(!S.playing);
  if(d.pvTimeline!==undefined)setPreviewTimeline(modal.classList.contains('pv-timeline-hidden'));
  if(d.pvTree!==undefined){setMonitors(false);setNarrowPanel(modal.classList.contains('pv-tree-open')?'':'tree');shell.classList.remove('sb-left-collapsed');}
  if(d.pvInspector!==undefined){setAssets(false);setNarrowPanel(modal.classList.contains('pv-inspector-open')?'':'inspector');h.renderInspector();}
  if(d.pvUndo!==undefined)h.undo();if(d.pvRedo!==undefined)h.redo();
  if(d.pvShot!==undefined)h.captureViewport();if(d.pvExport!==undefined)h.toggleRecording();
  if(d.pvShare!==undefined){closeChoice();controls.querySelectorAll('details[open]').forEach(e=>e.open=false);sharePopup.toggle();return;}
  if(d.pvCamera!==undefined){const shot=window.DirectorAnimation.cameraShots(S.project).find(s=>s.index===Number(d.pvCamera));if(shot){h.setPlaying(false);h.selectObject(shot.camera.id);h.setPlayhead(shot.start);}}
  if(d.pvLoop!==undefined)h.toggleLoop();
  if(d.pvDuration!==undefined)durationDialog();
  closeMenus();lastLayout='';update();
 }
 function durationDialog(){
  if(modal.querySelector('.pv-duration-dialog'))return;
  const layer=document.createElement('div');layer.className='pv-duration-layer';layer.innerHTML='<section class="pv-duration-dialog" role="dialog" aria-modal="true" aria-label="预演时长"><header>预演时长<button data-duration-cancel aria-label="关闭">×</button></header><label>时长（秒）<input type="number" min="0.1" max="3600" step="0.1" aria-label="预演时长（秒）"></label><p>调整场景和机位共用的时间轴时长。</p><footer><button data-duration-cancel>取消</button><button data-duration-save>确定</button></footer></section>';
  modal.appendChild(layer);const field=layer.querySelector('input');field.value=String(duration());field.focus();field.select();
  const done=()=>{layer.remove();button('[data-pv-duration]').focus();};
  const save=()=>{const n=Number(field.value);if(!Number.isFinite(n)||n<.1||n>3600){field.reportValidity();return;}if(S.recording)return;h.setPlaying(false);h.setDuration(Math.round(n*S.project.sequence.fps));lastLayout='';done();update();};
  layer.addEventListener('click',e=>{if(e.target.closest('[data-duration-cancel]'))done();if(e.target.closest('[data-duration-save]'))save();});
  layer.addEventListener('keydown',e=>{if(e.key==='Escape'){e.preventDefault();e.stopPropagation();done();}if(e.key==='Enter'){e.preventDefault();save();}if(e.key==='Tab'){const items=[...layer.querySelectorAll('button,input')],i=items.indexOf(document.activeElement);e.preventDefault();items[(i+(e.shiftKey?-1:1)+items.length)%items.length].focus();}});
 }
 function drawShots(track,shots){
  const focused=document.activeElement?.closest('[data-pv-trim]');
  const focusKey=focused&&track.contains(focused)?[focused.dataset.index,focused.dataset.pvTrim]:null;
  const frames=S.project.sequence.durationFrames,fps=S.project.sequence.fps;
  const parts=[];
  for(const [i,shot] of shots.entries()){
   const {camera,index,start,end}=shot,name=esc(camera.name||'机位');
   const span=(start/fps).toFixed(1)+'s – '+(end/fps).toFixed(1)+'s';
   parts.push(`<button type="button" class="pv-shot" data-pv-camera="${index}" data-start="${start}" data-end="${end}" style="left:${start/frames*100}%;width:calc(${(end-start)/frames*100}% - 1px)" aria-label="${name}，${span}" title="${name} · ${span}"><span aria-hidden="true">▣</span><span data-pv-shot-name>${name}</span><span data-pv-shot-duration>${span}</span></button>`);
   if(shots.length<2||S.readOnly||S.recording||h.isLocked?.(camera.id))continue;
   for(const edge of ['start','end']){
    const atStart=edge==='start',adjacent=shots[i+(atStart?-1:1)];
    if(adjacent&&h.isLocked?.(adjacent.camera.id))continue;
    const label='调整'+name+(atStart?'入点':'出点');
    parts.push(`<button type="button" class="pv-trim-handle" data-index="${index}" data-pv-trim="${edge}" style="left:${shot[edge]/frames*100}%" aria-label="${label}" title="${label}"></button>`);
   }
  }
  track.innerHTML=parts.join('');
  if(focusKey)track.querySelector(`[data-index="${focusKey[0]}"][data-pv-trim="${focusKey[1]}"]`)?.focus({preventScroll:true});
 }
 function editShot(index,edge,frame){
  if(S.readOnly||S.recording||!window.DirectorAnimation.trimCameraShot(S.project,index,edge,frame))return;
  const clip=S.project.cameraTrack.clips[index];
  h.setPlayhead(edge==='start'?clip.startFrame:clip.endFrame-1);
  update();
 }
 const shotTrack=footer.querySelector('.pv-shot-track');
 shotTrack.addEventListener('pointerdown',e=>{
  const handle=e.target.closest('[data-pv-trim]');
  if(!handle||e.button!==0||S.readOnly||S.recording)return;
  e.preventDefault();e.stopPropagation();dragCleanup?.();h.setPlaying(false);handle.focus();
  const index=Number(handle.dataset.index),edge=handle.dataset.pvTrim,pointer=e.pointerId;
  const ruler=footer.querySelector('.pv-ruler');
  h.beginShotEdit();shotTrack.setPointerCapture(pointer);
  const move=ev=>{
   if(ev.pointerId!==pointer)return;
   const rect=ruler.getBoundingClientRect();
   editShot(index,edge,(ev.clientX-rect.left)/Math.max(1,rect.width)*S.project.sequence.durationFrames);
  };
  const end=ev=>{if(ev.pointerId===pointer)dragCleanup?.();};
  dragCleanup=()=>{
   dragCleanup=null;
   shotTrack.removeEventListener('pointermove',move);shotTrack.removeEventListener('pointerup',end);
   shotTrack.removeEventListener('pointercancel',end);shotTrack.removeEventListener('lostpointercapture',end);
   if(shotTrack.hasPointerCapture(pointer))shotTrack.releasePointerCapture(pointer);
   h.endShotEdit();
  };
  shotTrack.addEventListener('pointermove',move);shotTrack.addEventListener('pointerup',end);
  shotTrack.addEventListener('pointercancel',end);shotTrack.addEventListener('lostpointercapture',end);
 });
 shotTrack.addEventListener('keydown',e=>{
  const handle=e.target.closest('[data-pv-trim]');
  if(!handle||!['ArrowLeft','ArrowRight'].includes(e.key)||S.readOnly||S.recording)return;
  e.preventDefault();e.stopPropagation();h.setPlaying(false);
  const index=Number(handle.dataset.index),edge=handle.dataset.pvTrim,clip=S.project.cameraTrack.clips[index];
  if(!clip)return;
  const step=Math.max(1,Math.round(S.project.sequence.fps*(e.shiftKey?1:.1)));
  h.beginShotEdit();
  try{editShot(index,edge,clip[edge+'Frame']+(e.key==='ArrowRight'?step:-step));}finally{h.endShotEdit();}
 });
 function layout(){
  const scroll=footer.querySelector('.pv-timeline-scroll'),ruler=footer.querySelector('.pv-ruler');
  const width=Math.max(1,scroll.clientWidth-24)*zoom,total=duration();
  const shots=mode==='film'?window.DirectorAnimation.cameraShots(S.project):[];
  const key=JSON.stringify([width,total,mode,S.readOnly,S.recording,shots.map(s=>[s.index,s.camera.id,s.camera.name,s.start,s.end,h.isLocked?.(s.camera.id)])]);if(key===lastLayout)return;lastLayout=key;
  ruler.style.width=width+'px';const step=tickStep(total,width),ticks=[];
  for(let t=0;t<=total+1e-6;t+=step)ticks.push(`<span style="left:${Math.min(100,t/total*100)}%">${Number(t.toFixed(2))}s</span>`);
  footer.querySelector('.pv-ticks').innerHTML=ticks.join('');const track=footer.querySelector('.pv-shot-track');track.hidden=mode!=='film';
  if(mode==='film')drawShots(track,shots);
  ruler.setAttribute('aria-valuemax',String(total));
 }
 let nextPanelUpdate=0;
 function update(frameTime){
  if(typeof frameTime==='number'){
   if(frameTime<nextPanelUpdate)return;
   nextPanelUpdate=frameTime+(S.playing?1000/30:100);
  }
  if(!active||!S.project)return;layout();
  for(const b of footer.querySelectorAll('[data-pv-camera]')){
    const current=S.playhead>=Number(b.dataset.start)&&S.playhead<Number(b.dataset.end);
    if(b.getAttribute('aria-pressed')!==String(current))b.setAttribute('aria-pressed',String(current));
  }
  updateAssets();if(exportMenu.closest('details').open)updateExport();updateComposer();updateChoices();const cam=h.activeCameraObj(),seconds=S.playhead/S.project.sequence.fps,total=duration();
  if(monitorsOpen)syncMonitors(cam);
  const key=[cam?.id,cam?.name,cam?.aspectRatio,S.selectedId,S.playing,S.recording,S.exportState?.saving,S.undoStack.length,S.redoStack.length,S.loopWorkArea,h.isLocked?.(cam?.id),total].join('|');
  if(key!==lastUi){lastUi=key;
   controls.querySelector('[data-pv-title]').textContent=S.onClose?'CanvasFlow 3D-BOX':'3D导演台';
   controls.querySelectorAll('[data-pv-back]').forEach(b=>{const label=S.onClose?'返回 3D-BOX':'返回画布';if(b.closest('.pv-menu'))b.textContent=label;b.setAttribute('aria-label',label);b.title=label;});

   for(const q of ['[data-pv-play]','[data-pv-preview-play]']){const b=button(q);b.innerHTML=S.playing?ICONS.pause:ICONS.play;b.setAttribute('aria-label',q.includes('preview')?(S.playing?'暂停机位预览':'播放机位预览'):(S.playing?'暂停预演':'播放预演'));b.setAttribute('aria-pressed',String(S.playing));}
   button('[data-pv-loop]').setAttribute('aria-pressed',String(S.loopWorkArea));button('[data-pv-undo]').disabled=!S.undoStack.length||S.recording;button('[data-pv-redo]').disabled=!S.redoStack.length||S.recording;
   
   const aspect=button('[data-pv-aspect]');aspect.value=cam?.aspectRatio||'16:9';aspect.disabled=!cam||S.recording||!!h.isLocked?.(cam?.id);
   button('[data-pv-export-fps]').value=String(S.project.timeline.exportFps===60?60:30);button('[data-pv-export-fps]').disabled=!!S.recording;
   
  }
  button('[data-pv-time]').textContent=timecode(seconds)+' / '+timecode(total);const ruler=footer.querySelector('.pv-ruler');ruler.setAttribute('aria-valuenow',String(seconds));ruler.setAttribute('aria-valuetext',seconds.toFixed(2)+'秒，共'+total.toFixed(2)+'秒');
  const head=footer.querySelector('.pv-playhead');head.style.left=(seconds/total*100)+'%';head.firstElementChild.textContent=seconds.toFixed(1)+'s';
  if(S.playing&&!dragCleanup){const scroll=footer.querySelector('.pv-timeline-scroll'),x=seconds/total*ruler.clientWidth;if(x>scroll.scrollLeft+scroll.clientWidth-35)scroll.scrollLeft=Math.max(0,x-50);if(x<scroll.scrollLeft)scroll.scrollLeft=x;}
 }
 function seekPointer(e){
  if(e.button!==0||S.recording||e.target.closest('.pv-shot,[data-pv-trim]'))return;e.preventDefault();h.setPlaying(false);dragCleanup?.();
  const ruler=footer.querySelector('.pv-ruler'),pointer=e.pointerId;ruler.setPointerCapture?.(pointer);
  const seek=ev=>{if(ev.pointerId!==pointer)return;h.setPlayhead(frameAt(ev.clientX,ruler.getBoundingClientRect(),S.project.sequence.durationFrames));update();};
  const end=ev=>{if(ev&&ev.pointerId!==pointer)return;dragCleanup?.();};
  const move=ev=>{ev.preventDefault();seek(ev);};
  dragCleanup=()=>{window.removeEventListener('pointermove',move);window.removeEventListener('pointerup',end);window.removeEventListener('pointercancel',end);if(ruler.hasPointerCapture?.(pointer))ruler.releasePointerCapture(pointer);dragCleanup=null;};
  window.addEventListener('pointermove',move,{passive:false});window.addEventListener('pointerup',end);window.addEventListener('pointercancel',end);seek(e);
 }
 controls.addEventListener('click',click);footer.addEventListener('click',click);preview.addEventListener('click',click);
 controls.querySelectorAll('details').forEach(details=>details.addEventListener('toggle',()=>{if(details.open)controls.querySelectorAll('details').forEach(other=>{if(other!==details)other.open=false;});}));
 button('[data-pv-speed]').onchange=e=>{const rate=Number(e.target.value);if(SPEEDS.includes(rate))S.playbackRate=rate;};
 button('[data-pv-zoom]').oninput=e=>{zoom=Number(e.target.value);lastLayout='';update();};
 button('[data-pv-aspect]').onchange=e=>setAspect(e.target.value);
 button('[data-pv-export-fps]').onchange=e=>{if(S.recording)return;S.project.timeline.exportFps=Number(e.target.value)===60?60:30;S.el.shell.querySelector('#dtExportFps').value=e.target.value;h.persist();};
 footer.querySelector('.pv-ruler').addEventListener('pointerdown',seekPointer);
 footer.querySelector('.pv-ruler').addEventListener('keydown',e=>{if(S.recording||e.target!==e.currentTarget||e.altKey||e.metaKey||e.ctrlKey)return;if(['ArrowLeft','ArrowRight','Home','End',' '].includes(e.key)){e.preventDefault();e.stopPropagation();if(e.key===' ')h.setPlaying(!S.playing);else{h.setPlaying(false);h.setPlayhead(e.key==='Home'?0:e.key==='End'?S.project.sequence.durationFrames-1:S.playhead+(e.key==='ArrowRight'?1:-1)*Math.max(1,Math.round(S.project.sequence.fps*(e.shiftKey?1:.1))));}update();}});
 const outside=e=>{if(e.target.closest('.pv-share-card'))return;if(objectMenu&&!objectMenu.contains(e.target)&&!e.target.closest('[data-pv-menu]'))closeObjectMenu();if(!active||choiceLayer.contains(e.target)||currentChoice?.trigger.contains(e.target))return;const attachments=form.querySelector('.pv-attachment-menu');if(attachments&&!attachments.contains(e.target)&&!e.target.closest('[data-dock-attach]')){attachments.remove();form.querySelector('[data-dock-attach]').setAttribute('aria-expanded','false');}if(currentChoice)closeChoice();if(!controls.contains(e.target))closeMenus();};modal.addEventListener('pointerdown',outside);
 function escape(){if(!active||S.recording)return false;if(dragWidth){cancelMonitorDrag();return true;}if(assetDialog){closeAssetDialog();return true;}if(objectMenu){closeObjectMenu();return true;}if(annotation){annotation.close();return true;}const dialog=modal.querySelector('.pv-duration-layer');if(dialog){dialog.remove();button('[data-pv-duration]').focus();return true;}if(controls.querySelector('details[open]'))closeMenus();else if(assetsOpen)setAssets(false);else if(modal.matches('.pv-tree-open,.pv-inspector-open'))setNarrowPanel('');else return false;return true;}
 const keydown=e=>{if(e.target.closest('.pv-share-card'))return;if(sharePopup.open&&e.key==='Escape'){sharePopup.close();e.preventDefault();e.stopImmediatePropagation();return;}if(assetDialog?.contains(e.target)||objectMenu?.contains(e.target))return;if(active&&e.key==='Escape'){const attachments=form.querySelector('.pv-attachment-menu');if(attachments){attachments.remove();input.focus();e.preventDefault();e.stopImmediatePropagation();return;}}if(!active||e.target.closest('input,textarea,select,[contenteditable=true]'))return;if(e.key==='Escape'&&!choiceLayer.hidden){const trigger=currentChoice?.trigger;closeChoice();trigger?.focus();e.preventDefault();e.stopImmediatePropagation();return;}if(e.key==='Escape'&&controls.querySelector('details[open]')){closeMenus();e.preventDefault();e.stopImmediatePropagation();return;}if(e.key==='Escape'&&assetsOpen){setAssets(false);e.preventDefault();e.stopImmediatePropagation();return;}if(e.key==='1'||e.key==='3'){setMode(e.key==='1'?'scene':'film');e.preventDefault();e.stopImmediatePropagation();}};
 modal.addEventListener('keydown',keydown,true);
 return {activate,setMode,setPreviewTimeline,update,escape,openObjectMenu,get active(){return active;},get mode(){return mode;},get previewHost(){return active&&mode==='scene'?preview.querySelector('.pv-camera-host'):null;},dispose(){sharePopup.dispose();axisCleanup?.();window.removeEventListener('canvasflow:3d-assets-changed',assetsChanged);active=false;assetDialog?.remove();closeObjectMenu();S.previsMonitorTarget?.dispose();S.previsMonitorTarget=null;annotation?.close();input.removeEventListener('scroll',scrollToken);form.removeEventListener('click',focusComposer);modelLoad++;window.removeEventListener('canvasflow:models-changed',modelsChanged);window.removeEventListener('canvasflow:previs-models-changed',modelsChanged);resizeCleanup?.();h.endTransform?.();dragCleanup?.();modal.removeEventListener('pointerdown',outside);modal.removeEventListener('keydown',keydown,true);S.playbackRate=1;S.workspace='director';active=false;}};
};
})();
