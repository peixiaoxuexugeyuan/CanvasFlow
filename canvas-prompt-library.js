(() => {
  'use strict';

  const tabs = { mine: '我的提示词库', official: '官方提示词库', recent: '最近使用' };
  const icons = {
    close: '<path d="m6 6 12 12M18 6 6 18"/>',
    more: '<circle cx="4" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="20" cy="12" r="1"/>',
    eye: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
    search: '<circle cx="10" cy="10" r="7"/><path d="m15.5 15.5 5 5"/>',
    settings: '<path d="M3 7h4m5 0h9M3 17h10m5 0h3"/><circle cx="9.5" cy="7" r="2.5"/><circle cx="15.5" cy="17" r="2.5"/>',
    sparse: '<rect x="2" y="2" width="20" height="20" rx="3"/><path d="M12 2v20M2 12h20"/>',
    dense: '<rect x="2" y="2" width="20" height="20" rx="3"/><path d="M9 2v20m6-20v20M2 9h20M2 15h20"/>',
    previous: '<path d="m15 5-7 7 7 7"/>',
    next: '<path d="m9 5 7 7-7 7"/>',
  };
  let active;

  function el(tag, className, text) {
    const result = document.createElement(tag);
    if (className) result.className = className;
    if (text !== undefined) result.textContent = text;
    return result;
  }
  function icon(name) {
    const span = el('span', 'cpl-icon');
    span.innerHTML = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round">' + icons[name] + '</svg>';
    return span;
  }
  function button(label, action, iconName, className = '') {
    const btn = el('button', className);
    btn.type = 'button';
    if (iconName) {
      btn.classList.add('cpl-icon-button');
      btn.title = label;
      btn.setAttribute('aria-label', label);
      btn.append(icon(iconName));
    } else {
      btn.textContent = label;
    }
    btn.addEventListener('click', action);
    return btn;
  }

  function storageKey(workspaceKey) { return 'canvasflow.prompt-library.v1:' + (workspaceKey || 'local'); }
  function readShelf(scope) {
    let data = {};
    try {
      data = JSON.parse(localStorage.getItem(scope)) || {};
    } catch {
      // The bundled catalog is usable even if browser storage is unavailable.
    }
    return {
      tab: Object.hasOwn(tabs, data.tab) ? data.tab : 'official',
      mine: Array.isArray(data.mine) ? data.mine.filter(item =>
        typeof item?.id === 'string' && typeof item.title === 'string' && typeof item.text === 'string') : [],
      recent: Array.isArray(data.recent) ? data.recent.filter(id => typeof id === 'string') : [],
      density: Number.isInteger(data.density) ? Math.min(5, Math.max(1, data.density)) : 4,
    };
  }
  function writeShelf(scope, data) {
    localStorage.setItem(scope, JSON.stringify(data));
    window.dispatchEvent(new Event('canvasflow:prompt-library-changed'));
  }
  function createSession(options) {
    active?.close();
    const scope = storageKey(options.workspaceKey);
    const read = () => readShelf(scope);
    const official = Array.from(window.CanvasOfficialPrompts || []);
    const layers = [];
    let tab = read().tab;
    let visible = [];
    const selected = new Set();
    let list, grid, search, addButton, batch;
    let popup, popupTrigger;
    let applying = false;
    function notice(message) {
      const layer = layers.at(-1);
      if (!layer) return;
      layer.querySelector('.cpl-notice')?.remove();
      const msg = el('div', 'cpl-notice', message);
      msg.setAttribute('role', 'status');
      layer.append(msg);
      setTimeout(() => msg.remove(), 3000);
    }
    function update(change) {
      try {
        const next = read();
        change(next);
        writeShelf(scope, next);
        return true;
      } catch {
        notice('无法保存提示词库，请检查本机存储空间和浏览器权限。');
        return false;
      }
    }
    function dismissMenu(restoreFocus = false) {
      if (!popup) return;
      popup.remove();
      popupTrigger.setAttribute('aria-expanded', 'false');
      if (restoreFocus && popupTrigger.isConnected) popupTrigger.focus();
      popup = popupTrigger = null;
    }
    function closeLayer(layer) {
      dismissMenu();
      layer.close();
      layer.remove();
      layers.splice(layers.indexOf(layer), 1);
      if (!layers.length) {
        window.removeEventListener('resize', onResize);
        window.removeEventListener('storage', onStorage);
        active = null;
      }
    }
    function close() {
      while (layers.length) closeLayer(layers.at(-1));
    }
    function onResize() { dismissMenu(); }
    function onStorage(event) {
      if (list && (event.key === scope || event.key === null)) renderGrid();
    }
    window.addEventListener('resize', onResize);
    window.addEventListener('storage', onStorage);
    function dialog(label, kind, canDismiss = () => true) {
      dismissMenu();
      const layer = el('dialog', 'cpl-dialog cpl-' + kind);
      layer.setAttribute('aria-label', label);
      layer.addEventListener('pointerdown', event => {
        if (popup && !popup.contains(event.target) && !popupTrigger.contains(event.target)) dismissMenu();
        if (event.target !== layer) return;
        const rect = layer.getBoundingClientRect();
        if (kind !== 'editor' && (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom)) closeLayer(layer);
      });
      layer.addEventListener('cancel', event => {
        event.preventDefault();
        if (popup) dismissMenu(true);
        else if (canDismiss()) closeLayer(layer);
      });
      layer.addEventListener('keydown', event => event.stopPropagation());
      layer.addEventListener('pointerdown', event => event.stopPropagation());
      document.body.append(layer);
      layers.push(layer);
      return layer;
    }
    function showPopup(trigger, body) {
      if (popupTrigger === trigger) return dismissMenu(true);
      dismissMenu();
      const layer = layers.at(-1);
      popup = body;
      popupTrigger = trigger;
      trigger.setAttribute('aria-expanded', 'true');
      layer.append(body);
      const anchor = trigger.getBoundingClientRect();
      const bounds = layer.getBoundingClientRect();
      const size = body.getBoundingClientRect();
      const left = Math.max(bounds.left + 4, Math.min(anchor.right - size.width, bounds.right - size.width - 4));
      const below = anchor.bottom + 4;
      const top = below + size.height <= bounds.bottom ? below : Math.max(bounds.top + 4, anchor.top - size.height - 4);
      body.style.left = (left - bounds.left - layer.clientLeft) + 'px';
      body.style.top = (top - bounds.top - layer.clientTop) + 'px';
      body.querySelector('button,input')?.focus();
      body.addEventListener('focusout', event => {
        if (event.relatedTarget && !body.contains(event.relatedTarget) && event.relatedTarget !== trigger) dismissMenu();
      });
    }
    function popupTriggerButton(label, symbol, open) {
      const trigger = button(label, () => open(trigger), symbol);
      trigger.setAttribute('aria-haspopup', 'true');
      trigger.setAttribute('aria-expanded', 'false');
      return trigger;
    }
    function changeDensity(value) {
      const columns = value + 2;
      grid.style.setProperty('--cpl-card-width', 'calc((100% - ' + ((columns - 1) * 12) + 'px) / ' + columns + ' - .5px)');
    }
    function densityMenu(trigger) {
      const box = el('div', 'cpl-popover cpl-density');
      const range = el('input');
      range.type = 'range';
      range.min = 1;
      range.max = 5;
      range.value = read().density;
      range.setAttribute('aria-label', '视图密度');
      range.oninput = () => changeDensity(Number(range.value));
      range.onchange = () => update(data => { data.density = Number(range.value); });
      const row = el('div', 'cpl-density-row');
      row.append(icon('sparse'), range, icon('dense'));
      box.append(el('span', '', '视图密度'), row);
      showPopup(trigger, box);
    }
    function renderGrid() {
      if (!list) return;
      const data = read();
      list.querySelectorAll('[role=tab]').forEach(btn => btn.setAttribute('aria-selected', String(tab === btn.dataset.tab)));
      addButton.hidden = tab !== 'mine';
      const all = new Map([...official, ...data.mine].map(item => [item.id, item]));
      let items = tab === 'official' ? official : data.mine;
      if (tab === 'recent') items = data.recent.map(id => all.get(id)).filter(Boolean);
      const filter = search.value.trim().toLocaleLowerCase();
      visible = items.filter(item => (item.title + '\n' + item.text).toLocaleLowerCase().includes(filter));
      grid.replaceChildren(...visible.map(card));
      const ids = new Set(visible.map(item => item.id));
      for (const id of selected) if (!ids.has(id)) selected.delete(id);
      if (!visible.length) {
        const empty = el('div', 'cpl-empty', filter ? '没有找到匹配的提示词预设' : '暂无' + {mine:'我的', recent:'最近使用的', official:'官方'}[tab] + '提示词预设');
        if (filter) empty.append(el('small', '', '换个关键词或筛选条件试试'));
        else if (tab === 'mine') empty.append(button('创建提示词预设', () => editor({}, 'create'), null, 'cpl-new'));
        grid.append(empty);
      }
      renderSelection();
      changeDensity(data.density);
    }
    function renderSelection() {
      grid.querySelectorAll('.cpl-card-body').forEach(btn => btn.setAttribute('aria-pressed', String(selected.has(btn.dataset.presetId))));
      batch.replaceChildren();
      batch.hidden = !selected.size;
      if (!selected.size) return;
      const items = new Map(visible.map(item => [item.id, item]));
      const chosen = [...selected].map(id => items.get(id)).filter(Boolean);
      const all = el('input');
      all.type = 'checkbox';
      all.checked = chosen.length === visible.length;
      all.indeterminate = !all.checked;
      all.setAttribute('aria-label', '全选提示词');
      all.onchange = () => {
        if (chosen.length === visible.length) selected.clear();
        else visible.forEach(item => selected.add(item.id));
        renderSelection();
      };
      const count = el('label', 'cpl-count');
      count.append(all, '已选择 ' + chosen.length + ' 项');
      const cancel = button('取消', () => { selected.clear(); renderSelection(); });
      cancel.setAttribute('aria-label', '取消选择提示词');
      batch.append(count, cancel);
      const mine = new Set(read().mine.map(item => item.id));
      if (chosen.every(item => mine.has(item.id))) {
        const remove = button('删除', () => removeItems(chosen), null, 'cpl-remove');
        remove.setAttribute('aria-label', '删除已选提示词');
        batch.append(remove);
      }
      batch.append(button('添加到画布', () => apply(chosen), null, 'cpl-primary'));
    }
    function removeItems(items) {
      const title = items.length === 1 ? '“' + items[0].title + '”' : '已选的 ' + items.length + ' 个提示词预设';
      if (!window.confirm('确定删除' + title + '？')) return;
      const ids = new Set(items.map(item => item.id));
      if (update(data => {
        data.mine = data.mine.filter(row => !ids.has(row.id));
        data.recent = data.recent.filter(id => !ids.has(id));
      })) {
        if (layers.at(-1) !== list) closeLayer(layers.at(-1));
        renderGrid();
      }
    }
    function card(item) {
      const article = el('article', 'cpl-card');
      const tile = el('div', 'cpl-tile');
      const select = button('', () => {
        if (selected.has(item.id)) selected.delete(item.id);
        else selected.add(item.id);
        renderSelection();
      }, null, 'cpl-card-body');
      select.dataset.presetId = item.id;
      select.setAttribute('aria-label', '选择提示词：' + item.title);
      select.append(el('span', 'cpl-excerpt', item.text));
      const eye = button('查看', () => preview(item), 'eye', 'cpl-eye');
      const use = button('添加到画布', () => apply(item), null, 'cpl-use');
      tile.append(select, eye, use);
      const caption = el('div', 'cpl-caption');
      const title = el('span', '', item.title);
      title.title = item.title;
      caption.append(title, popupTriggerButton('更多操作', 'more', trigger => actions(item, trigger, false)));
      article.append(tile, caption);
      return article;
    }
    async function apply(selection) {
      if (applying) return;
      applying = true;
      try {
        const items = Array.isArray(selection) ? selection : [selection];
        const payload = items.map(({title,text}) => ({title,text}));
        if (!options.onApply || await options.onApply(Array.isArray(selection) ? payload : payload[0]) === false) {
          notice('无法添加到画布，请重新选择目标节点。');
          return;
        }
        const ids = items.map(item => item.id);
        update(data => { data.recent = [...ids, ...data.recent.filter(id => !ids.includes(id))]; });
        close();
      } catch {
        notice('添加失败，请重试。');
      } finally { applying = false; }
    }
    function saveCopy(item, mine) {
      const title = mine ? [...item.title].slice(0,15).join('') + ' - 副本' : item.title;
      if (update(data => data.mine.unshift({id: 'user-' + crypto.randomUUID(), title, text:item.text}))) {
        if (layers.at(-1) !== list) closeLayer(layers.at(-1));
        if (mine && tab !== 'mine') setTab('mine');
        else renderGrid();
        notice(mine ? '已创建副本' : '已保存到我的提示词库');
      }
    }
    async function copy(item) {
      try {
        await navigator.clipboard.writeText(item.text);
        notice('已复制提示词');
      } catch { notice('复制失败，可在「查看」中选中正文复制。'); }
    }
    function actions(item, trigger, inDetail) {
      const box = el('div', 'cpl-popover cpl-menu');
      box.setAttribute('role', 'menu');
      const mine = read().mine.some(row => row.id === item.id);
      function choice(label, run) {
        const btn = button(label, () => { dismissMenu(true); run(); });
        btn.setAttribute('role', 'menuitem');
        box.append(btn);
      }
      choice('复制', () => copy(item));
      choice('编辑', () => {
        if (inDetail) closeLayer(layers.at(-1));
        editor(item, mine ? 'edit' : 'fork');
      });
      if (!inDetail) choice('查看', () => preview(item));
      choice(mine ? '创建副本' : '保存为我的', () => saveCopy(item, mine));
      if (!inDetail) choice('添加到画布', () => apply(item));
      if (mine) choice('删除', () => removeItems([item]));
      box.addEventListener('keydown', event => {
        const choices = [...box.children];
        if (['ArrowDown', 'ArrowUp'].includes(event.key)) {
          event.preventDefault();
          const i = choices.indexOf(document.activeElement);
          choices[(i + (event.key === 'ArrowDown' ? 1 : -1) + choices.length) % choices.length].focus();
        }
      });
      showPopup(trigger, box);
    }
    function preview(initial) {
      const layer = dialog(initial.title, 'preview');
      let current = initial;
      const title = el('h2');
      const closeBtn = button('关闭预览', () => closeLayer(layer), 'close');
      const bar = el('header', 'cpl-heading');
      bar.append(title, popupTriggerButton('更多操作', 'more', trigger => actions(current, trigger, true)), closeBtn);
      const body = el('div', 'cpl-detail-text');
      body.tabIndex = 0;
      const footer = el('footer', 'cpl-footer');
      footer.append(button('添加到画布', () => apply(current), null, 'cpl-primary'));
      const prev = button('上一个提示词', () => move(-1), 'previous', 'cpl-prev');
      const next = button('下一个提示词', () => move(1), 'next', 'cpl-next');
      function draw() {
        title.textContent = current.title;
        layer.setAttribute('aria-label', current.title);
        body.textContent = current.text;
        body.scrollTop = 0;
        const i = visible.findIndex(row => row.id === current.id);
        prev.hidden = i <= 0;
        next.hidden = i < 0 || i >= visible.length - 1;
      }
      function move(step) {
        const i = visible.findIndex(row => row.id === current.id);
        const target = visible[i + step];
        if (i < 0 || !target) return;
        dismissMenu();
        current = target;
        draw();
      }
      layer.addEventListener('keydown', event => {
        if (!popup && (event.key === 'ArrowLeft' || event.key === 'ArrowRight')) {
          event.preventDefault();
          move(event.key === 'ArrowLeft' ? -1 : 1);
        }
      });
      layer.append(bar, body, footer, prev, next);
      draw();
      layer.showModal();
      closeBtn.focus();
    }
    function editor(item, mode) {
      const title = mode === 'edit' || mode === 'fork' ? '编辑提示词' : '保存为预设提示词';
      const initialName = item.title || '';
      const initialText = item.text || '';
      function changed() { return name.value !== initialName || content.value !== initialText; }
      function canDismiss() { return !changed() || window.confirm('您有未保存的更改，确定要退出吗？\n退出后将不保存当前内容'); }
      const layer = dialog(title, 'editor', canDismiss);
      function cancel() { if (canDismiss()) closeLayer(layer); }
      const form = el('form', 'cpl-form');
      const bar = el('header', 'cpl-heading');
      const name = el('input');
      name.required = true;
      name.value = initialName;
      name.placeholder = '提示词预设名称';
      name.setAttribute('aria-label', name.placeholder);
      bar.append(name, button('关闭编辑', cancel, 'close'));
      const content = el('textarea');
      content.required = true;
      content.value = initialText;
      content.placeholder = '请输入提示词内容';
      content.setAttribute('aria-label', '提示词内容');
      const warning = el('p', 'cpl-validation');
      warning.setAttribute('role', 'status');
      const footer = el('footer', 'cpl-footer');
      const save = el('button', 'cpl-primary', mode === 'fork' ? '保存为我的' : '保存');
      save.type = 'submit';
      function validate() {
        const nameLength = Array.from(name.value.trim()).length;
        const textLength = Array.from(content.value.trim()).length;
        name.setAttribute('aria-invalid', String(nameLength > 20));
        content.setAttribute('aria-invalid', String(textLength > 5000));
        warning.textContent = nameLength > 20 ? '提示词预设名称最多 20 个字' : textLength > 5000 ? '提示词内容最多 5000 个字' : '';
        warning.hidden = !warning.textContent;
        save.disabled = !nameLength || !textLength || Boolean(warning.textContent) || (mode !== 'create' && !changed());
      }
      form.oninput = validate;
      validate();
      footer.append(button('取消', cancel), save);
      form.append(bar, content, warning, footer);
      form.onsubmit = event => {
        event.preventDefault();
        const titleValue = name.value.trim();
        validate();
        if (save.disabled) return;
        const value = {id: mode === 'edit' ? item.id : 'user-' + crypto.randomUUID(), title:titleValue, text:content.value.trim()};
        if (mode === 'edit') {
          const latest = read().mine.find(row => row.id === item.id);
          if (!latest) {
            closeLayer(layer);
            renderGrid();
            notice('这条提示词已被删除。');
            return;
          }
          if ((latest.title !== initialName || latest.text !== initialText)
            && !window.confirm('这条提示词已在其他窗口修改，确定覆盖最新内容吗？')) return;
        }
        const ok = update(data => {
          if (mode === 'edit') {
            const i = data.mine.findIndex(row => row.id === item.id);
            if (i < 0) throw new Error('missing');
            data.mine[i] = value;
          } else data.mine.unshift(value);
        });
        if (!ok) return;
        closeLayer(layer);
        if (list) {
          if (layers.at(-1) !== list) closeLayer(layers.at(-1));
          if (mode === 'create') setTab('mine');
          else renderGrid();
          notice('已保存到我的提示词库');
        }
      };
      layer.append(form);
      layer.showModal();
      name.focus();
    }
    function setTab(id) {
      tab = id;
      selected.clear();
      search.value = '';
      grid.scrollTop = 0;
      update(data => { data.tab = tab; });
      renderGrid();
    }
    function open() {
      list = dialog('提示词库', 'library');
      const header = el('header', 'cpl-heading');
      const tablist = el('div', 'cpl-tabs');
      tablist.setAttribute('role', 'tablist');
      for (const [id, label] of Object.entries(tabs)) {
        const btn = button(label, () => setTab(id));
        btn.dataset.tab = id;
        btn.setAttribute('role', 'tab');
        tablist.append(btn);
      }
      header.append(tablist, button('关闭提示词库', () => closeLayer(list), 'close'));
      const toolbar = el('div', 'cpl-controls');
      const searchBox = el('label', 'cpl-search');
      search = el('input');
      search.type = 'search';
      search.setAttribute('aria-label', '搜索提示词预设');
      search.placeholder = '搜索提示词预设…';
      search.oninput = () => { selected.clear(); grid.scrollTop = 0; renderGrid(); };
      searchBox.append(icon('search'), search);
      addButton = button('创建提示词预设', () => editor({}, 'create'), null, 'cpl-new');
      toolbar.append(searchBox, popupTriggerButton('视图管理', 'settings', densityMenu), addButton);
      grid = el('div', 'cpl-grid');
      grid.addEventListener('scroll', () => dismissMenu());
      batch = el('div', 'cpl-batch');
      list.append(header, toolbar, grid, batch);
      renderGrid();
      list.showModal();
      search.focus();
    }
    active = {open, close};
    return active;
  }
  window.CanvasPromptLibrary = Object.freeze({
    open(options = {}) { createSession(options).open(); },
    hasSavedText({text = '', workspaceKey}) {
      const prompt = text.trim();
      return !!prompt && readShelf(storageKey(workspaceKey)).mine.some(item => item.text === prompt);
    },
    saveFromNode({title = '', text = '', workspaceKey}) {
      const scope = storageKey(workspaceKey);
      const data = readShelf(scope);
      const name = Array.from(title.trim()).slice(0,20).join('').trimEnd();
      const prompt = text.trim();
      if (!name || !prompt || Array.from(prompt).length > 5000 || data.mine.some(item => item.text === prompt)) return false;
      data.mine.unshift({id:'user-' + crypto.randomUUID(), title:name, text:prompt});
      writeShelf(scope, data);
      return true;
    },
  });
})();
