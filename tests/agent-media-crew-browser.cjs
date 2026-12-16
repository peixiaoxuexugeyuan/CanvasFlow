'use strict';
const assert = require('node:assert/strict');
const run = require('./canvas-node-dock-geometry-browser.cjs');

run(async (page,{addNode,centerNode,settle}) => {
  const requests = [], errors = [];
  const by = selector => page.locator(selector);
  const snap = async name => {
    if (process.env.CF_CREW_SHOTS) await page.screenshot({path:process.env.CF_CREW_SHOTS+'/'+name+'.png'});
  };
  const panel = by('.canvas-crew-question');
  const drawer = by('#agentDrawer .agent-ask').last();
  const prompt = '山谷清晨，薄雾轻轻散开，远处传来火车进站的声音。';
  let source, other;
  page.on('pageerror', error => errors.push(error.message));
  page.setDefaultTimeout(8000);
  await page.route('**/api/agent/quote',route => route.fulfill({json:{quote:{canAfford:true,requiredBalance:0}}}));
  await page.route('**/api/agent/chat',async route => {
    const body = route.request().postDataJSON();
    requests.push(body);
    const id = body.resume?.toolCallId || body.message.split('\n')[0];
    const video = id === '视频', audio = id === '配乐';
    const name = video ? 'submit_video_job' : audio ? 'generate_audio' : 'ask_user';
    const args = video ? {modelId:'fixture-video',prompt,referenceTextNodeIds:[source,other]}
      : audio ? {modelId:'fixture-music',mode:'music',prompt,referenceNodeIds:[source]}
      : id === '风格' ? {question:'配乐用哪些乐器？',allowMultiple:true,options:[{label:'钢琴'},{label:'小提琴'},{label:'长笛'}]}
      : {question:'你想听到什么声音？',options:[]};
    const events = [{type:'session',sessionId:'fixture',title:'声音与镜头'}];
    if (!body.resume) {
      events.push({type:'tool_call',id,name,args},{type:'ask',name:'ask_user',toolCallId:id,...(video || audio ? {
        question:'此操作会调用模型生成内容并按配置计费，是否继续？',generationApproval:{name,args},
        options:[{label:'确认生成',description:'按当前模型配置执行生成'},{label:'取消',description:'本次不生成'}],
      } : args)});
    } else {
      const nodeId = video ? 'video-result' : 'music-result';
      const effects = video || audio ? [
        {op:'create_node',type:video?'model':'audio',nodeId,title:id,copy:prompt},
        {op:'connect_nodes',edges:[{source,target:nodeId}]},
        ...(video ? [{op:'connect_nodes',edges:[{source:other,target:nodeId}]}] : []),
        {op:video?'bind_job':'bind_audio_job',nodeId,modelId:args.modelId,mode:args.mode,jobId:'fixture-'+nodeId,status:'queued'},
      ] : [];
      events.push({type:'tool_result',id,name,ok:true,effects},{type:'finished'});
    }
    events.push({type:'done',sessionId:'fixture',awaiting:!body.resume});
    await route.fulfill({contentType:'text/event-stream',body:events.map(e=>'data: '+JSON.stringify(e)+'\n\n').join('')});
  });
  async function ask(id) {
    await by('#canvasAgentIdle').click();
    await by('#canvasAgentInput').fill(id);
    await by('#canvasAgentSend').click();
    await panel.waitFor();
    if (await by('#agentDrawer').isHidden()) await by('#agentOrb').click();
    await drawer.waitFor();
    await settle(page);
    const a=await panel.boundingBox(), b=await by('#agentDrawer').boundingBox();
    assert.ok(a.x+a.width<=b.x || b.x+b.width<=a.x || a.y+a.height<=b.y, 'drawer overlaps '+id+' question');
    assert.equal(await panel.locator('p').innerText(),await drawer.locator('.agent-ask-q').innerText());
  }
  async function check(id,content) {
    await drawer.locator('.agent-ask-answer').waitFor();
    await by('#agentInput:enabled').waitFor();
    assert.equal(await panel.count(),0);
    assert.deepEqual(requests.filter(x=>x.resume?.toolCallId===id).map(x=>x.resume.content),[content]);
    assert.equal(await drawer.locator('button:enabled, textarea').count(),0);
    await by('#agentCloseBtn').click();
  }
  try {
    await page.setViewportSize({width:1096,height:889});
    if (!await by('#agentOrb').isVisible()) await by('#newProjectBtn').click();
    await by('#agentOrb').waitFor();
    await settle(page);
    await ask('风格');
    assert.ok(await drawer.locator('.agent-send').isDisabled());
    await panel.getByText('长笛').click();
    await drawer.getByText('钢琴').click();
    assert.equal(await drawer.locator('[aria-pressed=true]').count(),2);
    await panel.getByRole('button',{name:'收起问题'}).click();
    await by('.canvas-crew-seat[data-phase=waiting] .canvas-crew-avatar').click();
    assert.equal(await panel.locator('[aria-pressed=true]').count(),2);
    assert.equal(requests.length,1);
    await snap('choices');
    await drawer.locator('.agent-send').click();
    await check('风格','钢琴、长笛');
    await ask('回答');
    await drawer.locator('textarea').fill('远处');
    assert.equal(await panel.locator('textarea').inputValue(),'远处');
    await panel.locator('textarea').press('End');
    await panel.locator('textarea').press('Shift+Enter');
    await panel.locator('textarea').pressSequentially('ABC');
    assert.equal(await drawer.locator('textarea').inputValue(),'远处\nABC');
    await panel.locator('textarea').press('Enter');
    await check('回答','远处\nABC');
    await page.setViewportSize({width:1440,height:960});
    await addNode(page,'prompt');
    source=await by('.flow-node.selected').getAttribute('data-node-id');
    await addNode(page,'prompt');
    await centerNode(page);
    other=await by('.flow-node.selected').getAttribute('data-node-id');
    for(const [id,role,sprite,n] of [['视频','camera','Camera',2],['配乐','audio','Audio',1]]) {
      await ask(id);
      const actor=by('.canvas-crew-seat[data-phase=waiting][data-role='+role+']');
      await actor.waitFor();
      await panel.getByText(/^参考：/).waitFor();
      await snap(role);
      await (n===2 ? drawer : panel).getByText('确认生成').click();
      await by('.canvas-crew-seat[data-phase=returning][data-role='+role+']').waitFor({state:'attached'});
      await by('.edge-agent-drag-cursor').first().waitFor({state:'attached'});
      const avatars=await by('.edge-agent-drag-assistant use').evaluateAll(els=>els.map(el=>el.getAttribute('href')));
      assert.deepEqual(avatars,Array(n).fill('#canvasAgent'+sprite+'Sprite'));
      assert.equal(await by('.port-right.port-agent-drag-source').count(),n);
      assert.equal(await by('.flow-node.selected .port-left.port-agent-drag-target').count(),1);
      assert.equal(await by('.flow-node.selected').getAttribute('data-media-prompt'),prompt);
      assert.equal(await by('#promptInput').inputValue(),prompt);
      assert.ok(await by('#promptHighlight.agent-prompt-reveal .agent-text-glyph').count()>2);
      // Force a real SVG rebuild mid-drag. Both the glowing stroke and its carrier
      // should retain their progress instead of jumping back to the source port.
      const progress = await page.evaluate(async () => {
        function sample() {
          const path = document.querySelector('.edge-group.agent-drawing .edge-path');
          const cursor = document.querySelector('.edge-agent-drag-cursor');
          const matrix = cursor.getScreenCTM();
          const start = path.getPointAtLength(0).matrixTransform(path.getScreenCTM());
          return {distance:Math.hypot(matrix.e-start.x,matrix.f-start.y),
            drawn:1-parseFloat(getComputedStyle(path).strokeDashoffset)};
        }
        const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
        let before = sample();
        while (before.drawn < .2) { await frame(); before = sample(); }
        window.CanvasFlowConnections.draw();
        await frame();
        return {before,after:sample()};
      });
      assert.ok(progress.after.drawn >= progress.before.drawn - .06, JSON.stringify(progress));
      assert.ok(progress.after.distance > 5 && progress.after.distance >= progress.before.distance * .7, JSON.stringify(progress));
      await snap(role+'-drag');
      await check(id,'确认生成');
      await by('.edge-agent-drag-cursor').first().waitFor({state:'detached'});
    }
    assert.deepEqual(errors,[]);
    console.log('Dual questions, multi-select, text, video and music approvals, prompts and connections passed.');
  } catch(error) {
    await snap('failed');
    console.error(errors, requests.map(r=>r.resume||r.message));
    throw error;
  }
}).catch(error=>{console.error(error);process.exitCode=1;});
