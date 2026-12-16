/* Inline references in the canvas prompt dock. The existing textarea remains the
   canonical plain-text input for generation, external tools and graph restore. */
(() => {
  'use strict';
  const editors = new WeakMap();
  let releasePrevious;
  const clipboardType = 'application/x-canvasflow-prompt-references';
  const names = {image:'图片', video:'视频', audio:'音频'};
  const symbols = {
    image:'M4 3h12a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2ZM3 14l4-4 3 3 3-4 4 5M6 7h.01',
    video:'M4 3h12a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2ZM8 7l5 3-5 3Z',
    audio:'M2 9v2m4-6v10m4-13v16m4-12v8m4-5v2'
  };
  const element = (tag, cls, value) => {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (value !== undefined) el.textContent = value;
    return el;
  };
  function icon(item) {
    const video = item.kind === 'video' && item.node?.querySelector('video');
    const thumbnail = item.thumb || video?.poster;
    if (thumbnail && /^(?:https?:\/\/|\/media\/|data:image\/|blob:)/i.test(thumbnail)) {
      const image = element('img','pm-thumb');
      image.alt = '';
      image.src = thumbnail;
      image.draggable = false;
      return image;
    }
    if (video && (video.currentSrc || video.getAttribute('src'))) {
      const frame = element('video','pm-thumb');
      frame.muted = true; frame.playsInline = true; frame.preload = 'metadata';
      frame.src = video.currentSrc || video.src;
      frame.setAttribute('aria-hidden','true');
      return frame;
    }
    const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.setAttribute('class','pm-symbol'); svg.setAttribute('viewBox','0 0 20 20'); svg.setAttribute('aria-hidden','true');
    const path = document.createElementNS(svg.namespaceURI,'path');
    path.setAttribute('d',symbols[item.kind] || symbols.image);
    svg.appendChild(path);
    return svg;
  }
  function badge(item, label, metadata) {
    const chip = element('span','pm-chip');
    chip.contentEditable = 'false';
    chip.draggable = true;
    chip.dataset.id = item.id;
    chip.dataset.kind = item.kind;
    chip.title = item.name;
    chip.mention = metadata;
    chip.append(icon(item),element('span','pm-label',label));
    return chip;
  }
  function read(root) {
    let text = '';
    const mentions = [];
    const visit = node => {
      if (node.nodeType === Node.TEXT_NODE) { text += node.data; return; }
      if (node.classList?.contains('pm-chip')) {
        const start = text.length;
        text += node.querySelector('.pm-label').textContent;
        mentions.push({...node.mention,nodeId:node.dataset.id,type:node.dataset.kind,start,end:text.length});
      } else if (node.nodeName === 'BR') text += '\n';
      else {
        if (['DIV','P'].includes(node.nodeName) && node.previousSibling && !text.endsWith('\n')) text += '\n';
        for (const child of node.childNodes) visit(child);
      }
    };
    for (const child of root.childNodes) visit(child);
    return {text,mentions};
  }
  function caretOffset(root) {
    const selection = getSelection();
    if (!selection.rangeCount || !root.contains(selection.focusNode)) return null;
    const range = document.createRange();
    range.selectNodeContents(root);
    range.setEnd(selection.focusNode,selection.focusOffset);
    return read(range.cloneContents()).text.length;
  }
  function placeCaret(root, offset) {
    const range = document.createRange();
    range.selectNodeContents(root);
    range.collapse(false);
    for (const child of root.childNodes) {
      const len = (child.querySelector?.('.pm-label') || child).textContent.length;
      if (offset <= len) {
        if (child.nodeType === Node.TEXT_NODE) range.setStart(child,offset);
        else if (offset === 0) range.setStartBefore(child);
        else range.setStartAfter(child);
        range.collapse(true);
        break;
      }
      offset -= len;
    }
    const selection = getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  }
  function textareaCaret(input, offset) {
    const bounds = input.getBoundingClientRect();
    const style = getComputedStyle(input);
    const mirror = document.createElement('div');
    Object.assign(mirror.style,{position:'fixed',visibility:'hidden',pointerEvents:'none',
      top:bounds.top+'px',left:bounds.left+'px',width:input.clientWidth+'px',height:input.clientHeight+'px',
      boxSizing:'border-box',overflow:'hidden',whiteSpace:'pre-wrap',overflowWrap:'break-word',
      padding:style.padding,font:style.font,lineHeight:style.lineHeight,letterSpacing:style.letterSpacing});
    const mark = document.createElement('span');
    mark.textContent = '@';
    mirror.append(document.createTextNode(input.value.slice(0,offset)),mark,document.createTextNode(input.value.slice(offset+1)));
    document.body.appendChild(mirror);
    mirror.scrollTop = input.scrollTop;
    mirror.scrollLeft = input.scrollLeft;
    const rect = mark.getBoundingClientRect();
    mirror.remove();
    return rect;
  }
  function bind(input, api) {
    if (editors.has(input)) return;
    releasePrevious?.();
    const events = new AbortController();
    const rich = element('div','pm-rich');
    rich.contentEditable = 'true';
    rich.setAttribute('role','textbox');
    rich.setAttribute('aria-multiline','true');
    rich.setAttribute('aria-label','提示词');
    rich.hidden = true;
    input.after(rich);
    let menu, signature, rendering = false, composing = false;
    let menuStart, menuEnd, menuOwner, category, replaced, dragChip;
    const active = () => {
      const node = api.owner();
      return node && ['image','model','output','audio','script'].includes(node.dataset.node) ? node : null;
    };
    const refsOf = node => JSON.parse(node?.dataset.mediaPromptMentions || '[]').sort((a,b) => a.start - b.start);
    function saveRefs(node, refs) {
      if (refs.length) node.dataset.mediaPromptMentions = JSON.stringify(refs);
      else delete node.dataset.mediaPromptMentions;
    }
    function close() {
      menu?.remove();
      menu = menuOwner = replaced = null;
      input.removeAttribute('aria-expanded');
      rich.removeAttribute('aria-expanded');
    }
    function focusAt(offset) {
      if (rich.hidden) { input.focus({preventScroll:true}); input.setSelectionRange(offset,offset); }
      else { rich.focus({preventScroll:true}); placeCaret(rich,offset); }
    }
    function sync() {
      const node = active();
      if (menu && menuOwner !== node) close();
      if (rendering || composing) return;
      const refs = refsOf(node);
      const items = refs.length ? new Map(api.options(node).map(item => [item.id,item])) : new Map();
      const key = JSON.stringify([node?.dataset.nodeId,input.value,refs.map(r => [r.start,r.end,r.nodeId,items.get(r.nodeId)?.name,items.get(r.nodeId)?.label])]);
      if (signature === key) return;
      signature = key;
      const wasRich = rich.contains(document.activeElement);
      const caret = wasRich ? caretOffset(rich) : input.selectionEnd;
      rich.hidden = !refs.length;
      input.parentElement.classList.toggle('pm-active',!rich.hidden);
      if (rich.hidden) {
        rich.replaceChildren();
        if (wasRich) focusAt(Math.min(caret ?? 0,input.value.length));
        return;
      }
      const fragment = document.createDocumentFragment();
      let cursor = 0;
      for (const ref of refs) {
        if (ref.start < cursor || ref.end > input.value.length) continue;
        const label = input.value.slice(ref.start,ref.end);
        const item = items.get(ref.nodeId) || {id:ref.nodeId,kind:ref.mediaType || ref.type,name:label};
        fragment.append(document.createTextNode(input.value.slice(cursor,ref.start)),badge(item,label,ref));
        cursor = ref.end;
      }
      fragment.append(document.createTextNode(input.value.slice(cursor)));
      rich.replaceChildren(fragment);
      if (wasRich || document.activeElement === input) focusAt(Math.min(caret ?? 0,input.value.length));
      if (api.ready() && refs.some(ref => {
        const item = items.get(ref.nodeId);
        return !item || item.label !== input.value.slice(ref.start,ref.end);
      })) queueMicrotask(() => { if (active() === node && api.ready()) reconcile(); });
    }
    function commit(node,text,refs,offset) {
      saveRefs(node,refs);
      input.value = text;
      input.dispatchEvent(new CustomEvent('input',{bubbles:true,detail:{mentionEdit:true}}));
      api.save();
      if (offset !== undefined) focusAt(offset);
    }
    function reflect() {
      const node = active();
      if (!node || composing) return;
      const {text,mentions} = read(rich);
      const offset = caretOffset(rich);
      rendering = mentions.length > 0;
      try { commit(node,text,mentions); } finally { rendering = false; }
      if (!mentions.length && offset !== null) focusAt(offset);
    }
    function replaceRange(item) {
      const node = active();
      if (!node || menuOwner !== node) return close();
      const start = menuStart, end = menuEnd;
      if (!item.connected && !api.connect(node,item.node)) return api.toast('未能添加该素材引用');
      const current = api.options(node).find(ref => ref.id === item.id);
      if (!current) return api.toast('该素材已不可用');
      const refs = refsOf(node);
      const value = input.value;
      const label = current.label;
      const delta = label.length - (end-start);
      const next = refs.filter(r => r.end <= start || r.start >= end).map(r => r.start >= end ? {...r,start:r.start+delta,end:r.end+delta} : r);
      next.push({nodeId:item.id,type:item.kind,index:current.index,start,end:start+label.length});
      close();
      api.remember();
      commit(node,value.slice(0,start)+label+value.slice(end),next.sort((a,b) => a.start-b.start),start+label.length);
    }
    function open(start,end,anchor,previous) {
      const node = active();
      if (!node) return;
      close();
      menuStart = start; menuEnd = end; menuOwner = node; replaced = previous;
      const only = ['image','script'].includes(node.dataset.node) ? ['image'] : node.dataset.node === 'audio' ? ['audio'] : Object.keys(names);
      category = '';
      menu = element('div','pm-menu');
      menu.setAttribute('role','dialog');
      menu.setAttribute('aria-label','引用素材');
      const search = element('input','pm-search');
      search.type = 'search'; search.placeholder = '搜索'; search.setAttribute('aria-label','搜索素材');
      const list = element('div','pm-choices');
      menu.append(search,list);
      (input.closest('dialog[open]') || document.body).appendChild(menu);
      const source = api.options(node,true);
      let selected = -1, flyout;
      function row(name, action, item, parent = list) {
        const b = element('button','pm-option');
        b.type = 'button';
        if (item) b.append(icon(item));
        b.append(element('span','',name));
        b.onclick = action;
        parent.appendChild(b);
        return b;
      }
      function hideCategory() {
        flyout?.remove();
        flyout=null; category='';
        list.querySelectorAll('[aria-expanded=true]').forEach(b => b.setAttribute('aria-expanded','false'));
      }
      function showCategory(kind,trigger) {
        if (category === kind && flyout) return;
        hideCategory();
        category = kind;
        trigger.setAttribute('aria-expanded','true');
        flyout = element('div','pm-submenu');
        flyout.setAttribute('aria-label',names[kind]);
        menu.appendChild(flyout);
        const hits = source.filter(x => x.kind === kind && !x.connected);
        for (const item of hits) row(item.name,() => replaceRange(item),item,flyout);
        if (!hits.length) flyout.append(element('div','pm-heading','暂无其他可引用的'+names[kind]));
        const bounds = menu.getBoundingClientRect(), anchor = trigger.getBoundingClientRect();
        const room = innerWidth-bounds.right;
        flyout.style.left = (room >= flyout.offsetWidth+4 ? bounds.right+4 :
          bounds.left >= flyout.offsetWidth+4 ? bounds.left-flyout.offsetWidth-4 : Math.max(8,innerWidth-flyout.offsetWidth-8))+'px';
        flyout.style.top = Math.max(8,Math.min(anchor.top,innerHeight-flyout.offsetHeight-8))+'px';
      }
      function draw() {
        hideCategory();
        selected = -1;
        list.replaceChildren();
        const term = search.value.trim().toLowerCase();
        const match = x => !term || ((x.name || '')+' '+(x.label || '')).toLowerCase().includes(term);
        const add = item => row(item.name,() => replaceRange(item),item);
        const heading = value => list.append(element('div','pm-heading',value));
        const linked = source.filter(x => x.connected && match(x));
        if (linked.length) { heading('已引用'); linked.forEach(add); }
        heading('素材引用');
        if (term) {
          const hits = source.filter(x => !x.connected && match(x));
          hits.forEach(add);
          if (!linked.length && !hits.length) heading('未找到素材');
        } else for (const kind of only) {
          const b = row(names[kind],() => { showCategory(kind,b); flyout?.querySelector('button')?.focus(); },{kind});
          b.dataset.category = kind;
          b.setAttribute('aria-haspopup','true');
          b.setAttribute('aria-expanded','false');
          b.onpointerenter = b.onfocus = () => showCategory(kind,b);
          b.append(element('span','pm-forward','›'));
        }
      }
      search.oninput = draw;
      menu.onkeydown = event => {
        const onSubmenu = flyout?.contains(document.activeElement);
        const rows = Array.from((onSubmenu ? flyout : list).querySelectorAll('button'));
        if (event.key === 'ArrowLeft' && category) {
          event.preventDefault(); hideCategory(); search.focus();
        } else if (event.key === 'ArrowRight' && rows[selected]?.dataset.category) {
          event.preventDefault(); rows[selected].click();
        } else if (event.key === 'Escape') {
          event.stopPropagation(); event.preventDefault(); close(); focusAt(end);
        } else if (!event.isComposing && ['ArrowDown','ArrowUp','Enter'].includes(event.key) && rows.length) {
          event.preventDefault(); event.stopPropagation();
          if (event.key === 'Enter') { (onSubmenu ? document.activeElement : rows[selected] || rows[0]).click(); return; }
          selected = selected < 0 ? (event.key === 'ArrowUp' ? rows.length-1 : 0) :
            (selected + (event.key === 'ArrowUp' ? -1 : 1) + rows.length) % rows.length;
          rows.forEach((btn,i) => btn.classList.toggle('is-current',i === selected));
          if (onSubmenu) rows[selected].focus();
          else if (rows[selected].dataset.category) showCategory(rows[selected].dataset.category,rows[selected]);
          else hideCategory();
          rows[selected].scrollIntoView({block:'nearest'});
        }
      };
      draw();
      const rect = anchor || input.parentElement.getBoundingClientRect();
      menu.style.left = Math.max(8,Math.min(rect.left,innerWidth-menu.offsetWidth-8))+'px';
      const roomAbove = rect.top-8, roomBelow = innerHeight-rect.bottom-8;
      if (roomAbove >= menu.offsetHeight || roomAbove > roomBelow) {
        menu.style.bottom = Math.max(8,innerHeight-rect.top+4)+'px';
        menu.style.maxHeight = Math.max(110,roomAbove-6)+'px';
      } else {
        menu.style.top = Math.max(8,rect.bottom+4)+'px';
        menu.style.maxHeight = Math.max(110,roomBelow-6)+'px';
      }
      (rich.hidden ? input : rich).setAttribute('aria-expanded','true');
      search.focus({preventScroll:true});
    }
    function detect(event) {
      if (!active() || event.isComposing || event.data !== '@') return;
      const at = rich.hidden ? input.selectionStart : caretOffset(rich);
      if (!at || input.value[at-1] !== '@') return;
      const range = !rich.hidden && getSelection()?.rangeCount && getSelection().getRangeAt(0);
      const rect = range && range.getBoundingClientRect();
      open(at-1,at,rect?.height ? rect : textareaCaret(input,at-1));
    }
    rich.addEventListener('input',event => { reflect(); detect(event); });
    input.addEventListener('input',detect);
    rich.addEventListener('compositionstart',() => { composing=true; });
    rich.addEventListener('compositionend',() => { composing=false; reflect(); });
    rich.addEventListener('beforeinput',event => {
      if (['insertParagraph','insertLineBreak'].includes(event.inputType)) {
        event.preventDefault();
        document.execCommand('insertText',false,'\n');
      }
    });
    rich.addEventListener('copy',event => {
      const selection = getSelection();
      if (!selection.rangeCount || selection.isCollapsed || !rich.contains(selection.anchorNode) || !rich.contains(selection.focusNode)) return;
      const fragment = read(selection.getRangeAt(0).cloneContents());
      if (!fragment.mentions.length) return;
      event.preventDefault();
      event.clipboardData.setData('text/plain',fragment.text);
      event.clipboardData.setData(clipboardType,JSON.stringify({project:api.project(),...fragment}));
    });
    function paste(event) {
      if (!active() || event.defaultPrevented) return;
      const text = event.clipboardData.getData('text/plain');
      let fragment;
      try { fragment=JSON.parse(event.clipboardData.getData(clipboardType)); } catch { /* External plain text. */ }
      if (fragment?.project === api.project() && fragment.text === text && Array.isArray(fragment.mentions)) {
        const node = active();
        const options = new Map(api.options(node,true).map(item => [item.id,item]));
        const valid = fragment.mentions.filter(ref => options.has(ref.nodeId) && Number.isInteger(ref.start) &&
          Number.isInteger(ref.end) && ref.start >= 0 && ref.start < ref.end && ref.end <= text.length);
        if (valid.length) {
          event.preventDefault();
          let start=input.selectionStart, end=input.selectionEnd;
          if (event.currentTarget === rich) {
            const range = getSelection().getRangeAt(0), prefix=document.createRange();
            prefix.selectNodeContents(rich); prefix.setEnd(range.startContainer,range.startOffset);
            start=read(prefix.cloneContents()).text.length;
            end=start+read(range.cloneContents()).text.length;
          }
          api.remember();
          const old = input.value;
          const refs = refsOf(node).filter(r => r.end<=start || r.start>=end).map(r => r.start>=end ?
            {...r,start:r.start+text.length-(end-start),end:r.end+text.length-(end-start)} : r);
          for (const ref of valid) {
            const item=options.get(ref.nodeId);
            if (!item.connected && !api.connect(node,item.node)) continue;
            item.connected=true;
            refs.push({nodeId:item.id,type:item.kind,start:start+ref.start,end:start+ref.end});
          }
          commit(node,old.slice(0,start)+text+old.slice(end),refs.sort((a,b) => a.start-b.start),start+text.length);
          reconcile();
          return;
        }
      }
      if (event.currentTarget === rich) {
        event.preventDefault();
        document.execCommand('insertText',false,text);
      }
    }
    rich.addEventListener('paste',paste);
    input.addEventListener('paste',paste);
    rich.addEventListener('click',event => {
      const chip = event.target.closest('.pm-chip');
      if (!chip) return;
      const i = Array.from(rich.querySelectorAll('.pm-chip')).indexOf(chip);
      const ref = refsOf(active())[i];
      if (ref) open(ref.start,ref.end,chip.getBoundingClientRect(),chip);
    });
    rich.addEventListener('dragstart',event => {
      dragChip = event.target.closest('.pm-chip');
      if (!dragChip) return;
      event.dataTransfer.setData('text/plain',dragChip.textContent);
      event.dataTransfer.effectAllowed = 'move';
    });
    rich.addEventListener('dragover',event => { if (dragChip) event.preventDefault(); });
    rich.addEventListener('drop',event => {
      event.preventDefault();
      if (!dragChip) return;
      const range = document.caretRangeFromPoint?.(event.clientX,event.clientY);
      if (!range || !rich.contains(range.startContainer) || dragChip.contains(range.startContainer)) return;
      range.insertNode(dragChip);
      dragChip = null; reflect();
    });
    rich.addEventListener('dragend',() => { dragChip=null; });
    input.addEventListener('focus',() => { if (!rich.hidden) focusAt(input.selectionEnd); });
    document.addEventListener('pointerdown',event => { if (menu && !menu.contains(event.target) && !replaced?.contains(event.target)) close(); },{capture:true,signal:events.signal});
    function reconcile() {
      const node = active();
      if (!node || !input.isConnected || !node.dataset.mediaPromptMentions || !api.ready()) return;
      const items = new Map(api.options(node).map(item => [item.id,item]));
      const refs = refsOf(node);
      let text = '', cursor = 0;
      const next = [];
      for (const ref of refs) {
        text += input.value.slice(cursor,ref.start); cursor=ref.end;
        const item = items.get(ref.nodeId);
        if (item) {
          const start = text.length;
          text += item.label;
          next.push({...ref,start,end:text.length,index:item.index});
        }
      }
      text += input.value.slice(cursor);
      if (text !== input.value || refs.length !== next.length) commit(node,text,next);
    }
    document.addEventListener('canvasflow:connections-change',() => queueMicrotask(reconcile),{signal:events.signal});
    releasePrevious = () => { close(); events.abort(); editors.delete(input); };
    editors.set(input,sync);
  }
  window.CanvasFlowMentions = {bind,sync:input => editors.get(input)?.()};
})();
