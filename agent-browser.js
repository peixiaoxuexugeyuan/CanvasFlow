(() => {
  'use strict';
  const panel = document.querySelector('#agentBrowserPanel');
  const toggle = document.querySelector('#agentBrowserBtn');
  const canvas = document.querySelector('#canvasWrap');
  const splitter = document.querySelector('#agentBrowserSplitter');
  const drawer = document.querySelector('#agentDrawer');
  const dockSplitter = document.querySelector('#agentDockSplitter');
  if (!panel || !toggle || !canvas || !splitter || !drawer || !dockSplitter) return;
  const workspace = canvas.parentElement;
  const body = document.body;
  const narrow = matchMedia('(max-width:799px)');

  const desktop = window.CanvasFlowDesktop;
  const native = typeof desktop?.browserCommand === 'function';
  const content = panel.querySelector('.agent-browser-content');
  const tabsBar = panel.querySelector('[role=tablist]');
  const address = panel.querySelector('[data-address]');
  const start = panel.querySelector('.agent-browser-start');
  const status = panel.querySelector('[role=status]');
  const webTools = panel.querySelector('.agent-browser-web-tools');
  const external = panel.querySelector('[data-external]');
  const tabs = new Map();
  const maxTabs = 8;
  const tabIcon = '<svg viewBox="0 0 24 24" class="agent-browser-tab-icon" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><ellipse cx="12" cy="12" rx="3.8" ry="8.5"/><path d="M3.5 12h17"/></svg>';
  const closeIcon = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m7 7 10 10M17 7 7 17"/></svg>';
  const docked = () => body.classList.contains('agent-canvas-docked');
  let serial = 0, active = 0, layoutFrame, resizing = false;

  function paneResizer(handle, pane, storageKey, cssWidth) {
    const direction = handle === dockSplitter ? 1 : -1;
    let preferred = 0, lower = 296, upper = 720, drag;
    try {
      const saved = Number(localStorage.getItem(storageKey));
      if (Number.isFinite(saved) && saved > 0) preferred = saved;
    } catch {}

    function resize(width, save) {
      preferred = width ? Math.round(Math.min(upper, Math.max(lower, width))) : 0;
      syncGeometry();
      if (save) {
        try { localStorage.setItem(storageKey, String(preferred)); } catch {}
      }
    }

    handle.addEventListener('pointerdown', event => {
      if (event.button !== 0 || resizing || narrow.matches) return;
      drag = {id:event.pointerId, x:event.clientX, width:pane.getBoundingClientRect().width};
      handle.setPointerCapture(event.pointerId);
      resizing = true;
      body.classList.add('canvas-side-resizing');
      handle.classList.add('is-dragging');
      command('hide');
    });
    handle.addEventListener('pointermove', event => {
      if (drag?.id === event.pointerId) resize(drag.width + (event.clientX - drag.x) * direction, false);
    });
    handle.addEventListener('lostpointercapture', () => {
      if (!drag) return;
      drag = null;
      resizing = false;
      body.classList.remove('canvas-side-resizing');
      handle.classList.remove('is-dragging');
      resize(preferred, true);
    });
    handle.addEventListener('dblclick', () => resize(0, true));
    handle.addEventListener('keydown', event => {
      const width = pane.getBoundingClientRect().width;
      const step = event.shiftKey ? 48 : 16;
      const target = {ArrowLeft:width - step * direction, ArrowRight:width + step * direction, Home:lower, End:upper}[event.key];
      if (!Number.isFinite(target)) return;
      event.preventDefault();
      resize(target, true);
    });

    return (min, max, fallback) => {
      lower = min;
      upper = Math.max(min, Math.min(720, max));
      const width = Math.min(upper, Math.max(lower, preferred || fallback));
      body.style.setProperty(cssWidth, width + 'px');
      handle.setAttribute('aria-valuemin', String(lower));
      handle.setAttribute('aria-valuemax', String(upper));
      handle.setAttribute('aria-valuenow', String(width));
      handle.setAttribute('aria-valuetext', width + ' 像素');
      return width;
    };
  }

  const applyAgentWidth = paneResizer(dockSplitter, drawer, 'canvasflow:agent-docked-width', '--agent-dock-preferred');
  const applyBrowserWidth = paneResizer(splitter, panel, 'canvasflow:agent-browser-width', '--agent-browser-preferred');

  function syncGeometry() {
    const agentOpen = docked();
    const browserOpen = !panel.hidden;
    dockSplitter.hidden = !agentOpen;
    if (!agentOpen && !browserOpen) return;
    const panes = Number(agentOpen) + Number(browserOpen);
    const min = Math.max(220, Math.min(296, Math.floor(workspace.clientWidth / (panes + 1))));
    const available = Math.max(min * panes, workspace.clientWidth - 330 - 6 * panes);
    const agentDefault = Math.min(474, Math.max(336, Math.round(workspace.clientWidth * .4)));
    const browserDefault = Math.min(460, Math.max(320, Math.round(innerWidth * .32)));
    const agentWidth = agentOpen ? applyAgentWidth(min, available - (browserOpen ? min : 0), agentDefault) : 0;
    if (browserOpen) applyBrowserWidth(min, available - agentWidth, browserDefault);
    body.style.setProperty('--agent-side-top', Math.max(0, canvas.getBoundingClientRect().top) + 'px');
    body.style.setProperty('--agent-dock-left', Math.max(0, workspace.getBoundingClientRect().left) + 'px');
    layout();
  }

  function targetURL(value) {
    const text = value.trim();
    if (!text) return '';
    if (!/\s/.test(text) && (/^[\w-]+\.[^\s]+/.test(text) || /^https?:/i.test(text))) {
      try {
        const url = new URL(/^https?:/i.test(text) ? text : 'https://' + text);
        if (!['https:', 'http:'].includes(url.protocol) || url.origin === location.origin ||
            url.username || url.password || /^(?:localhost|127\.|0\.|0x|\[)/i.test(url.hostname)) return '';
        return url.href;
      } catch { return ''; }
    }
    if (/^[a-z][a-z\d+.-]*:/i.test(text)) return '';
    return 'https://www.google.com/search?q=' + encodeURIComponent(text);
  }

  function command(action, data = {}) {
    if (!native) return;
    desktop.browserCommand({action, tab:active, ...data}).catch(() => {
      status.textContent = '无法打开这个网页。';
    });
  }

  function layout() {
    cancelAnimationFrame(layoutFrame);
    layoutFrame = requestAnimationFrame(() => {
      if (panel.hidden || !native || resizing) return;
      const {x, y, width, height} = content.getBoundingClientRect();
      if (!tabs.get(active)?.url || !document.querySelector('#settingsBackdrop')?.hidden ||
          document.querySelector('dialog[open]')) return command('hide');
      command('show', {bounds:{x, y, width, height}});
    });
  }

  function update() {
    const tab = tabs.get(active);
    if (!tab) return;
    if (document.activeElement !== address || !address.value) address.value = tab.url;
    start.hidden = !!tab.url;
    status.textContent = tab.error || '';
    panel.querySelector('[data-back]').disabled = native ? !tab.back : tab.index <= 0;
    panel.querySelector('[data-forward]').disabled = native ? !tab.forward : tab.index >= tab.history.length - 1;
    panel.querySelector('[data-reload]').disabled = !tab.url;
    webTools.hidden = native || !tab.url;
    if (tab.url) external.href = tab.url;
    for (const item of tabs.values()) {
      item.button.setAttribute('aria-selected', String(tab === item));
      item.label.textContent = item.title || (item.url ? new URL(item.url).hostname : '新标签页');
      item.button.title = item.label.textContent;
      if (item.frame) item.frame.hidden = item !== tab;
    }
    layout();
  }

  function select(id) {
    active = id;
    address.value = tabs.get(id).url;
    command('hide');
    update();
  }

  function addTab() {
    if (tabs.size >= maxTabs) return;
    const id = ++serial;
    const cell = document.createElement('span');
    cell.className = 'agent-browser-tab';
    const button = document.createElement('button');
    button.type = 'button';
    button.setAttribute('role', 'tab');
    button.addEventListener('click', () => select(id));
    const label = document.createElement('span');
    label.className = 'agent-browser-tab-title';
    button.innerHTML = tabIcon;
    button.append(label);
    const close = document.createElement('button');
    close.type = 'button';
    close.className = 'agent-browser-tab-close';
    close.innerHTML = closeIcon;
    close.setAttribute('aria-label', '关闭标签页');
    close.addEventListener('click', () => {
      command('close', {tab:id});
      tabs.get(id).frame?.remove();
      tabs.delete(id);
      cell.remove();
      if (!tabs.size) addTab();
      else if (id === active) select(Array.from(tabs.keys()).at(-1));
      panel.querySelector('[data-new]').disabled = tabs.size >= maxTabs;
    });
    cell.append(button, close);
    tabsBar.append(cell);
    tabs.set(id, {button, label, url:'', title:'', history:[], index:-1});
    panel.querySelector('[data-new]').disabled = tabs.size >= maxTabs;
    select(id);
    address.focus();
  }

  function openWebTab(tab, url) {
    tab.url = url;
    tab.title = '';
    if (!tab.frame) {
      const frame = document.createElement('iframe');
      frame.title = '网页内容';
      frame.sandbox = 'allow-forms allow-scripts';
      frame.referrerPolicy = 'no-referrer';
      content.append(frame);
      tab.frame = frame;
    }
    tab.frame.src = url;
  }

  function navigate(value) {
    const url = targetURL(value);
    if (!url) {
      status.textContent = '请输入有效的网址或搜索词。';
      return;
    }
    const tab = tabs.get(active);
    tab.error = '';
    if (native) {
      tab.url = url;
      tab.title = '';
      command('navigate', {url});
    } else {
      tab.history.splice(tab.index + 1, Infinity, url);
      tab.index++;
      openWebTab(tab, url);
    }
    address.value = url;
    update();
  }

  function step(action, offset) {
    const tab = tabs.get(active);
    if (native) command(action);
    else if (tab.history[tab.index + offset]) {
      tab.index += offset;
      openWebTab(tab, tab.history[tab.index]);
      address.value = tab.url;
      update();
    }
  }

  function setOpen(open) {
    panel.hidden = splitter.hidden = !open;
    body.classList.toggle('agent-browser-open', open);
    toggle.setAttribute('aria-expanded', String(open));
    toggle.title = open ? '收起浏览器' : '显示浏览器';
    toggle.setAttribute('aria-label', toggle.title);
    if (open) {
      if (!tabs.size) addTab();
      address.focus();
    } else {
      command('hide');
      toggle.focus();
    }
    syncGeometry();
  }

  toggle.addEventListener('click', () => setOpen(panel.hidden));
  panel.querySelector('[data-close]').addEventListener('click', () => setOpen(false));
  panel.querySelector('[data-new]').addEventListener('click', addTab);
  panel.querySelector('[data-back]').addEventListener('click', () => step('back', -1));
  panel.querySelector('[data-forward]').addEventListener('click', () => step('forward', 1));
  panel.querySelector('[data-reload]').addEventListener('click', () => step('reload', 0));
  for (const form of panel.querySelectorAll('form')) {
    form.addEventListener('submit', event => {
      event.preventDefault();
      navigate(new FormData(form).get('location') || '');
    });
  }
  desktop?.onBrowserState?.(next => {
    const tab = tabs.get(next.tab);
    if (!tab) return;
    if (next.url) tab.url = next.url;
    Object.assign(tab, {title:next.title, error:next.error, back:next.back, forward:next.forward});
    update();
  });
  new ResizeObserver(layout).observe(content);
  const geometryObserver = new ResizeObserver(syncGeometry);
  geometryObserver.observe(workspace);
  window.addEventListener('resize', syncGeometry);
  let wasDocked = docked();
  new MutationObserver(() => {
    if (wasDocked === docked()) return;
    wasDocked = docked();
    syncGeometry();
  }).observe(body, {attributes:true, attributeFilter:['class']});
  syncGeometry();
  const checkOverlays = new MutationObserver(layout);
  checkOverlays.observe(document.querySelector('#settingsBackdrop'), {attributes:true, attributeFilter:['hidden']});
  checkOverlays.observe(document.body, {childList:true});
  document.addEventListener('close', layout, true);
  window.CanvasFlowAgentBrowser = {open: () => setOpen(true)};
})();

