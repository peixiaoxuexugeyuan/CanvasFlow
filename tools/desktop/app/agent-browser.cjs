'use strict';
const {WebContentsView, ipcMain, session} = require('electron');

function browserURL(value, appOrigin) {
  if (typeof value !== 'string' || value.length > 4096) return '';
  try {
    const url = new URL(value);
    if (!['http:', 'https:'].includes(url.protocol) || url.origin === appOrigin ||
        url.username || url.password || /^(?:localhost|127\.|0\.|0x|\[)/i.test(url.hostname)) return '';
    return url.href;
  } catch { return ''; }
}

function registerAgentBrowser(getWindow, validSender, getOrigin) {
  const tabs = new Map();
  let attached;
  let observedWindow;
  const partition = 'canvasflow-agent-browser';
  let configured = false;

  function hide() {
    attached?.setVisible(false);
    attached = undefined;
  }

  function clear(window) {
    hide();
    for (const view of tabs.values()) {
      if (!window.isDestroyed()) window.contentView.removeChildView(view);
      if (!view.webContents.isDestroyed()) view.webContents.close();
    }
    tabs.clear();
  }

  function create(window, tab) {
    if (!configured) {
      const isolated = session.fromPartition(partition);
      isolated.setPermissionRequestHandler((_sender, _permission, respond) => respond(false));
      isolated.setPermissionCheckHandler(() => false);
      isolated.on('will-download', event => event.preventDefault());
      configured = true;
    }
    const view = new WebContentsView({webPreferences:{
      partition, sandbox:true, contextIsolation:true, nodeIntegration:false, webSecurity:true,
      webviewTag:false, navigateOnDragDrop:false
    }});
    view.setVisible(false);
    window.contentView.addChildView(view);
    tabs.set(tab, view);
    const wc = view.webContents;
    const navigation = wc.navigationHistory;
    const send = (error = '') => {
      if (tabs.get(tab) !== view || window.isDestroyed() || wc.isDestroyed()) return;
      window.webContents.send('desktop:browser-state', {
        tab, url:browserURL(wc.getURL(), getOrigin()), title:wc.getTitle().slice(0, 160),
        back:navigation.canGoBack(), forward:navigation.canGoForward(), error
      });
    };
    for (const name of ['did-navigate', 'did-navigate-in-page', 'page-title-updated', 'did-finish-load']) {
      wc.on(name, () => send());
    }
    wc.on('did-fail-load', (_event, code, _reason, _url, mainFrame) => {
      if (mainFrame && code !== -3) send('此网页加载失败。');
    });
    for (const name of ['will-navigate','will-redirect','will-frame-navigate']) {
      wc.on(name, (event, legacyURL) => {
        if (!browserURL(event.url ?? legacyURL, getOrigin())) event.preventDefault();
      });
    }
    wc.setWindowOpenHandler(({url}) => {
      const target = browserURL(url, getOrigin());
      if (target) wc.loadURL(target).catch(() => {});
      return {action:'deny'};
    });
    return view;
  }

  ipcMain.handle('desktop:agent-browser', (event, request) => {
    if (!validSender(event) || !request || typeof request !== 'object') throw Error('无效的浏览器请求');
    const window = getWindow();
    if (window !== observedWindow) {
      observedWindow = window;
      window.once('closed', () => clear(window));
      window.webContents.on('did-start-navigation', (navigation, _url, inPlace, mainFrame) => {
        if ((navigation.isMainFrame ?? mainFrame) && !(navigation.isInPlace ?? inPlace)) clear(window);
      });
    }
    const {tab, action} = request;
    if (action === 'hide') { hide(); return; }
    if (!Number.isSafeInteger(tab) || tab < 1) throw Error('无效的标签页');
    let view = tabs.get(tab);
    if (action === 'close') {
      if (!view) return;
      if (attached === view) hide();
      tabs.delete(tab);
      window.contentView.removeChildView(view);
      view.webContents.close();
      return;
    }
    if (action === 'navigate') {
      const url = browserURL(request.url, getOrigin());
      if (!url || (!view && tabs.size >= 8)) throw Error('无法打开这个网址');
      view ||= create(window, tab);
      view.webContents.loadURL(url).catch(() => {});
      return;
    }
    if (!view) return;
    const wc = view.webContents;
    if (action === 'back' && wc.navigationHistory.canGoBack()) wc.navigationHistory.goBack();
    if (action === 'forward' && wc.navigationHistory.canGoForward()) wc.navigationHistory.goForward();
    if (action === 'reload') wc.reload();
    if (action === 'show' && request.bounds) {
      const bounds = request.bounds;
      if (!['x','y','width','height'].every(key => Number.isFinite(bounds[key]))) return;
      const zoom = event.sender.getZoomFactor();
      const [outerWidth, outerHeight] = window.getContentSize();
      const x = Math.min(outerWidth, Math.max(0, Math.round(bounds.x * zoom)));
      const y = Math.min(outerHeight, Math.max(0, Math.round(bounds.y * zoom)));
      const width = Math.min(outerWidth - x, Math.max(0, Math.round(bounds.width * zoom)));
      const height = Math.min(outerHeight - y, Math.max(0, Math.round(bounds.height * zoom)));
      if (attached && attached !== view) hide();
      view.setBounds({x, y, width, height});
      view.setVisible(width > 0 && height > 0);
      attached = view;
    }
  });
}

module.exports = {registerAgentBrowser};

