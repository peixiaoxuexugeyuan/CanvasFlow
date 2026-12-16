'use strict';
const pair=document.querySelector('#pair'), code=document.querySelector('#code');
const status=document.querySelector('#status'), bind=document.querySelector('#bind'), repair=document.querySelector('#repair');

async function request(action, value) {
  try {
    const reply=await chrome.runtime.sendMessage({action,code:value});
    if (reply?.error) throw new Error(reply.error);
    status.textContent=reply.site ? '当前选择 '+reply.site : reply.connected ? '已连接，请选择要交给 Agent 的标签页。' : '从 CanvasFlow 的浏览器权限页复制连接码。';
    pair.hidden=!!reply.connected;
    bind.hidden=repair.hidden=!reply.connected;
  } catch (error) { status.textContent=error.message; }
}
pair.addEventListener('submit',event=>{event.preventDefault();void request('pair',code.value);});
bind.addEventListener('click',()=>void request('bind'));
repair.addEventListener('click',()=>{pair.hidden=false;code.focus();});
void request('status');

