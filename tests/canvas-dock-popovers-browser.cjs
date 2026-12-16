const assert = require('node:assert/strict');

const menus = {
  image: [['#t2iModelSelectBtn','#choiceMenu'], ['#imageAspectSelectBtn','.image-settings-popover'], ['#dockToolboxBtn','#imageToolboxMenu']],
  model: [['#modelSelectBtn','#choiceMenu'], ['#referenceModeSelectBtn','#choiceMenu'], ['#videoSpecSelectBtn','.video-spec-popover']],
  audio: [['#audioModelSelectBtn','#choiceMenu'], ['#audioSpecSelectBtn','.audio-spec-popover']],
  prompt: [['#textModelSelectBtn','.script-popover--menu']],
  script: [['#scriptReferenceBtn','#dockToolMenu']],
  director: [['[data-director-model]','#choiceMenu']]
};

async function frames(page) {
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
}

async function checkChrome(page, type) {
  const root = page.locator('html'), wasLight = await root.evaluate(el => el.classList.contains('light'));
  async function theme(light) {
    if (await root.evaluate(el => el.classList.contains('light')) !== light) await page.locator('#themeToggleBtn').click();
  }
  try {
    for (const light of [true,false]) {
      await theme(light);
      const buttons = page.locator('#promptDock .dock-icon-plain:visible,#sidebarToggle:visible');
      for (const button of await buttons.all()) {
        const style = await button.evaluate(el => {
          const css = getComputedStyle(el);
          return [css.borderTopWidth,css.backgroundColor,css.boxShadow];
        });
        assert.deepEqual(style,['0px','rgba(0, 0, 0, 0)','none']);
      }
      const send = page.locator('#promptDock .dock-send:visible');
      assert.equal(await send.textContent(),'↑');
      const style = await send.evaluate(el => {
        const css = getComputedStyle(el);
        return [css.width,css.height,css.borderRadius];
      });
      assert.deepEqual(style,['32px','32px','12px']);
      if (['image','prompt'].includes(type)) {
        const input = page.locator('#promptInput');
        const colors = () => send.evaluate(el => {
          el.getAnimations().forEach(animation => animation.finish());
          const css = getComputedStyle(el);
          return [css.backgroundColor,css.color];
        });
        assert.ok(await send.isDisabled(),type+' starts disabled with an empty prompt');
        const inactiveColors = light ? ['rgb(231, 229, 228)','rgb(104, 100, 96)'] : ['rgb(146, 146, 146)','rgb(32, 32, 32)'];
        assert.deepEqual(await colors(),inactiveColors,type+' uses the shared disabled arrow colors');
        await input.fill('生成一个雪夜车站');
        assert.ok(await send.isEnabled());
        assert.notDeepEqual(await colors(),inactiveColors);
        await input.fill('   ');
        assert.ok(await send.isDisabled(),'whitespace cannot be submitted');
        await input.fill('');
      }
    }
  } finally { await theme(wasLight); }
}

async function measure(page, anchor, panel) {
  const [a,p] = await Promise.all([anchor.boundingBox(),panel.boundingBox()]);
  assert.ok(a && p, 'visible trigger and panel');
  const size = page.viewportSize();
  assert.ok(p.x>=0 && p.y>=0 && p.x+p.width<=size.width+1 && p.y+p.height<=size.height+1,'fits viewport');
  assert.ok(p.y+p.height<=a.y+1 || p.y>=a.y+a.height-1,'button remains reachable');
  return {a,p};
}

module.exports = async function checkDockPopovers(page,type) {
  await checkChrome(page,type);
  if (type === 'director') {
    await page.locator('#sidebarToggle').click();
    const reveal = page.locator('#sidebarRevealBtn');
    await reveal.waitFor();
    assert.equal(await reveal.evaluate(el => getComputedStyle(el).borderTopWidth),'0px');
    await reveal.click();
    await page.locator('#sidebarToggle[aria-expanded="true"]').waitFor();
    await page.evaluate(() => Promise.all(document.querySelector('.sidebar').getAnimations().map(a => a.finished)));
  }
  for (const [trigger,menu] of menus[type] || []) {
    const anchor = page.locator(trigger), panel = page.locator(menu);
    await anchor.click();
    await panel.waitFor();
    await frames(page);
    const before = await measure(page,anchor,panel);
    await page.locator('#canvasWrap').evaluate(el => el.dispatchEvent(new WheelEvent('wheel',{deltaX:42,bubbles:true,cancelable:true})));
    await frames(page);
    const after = await measure(page,anchor,panel);
    assert.ok(Math.abs(after.a.x-before.a.x)>10, trigger+' actually moved');
    assert.ok(Math.abs((after.a.x-before.a.x)-(after.p.x-before.p.x))<=1,trigger+' follows canvas pan');
    await anchor.click();
    await panel.waitFor({state:'hidden'});
    assert.equal(await anchor.getAttribute('aria-expanded'),'false');
    await page.locator('#canvasWrap').evaluate(el => el.dispatchEvent(new WheelEvent('wheel',{deltaX:-42,bubbles:true,cancelable:true})));
    await frames(page);
  }
  if(type === 'audio') {
    const anchor=page.locator('#audioModelSelectBtn'), panel=page.locator('#choiceMenu');
    let resumed, received;
    const gate=new Promise(resolve => { resumed=resolve; });
    const arrival=new Promise(resolve => { received=resolve; });
    const pattern='**/api/ai/models';
    await page.route(pattern,async route => { received(); await gate; await route.continue(); });
    try {
      await anchor.click(); await arrival;
      const response=page.waitForResponse(r => new URL(r.url()).pathname==='/api/ai/models');
      await anchor.click(); resumed(); await response; await frames(page);
      assert.equal(await panel.isVisible(),false,'late registry response cannot reopen a closed menu');
    } finally { resumed(); await page.unroute(pattern); }
    await anchor.click(); await panel.waitFor();
    const rect=await page.locator('.flow-node.selected').boundingBox();
    const before=await measure(page,anchor,panel);
    await page.mouse.move(rect.x+12,rect.y+rect.height/2); await page.mouse.down();
    await page.mouse.move(rect.x+72,rect.y+rect.height/2+30,{steps:6});
    await frames(page); await page.mouse.up(); await frames(page);
    const after=await measure(page,anchor,panel);
    assert.ok(Math.abs(after.p.x-before.p.x)>30,'audio menu follows a real node drag and stays open after release');
    const zoom = page.locator('#zoomLabel');
    await zoom.dispatchEvent('wheel',{deltaY:-120,bubbles:true,cancelable:true});
    await frames(page);
    const zoomed=await measure(page,anchor,panel);
    assert.ok(Math.abs(zoomed.a.x-after.a.x)>3 && Math.abs(zoomed.a.x-zoomed.p.x)<=1,'menu tracks its button during zoom');
    await zoom.dispatchEvent('wheel',{deltaY:120,bubbles:true,cancelable:true});
    await page.keyboard.press('Escape'); await panel.waitFor({state:'hidden'});

    await page.locator('[data-audio-tool="voice-design"]').click();
    const method=page.locator('#audioDesignMethod'), parameters=page.locator('#audioParameterMenu');
    await method.click(); await parameters.waitFor(); await method.click(); await parameters.waitFor({state:'hidden'});
    await page.locator('[data-audio-tool="speech"]').click();
    await page.locator('#dockExpandEditBtn').click();
    await anchor.click(); await panel.waitFor();
    await measure(page,anchor,panel);
    await page.locator('#audioSpecSelectBtn').click();
    await panel.waitFor({state:'hidden'}); await page.locator('.audio-spec-popover').waitFor();
    await page.keyboard.press('Escape');
    await page.locator('.audio-spec-popover').waitFor({state:'hidden'});
    assert.ok(await page.locator('#promptDock.is-expanded').count(),'Escape closes the menu first');
    await page.locator('#dockExpandEditBtn').click();
  }
};
