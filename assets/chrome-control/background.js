'use strict';

const endpoint = '/api/computer-control/chrome/';
let polling = false;
let timer;

async function send(connection, action, body) {
  const response = await fetch(connection.base + endpoint + action, {
    method: 'POST', credentials: 'omit', cache: 'no-store',
    headers: {'Content-Type':'application/json', ...(connection.token ? {'Authorization':'Bearer ' + connection.token} : {})},
    body: JSON.stringify(body)
  });
  const result = await response.json();
  if (!response.ok) {
    const error = new Error(result.message || '无法连接 CanvasFlow');
    error.status = response.status;
    throw error;
  }
  return result;
}

function operation(action, ref, value, direction, origin) {
  if (location.origin !== origin) throw new Error('网站已变化，请重新选择标签页');
  const visible = element => {
    const box = element.getBoundingClientRect();
    return box.width > 0 && box.height > 0 && box.top < innerHeight && box.bottom > 0 &&
      box.left < innerWidth && box.right > 0 && getComputedStyle(element).visibility === 'visible' &&
      !element.closest('[hidden],[inert],[aria-hidden="true"]');
  };
  const privateField = element => element.closest('[type=password],[type=file],[autocomplete*=password],[autocomplete*=cc-],[autocomplete=one-time-code]') ||
    /密码|口令|验证码|passcode|password|security code|credit card/i.test(
      [element.name, element.id, element.getAttribute('aria-label'), element.placeholder].filter(Boolean).join(' '));
  const label = el => (el.getAttribute('aria-label') || el.labels?.[0]?.innerText || el.innerText ||
    el.title || el.placeholder || el.getAttribute('alt') || el.name || el.tagName).trim().slice(0, 100);
  if (action === 'observe') {
    const elements = [...document.querySelectorAll('a[href],button,input[type=text],input[type=search],input:not([type]),textarea,[role=button],[contenteditable=true]')]
      .filter(el => !privateField(el) && !el.disabled && visible(el)).slice(0, 24);
    const map = new Map();
    const controls = elements.map(el => {
      const ref = crypto.randomUUID();
      map.set(ref, {el, label:label(el)});
      return {ref, label:label(el), role:el.getAttribute('role') || el.tagName.toLowerCase()};
    });
    globalThis.canvasFlowPageSnapshot = {map, saved:performance.now()};
    const readable = [...document.querySelectorAll('h1,h2,h3,p,li,figcaption')]
      .filter(el => !el.closest('form,[contenteditable]') && visible(el))
      .slice(0, 25).map(el => el.innerText.trim()).join('\n').slice(0, 950);
    return {ok:true,title:document.title.slice(0,160),site:origin,controls,text:readable};
  }
  const snapshot = globalThis.canvasFlowPageSnapshot;
  globalThis.canvasFlowPageSnapshot = null;
  if (!snapshot || performance.now()-snapshot.saved > 120000) throw new Error('页面已变化，请重新读取');
  if (action === 'scroll') {
    window.scrollBy(0,(direction === 'up' ? -1 : 1)*Math.round(innerHeight*.65));
    return {ok:true,message:'已滚动，可重新读取界面。'};
  }
  const entry = snapshot.map.get(ref), el = entry?.el;
  if (!el?.isConnected || !visible(el) || label(el) !== entry.label || el.disabled || privateField(el)) {
    throw new Error('控件已变化，请重新读取');
  }
  if (action === 'type') {
    if (el.matches('input,textarea')) {
      const type = el instanceof HTMLInputElement ? el.type : '';
      if (type && !['text','search'].includes(type)) throw new Error('只能填写普通文本框');
      if (el.readOnly) throw new Error('该字段不可编辑');
      const proto = el instanceof HTMLInputElement ? HTMLInputElement.prototype : HTMLTextAreaElement.prototype;
      Object.getOwnPropertyDescriptor(proto,'value').set.call(el,value);
    } else if (el.isContentEditable) el.textContent = value;
    else throw new Error('请选择一个普通文本框');
    el.dispatchEvent(new Event('input',{bubbles:true,composed:true}));
    el.dispatchEvent(new Event('change',{bubbles:true,composed:true}));
  } else if (action === 'click') {
    if (el.closest('a')) {
      const link = el.closest('a');
      const destination = new URL(link.href);
      if (destination.origin !== origin || link.hasAttribute('download') || link.target && link.target !== '_self') {
        throw new Error('请手动打开该链接，再选择目标标签页');
      }
    }
    el.click();
  } else throw new Error('不支持该操作');
  return {ok:true,message:'操作已送达，可重新读取页面确认效果。'};
}

function schedule() {
  clearTimeout(timer);
  timer = setTimeout(poll, 1300);
}

async function poll() {
  if (polling) return;
  polling = true;
  let willRetry = false;
  try {
    const {connection} = await chrome.storage.local.get('connection');
    if (!connection) return;
    willRetry = true;
    const {job} = await send(connection,'poll',{});
    if (!job) return;
    let result;
    try {
      const {activeTab} = await chrome.storage.local.get('activeTab');
      if (activeTab?.tab !== job.tab || activeTab.origin !== job.origin || activeTab.binding !== job.key) {
        throw new Error('请重新选择标签页');
      }
      const current = await chrome.tabs.get(job.tab);
      if (new URL(current.url).origin !== job.origin) throw new Error('请重新授权当前网站');
      const [output] = await chrome.scripting.executeScript({
        target:{tabId:job.tab,frameIds:[0]}, func:operation,
        args:[job.action,job.ref,job.text,job.direction,job.origin]
      });
      result = output?.result || {ok:false,reason:'标签页无法读取或已关闭'};
    } catch (error) {
      result = {ok:false,reason:error.message.slice(0,300)};
    }
    await send(connection,'result',{id:job.id,result});
  } catch (error) {
    if (error.status === 403) {
      await chrome.storage.local.remove(['connection','activeTab']);
      willRetry = false;
    }
  } finally {
    polling = false;
    if (willRetry) schedule();
  }
}

chrome.alarms.onAlarm.addListener(alarm => { if (alarm.name === 'canvasflow') void poll(); });
async function start() {
  await chrome.alarms.create('canvasflow',{periodInMinutes:.5});
  void poll();
}
async function releaseTab(id, url) {
  const {connection, activeTab} = await chrome.storage.local.get(['connection', 'activeTab']);
  if (activeTab?.tab !== id) return;
  if (url) {
    try {
      if (new URL(url).origin === activeTab.origin) return;
    } catch {}
  }
  await chrome.storage.local.remove('activeTab');
  if (connection && activeTab.binding) await send(connection, 'unbind', {binding:activeTab.binding});
}

chrome.tabs.onRemoved.addListener(id => { void releaseTab(id).catch(() => {}); });
chrome.tabs.onUpdated.addListener((id, change, tab) => {
  if (change.url || change.status === 'complete') {
    void releaseTab(id, change.url || tab.url).catch(() => {});
  }
});
chrome.runtime.onStartup.addListener(start);
chrome.runtime.onInstalled.addListener(start);
chrome.runtime.onMessage.addListener((request, sender, respond) => {
  if (sender.id !== chrome.runtime.id || sender.url !== chrome.runtime.getURL('popup.html')) return false;
  (async () => {
    const {connection,activeTab} = await chrome.storage.local.get(['connection','activeTab']);
    if (request.action === 'status') return {connected:!!connection,site:activeTab?.origin};
    if (request.action === 'pair') {
      const match = String(request.code || '').trim().match(/^(http:\/\/127\.0\.0\.1:[0-9]{2,5})\|([A-Za-z0-9_-]{24})$/);
      if (!match) throw new Error('请粘贴 CanvasFlow 的完整连接码');
      const next = {base:match[1]};
      const result = await send(next,'pair',{code:match[2]});
      await chrome.storage.local.set({connection:{...next,token:result.token}});
      await chrome.storage.local.remove('activeTab');
      await start();
      return {connected:true};
    }
    if (request.action !== 'bind' || !connection) throw new Error('请先连接 CanvasFlow');
    const [tab] = await chrome.tabs.query({active:true,currentWindow:true});
    if (!tab?.url || !Number.isInteger(tab.id)) throw new Error('没有可选的标签页');
    const result = await send(connection,'bind',{tab:tab.id,url:tab.url});
    await chrome.storage.local.set({activeTab:{tab:tab.id,origin:result.origin,binding:result.binding}});
    await start();
    return {connected:true,site:result.origin};
  })().then(respond, error => respond({error:error.message}));
  return true;
});

