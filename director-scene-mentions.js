/* Attach scene-object references to director textareas while keeping their drafts plain text. */
(function () {
  'use strict';
  let nextMenu = 0;
  const kinds = {character:'角色', camera:'机位', geometry:'模型', empty:'空对象', group:'分组', sceneGroup:'混合分组'};

  function targets(project) {
    return [...(project?.objects || []), ...(project?.sceneGroups || [])];
  }

  function used(prompt, references) {
    if (!Array.isArray(references)) return [];
    const tokens = new Set();
    return references.filter(ref => {
      if (!ref || typeof ref.id !== 'string' || !ref.id || ref.id.length > 120 ||
          typeof ref.token !== 'string' || !/^@【[^【】\r\n]{1,120}】$/u.test(ref.token) ||
          !prompt.includes(ref.token) || tokens.has(ref.token)) return false;
      tokens.add(ref.token);
      return true;
    }).map(({id,token}) => ({id,token}));
  }

  function instruction(prompt, references, objects, review = false) {
    const refs = used(prompt, references);
    if (!refs.length) return prompt;
    const byId = new Map(objects.map(obj => [obj.id, obj]));
    const targets = refs.map(({token,id}) => {
      const target = byId.get(id);
      if (!target && !review) throw Error('场景中已找不到 '+token+'，请重新选择后提交。');
      return {引用:token, id, 名称:target?.name || '', 状态:target?'现有对象':'已移除'};
    });
    return prompt+'\n场景对象引用（按对应 id 操作）：'+JSON.stringify(targets);
  }

  function bind(input, {objects, read, write}) {
    const doc = input.ownerDocument, list = doc.createElement('div');
    list.hidden = true; list.className = 'director-mention-list'; list.id = 'director-mentions-'+(++nextMenu);
    list.setAttribute('role','listbox'); list.setAttribute('aria-label','引用场景对象');
    input.parentElement.closest('form').appendChild(list);
    input.setAttribute('aria-controls',list.id); input.setAttribute('aria-autocomplete','list');input.setAttribute('aria-haspopup','listbox');
    let active = 0, range = null, rows = [];
    function close() {
      range = null; rows = []; list.hidden = true; list.replaceChildren();
      input.removeAttribute('aria-activedescendant');input.removeAttribute('data-scene-mention-open');
    }
    function queryRange() {
      if (input.readOnly || input.selectionStart!==input.selectionEnd || doc.activeElement!==input) return null;
      const end = input.selectionStart, prefix = input.value.slice(0,end);
      const match = /@([^@\n【】]{0,80})$/u.exec(prefix);
      if (!match || /[A-Za-z0-9_.-]/.test(prefix.charAt(match.index-1))) return null;
      return {start:match.index, end, query:match[1].trim().toLocaleLowerCase()};
    }
    function candidates() {
      const all = objects().filter(o => o && typeof o.id==='string' && o.id);
      const totals = new Map(), ordinals = new Map();
      for (const o of all) totals.set(o.name, (totals.get(o.name)||0)+1);
      return all.map(o => {
        const n = (ordinals.get(o.name)||0)+1; ordinals.set(o.name,n);
        const name = String(o.name || kinds[o.kind] || '对象').replace(/[【】\r\n]/g,' ').trim().slice(0,90);
        const label = totals.get(o.name)>1 ? name+' · '+n : name;
        return {id:o.id, label, kind:kinds[o.kind] || '对象'};
      });
    }
    function highlight() {
      const options = [...list.children];
      options.forEach((el,i) => el.setAttribute('aria-selected',String(i===active)));
      if (!options[active] || !rows.length) return;
      input.setAttribute('aria-activedescendant',options[active].id);
      const row=options[active],top=row.offsetTop,bottom=top+row.offsetHeight;
      if(top<list.scrollTop)list.scrollTop=top;
      else if(bottom>list.scrollTop+list.clientHeight)list.scrollTop=bottom-list.clientHeight;
    }
    function render() {
      range = queryRange(); if (!range) return close();
      rows = candidates().filter(o => [o.label,o.kind,o.id].some(v => v.toLocaleLowerCase().includes(range.query)));
      active = 0; list.replaceChildren(); list.hidden = false;input.setAttribute('data-scene-mention-open','');
      if (!rows.length) {
        input.removeAttribute('aria-activedescendant');
        const empty = doc.createElement('span'); empty.textContent = '没有匹配的场景对象'; list.appendChild(empty); return;
      }
      rows.forEach((row,i) => {
        const opt = doc.createElement('div'); opt.setAttribute('role','option'); opt.id = list.id+'-'+i; opt.dataset.index=i;
        const label = doc.createElement('span'); label.textContent = row.label;
        const kind = doc.createElement('small'); kind.textContent = row.kind;
        opt.append(label,kind); list.appendChild(opt);
      });
      highlight();
    }
    function select(i) {
      const row = rows[i], cursor = queryRange();
      if (!row || !cursor || !objects().some(o=>o.id===row.id)) return render();
      const refs = used(input.value, read());
      let token = refs.find(r => r.id===row.id)?.token || '@【'+row.label+'】';
      for (let n=2;refs.some(r => r.token===token && r.id!==row.id);n++) token='@【'+row.label+' · '+n+'】';
      input.setRangeText(token,cursor.start,cursor.end,'end');
      write(used(input.value,[...refs,{id:row.id,token}]));
      close();
      input.dispatchEvent(new Event('input',{bubbles:true}));
    }
    list.addEventListener('pointerdown',e => e.preventDefault());
    list.addEventListener('click',e => {const opt=e.target.closest('[role=option]'); if(opt) select(Number(opt.dataset.index));});
    input.addEventListener('input',render);
    input.addEventListener('click',render);
    input.addEventListener('blur',close);
    input.addEventListener('keydown',e => {
      if (list.hidden || e.isComposing || e.keyCode===229) return;
      if (e.key==='ArrowLeft'||e.key==='ArrowRight'||e.key==='Home'||e.key==='End') {close();return;}
      if (!['ArrowUp','ArrowDown','Enter','Escape'].includes(e.key) || e.shiftKey) return;
      if (!rows.length && e.key!=='Escape') {close();return;}
      e.preventDefault(); e.stopImmediatePropagation();
      if (e.key==='Escape') return close();
      if (e.key==='Enter') return select(active);
      active=(active+(e.key==='ArrowDown'?1:-1)+rows.length)%rows.length; highlight();
    },true);
    return {close};
  }
  window.CanvasFlowSceneMentions = {bind, used, instruction, targets};
})();
