(() => {
  'use strict';
  const endpoint = '/api/computer-control';
  const icon = {
    window:'<rect x="3" y="4" width="18" height="13" rx="2"/><path d="M8 21h8m-4-4v4"/>',
    browser:'<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M3 9h18M6 6.5h1m2 0h1"/>',
    globe:'<circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4" ry="9"/><path d="M3 12h18"/>',
    back:'<path d="m15 5-7 7 7 7"/>'
  };
  const symbol = name => '<svg viewBox="0 0 24 24" width="19" height="19" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+icon[name]+'</svg>';
  const escape = text => String(text ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  let modal = null, nextPage = 'device';

  function close() { modal?.close(); }
  function openBrowser() {
    nextPage = 'browser';
    window.CanvasFlowSettings.open('computerControl');
  }

  async function render(pane, api) {
    const page = nextPage;
    nextPage = 'device';
    const area = document.createElement('div');
    area.className = 'computer-preferences';
    pane.replaceChildren(area);
    const req = body => api(endpoint, body ? {method:'POST',body:JSON.stringify(body),throwOnError:true} : {throwOnError:true});
    let mode = page, prefs, working = false;
    const switcher = (name, key) => '<button type="button" class="settings-switch'+(prefs[key]?' is-on':'')+'" role="switch" aria-label="'+name+'" aria-checked="'+String(prefs[key])+'" data-setting="'+key+'"><span></span></button>';
    const section = (title, content) => '<section><h3>'+title+'</h3><div class="computer-cards">'+content+'</div></section>';
    const row = (image, title, detail, buttons) => '<div class="computer-row"><span class="computer-row-icon">'+image+'</span><div><strong>'+title+'</strong><p>'+detail+'</p></div><div class="computer-actions">'+buttons+'</div></div>';
    const button = (label, action, data = '') => '<button class="computer-button" type="button" data-command="'+action+'" '+data+'>'+label+'</button>';
    const chrome = '<span class="computer-chrome" aria-hidden="true"></span>';
    const errorLine = message => { const label=area.querySelector('[data-status]'); if(label) label.textContent=message || ''; };
    const list = (items, empty) => items.length ? '<ul class="computer-grants">'+items.join('')+'</ul>' : '<p class="computer-empty">'+empty+'</p>';

    function draw() {
      if (!area.isConnected) return;
      const browser = mode === 'browser';
      const heading = browser ? '浏览器权限' : '操作电脑';
      area.innerHTML = '<header class="settings-pane-head computer-heading">'+(browser ? '<button class="computer-back" type="button" data-command="back" aria-label="返回操作电脑">'+symbol('back')+'</button>':'')+
        '<div><h2 class="settings-pane-title">'+heading+'</h2><p class="settings-pane-sub">'+
        (browser ? '选择 Agent 能访问的网站和你要交给它的 Chrome 标签页。' : '授权 Agent 读取窗口、点击和输入，也可以连接你的 Chrome。')+
        '</p></div></header><p role="status" data-status class="computer-status"></p>';
      if (browser) {
        area.insertAdjacentHTML('beforeend',
          section('网站访问',
            row(symbol('globe'),'允许所有网站访问','允许 Agent 在你选择的标签页内访问公网网站。',switcher('允许所有网站访问','allSites'))) +
          section('外部浏览器',
            row(chrome,'Google Chrome',prefs.chromeSite ? '当前标签页 · '+escape(prefs.chromeSite) :
              prefs.chromeConnected ? '扩展已连接，在 Chrome 扩展中选择标签页。' : '通过 CanvasFlow 扩展连接你已有的 Chrome 标签页。',
              prefs.chromeConnected ? button('断开','disconnectChrome') : button('连接','connect'))) +
          section('已授权的网站 <small>'+prefs.sites.length+'</small>',
            '<form data-site class="computer-site-form"><label class="sr-only" for="computer-site">网站地址</label><input id="computer-site" name="site" placeholder="输入网站地址" required><button type="submit" class="computer-button">添加授权</button></form>' +
            list(prefs.sites.map(site => '<li><span>'+escape(site)+'</span>'+button('撤销','revokeSite','data-site-value="'+escape(site)+'"')+'</li>'),'尚未授权任何网站')));
      } else {
        area.insertAdjacentHTML('beforeend',
          section('控制',
            row(symbol('window'),'任意应用','开启后，可为 Agent 选择受支持的窗口。每次操作前仍会显示确认。',switcher('任意应用','anyApp')) +
            row(symbol('browser'),'浏览器','管理网站授权与 Chrome 连接。',button('管理','browser')+switcher('浏览器','browserEnabled'))) +
          section('已授权的应用 <small>'+prefs.apps.length+'</small>',
            '<div class="computer-app-tools">'+(prefs.nativeReady ?
              button('选择应用窗口','windows') : prefs.nativeAvailable ?
              button('安装 Windows 驱动','installDriver') : '<span>应用操作需要 Windows x64。</span>')+
            (prefs.activeApp ? '<span>当前窗口 · '+escape(prefs.activeApp)+'</span>'+button('清除选择','clearWindow') : '')+'</div>' +
            list(prefs.apps.map(app => '<li><span>'+escape(app.name)+'</span>'+
              button('撤销','revokeApp','data-app-path="'+escape(app.path)+'"')+'</li>'),'暂无单独授权的应用')));
      }
    }

    function showDialog(markup, heading) {
      close();
      const dialog = document.createElement('dialog');
      dialog.className = 'computer-dialog';
      dialog.setAttribute('aria-label',heading);
      dialog.innerHTML = '<form method="dialog" class="computer-dialog-close"><button aria-label="关闭">×</button></form>'+markup;
      document.body.append(dialog);
      modal = dialog;
      dialog.addEventListener('close', () => { if (modal === dialog) modal=null;dialog.remove(); }, {once:true});
      dialog.showModal();
      return dialog;
    }

    async function connect() {
      const dialog = showDialog(
        '<div class="computer-connect-head">'+chrome+'<h3>连接 Google Chrome</h3><p>安装 CanvasFlow 扩展后，选择要交给 Agent 的标签页。</p></div>'+
        '<ol class="computer-connect-steps"><li><div><strong>添加 CanvasFlow 扩展</strong><p>下载并解压，再到 Chrome 扩展程序页打开开发者模式，加载解压后的文件夹。</p></div>'+
        '<a class="computer-button" href="'+endpoint+'/extension" download>下载扩展</a></li>'+
        '<li><div><strong>完成连接</strong><p>把连接码粘贴到扩展，连接成功后选择当前标签页。</p></div><button type="button" class="computer-button" data-copy>复制连接码</button></li></ol>'+
        '<input class="computer-copy" readonly aria-label="Chrome 连接码" hidden><p class="computer-status" role="status" data-connect-state>等待扩展连接</p>', '连接 Google Chrome');
      const status = dialog.querySelector('[data-connect-state]');
      dialog.querySelector('[data-copy]').addEventListener('click',async () => {
        try {
          if (!prefs.browserEnabled) prefs = await req({action:'set',key:'browserEnabled',value:true});
          const result = await req({action:'pairChrome'});
          const field = dialog.querySelector('.computer-copy');
          field.value = 'http://127.0.0.1:'+(location.port || '80')+'|'+result.code;
          field.hidden=false;
          try {
            await navigator.clipboard.writeText(field.value);
            status.textContent='已复制连接码，5 分钟内有效。';
          } catch {
            field.select();
            status.textContent='请复制选中的连接码，5 分钟内有效。';
          }
        } catch (error) { status.textContent=error.message; }
      });
      const refresh = setInterval(async () => {
        if (!dialog.open) return;
        try {
          const state = await req();
          if (dialog.open && state.chromeConnected) {
            status.textContent='扩展已连接，可在 Chrome 中选择标签页。';
            prefs=state;
            draw();
            clearInterval(refresh);
          }
        } catch { /* Polls stop when the dialog closes. */ }
      },1500);
      dialog.addEventListener('close',()=>{clearInterval(refresh); if(area.isConnected) draw();}, {once:true});
    }

    async function chooseWindow() {
      const {windows} = await req({action:'listWindows'});
      const dialog = showDialog('<h3>选择应用窗口</h3><p>请选择此次任务要操作的窗口。</p>'+
        list(windows.map(w => '<li><span><strong>'+escape(w.title)+'</strong><small>'+escape(w.name)+'</small></span>'+
          button(prefs.anyApp?'选择':'授权并选择','authorizeWindow','data-id="'+Number(w.windowId)+'"')+'</li>'),'没有可授权的窗口。打开应用后再试。')+
        '<p role="status" class="computer-status"></p>','选择应用窗口');
      dialog.addEventListener('click',async event=>{
        const control=event.target.closest('[data-command=authorizeWindow]');
        if(!control || control.disabled)return;
        control.disabled=true;
        try {
          prefs=await req({action:prefs.anyApp?'selectWindow':'authorizeWindow',windowId:Number(control.dataset.id)});
          dialog.close();
          draw();
        } catch (error) {
          dialog.querySelector('[role=status]').textContent=error.message;
          control.disabled=false;
        }
      });
    }

    area.addEventListener('submit',async event => {
      const form=event.target.closest('[data-site]');
      if (!form) return;
      event.preventDefault();
      try { prefs=await req({action:'allowSite',site:new FormData(form).get('site')});draw(); }
      catch(error) { errorLine(error.message); }
    });
    area.addEventListener('click',async event => {
      const control=event.target.closest('[data-command],[data-setting]');
      if (!control || working) return;
      const action=control.dataset.command;
      if (action==='browser' || action==='back') {
        mode=action==='browser'?'browser':'device';
        draw();pane.scrollTop=0;
        area.querySelector(action==='browser'?'.computer-back':'[data-command=browser]')?.focus();
        return;
      }
      if (action==='connect') { void connect();return; }
      working=true;
      control.disabled=true;
      try {
        if (action==='windows') return await chooseWindow();
        if (action==='installDriver') errorLine('正在校验并安装 Windows 窗口驱动…');
        const key=control.dataset.setting;
        prefs=await req(key ? {action:'set',key,value:!prefs[key]} : {action,path:control.dataset.appPath,site:control.dataset.siteValue});
        draw();
        if (key) area.querySelector('[data-setting="'+key+'"]')?.focus();
      } catch (error) { errorLine(error.message); }
      finally { working=false;control.disabled=false; }
    });
    async function refreshBrowser() {
      if (!area.isConnected || pane.closest('.settings-backdrop')?.hidden) return;
      if (mode === 'browser' && !modal && !working && !area.querySelector('form:focus-within')) {
        try {
          const updated=await req();
          if (updated.chromeConnected!==prefs?.chromeConnected || updated.chromeSite!==prefs?.chromeSite) {
            prefs=updated;
            draw();
          }
        } catch { /* The section can be reopened if the server is restarting. */ }
      }
      setTimeout(refreshBrowser,2100);
    }
    area.innerHTML='<p class="computer-status" role="status">读取电脑操作设置…</p>';
    try { prefs=await req();draw();setTimeout(refreshBrowser,2100); }
    catch(error) {
      const status = area.querySelector('[role=status]');
      status.textContent = error.message === 'not_found'
        ? '当前本地服务版本较旧。重启 CanvasFlow 本地服务后，再打开此页面。'
        : '无法读取电脑操作设置。'+error.message;
    }
  }

  window.CanvasFlowComputerPreferences = {render, close, openBrowser};
})();

