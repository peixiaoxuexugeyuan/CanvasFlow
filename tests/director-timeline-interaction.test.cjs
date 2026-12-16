const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const A=require('../director-animation.js');
const source=fs.readFileSync(require.resolve('../director-timeline.js'),'utf8');
function events(){
 const handlers=new Map();
 return {addEventListener(name,fn){const set=handlers.get(name)||new Set();set.add(fn);handlers.set(name,set);},removeEventListener(name,fn){handlers.get(name)?.delete(fn);},emit(name,event={}){for(const fn of [...handlers.get(name)||[]])fn(event);},count(){return [...handlers.values()].reduce((sum,set)=>sum+set.size,0);}};
}
function menuHarness(){
 const doc=events(),win=events();doc.createElement=()=>({style:{},setAttribute(){},getBoundingClientRect:()=>({width:160,height:120}),contains:el=>!!el.inside,remove(){this.removed=true;}});
 const scope={document:doc,window:win,openMenu:null,innerWidth:1000,innerHeight:800,S:{el:{shell:{appendChild(){}}}}};vm.createContext(scope);vm.runInContext(source.slice(source.indexOf('function dismissMenuOutside('),source.indexOf('function contextMenu(')),scope);return {scope,doc,win,open:()=>scope.menuAt(600,600,'actions')};
}
test('menus dismiss on any outside pointer, including buttons, without swallowing that action',()=>{
 const h=menuHarness();for(let i=0;i<3;i++){h.open();h.doc.emit('pointerdown',{target:{inside:true}});assert.ok(h.scope.openMenu);h.doc.emit('pointerdown',{target:{tagName:'BUTTON'},preventDefault(){throw Error('outside action swallowed');}});assert.equal(h.scope.openMenu,null);assert.equal(h.doc.count()+h.win.count(),0);}
});
test('Escape closes only the menu; wheel, new context menu, resize and blur also clean up',()=>{
 const h=menuHarness();h.open();let prevented=false,stopped=false;h.doc.emit('keydown',{key:'Escape',preventDefault(){prevented=true;},stopPropagation(){stopped=true;}});assert.ok(prevented&&stopped);assert.equal(h.scope.openMenu,null);
 for(const [bus,event]of [[h.doc,'wheel'],[h.doc,'contextmenu'],[h.win,'resize'],[h.win,'blur']]){h.open();bus.emit(event,{target:{}});assert.equal(h.scope.openMenu,null);assert.equal(h.doc.count()+h.win.count(),0);}
});

test('the property diamond toggles only its channels at the playhead and respects locks',()=>{
 const win={DirectorAnimation:A,DirectorCrowd:{inherited:()=>false}};
 vm.runInNewContext(source,{window:win});
 const obj={id:'actor',kind:'character',transform:{position:[1,2,3],rotation:[0,0,0],scale:[1,1,1]}};
 const S={project:{objects:[obj],objectAnimationTracks:[]},selectedId:obj.id,playhead:4,el:{}};
 const undo=[],saved=[],sampled=[];
 const tl=win.createDirectorTimeline({S,toast(){},renderInspector(){},
   pushUndo(){undo.push(JSON.stringify(S.project));},persist(){saved.push(JSON.stringify(S.project));},sampleAtFrame(f){sampled.push(f);}});
 tl.toggleKeyframe('位置');
 const track=tl.trackOf(obj.id);
 assert.deepEqual(A.entries(track).map(e=>e.channel).sort(),['position.x','position.y','position.z']);
 A.putKey(track,'rotation.y',4,45);
 A.putKey(track,'position.y',8,8,'hold');
 tl.toggleKeyframe('position.x');
 assert.ok(!tl.hasKey('position.x') && tl.hasKey('位置'));
 track.locked=true;
 tl.toggleKeyframe('position');
 track.locked=false;
 S.readOnly=true;
 tl.toggleKeyframe('position');
 S.readOnly=false;
 assert.equal(undo.length,2);
 tl.toggleKeyframe('position');
 assert.equal(tl.hasKey('position'),false);
 assert.equal(tl.hasKey('rotation'),true);
 assert.equal(track.channels['position.y'][0].interp,'hold');
 assert.deepEqual(sampled,[4,4]);
 assert.equal(saved.length,3);
 tl.keyframe('position');tl.keyframe('position');
 assert.equal(A.entries(track,'position').filter(e=>e.key.frame===4).length,3,'explicit add remains idempotent');
});

test('key navigation selects the clicked track and requires an in-range key in that channel',()=>{
 const win={DirectorAnimation:A};vm.runInNewContext(source,{window:win});
 const S={project:{objects:[],objectAnimationTracks:[],sequence:{durationFrames:20}},selectedId:'b',playhead:5};
 const actions=[],tl=win.createDirectorTimeline({S,selectObject(id){actions.push(id);S.selectedId=id;},
   setPlaying(on){actions.push(on);},setPlayhead(frame){actions.push(frame);S.playhead=frame;}});
 const t=tl.track('a');
 for(const f of [0,8,17,35])A.putKey(t,'position.x',f,1);
 A.putKey(t,'rotation.y',6,12);
 tl.navigate(1,'b','position');assert.deepEqual(actions,[]);
 tl.navigate(1,'a','position');assert.deepEqual(actions,['a',false,8]);
 tl.navigate(-1,'a','position');assert.equal(S.playhead,0);
 tl.navigate(1,'a','rotation');assert.equal(S.playhead,6);
 S.playhead=17;const n=actions.length;
 tl.navigate(1,'a','position');assert.equal(actions.length,n);
});
