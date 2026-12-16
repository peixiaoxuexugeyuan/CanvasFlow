const assert = require('node:assert/strict');

module.exports = async function checkDirectorTheme(page) {
  const modal=page.locator('.director-modal.dt-unified');
  const projectMenu=modal.locator('.pv-project-menu');
  const menuToggle=projectMenu.locator('summary');
  const theme=projectMenu.getByRole('button',{name:'切换深浅主题'});
  const sceneColors=()=>page.evaluate(()=>{
    const {project,scene}=window.__poseDebug.S;
    return [project.scene.backgroundColor,project.scene.groundColor,scene.background?.getHex?.()];
  });
  const original=await sceneColors();
  const cameraCapture=()=>page.evaluate(async()=>{
    const previous=window.CanvasFlowDirectorSnapshot;
    try{
      return await new Promise(resolve=>{
        window.CanvasFlowDirectorSnapshot=({dataUrl})=>resolve(dataUrl);
        document.querySelector('[data-dock-shot]').click();
      });
    }finally{window.CanvasFlowDirectorSnapshot=previous;}
  });
  const darkShot=await cameraCapture();
  async function switchTheme(){
    if(!await projectMenu.evaluate(e=>e.open)) await menuToggle.click();
    await theme.click();
  }
  async function checkPromptFocus(){
    const input=modal.locator('[data-dock-prompt]');
    async function checkInnerEdges(){
      const edges=await input.evaluate(el=>{
        const css=getComputedStyle(el);
        return [el===document.activeElement, el.form.matches(':focus-within'), css.outlineStyle,
          css.borderTopWidth, css.borderRightWidth, css.borderBottomWidth, css.borderLeftWidth, css.boxShadow];
      });
      assert.deepEqual(edges,[true,true,'none','0px','0px','0px','0px','none']);
    }
    await input.click();
    await checkInnerEdges();
    await input.press('Shift+Tab');
    await page.keyboard.press('Tab');
    await checkInnerEdges();
  }
  async function checkText(locator,light){
    const colors=await locator.evaluate(el=>{
      const rgb=s=>s.match(/[\d.]+/g).map(Number);
      const luminance=c=>c.slice(0,3).map(n=>n/255).map(n=>n<=.04045?n/12.92:((n+.055)/1.055)**2.4)
        .reduce((sum,n,i)=>sum+n*[.2126,.7152,.0722][i],0);
      let cur=el,bg;
      while(cur){bg=rgb(getComputedStyle(cur).backgroundColor);if(bg.length===3||bg[3]>.6)break;cur=cur.parentElement;}
      const front=luminance(rgb(getComputedStyle(el).color)),back=luminance(bg);
      return {front,back,ratio:(Math.max(front,back)+.05)/(Math.min(front,back)+.05)};
    });
    const label=String(locator)+' '+JSON.stringify(colors);
    assert.equal(colors.back>0.5,light,label);
    assert.ok(colors.ratio>=4.5,label);
  }
  await switchTheme();
  try {
    assert.equal(await page.evaluate(()=>localStorage.getItem('canvasflow-theme')),'light');
    assert.equal((await cameraCapture())===darkShot,true,'the theme must not affect the rendered scene capture');
    await checkText(theme,true);
    await menuToggle.click();
    for(const selector of ['.pv-header-right [data-pv-assets]','.pv-project-menu [data-pv-title]','.director-sidebar-right .director-panel-title',
      '.director-timeline-toolbar button:not(:disabled)','.pv-camera-preview header .pv-choice-trigger']) {
      await checkText(modal.locator(selector).first(),true);
    }
    await modal.locator('.pv-export-menu summary').click();
    await checkText(modal.locator('.pv-export-card h3'),true);
    await modal.locator('.pv-export-menu summary').click();
    await modal.locator('[data-pv-assets]').click();
    await checkText(modal.locator('.pv-assets header'),true);
    await checkText(modal.locator('[data-pv-object]').first(),true);
    await modal.locator('.pv-add-assets').click();
    const library=modal.getByRole('dialog',{name:'添加资产'});
    await checkText(library.getByRole('tab',{selected:true}),true);
    await checkText(library.getByRole('searchbox'),true);
    await library.locator('[data-asset-close]').click();
    await modal.locator('[data-pv-assets]').click();
    const input=modal.locator('[data-dock-prompt]');
    await checkPromptFocus();
    await input.fill('@');
    const option=modal.locator('.director-mention-list [role=option]').first();
    await option.waitFor();
    await checkText(input,true);
    await checkText(option,true);
    await input.press('Escape');await input.fill('');
    await menuToggle.focus();await menuToggle.press('Enter');await menuToggle.press('Tab');
    assert.equal(await page.locator(':focus').evaluate(el=>getComputedStyle(el).outlineStyle),'solid');
    assert.deepEqual(await sceneColors(),original);
  } finally {
    await switchTheme();
    await checkText(theme,false);
    await menuToggle.click();
    assert.equal(await page.evaluate(()=>localStorage.getItem('canvasflow-theme')),'dark');
    await checkPromptFocus();
  }

  await modal.locator('[data-dt-sbrail="addchar"]').click();
  await modal.locator('[data-dt-addcrowd]').click();
  await modal.locator('[data-crowd-confirm]').click();
  const group=modal.locator('#dtObjectTree .dt-tree-object-group');
  const header=group.locator('[data-dt-group-toggle]');
  const toggle=header.locator('.dt-tree-collapse');
  const members=group.locator('.dt-tree-children .dt-tree-row');
  const member=members.first();
  await member.waitFor();
  const expanded=async open=>{
    assert.equal(await toggle.getAttribute('aria-expanded'),String(open));
    assert.equal(await members.count(),open?9:0);
  };
  const colorDot=()=>member.locator('.dt-tree-dot').evaluate(el=>getComputedStyle(el).backgroundColor);
  const originalDot=await colorDot();
  for(const light of [false,true]){
    if(light){await switchTheme();await menuToggle.click();}
    await expanded(true);
    await checkText(header.locator('.dt-tree-name'),light);
    await checkText(modal.locator('.dt-group-summary'),light);
    await checkText(member.locator('.dt-tree-name'),light);
    await checkText(member.locator('.dt-tree-icon'),light);
    await member.hover();
    await checkText(member.locator('.dt-tree-name'),light);
    await member.locator('.dt-tree-name').click();
    assert.ok(await member.evaluate(el=>el.classList.contains('is-selected')));
    await header.hover();
    await checkText(member.locator('.dt-tree-name'),light);
    assert.equal(await colorDot(),originalDot);

    await header.locator('.dt-tree-name').click();
    await expanded(false);
    assert.ok(await header.evaluate(el=>el.classList.contains('is-selected')));
    await header.locator('.dt-tree-icon').click();
    await expanded(true);
    await header.click({position:{x:2,y:3}});
    await expanded(false);
    await toggle.press('Enter');
    await expanded(true);
    assert.ok(await toggle.evaluate(el=>document.activeElement===el));
    for(const action of ['visible','lock']){
      const flag=header.locator('[data-dt-'+action+']');
      await header.hover();await flag.click();
      await expanded(true);
      await header.hover();await flag.click();
    }
  }
  await toggle.press('Space');
  await expanded(false);
  const search=modal.locator('#dtTreeSearch');
  await search.fill('群众');
  await expanded(true);
  await header.locator('.dt-tree-name').click();
  await expanded(false);
  await search.fill('');
  await expanded(false);
  await header.click({button:'right'});
  const context=modal.getByRole('menu',{name:/场景操作$/});
  await context.waitFor();
  await expanded(false);
  assert.equal(await context.getByRole('menuitem',{name:'打组'}).isDisabled(),true);
  assert.equal(await context.getByRole('menuitem',{name:'创建副本'}).isDisabled(),true);
  await context.getByRole('menuitem',{name:'隐藏',exact:true}).click();
  await header.click({button:'right'});
  await context.getByRole('menuitem',{name:'显示',exact:true}).click();
  await header.click({button:'right'});
  await context.getByRole('menuitem',{name:'锁定',exact:true}).click();
  await header.click({button:'right'});
  assert.equal(await context.getByRole('menuitem',{name:'删除',exact:true}).isDisabled(),true);
  await context.getByRole('menuitem',{name:'解锁',exact:true}).click();
  await modal.getByRole('button',{name:'删除群众分组'}).click();
  await group.waitFor({state:'detached'});

  await modal.locator('[data-dt-sbrail="addchar"]').click();
  await modal.locator('[data-dt-addcrowd]').click();
  await modal.getByRole('spinbutton',{name:'行数'}).fill('1');
  await modal.getByRole('spinbutton',{name:'列数'}).fill('1');
  await modal.locator('[data-crowd-confirm]').click();
  await member.locator('.dt-tree-name').click();
  await modal.getByRole('button',{name:'删除对象',exact:true}).click();
  await header.locator('.dt-tree-name').click();
  assert.match(await modal.locator('.dt-group-summary').innerText(),/^0 个独立角色/);
  await page.keyboard.press('Delete');
  await group.waitFor({state:'detached'});
  await page.keyboard.press('Control+z');
  await group.waitFor();
  await header.click({button:'right'});
  await context.getByRole('menuitem',{name:'删除',exact:true}).click();
  await group.waitFor({state:'detached'});
  await switchTheme();await menuToggle.click();
};
