// Isolated project and simulated SSE: no model, account, or paid requests.
const assert = require('node:assert/strict');
const path = require('node:path');
const run = require('./canvas-node-dock-geometry-browser.cjs');

run(async (page,{addNode,centerNode,settle}) => {
  const errors = [], requests = [];
  const by = selector => page.locator(selector);
  const button = name => page.getByRole('button',{name,exact:true});
  const phase = value => by(`.agent-tour[data-phase="${value}"]`).waitFor({timeout:20000});
  const snap = async name => {
    if (process.env.CF_CREW_SHOTS) await page.screenshot({path:path.join(process.env.CF_CREW_SHOTS,name+'.png')});
  };
  page.setDefaultTimeout(6500);
  page.on('pageerror',error=>{errors.push(error.message);console.error(error.message);});
  let nodeId, release;
  const responseGate = new Promise(resolve => { release=resolve; });
  await page.route('**/api/agent/quote',route=>route.fulfill({json:{quote:{canAfford:true,requiredBalance:0}}}));
  await page.route(url=>new URL(url).pathname.startsWith('/api/agent/sessions'),async route=>{
    const requestUrl=new URL(route.request().url());
    if (requestUrl.pathname.endsWith('/recovered-team')) return route.fulfill({json:{session:{
      id:'recovered-team',projectId:'',title:'协作断线恢复',messages:[
        {role:'user',content:'继续上次的协作'},
        {role:'assistant',content:null,tool_calls:[{id:'recovered-call',type:'function',function:{
          name:'delegate_agent_tasks',arguments:JSON.stringify({tasks:[{id:'first',title:'已完成的审查',role:'code',task:'读取接口并给出审查结论'},{id:'next',title:'等待上游的实现',role:'general',task:'基于审查结果整理方案',dependsOn:['first']}]})
        }}]},
      ],pendingAsk:null,agentTaskSnapshots:{'recovered-call':{
        type:'task_snapshot',schema_version:'agent_task_snapshot.v1',toolCallId:'recovered-call',parentCallId:'recovered-call',plan_ready:true,
        tasks:[
          {task_id:'first',subject:'已完成的审查',role:'code',status:'completed',active_form:'已完成',depends_on:[],blocked_by:[],report:'接口审查已完成。'},
          {task_id:'next',subject:'等待上游的实现',role:'general',status:'in_progress',active_form:'正在协作',depends_on:['first'],blocked_by:[]},
        ],
      }},
    }}});
    return route.fulfill({json:{sessions:[{id:'recovered-team',projectId:'',title:'协作断线恢复',createdAt:new Date().toISOString(),updatedAt:new Date().toISOString()}]}});
  });
  await page.route('**/api/agent/chat',async route=>{
    const payload = route.request().postDataJSON();
    requests.push(payload);
    const events = payload.message === '新建剧本' ? [
      {type:'session',sessionId:'fixture',title:'新建剧本'},
      {type:'tool_call',id:'draft',name:'generate_text',args:{prompt:'写新剧本'}},
      {type:'tool_result',id:'draft',name:'generate_text',ok:true,summary:'完成初稿'},
      {type:'tool_call',id:'new-script',name:'create_node',args:{type:'script',title:'第二份剧本'}},
      {type:'tool_result',id:'new-script',name:'create_node',ok:true,effects:[{op:'create_node',type:'script',nodeId:'script-two',title:'第二份剧本',copy:'车站，傍晚。'}]},
      {type:'ask',toolCallId:'new-choice',name:'ask_user',question:'新剧本要加旁白吗？',options:[{label:'不用旁白'}]},
      {type:'done',sessionId:'fixture',awaiting:true},
    ] : payload.message === '修改第一份剧本' ? [
      {type:'session',sessionId:'fixture',title:'修改剧本'},
      {type:'tool_call',id:'edit',name:'update_node',args:{nodeId,title:'第一份剧本'}},
      {type:'tool_result',id:'edit',name:'update_node',ok:true,effects:[{op:'update_node',nodeId,title:'第一份剧本'}]},
      {type:'finished'},{type:'done',sessionId:'fixture'},
    ] : payload.message === '文字与连线动效验证' ? [
      {type:'session',sessionId:'fixture',title:'提示词动效验证'},
      {type:'tool_call',id:'motion-prompt',name:'create_node',args:{type:'prompt',title:'画面提示词'}},
      {type:'tool_result',id:'motion-prompt',name:'create_node',ok:true,effects:[
        {op:'create_node',type:'prompt',nodeId:'prompt-motion',title:'画面提示词',copy:'冷月下，旅人穿过空巷。'},
      ]},
      {type:'tool_call',id:'motion-connect',name:'connect_nodes',args:{edges:[{source:nodeId,target:'prompt-motion'}]}},
      {type:'tool_result',id:'motion-connect',name:'connect_nodes',ok:true,effects:[
        {op:'connect_nodes',edges:[{source:nodeId,target:'prompt-motion'}]},
      ]},
      {type:'finished'},{type:'done',sessionId:'fixture'},
    ] : payload.message === '更新提示词动效验证' ? [
      {type:'session',sessionId:'fixture',title:'更新提示词动效验证'},
      {type:'tool_call',id:'motion-update',name:'update_node',args:{nodeId:'prompt-motion',copy:'雨停后，灯火渐亮。'}},
      {type:'tool_result',id:'motion-update',name:'update_node',ok:true,effects:[
        {op:'update_node',nodeId:'prompt-motion',copy:'雨停后，灯火渐亮。'},
      ]},
      {type:'finished'},{type:'done',sessionId:'fixture'},
    ] : payload.message === '创建图片提示词逐字输入' ? [
      {type:'session',sessionId:'fixture',title:'图片提示词逐字输入'},
      {type:'tool_call',id:'image-prompt-write',name:'create_node',args:{type:'image',title:'冰雪少女'}},
      {type:'tool_result',id:'image-prompt-write',name:'create_node',ok:true,effects:[
        {op:'create_node',type:'image',nodeId:'agent-image-prompt',title:'冰雪少女',copy:'月光下的蓝发少女，缓缓回眸。'},
      ]},
      {type:'finished'},{type:'done',sessionId:'fixture'},
    ] : payload.message?.startsWith('协作调度测试') ? [
      {type:'session',sessionId:'fixture',title:'协作调度测试'},
      {type:'tool_call',id:'team-parent',name:'delegate_agent_tasks',args:{tasks:[
        {id:'look',title:'视觉方案',role:'look',task:'确定构图与光线'},
        {id:'light',title:'光线方案',role:'look',task:'设计光线与色彩'},
        {id:'shots',title:'镜头方案',role:'video',task:'根据视觉方案拆分镜头',dependsOn:['look']},
      ]}},
      {type:'task_snapshot',schema_version:'agent_task_snapshot.v1',toolCallId:'team-parent',parentCallId:'team-parent',plan_ready:true,tasks:[
        {task_id:'look',subject:'视觉方案',role:'look',status:'in_progress',active_form:'正在协作',depends_on:[],blocked_by:[]},
        {task_id:'light',subject:'光线方案',role:'look',status:'in_progress',active_form:'正在协作',depends_on:[],blocked_by:[]},
        {task_id:'shots',subject:'镜头方案',role:'video',status:'pending',active_form:'等待上游任务',depends_on:['look'],blocked_by:['look']},
      ]},
      {type:'subagent_event',schema_version:'subagent_event.v1',parent_tool_call_id:'team-parent',parentCallId:'team-parent',task_id:'look',subagent_id:'team-parent.look',agent_role:'look',phase:'content',text:'柔和侧光，角色位于画面左侧。'},
      {type:'task_snapshot',schema_version:'agent_task_snapshot.v1',toolCallId:'team-parent',parentCallId:'team-parent',plan_ready:true,tasks:[
        {task_id:'look',subject:'视觉方案',role:'look',status:'completed',active_form:'已完成',depends_on:[],blocked_by:[],report:'柔和侧光，角色位于画面左侧。'},
        {task_id:'light',subject:'光线方案',role:'look',status:'in_progress',active_form:'正在协作',depends_on:[],blocked_by:[]},
        {task_id:'shots',subject:'镜头方案',role:'video',status:'in_progress',active_form:'正在协作',depends_on:['look'],blocked_by:[]},
      ]},
      {type:'subagent_event',schema_version:'subagent_event.v1',parent_tool_call_id:'team-parent',parentCallId:'team-parent',task_id:'light',subagent_id:'team-parent.light',agent_role:'look',phase:'content',text:'暖色轮廓光，冷色环境光。'},
      {type:'subagent_event',schema_version:'subagent_event.v1',parent_tool_call_id:'team-parent',parentCallId:'team-parent',task_id:'shots',subagent_id:'team-parent.shots',agent_role:'video',phase:'content',text:'先用中景建立空间，再推近角色。'},
      {type:'tool_result',id:'team-parent',name:'delegate_agent_tasks',ok:true,summary:'3/3 个专业任务完成',taskGraph:[
        {id:'look',title:'视觉方案',role:'look',status:'completed',dependsOn:[],report:'柔和侧光，角色位于画面左侧。',error:''},
        {id:'light',title:'光线方案',role:'look',status:'completed',dependsOn:[],report:'暖色轮廓光，冷色环境光。',error:''},
        {id:'shots',title:'镜头方案',role:'video',status:'completed',dependsOn:['look'],report:'先用中景建立空间，再推近角色。',error:''},
      ]},
      {type:'finished'},{type:'done',sessionId:'fixture'},
    ] : ['准备图片','再次准备图片'].includes(payload.message) ? [
      {type:'session',sessionId:'fixture',title:'图片创作'},
      ...(payload.message === '准备图片' ? [{type:'tool_call',id:'paid',name:'generate_image',args:{modelId:'fixture-image',referenceNodeIds:[nodeId]}}] : []),
      {type:'ask',toolCallId:payload.message === '准备图片' ? 'paid' : 'paid-again',name:'ask_user',question:'此操作会调用模型生成内容并按配置计费，是否继续？',
        generationApproval:{name:'generate_image',args:{modelId:'fixture-image',referenceNodeIds:[nodeId]}},
        options:[{key:'confirm',label:'确认生成',description:'按当前模型配置执行生成'},{key:'cancel',label:'取消',description:'本次不生成'}]},
      {type:'done',sessionId:'fixture',awaiting:true},
    ] : payload.resume ? [
      ...(payload.resume.toolCallId==='paid' ? [{type:'tool_result',id:'paid',name:'generate_image',ok:false,summary:'用户取消生成',effects:[]}] : []),
      {type:'text',delta:'已按你的选择写好结局。'}, {type:'finished'}, {type:'done',sessionId:'fixture'},
    ] : [
      {type:'session',sessionId:'fixture',title:'剧本创作'},
      {type:'tool_call',id:'write',name:'generate_text',args:{nodeId}},
      {type:'tool_result',id:'write',name:'generate_text',ok:true,summary:'完成初稿'},
      {type:'ask',toolCallId:'choice',name:'ask_user',question:'主角要打开信吗？',options:[{label:'打开信'},{label:'留下悬念'}]},
      {type:'done',sessionId:'fixture',awaiting:true},
    ];
    if (!payload.resume) await responseGate;
    await route.fulfill({contentType:'text/event-stream',body:events.map(item=>'data: '+JSON.stringify(item)+'\n\n').join('')});
  });
  try {
    if (!await by('#agentOrb').isVisible()) await by('#newProjectBtn').click();
    await by('#agentOrb').waitFor();
    await settle(page);
    const full = await by('#canvasWrap').boundingBox();
    const orb = await by('#agentOrb').boundingBox();
    assert.ok(orb && Math.abs(orb.y+orb.height/2-full.y-full.height/2)<3 && full.x+full.width-(orb.x+orb.width)<25,'director is on the right, centered vertically');
    await by('#agentOrb').click();
    await settle(page);
    const drawer = await by('#agentDrawer').boundingBox(), canvas = await by('#canvasWrap').boundingBox();
    assert.ok(Math.abs(drawer.x+drawer.width+6-canvas.x)<2,'Agent occupies a separate left column');
    await by('#agentCrewToggle').click();
    assert.equal(await by('#agentCrewList .agent-crew-member:visible').count(),4);
    await snap('members');
    await page.keyboard.press('Escape');
    assert.ok(await by('#agentCrewList').isHidden() && await by('#agentDrawer').isVisible());
    await by('#agentInput').fill('保留在侧栏的草稿');
    await by('#agentCloseBtn').click();
    await by('#canvasAgentIdle').click();
    await by('#canvasAgentInput').fill('保留在画布的草稿');
    const original = await by('.flow-node').count();
    for (const narrow of [true,false]) {
      const width=narrow?1096:1440;
      await page.setViewportSize({width,height:narrow?881:960});
      await page.emulateMedia({reducedMotion:narrow?'reduce':'no-preference'});
      await by('#canvasAgentGuideReplay').click();
      await phase('intro');
      await settle(page);
      await snap('intro-'+width);
      if (narrow) await by('.agent-tour [data-card=reference]').click();
      else await button('就用这个画面').click();
      await phase('compose');
      await settle(page);
      await snap('compose-'+width);
      await by('#canvasAgentSend').click();
      await phase('building');
      if (!narrow) { await page.waitForTimeout(1800); await snap('working'); }
      await phase('question');
      await page.waitForTimeout(700);
      await snap('question-'+width);
      await by('.agent-tour-question').click();
      await phase('review');
      await page.waitForTimeout(720);
      await snap('review-'+width);
      const script = await by('.agent-tour [data-card=script]').boundingBox();
      const cue = await by('.agent-tour-cue').boundingBox();
      assert.ok(Math.abs(cue.x-script.x-script.width-16)<2 && cue.x+cue.width<=width,'review stays beside the script');
      await button(narrow?'保留这个结局':'换成意外礼物').click();
      await phase('ready');
      await page.waitForTimeout(700);
      await snap('ready-'+width);
      await button('去看成片').click();
      await phase('screening');
      await by('.agent-tour-screening video').evaluate(video=>{video.playbackRate=4;});
      if (narrow) await button('跳过这段').click();
      await phase('closing');
      await settle(page);
      await snap('closing-'+width);
      if (narrow) {
        await button('再看一遍').click();
        await button('跳过这段').click();
        await phase('closing');
      }
      await button('开始自己的创作').click();
      assert.equal(await by('#canvasAgentInput').inputValue(),'保留在画布的草稿');
      assert.equal(await by('.flow-node').count(),original);
      console.log('Tour complete:',width);
    }
    await by('#canvasAgentGuideReplay').click();
    await button('就用这个画面').click();
    await by('#canvasAgentSend').click();
    await phase('building');
    await button('退出教程 ×').click();
    await button('回到原画布').click();
    assert.equal(await by('.agent-tour').count(),0);
    assert.equal(requests.length,0,'tutorial never sends Agent requests');
    await by('#canvasAgentInput').press('Escape');
    await addNode(page,'script');
    await centerNode(page);
    nodeId=await by('.flow-node.selected').getAttribute('data-node-id');
    const box=await by('#canvasWrap').boundingBox();
    await page.mouse.click(box.x+90,box.y+120);
    await settle(page);
    if (!await by('#canvasAgentInput').isVisible()) await by('#canvasAgentIdle').click();
    await by('#canvasAgentInput').fill('写一段开场');
    await by('#canvasAgentSend').click();
    await by('#canvasAgentActivity').waitFor();
    assert.ok(await by('#agentDrawer').isHidden());
    release();
    const flying = by('.canvas-crew-seat.is-flying');
    await flying.waitFor();
    const first = await flying.boundingBox();
    await by('.canvas-crew-seat[data-phase=waiting]:not(.is-flying) .canvas-crew-question').waitFor();
    const landed = await by('.canvas-crew-seat').boundingBox();
    assert.ok(first.y > landed.y+40,'assistant travels from the composer to the node');
    await page.waitForTimeout(4000);
    assert.ok(await by('.canvas-crew-question').getByText('主角要打开信吗？').isVisible(),'question survives the transient notice timeout');
    assert.ok(await by('#agentGuideOpen').isHidden(),'the director does not duplicate a node question');
    assert.equal(requests[0].message,'写一段开场');
    await snap('ask');
    assert.ok(await by('.canvas-crew-question').isVisible());
    await button('收起问题').click();
    await by('#agentOrb').click();
    await by('#agentDrawer .agent-ask').waitFor();
    assert.equal(await by('#agentInput').inputValue(),'保留在侧栏的草稿');
    await by('#agentCloseBtn').click();
    await by('.canvas-crew-question').waitFor();
    await settle(page);
    await snap('inline');
    const question = await by('.canvas-crew-question').boundingBox();
    assert.ok(question.x>=box.x && question.x+question.width<=box.x+box.width && question.y>=box.y && question.y+question.height<=box.y+box.height);
    await by('.canvas-crew-question').getByRole('button',{name:'留下悬念'}).click();
    await by('#agentGuideText').getByText('已按你的选择写好结局。').waitFor();
    assert.deepEqual(requests[1].resume,{toolCallId:'choice',content:'留下悬念'});
    assert.ok(await by('#agentDrawer').isHidden());
    await by('#agentGuideOpen').click();
    await by('#agentMessages').getByText('已按你的选择写好结局。').waitFor();
    await by('#agentCloseBtn').click();
    assert.ok(await by('#agentGuideOpen').isHidden());
    await by('.canvas-crew-seat').waitFor({state:'detached'});
    const originalViewport = page.viewportSize();
    await page.setViewportSize({width:1096,height:889});
    for (const [callId, answer] of [['paid','取消'],['paid-again','确认生成']]) {
      const before = requests.length;
      await by('#canvasAgentIdle').click();
      await by('#canvasAgentInput').fill(callId === 'paid' ? '准备图片' : '再次准备图片');
      await by('#canvasAgentSend').click();
      const artist = by('.canvas-crew-seat[data-role=artist][data-phase=waiting]:not(.is-flying)');
      const confirmation = artist.locator('.canvas-crew-question');
      await confirmation.getByText(/按配置计费/).waitFor();
      await confirmation.getByText('模型：fixture-image').waitFor();
      await confirmation.getByText(/^参考：/).waitFor();
      assert.equal(await artist.getAttribute('data-actor-key'),'tool:'+callId);
      assert.equal(await by('.canvas-crew-seat[data-role=artist]').count(),1);
      assert.equal(await by('.canvas-agent-scanning').count(),0);
      assert.ok(await by('#agentDrawer').isHidden() && await by('#agentGuideBubble').isHidden());
      assert.equal(await confirmation.locator('footer button:focus').count(),0);
      const bounds = await by('#canvasWrap').boundingBox(), card = await confirmation.boundingBox();
      assert.ok(card.x>=bounds.x && card.x+card.width<=bounds.x+bounds.width && card.y>=bounds.y && card.y+card.height<=(await by('#agentComposerDock').boundingBox()).y);
      if (callId === 'paid') {
        await snap('agent-approval');
        await button('收起问题').click();
        await artist.locator('[data-question-trigger]').waitFor();
        await artist.locator('.canvas-crew-avatar').click();
        await confirmation.waitFor();
        await by('#agentOrb').click();
        await by('#agentDrawer .agent-ask').last().getByText('模型：fixture-image').waitFor();
        assert.ok(await confirmation.isVisible(),'the same assistant remains available while the drawer is open');
        await by('#agentCloseBtn').click();
        await confirmation.waitFor();
      }
      assert.equal(requests.length,before+1,'viewing or reopening does not approve generation');
      // Track the same on-screen assistant through a real click and an immediate SSE response.
      const trace = await artist.evaluateHandle(el => ({done:new Promise(resolve => {
        el.addEventListener('click', () => {
          const frames = [];
          const start = performance.now();
          function sample() {
            if (!el.isConnected || performance.now()-start > 2000) {
              const dock = document.querySelector('#agentComposerDock').getBoundingClientRect();
              resolve({frames,removed:!el.isConnected,center:dock.left+dock.width/2,top:dock.top});
              return;
            }
            const rect = el.getBoundingClientRect();
            frames.push({x:rect.left+rect.width/2,y:rect.bottom});
            requestAnimationFrame(sample);
          }
          sample();
        }, {capture:true,once:true});
      })}));
      await confirmation.getByRole('button',{name:new RegExp('^'+answer)}).click();
      const {frames,removed,center,top} = await trace.evaluate(result => result.done);
      await trace.dispose();
      assert.ok(removed && frames.length>=4,answer+' returns visibly before removal');
      const firstFrame = frames[0], landing = frames.at(-1);
      assert.ok(frames.some(p=>p.y>firstFrame.y+30 && p.y<top-30),answer+' travels down the canvas');
      assert.ok(Math.abs(landing.x-center)<28 && Math.abs(landing.y-top)<40,answer+' lands just above the composer');
      await by('#agentGuideOpen').waitFor();
      assert.ok(await by('#agentDrawer').isHidden());
      assert.equal(await by('.canvas-crew-question').count(),0);
      assert.equal(requests.length,before+2);
      assert.deepEqual(requests.at(-1).resume,{toolCallId:callId,content:answer});
      await by('#agentOrb').click();
      await by('#agentMessages .agent-ask-answer').last().getByText(answer).waitFor();
      if (answer === '取消') {
        const cancelled = by('.agent-tool[data-tool-call-id=paid]');
        assert.equal(await cancelled.locator('.agent-tool-phase').innerText(),'已取消');
        assert.equal(await cancelled.evaluate(el=>el.classList.contains('is-error')),false);
      }
      await by('#agentInput:enabled').waitFor();
      await by('#agentCloseBtn').click();
    }
    await page.setViewportSize(originalViewport);
    for (const [message,targetId] of [['新建剧本','script-two'],['修改第一份剧本',nodeId]]) {
      await by('#canvasAgentIdle').click();
      await by('#canvasAgentInput').fill(message);
      await by('#canvasAgentSend').click();
      const target = by(`.flow-node[data-node-id="${targetId}"]`);
      await target.waitFor();
      const actorKey=targetId==='script-two'?'tool:new-script':'tool:edit';
      const writer = by('.canvas-crew-seat[data-actor-key="'+actorKey+'"]:not(.is-flying)');
      await writer.waitFor();
      await target.evaluate(el=>{
        const wrap=document.querySelector('#canvasWrap'), area=wrap.getBoundingClientRect(), r=el.getBoundingClientRect();
        wrap.dispatchEvent(new WheelEvent('wheel',{deltaX:r.x+r.width/2-area.x-area.width/2,deltaY:r.top-area.y-130,bubbles:true,cancelable:true}));
      });
      await settle(page);
      const card=await target.boundingBox(), actor=await writer.boundingBox();
      assert.ok(Math.abs(actor.x+actor.width-card.x-card.width)<2 && Math.abs(actor.y+48-card.y)<2, message+' follows the intended script after panning');
      if (targetId==='script-two') {
        await writer.locator('.canvas-crew-question').waitFor();
        await button('不用旁白').click();
        await by('#agentGuideOpen').waitFor();
        await by('#agentGuideDismiss').click();
      }
    }
    await by('#canvasAgentIdle').click();
    await by('#canvasAgentInput').fill('文字与连线动效验证');
    await by('#canvasAgentSend').click();
    const motionNode=by('.flow-node[data-node-id="prompt-motion"]');
    await motionNode.waitFor({state:'attached'});
    const dragCursor=by('#edgeBadgeLayer .edge-agent-drag-cursor');
    await dragCursor.waitFor({state:'attached'});
    const dragPoint=async()=>dragCursor.evaluate(el=>{const matrix=el.getScreenCTM();return{x:matrix.e,y:matrix.f};});
    await page.waitForTimeout(140);
    const dragStart=await dragPoint();
    const pathDistance=await dragCursor.evaluate(el=>{
      const matrix=el.getScreenCTM();
      const cursor={x:matrix.e,y:matrix.f};
      const line=document.querySelector('#connectionLayer .edge-group.agent-drawing .edge-path');
      const lineMatrix=line.getScreenCTM(),length=line.getTotalLength();
      let nearest=Infinity;
      for(let i=0;i<=160;i++){
        const point=line.getPointAtLength(length*i/160);
        const x=lineMatrix.a*point.x+lineMatrix.c*point.y+lineMatrix.e;
        const y=lineMatrix.b*point.x+lineMatrix.d*point.y+lineMatrix.f;
        nearest=Math.min(nearest,Math.hypot(x-cursor.x,y-cursor.y));
      }
      return nearest;
    });
    assert.ok(pathDistance<3,'the animated assistant stays on the actual drawn connection path');
    await snap('edge-drag-early');
    await snap('edge-drag-start');
    const reveal=motionNode.locator('.node-copy.canvas-agent-text-reveal');
    await reveal.waitFor({state:'visible'});
    assert.equal(await reveal.evaluate(el=>el.textContent),'冷月下，旅人穿过空巷。','new prompt text is revealed in place');
    const firstGlyphRun=await reveal.locator('.agent-text-glyph').evaluateAll(els=>els.map(el=>({text:el.textContent,animation:getComputedStyle(el).animationName,delay:parseFloat(getComputedStyle(el).getPropertyValue('--agent-text-delay'))})));
    assert.ok(firstGlyphRun.length>5,'prompt is split into individual visible glyphs');
    assert.ok(firstGlyphRun.every(glyph=>glyph.animation==='canvas-agent-glyph-pop'),'every glyph has its own pop animation');
    assert.ok(firstGlyphRun.slice(1).every((glyph,index)=>glyph.delay>firstGlyphRun[index].delay),'glyph animations start one after another');
    assert.ok(firstGlyphRun[1].delay-firstGlyphRun[0].delay>=40,'short prompt uses a clearly visible per-glyph delay');
    assert.equal(await motionNode.evaluate(el=>getComputedStyle(el).animationName),'canvas-agent-write-edge','new prompt card glows while writing');
    const promptWriter=by('.canvas-crew-seat[data-actor-key="tool:motion-prompt"]');
    await promptWriter.waitFor({state:'attached'});
    assert.equal(await promptWriter.getAttribute('data-role'),'writer','prompt creation is visibly assigned to the writing assistant');
    const animatedEdge=by('#connectionLayer .edge-group.agent-drawing');
    await animatedEdge.waitFor({state:'attached'});
    assert.match(await page.evaluate(()=>getComputedStyle(document.querySelector('#connectionLayer .edge-group.agent-drawing .edge-path')).animationName),/canvas-agent-edge-draw/,'new connection draws with a light effect');
    await animatedEdge.locator('.edge-flow-segments.agent-drawing-flow').waitFor({state:'attached'});
    const drag=await dragCursor.evaluate(el=>({source:el.dataset.sourceNode,target:el.dataset.targetNode,sourcePort:el.dataset.sourcePort,targetPort:el.dataset.targetPort,path:el.querySelector('animateMotion')?.getAttribute('path'),duration:el.querySelector('animateMotion')?.getAttribute('dur')}));
    assert.deepEqual({source:drag.source,target:drag.target,sourcePort:drag.sourcePort,targetPort:drag.targetPort},{source:nodeId,target:'prompt-motion',sourcePort:'right',targetPort:'left'},'agent drags from the source output port to the target input port');
    assert.equal(drag.path,await animatedEdge.locator('.edge-path').getAttribute('d'),'the moving cursor follows the exact connection path');
    assert.equal(drag.duration,'.9s','the drag is visibly animated before the edge settles');
    assert.equal(await dragCursor.locator('.edge-agent-drag-assistant use').getAttribute('href'),'#canvasAgentDirectorSprite','the canvas assistant, rather than a mouse pointer, carries the new line');
    assert.equal(await dragCursor.locator('.edge-agent-drag-pointer').count(),0,'the connection cue is not a generic mouse cursor');
    const endpoints=await animatedEdge.locator('.edge-path').evaluate(line=>{
      const edge=window.CanvasFlowConnections.getEdges().find(item=>item.id===line.closest('.edge-group').dataset.edgeId);
      const source=document.querySelector(`.flow-node[data-node-id="${edge.source}"] .port-right`).getBoundingClientRect();
      const target=document.querySelector(`.flow-node[data-node-id="${edge.target}"] .port-left`).getBoundingClientRect();
      const matrix=line.getScreenCTM();
      const first=line.getPointAtLength(0),last=line.getPointAtLength(line.getTotalLength());
      const start={x:matrix.a*first.x+matrix.c*first.y+matrix.e,y:matrix.b*first.x+matrix.d*first.y+matrix.f};
      const end={x:matrix.a*last.x+matrix.c*last.y+matrix.e,y:matrix.b*last.x+matrix.d*last.y+matrix.f};
      return {start:[start.x,start.y],end:[end.x,end.y],source:[source.x+source.width/2,source.y+source.height/2],target:[target.x+target.width/2,target.y+target.height/2]};
    });
    assert.ok(Math.hypot(endpoints.start[0]-endpoints.source[0],endpoints.start[1]-endpoints.source[1])<1.5,'the line begins at the source node right port: '+JSON.stringify(endpoints));
    assert.ok(Math.hypot(endpoints.end[0]-endpoints.target[0],endpoints.end[1]-endpoints.target[1])<1.5,'the line lands on the target node left port: '+JSON.stringify(endpoints));
    await page.waitForTimeout(220);
    const dragProgress=await dragPoint();
    assert.ok(Math.hypot(dragProgress.x-dragStart.x,dragProgress.y-dragStart.y)>8,'the connection cursor actually travels along the edge: '+JSON.stringify({dragStart,dragProgress,rect:await dragCursor.evaluate(el=>{const r=el.getBoundingClientRect();return{x:r.x,y:r.y,width:r.width,height:r.height};}),animation:await dragCursor.locator('animateMotion').evaluate(el=>({time:el.getCurrentTime?.(),begin:el.getAttribute('begin')}))}));
    await snap('edge-drag');
    await by(`.flow-node[data-node-id="${nodeId}"] .port-right.port-agent-drag-source`).waitFor({state:'attached'});
    await by('.flow-node[data-node-id="prompt-motion"] .port-left.port-agent-drag-target').waitFor({state:'attached'});
    const connector=by('.canvas-crew-seat[data-actor-key="tool:motion-connect"]');
    await connector.waitFor({state:'attached'});
    assert.equal(await connector.getAttribute('data-role'),'director','connecting nodes is visibly assigned to the canvas assistant');
    await by('#canvasAgentIdle').click();
    await by('#canvasAgentInput').fill('更新提示词动效验证');
    await by('#canvasAgentSend').click();
    const updatedReveal=motionNode.locator('.node-copy.canvas-agent-text-reveal');
    await updatedReveal.waitFor({state:'visible'});
    assert.equal(await updatedReveal.evaluate(el=>el.textContent),'雨停后，灯火渐亮。','updated prompt uses the same reveal effect');
    const updatedGlyphRun=await updatedReveal.locator('.agent-text-glyph').evaluateAll(els=>els.map(el=>({animation:getComputedStyle(el).animationName,delay:parseFloat(getComputedStyle(el).getPropertyValue('--agent-text-delay'))})));
    assert.ok(updatedGlyphRun.length>5 && updatedGlyphRun.every(glyph=>glyph.animation==='canvas-agent-glyph-pop'),'updated prompt also pops out one glyph at a time');
    assert.ok(updatedGlyphRun.slice(1).every((glyph,index)=>glyph.delay>updatedGlyphRun[index].delay),'updated glyph delays are staggered');
    assert.ok(updatedGlyphRun[1].delay-updatedGlyphRun[0].delay>=40,'short updated prompt keeps the visible per-glyph rhythm');
    await by('#canvasAgentIdle').click();
    await by('#canvasAgentInput').fill('创建图片提示词逐字输入');
    await by('#canvasAgentSend').click();
    const imagePromptNode=by('.flow-node[data-node-id="agent-image-prompt"]');
    await imagePromptNode.waitFor({state:'attached'});
    await by('.prompt-editor.agent-prompt-reveal').waitFor({state:'visible'});
    const promptValue='月光下的蓝发少女，缓缓回眸。';
    const promptInput=by('#promptInput');
    const promptReveal=by('#promptHighlight.agent-prompt-reveal');
    assert.equal(await imagePromptNode.evaluate(el=>el.classList.contains('selected')),true,'the media node is selected while Agent writes its prompt');
    assert.equal(await promptInput.inputValue(),promptValue,'the complete prompt is already stored in the real prompt editor');
    assert.equal(await promptReveal.evaluate(el=>el.textContent),promptValue,'the prompt editor mirror shows the revealed text');
    const promptGlyphs=await promptReveal.locator('.agent-text-glyph').evaluateAll(els=>els.map(el=>({text:el.textContent,animation:getComputedStyle(el).animationName,delay:parseFloat(getComputedStyle(el).getPropertyValue('--agent-text-delay'))})));
    assert.ok(promptGlyphs.length>8,'the real prompt editor reveals individual graphemes');
    assert.ok(promptGlyphs.every(glyph=>glyph.animation==='canvas-agent-glyph-pop'),'each editor grapheme uses the pop animation');
    assert.ok(promptGlyphs.slice(1).every((glyph,index)=>glyph.delay>promptGlyphs[index].delay),'editor glyphs pop in sequence');
    assert.equal(await promptInput.evaluate(el=>getComputedStyle(el).color),'rgba(0, 0, 0, 0)','the textarea keeps its full value under the visible animated mirror');
    await page.waitForTimeout(1500);
    assert.equal(await by('.prompt-editor.agent-prompt-reveal').count(),0,'the editor returns to normal after the typing animation');
    assert.equal(await promptInput.inputValue(),promptValue,'finishing the reveal preserves the editable prompt');
    await by('#canvasAgentIdle').click();
    await by('#canvasAgentInput').fill('协作调度测试');
    await by('#canvasAgentSend').click();
    if (await by('#agentDrawer').isHidden()) await by('#agentOrb').click();
    const teamCard=by('.agent-tool[data-tool-call-id="team-parent"]');
    await teamCard.locator('.agent-team-task[data-task-id="shots"]').waitFor({state:'attached'});
    await teamCard.locator('.agent-team-task[data-task-id="shots"]').waitFor({state:'attached'});
    assert.equal(await teamCard.locator('.agent-team-task').count(),3);
    assert.equal(await teamCard.locator('.agent-team-task[data-task-id="shots"] .agent-team-task-deps').innerText(),'依赖：look');
    assert.equal(await teamCard.locator('.agent-team-task[data-task-id="look"] .agent-team-task-status').innerText(),'已完成');
    assert.match(await teamCard.locator('.agent-team-task[data-task-id="shots"] .agent-team-task-output').innerText(),/中景建立空间/);
    const taskSeats=by('.canvas-crew-seat[data-actor-key^="task:team-parent:"]');
    await taskSeats.first().waitFor();
    assert.equal(await taskSeats.count(),3,'each delegated task has an independent canvas actor');
    await by('.canvas-crew-seat[data-actor-key="task:team-parent:look"]:not(.is-flying)').waitFor();
    await by('.canvas-crew-seat[data-actor-key="task:team-parent:light"]:not(.is-flying)').waitFor();
    await by('.canvas-crew-seat[data-actor-key="task:team-parent:shots"]:not(.is-flying)').waitFor();
    await settle(page);
    const lookActors=by('.canvas-crew-seat[data-actor-key^="task:team-parent:"][data-role="artist"]');
    assert.equal(await lookActors.count(),2,'parallel tasks keep separate identities even when they share a role');
    assert.equal(await lookActors.filter({hasText:'视觉方案'}).count(),1);
    assert.equal(await lookActors.filter({hasText:'光线方案'}).count(),1);
    const lookBox=await lookActors.filter({hasText:'视觉方案'}).boundingBox();
    const lightBox=await lookActors.filter({hasText:'光线方案'}).boundingBox();
    assert.ok(lookBox && lightBox && Math.abs(lookBox.y-lightBox.y)>24,'parallel actors receive separate landing positions');
    await lookActors.filter({hasText:'视觉方案'}).locator('.canvas-crew-avatar').click();
    await by('.canvas-crew-task-card').getByText('视觉方案').waitFor();
    await button('打开对话').click();
    await by('#agentInput:enabled').waitFor();
    await by('#agentSessionsBtn').click();
    await by('#agentSessions').waitFor({state:'visible'});
    const recoveredRow=by('.agent-session-main').filter({hasText:'协作断线恢复'});
    await recoveredRow.waitFor({state:'visible'});
    const recoveredResponse=page.waitForResponse(response=>response.url().includes('/api/agent/sessions/recovered-team'),{timeout:2500});
    await recoveredRow.click();
    await recoveredResponse;
    const recoveredCard=by('.agent-tool[data-tool-call-id="recovered-call"]');
    await recoveredCard.locator('.agent-team-task[data-task-id="next"]').waitFor({state:'attached'});
    assert.equal(await recoveredCard.locator('.agent-team-task[data-task-id="first"] .agent-team-task-output').innerText(),'接口审查已完成。');
    assert.equal(await recoveredCard.locator('.agent-team-task[data-task-id="next"] .agent-team-task-status').innerText(),'进行中');
    await by('.canvas-crew-seat').waitFor({state:'detached'});
    assert.deepEqual(errors,[]);
    console.log('Agent menu, drafts, persistent question, resume and cleanup passed.');
  } catch(error) {
    release();
    await snap('failed');
    console.error('Mock requests:',requests.map(request=>request.message));
    console.error('Drawer state:',await by('#agentDrawer').evaluate(el=>({hidden:el.hidden,text:el.innerText.slice(-1800)})).catch(()=>null));
    console.error('Canvas input:',await by('#canvasAgentInput').inputValue().catch(()=>null));
    console.error('Last phase:',await by('.agent-tour').getAttribute('data-phase',{timeout:400}).catch(()=>null));
    throw error;
  }
}).catch(error=>{console.error(error);process.exitCode=1;});
