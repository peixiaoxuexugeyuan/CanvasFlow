(() => {
  'use strict';

  const row = document.getElementById('filmGuidanceRow');
  const toggle = document.getElementById('filmGuidanceToggle');
  const slots = document.createElement('div');
  slots.className = 'fg-slots';
  row.append(slots);
  const labels = { style: '风格', palette: '配色', composition: '构图', rhythm: '节奏', camera: '相机' };
  const cameraFields = { camera: '相机', lens: '镜头', focal: '焦距', aperture: '光圈' };
  const shapes = {
    style: '<path d="M4 6h16v13H4zM4 10h16M8 6l3 4m2-4 3 4"/>',
    palette: '<path d="M12 3a9 9 0 1 0 0 18c2.5 0 3-1.7 2-3-1.1-1.6 0-3 1.8-3H18c4.7 0 3.5-8.9-2-11a10 10 0 0 0-4-1Z"/><path d="M7 10h.1m3-3h.1m4.5 0h.1M18 10h.1" stroke-width="2.8"/>',
    composition: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M9 5v14m6-14v14M3 10h18M3 14h18"/>',
    rhythm: '<path d="M3 10v4m4-8v12m5-16v20m5-16v12m4-8v4"/>',
    camera: '<path d="m4 7 4.2-.1L10 4h4l2 3h4v12H4z"/><circle cx="12" cy="13" r="3"/>',
    lens: '<rect x="2" y="6" width="14" height="12" rx="3"/><path d="m16 10 5-3v10l-5-3"/>',
    focal: '<path d="M3 8V4h5m8 0h5v4M3 16v4h5m13-4v4h-5m-8-6 4-7 4 7m-6-2h4"/>',
    aperture: '<circle cx="12" cy="12" r="9"/><path d="m12 3 5 8-1 8m5-7-9 4-8-3m3 6 1-10 7-5"/>',
    star: '<path d="m12 3 2.7 5.7 6.3.9-4.5 4.4 1 6.3L12 17.4l-5.5 2.9 1-6.3L3 9.6l6.3-.9z"/>',
    view: '<path d="M3 7h7m4 0h7M3 17h11m4 0h3"/><circle cx="12" cy="7" r="2"/><circle cx="16" cy="17" r="2"/>',
    grid: '<rect x="3" y="3" width="18" height="18" rx="3"/><path d="M12 3v18M3 12h18"/>',
    gallery: '<rect x="6" y="4" width="12" height="16" rx="2"/><path d="M3 7v10m18-10v10"/>',
    search: '<circle cx="10" cy="10" r="6.5"/><path d="m15 15 6 6"/>',
    close: '<path d="m6 6 12 12M18 6 6 18"/>',
    previous: '<path d="m15 5-7 7 7 7"/>',
    next: '<path d="m9 5 7 7-7 7"/>',
    more: '<circle cx="4" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="20" cy="12" r="1"/>',
  };
  let session;
  let lastRow = '';
  const bridge = () => window.CanvasFlowFilmBridge;
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  };
  function icon(key) {
    const node = el('span', 'fg-icon');
    node.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">' + shapes[key] + '</svg>';
    return node;
  }
  function button(label, action, cls = '', glyph) {
    const btn = el('button', cls, glyph ? undefined : label);
    btn.type = 'button';
    if (glyph) {
      btn.append(icon(glyph));
      btn.title = label;
      btn.setAttribute('aria-label', label);
    }
    btn.addEventListener('click', action);
    return btn;
  }
  function readLibrary(project) {
    let value;
    try { value = JSON.parse(localStorage.getItem('canvasflow.film-guidance.' + project)); } catch {}
    return {
      custom: Array.isArray(value?.custom) ? value.custom : [],
      favorites: Array.isArray(value?.favorites) ? value.favorites : [],
      recent: Array.isArray(value?.recent) ? value.recent : [],
      views: value?.views || {},
    };
  }
  function updateLibrary(project, change) {
    const value = readLibrary(project);
    change(value);
    localStorage.setItem('canvasflow.film-guidance.' + project, JSON.stringify(value));
  }
  function thumb(kind, item, large = false, controls = false) {
    const wrap = el('span', 'fg-thumb fg-thumb-' + kind);
    if (kind === 'palette' && item?.colors?.length) {
      const swatches = el('span','fg-swatches');
      if (item.cover) { const cover = el('img'); cover.alt = ''; cover.src = item.cover; wrap.append(cover); }
      for (const color of item.colors) {
        if (!/^#[0-9a-f]{3,8}$/i.test(color)) continue;
        const swatch = el('i');
        swatch.style.backgroundColor = color;
        swatches.append(swatch);
      }
      wrap.append(swatches);
    } else if (item?.cover || item?.preview) {
      // These official covers contain the complete animation, including the cut markers.
      const animatedCover = kind === 'rhythm' && /^assets\/film-guidance\/rhythm-\d+\.webp$/.test(item.cover);
      const url = (large && !animatedCover && item.preview) || item.cover || item.preview;
      if (large && /\.(mp4|webm|mov)(?:$|[?#])/i.test(url)) {
        const video = el('video');
        video.src = url;
        video.controls = controls;
        video.poster = item.cover || '';
        video.autoplay = true;
        video.muted = true;
        video.loop = true;
        video.playsInline = true;
        wrap.append(video);
      } else {
        const img = el('img');
        img.alt = '';
        img.loading = large ? 'eager' : 'lazy';
        img.src = url;
        wrap.append(img);
      }
    } else wrap.append(icon(kind));
    return wrap;
  }
  function modal(title, cls) {
    const dialog = el('dialog', 'fg-dialog ' + cls);
    dialog.setAttribute('aria-label', title);
    document.body.append(dialog);
    dialog.addEventListener('click', event => {
      if (event.target !== dialog) return;
      const box = dialog.getBoundingClientRect();
      if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) dialog.close();
    });
    dialog.addEventListener('close', () => dialog.remove(), { once: true });
    dialog.showModal();
    return dialog;
  }
  let slotPreview, slotTimer;
  function dismissSlotPreview() {
    clearTimeout(slotTimer);
    slotPreview?.remove();
    slotPreview = null;
  }
  function showSlotPreview(anchor,kind,item,camera) {
    const delay = slotPreview ? 0 : 60;
    dismissSlotPreview();
    slotTimer = setTimeout(() => {
      if (!anchor.isConnected || row.hidden || row.inert) return;
      const popup = el('div','fg-slot-preview');
      popup.setAttribute('role','tooltip');
      if (kind === 'camera') {
        popup.classList.add('fg-slot-camera-preview');
        for (const [key,label] of Object.entries(cameraFields)) {
          const line = el('div');
          line.setAttribute('aria-label',label);
          const value = bridge().cameraItems(key).find(entry => entry.key === camera[key]);
          line.append(icon(key),el('span','',value?.name || 'Auto'));
          popup.append(line);
        }
      } else {
        popup.append(thumb(kind,item.cover ? {cover:item.cover} : item));
      }
      const bounds = anchor.getBoundingClientRect();
      popup.style.left = Math.max(8,Math.min(innerWidth - 208,bounds.left + bounds.width/2 - 100)) + 'px';
      popup.style.top = (bounds.top >= 129 ? bounds.top - 121 : Math.min(innerHeight - 121,bounds.bottom + 8)) + 'px';
      document.body.append(popup);
      slotPreview = popup;
    },delay);
  }
  row.addEventListener('pointerleave',dismissSlotPreview);
  row.addEventListener('pointerdown',dismissSlotPreview,true);
  row.addEventListener('keydown',e => { if (e.key === 'Escape') dismissSlotPreview(); });
  window.addEventListener('scroll',dismissSlotPreview,true);
  window.addEventListener('resize',dismissSlotPreview);
  function sync() {
    const api = bridge();
    const target = api?.target();
    const sameSession = !session || (target?.id === session.id && api?.projectId() === session.project);
    if (!sameSession) session.close();
    const visible = !!target && ['image', 'video'].includes(target.type);
    toggle.hidden = !visible;
    const open = visible && api.openState(target.id) !== false;
    toggle.setAttribute('aria-expanded', String(Boolean(open)));
    row.hidden = !visible;
    row.inert = !open;
    row.setAttribute('aria-hidden', String(!open));
    if (!open) dismissSlotPreview();
    if (!visible) { lastRow = ''; slots.replaceChildren(); return; }
    const values = api.get(target.id) || {};
    const camera = api.camera?.(target.id);
    const signature = JSON.stringify([target.id, target.type, values, camera]);
    if (signature === lastRow) return;
    dismissSlotPreview();
    lastRow = signature;
    slots.replaceChildren();
    for (const kind of Object.keys(labels)) {
      if (kind === 'rhythm' && target.type !== 'video') continue;
      let item = values[kind];
      if (kind === 'camera' && camera?.enabled) {
        const name = Object.keys(cameraFields).filter(k => camera[k] && camera[k].toLowerCase() !== 'auto').map(k => api.cameraItems(k).find(entry => entry.key === camera[k])?.name).filter(Boolean).join(' · ');
        item = { name: name || labels.camera };
      }
      const group = el('div', 'fg-slot');
      const label = item?.name || labels[kind];
      const btn = button(label, () => kind === 'camera' ? openCamera(target) : openLibrary(kind, target), 'fg-slot-main');
      const cover = !item || kind === 'camera' ? { cover: 'assets/film-guidance/' + kind + '.png' } : item;
      btn.replaceChildren(thumb(kind, cover), el('span', 'fg-slot-label', label));
      btn.setAttribute('aria-label', item ? labels[kind] + ' · ' + label : '选择' + labels[kind]);
      btn.setAttribute('aria-haspopup', 'dialog');
      group.append(btn);
      group.addEventListener('pointerenter',e => {
        if (item && e.pointerType !== 'touch') showSlotPreview(group,kind,item,camera);
        else dismissSlotPreview();
      });
      if (item) {
        group.classList.add('has-value');
        btn.addEventListener('focus', () => { if (btn.matches(':focus-visible')) showSlotPreview(group,kind,item,camera); });
        btn.addEventListener('blur',dismissSlotPreview);
        group.append(button('清除' + labels[kind], () => {
          if (kind === 'camera') api.setCamera(target.id, { enabled: false });
          else api.apply(target.id, kind, null);
          sync();
        }, 'fg-clear', 'close'));
      }
      slots.append(group);
    }
  }
  toggle.addEventListener('click', () => {
    const api = bridge(), target = api?.target();
    if (target) api.setOpen(target.id, !api.openState(target.id));
    sync();
  });
  // The attached dock is clamped to the viewport. Track the actual reveal height
  // so its controls stay on screen throughout the transition, including reversals.
  new ResizeObserver(() => bridge()?.positionDock()).observe(row);
  function bindSession(dialog, target) {
    const entry = { id: target.id, project: bridge().projectId(), close: () => dialog.close() };
    session = entry;
    dialog.addEventListener('close', () => {
      if (session === entry) { session = null; sync(); }
    }, { once: true });
    return entry;
  }
  function addPromptEditor(header, parentDialog, kind, getItems, getSelection, onSaved) {
    const api = bridge();
    if (!api.canEditPrompts()) return;
    const entry = button('提示词编辑', () => {
      const groups = kind === 'camera' ? Object.entries(cameraFields) : [[kind,labels[kind]]];
      const tabs = groups.map(([group,label]) => ({
        id:group, label, kind:'filmGuidance',
        sub:'选择参数后，生成时会使用这里保存的提示词。修改对本机所有项目生效。',
        items:getItems(group).map(item => ({
          key:kind === 'camera' ? 'camera:' + group + ':' + item.key : kind + ':' + item.id,
          title:item.name,
          defaultPrompt:item.prompt || '',
        })),
      }));
      api.editPrompts({parentDialog, onSaved, title:labels[kind] + ' · 提示词编辑', tabs, ...getSelection()});
    }, 'fg-edit-prompts');
    header.append(entry);
  }
  function openCamera(target) {
    const api = bridge();
    const draft = { ...(api.camera(target.id) || {}) };
    if (!draft.enabled) for (const key of Object.keys(cameraFields)) draft[key] = 'auto';
    const dialog = modal('相机设置', 'fg-camera');
    bindSession(dialog, target);
    const header = el('header', 'fg-head'), grid = el('div', 'fg-camera-grid'), foot = el('footer', 'fg-foot');
    const finder = el('div', 'fg-finder'), image = el('img'), hud = el('div', 'fg-hud');
    const localPreview = 'assets/film-guidance/viewfinder.webp';
    image.alt = '相机取景预览';
    image.referrerPolicy = 'no-referrer';
    const previewNote = el('small', 'fg-preview-note','当前组合预览暂不可用，显示默认取景');
    previewNote.hidden = true;
    image.onload = () => finder.setAttribute('aria-busy','false');
    image.onerror = () => {
      if (remotePreview && image.getAttribute('src') !== remotePreview && previewNote.hidden && image.getAttribute('src') !== localPreview) {
        image.src = remotePreview;
        return;
      }
      finder.setAttribute('aria-busy','false');
      if (image.getAttribute('src') !== localPreview) {
        previewNote.hidden = false;
        image.src = localPreview;
      }
    };
    finder.append(image, hud, previewNote);
    let requestedPreview = '', remotePreview = '';
    const fields = Object.keys(cameraFields);
    let activeField = fields.find(key => draft[key] && draft[key] !== 'auto') || 'camera';
    const canonical = window.CANVASFLOW_CAMERA_LIBRARY || {};
    const normalize = key => (key || '').toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '');
    const defaults = fields.map(key => normalize(canonical[key]?.find(item => item.default)?.key));
    const wheels = Object.entries(cameraFields).map(([key, label]) => {
      const items = [{key:'auto', name:'Auto'}, ...api.cameraItems(key).filter(item => item.key.toLowerCase() !== 'auto')];
      const column = el('section', 'fg-wheel');
      const value = el('div', 'fg-wheel-value');
      value.tabIndex = 0;
      value.setAttribute('role', 'spinbutton');
      value.setAttribute('aria-label', label);
      value.setAttribute('aria-valuemin', '0');
      value.setAttribute('aria-valuemax', String(items.length - 1));
      const index = () => Math.max(0, items.findIndex(item => item.key === draft[key]));
      const track = el('div','fg-wheel-track');
      for (const item of items) {
        const face = el('span','fg-wheel-face');
        const glyph = key === 'focal' && item.key !== 'auto' ? el('b','fg-focal-number',item.name.match(/[\d.]+/)?.[0] || item.name) : icon(key);
        face.append(item.thumb ? thumb('camera', {cover:item.thumb}) : glyph, el('span','',item.name));
        track.append(face);
      }
      track.setAttribute('aria-hidden','true');
      value.append(track);
      function shift(delta) {
        const nextIndex = Math.max(0,Math.min(items.length - 1,index() + delta));
        if (nextIndex === index()) return;
        activeField = key;
        draft[key] = items[nextIndex].key;
        paint();
      }
      const prev = button('上一个' + label, () => shift(-1), 'fg-wheel-arrow', 'previous');
      const next = button('下一个' + label, () => shift(1), 'fg-wheel-arrow', 'next');
      value.onkeydown = event => {
        if (!['ArrowUp','ArrowDown'].includes(event.key)) return;
        event.preventDefault(); shift(event.key === 'ArrowUp' ? -1 : 1);
      };
      let lastStep = -Infinity;
      column.addEventListener('wheel', event => {
        event.preventDefault();
        const delta = event.deltaY * (event.deltaMode ? 16 : 1);
        if (performance.now() - lastStep < 350 || Math.abs(delta) < 15) return;
        shift(Math.sign(delta)); lastStep = performance.now();
      }, {passive:false});
      let touchY;
      value.onpointerdown = e => { touchY = e.clientY; value.setPointerCapture(e.pointerId); };
      value.onpointerup = e => { if (Math.abs(e.clientY - touchY) > 12) shift(Math.sign(touchY - e.clientY)); };
      column.append(prev, value, next, el('strong','',label));
      grid.append(column);
      return {key, items, index, value, track, prev, next};
    });
    const reset = button('全部重置', () => { for (const key in cameraFields) draft[key] = 'auto'; paint(); });
    function paint() {
      const keys = [], values = {};
      for (const {key, items, index, value, track, prev, next} of wheels) {
        const item = items[index()];
        values[key] = item.name;
        const preset = item.key === 'auto' ? items.find(entry => entry.default) || items[1] : item;
        keys.push(normalize(preset?.key));
        track.style.transform = 'translateY(' + (-100 * index()) + '%)';
        prev.disabled = index() === 0;
        next.disabled = index() === items.length - 1;
        value.setAttribute('aria-valuenow', String(index()));
        value.setAttribute('aria-valuetext', item.name);
      }
      reset.hidden = wheels.every(wheel => wheel.index() === 0);
      remotePreview = keys.includes('') ? '' : 'https://video.zzzapi.xyz/catalog-media/camera_v2/' + keys.join('_') + '.png?x-oss-process=image/resize,w_750,m_lfit/format,webp';
      let preview = remotePreview || localPreview;
      const differences = fields.map((key, i) => keys[i] === defaults[i] ? '' : key).filter(Boolean);
      if (!differences.length && remotePreview) preview = 'assets/film-guidance/camera/camera-default.webp';
      if (differences.length === 1) {
        const field = differences[0], slug = keys[fields.indexOf(field)];
        if (canonical[field]?.some(entry => normalize(entry.key) === slug))
          preview = 'assets/film-guidance/camera/camera-' + field + '-' + slug + '.webp';
      }
      if (preview !== requestedPreview) {
        requestedPreview = preview;
        previewNote.hidden = true;
        finder.setAttribute('aria-busy','true');
        image.src = preview;
      }
      hud.replaceChildren(...['16:9', values.focal, values.aperture, 'ISO Auto', 'WB 5600K', 'BAT 100%'].map(text => el('span','',text)));
    }
    header.append(el('h2', '', '相机设置'), reset);
    addPromptEditor(header, dialog, 'camera',
      key => api.cameraItems(key).filter(item => item.key.toLowerCase() !== 'auto'),
      () => ({tab:activeField,selectedKey:'camera:' + activeField + ':' + draft[activeField]}));
    header.append(button('关闭', () => dialog.close(), 'fg-square', 'close'));
    foot.append(button('确认', () => {
      api.setCamera(target.id, { ...draft, enabled: Object.keys(cameraFields).some(k => draft[k] && draft[k] !== 'auto') });
      dialog.close();
    }, 'fg-primary'));
    dialog.append(header, finder, grid, foot);
    paint();
  }
  function openLibrary(kind, target) {
    const api = bridge(), label = labels[kind], project = api.projectId();
    const dialog = modal(label, 'fg-library');
    const owner = bindSession(dialog, target);
    const title = kind === 'style' ? '影视风格库' : '官方' + label;
    const chosen = api.get(target.id)?.[kind];
    let tab = 'builtIn', term = '', category = '', selected = chosen?.id || '';
    const canSwitchView = kind === 'style' || kind === 'rhythm';
    let view = canSwitchView && readLibrary(project).views[kind] !== 'grid' ? 'gallery' : 'grid';
    let list = [], menu, detail;
    const header = el('header', 'fg-head'), tabs = el('div', 'fg-tabs');
    const tools = el('div', 'fg-tools'), field = el('label', 'fg-search'), query = el('input');
    const grid = el('div', 'fg-results'), foot = el('footer', 'fg-foot');
    const types = el('select', 'fg-categories'), views = el('div', 'fg-view');
    const isGallery = () => view === 'gallery' && (kind !== 'style' || tab === 'builtIn');
    const shelf = () => readLibrary(project);
    const builtIn = () => window.CanvasFlowGuideCatalog?.[kind] || [];
    const custom = () => kind === 'palette' ? shelf().custom : [];
    const all = () => [...custom(), ...builtIn()];
    const token = id => kind + ':' + id;
    const save = change => updateLibrary(project, change);
    function apply(item) {
      if (!item || session !== owner || api.target()?.id !== target.id || api.projectId() !== project) return;
      if (api.apply(target.id, kind, item) === false) return;
      save(s => { const id = token(item.id); s.recent = [id, ...s.recent.filter(v => v !== id)].slice(0, 150); });
      detail?.close();
      dialog.close();
      sync();
    }
    function editPalette(item) {
      const initial = item && (custom().some(e => e.id === item.id) ? item : { ...item, id: undefined });
      window.CanvasFlowGuidePalette.edit(initial || null, {
        pickImage: () => api.pickImage(),
        onSave(value) {
          if (session !== owner) return;
          const stored = { ...value, id: value.id || crypto.randomUUID() };
          save(s => { s.custom = [stored, ...s.custom.filter(x => x.id !== stored.id)]; });
          tab = 'mine'; term = ''; query.value = ''; selected = stored.id; paint();
        },
      });
    }
    function favorite(item) {
      const id = token(item.id);
      save(s => { s.favorites = s.favorites.includes(id) ? s.favorites.filter(x => x !== id) : [...s.favorites, id]; });
      paint();
    }
    function showDetail(item) {
      detail?.close();
      detail = modal('查看' + label, 'fg-detail fg-film-detail');
      const current = detail;
      const media = el('div', 'fg-detail-media'), side = el('aside','fg-detail-side');
      const bar = el('header', 'fg-head'), info = el('div','fg-detail-info'), actions = el('footer','fg-foot');
      bar.append(el('h2','',item.name));
      const description = el('p');
      const refreshDescription = () => { description.textContent = item.description || api.itemPrompt(kind,item); };
      refreshDescription();
      addPromptEditor(bar,current,kind,all,() => ({selectedKey:token(item.id)}),refreshDescription);
      bar.append(button('关闭',() => current.close(),'fg-square','close'));
      if (description.textContent) info.append(description);
      const facts = el('dl');
      const date = new Date(item.publishedAt || item.createdAt || '');
      const stamp = Number.isNaN(date.getTime()) ? '—' : date.toLocaleString('sv-SE').slice(0,16);
      for (const [key,value] of [['创作者','CanvasFlow'],['创建于',stamp],
        ['应用次数',Number.isFinite(item.displayUseCount) ? item.displayUseCount.toLocaleString('zh-CN') : '—']]) {
        const entry = el('dd','',value);
        if (key === '应用次数' && item.useCountAsOf) {
          entry.title = '截至 ' + item.useCountAsOf;
          entry.setAttribute('aria-label',value + '，' + entry.title);
        }
        if (key === '创作者') {
          const avatar = el('span','brand-orb fg-detail-avatar');
          avatar.setAttribute('aria-hidden','true');
          entry.prepend(avatar);
        }
        facts.append(el('dt','',key),entry);
      }
      info.append(facts);
      const star = button('收藏',() => { favorite(item); updateStar(); },'fg-square fg-star','star');
      function updateStar() {
        const active = shelf().favorites.includes(token(item.id));
        star.setAttribute('aria-pressed',String(active));
        star.setAttribute('aria-label',active ? '取消收藏' : '收藏'); star.title = star.getAttribute('aria-label');
      }
      updateStar();
      const examples = item.exampleUrls?.length ? item.exampleUrls : [item.cover || item.preview];
      let index = 0;
      const step = amount => {
        if (!examples[index + amount]) return;
        index += amount; draw();
      };
      const prev = button('上一个示例',() => step(-1),'fg-example-step prev','previous');
      const next = button('下一个示例',() => step(1),'fg-example-step next','next');
      function draw() {
        const cover = examples[index] || item.cover;
        const preview = /\.(mp4|webm|mov)(?:$|[?#])/i.test(cover) ? cover : '';
        media.style.setProperty('--glow-image','url(' + JSON.stringify(preview ? item.cover : cover) + ')');
        media.replaceChildren(thumb(kind,{cover:preview ? item.cover : cover,preview},true,true));
        prev.disabled = index === 0; next.disabled = index === examples.length - 1;
      }
      draw();
      actions.append(star,button('确定',() => apply(item),'fg-primary'));
      side.append(bar,info,actions); current.append(media,side);
      if (examples.length > 1) {
        current.append(prev,next);
        current.addEventListener('keydown',e => {
          if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); step(e.key === 'ArrowLeft' ? -1 : 1); }
        });
      }
    }
    function closeMenu() {
      menu?.remove(); menu = null;
      views.firstElementChild?.setAttribute('aria-expanded','false');
    }
    function confirmRemoval(item) {
      const box = modal('删除配色', 'fg-confirm');
      box.append(el('h2', '', '删除「' + item.name + '」？'), button('取消', () => box.close()), button('删除', () => {
        save(s => {
          s.custom = s.custom.filter(x => x.id !== item.id);
          s.favorites = s.favorites.filter(x => x !== token(item.id));
          s.recent = s.recent.filter(x => x !== token(item.id));
        });
        box.close(); paint();
      }, 'fg-primary'));
    }
    function showMenu(item, anchor) {
      closeMenu();
      menu = el('div','fg-menu');
      menu.setAttribute('role','menu');
      const option = (name, fn) => menu.append(button(name, () => {closeMenu(); fn();}));
      if (canSwitchView) option('查看' + label, () => showDetail(item));
      option('确定', () => apply(item));
      if (kind === 'palette') option('编辑配色', () => editPalette(item));
      option(shelf().favorites.includes(token(item.id)) ? '取消收藏' : '收藏', () => favorite(item));
      if (custom().some(x => x.id === item.id)) {
        option('重命名', () => {
          const box = modal('重命名配色','fg-confirm');
          const input = el('input'); input.value = item.name; input.maxLength = 96;
          input.setAttribute('aria-label','配色名称');
          const submit = button('确定', () => {
            const name = input.value.trim();
            if (!name) { input.focus(); return; }
            save(state => { const entry = state.custom.find(x => x.id === item.id); if (entry) entry.name = name; });
            box.close(); paint();
          },'fg-primary');
          input.oninput = () => { submit.disabled = !input.value.trim(); };
          input.onkeydown = e => { if (e.key === 'Enter' && !e.isComposing) submit.click(); };
          box.append(el('h2','','重命名配色'),input,button('取消',() => box.close()),submit);
          input.select();
        });
        option('删除', () => confirmRemoval(item));
      }
      dialog.append(menu);
      const r = anchor.getBoundingClientRect(), d = dialog.getBoundingClientRect();
      menu.style.left = Math.max(4, Math.min(r.left - d.left, d.width - menu.offsetWidth - 8)) + 'px';
      menu.style.top = Math.max(4, Math.min(r.bottom - d.top + 3, d.height - menu.offsetHeight - 8)) + 'px';
      menu.querySelector('button')?.focus();
    }
    function card(item, isGallery = false) {
      const wrap = el('article', 'fg-card fg-' + kind + '-card');
      const pick = button(item.name, () => {
        if (isGallery && selected === item.id) { showDetail(item); return; }
        selected = selected === item.id ? '' : item.id; paint();
      }, 'fg-pick');
      pick.setAttribute('aria-label', item.name);
      pick.setAttribute('aria-pressed', String(selected === item.id));
      pick.replaceChildren(thumb(kind, item, isGallery), el('strong', '', item.name));
      wrap.append(pick);
      if (!isGallery) {
        const actions = el('div','fg-card-actions');
        const starred = shelf().favorites.includes(token(item.id));
        const star = button(starred ? '取消收藏' : '收藏', () => favorite(item), 'fg-square fg-star', 'star');
        star.setAttribute('aria-pressed', String(starred));
        actions.append(star);
        if (kind === 'style') actions.append(button('查看风格',() => showDetail(item),'fg-view-style'));
        const more = button('更多操作', () => showMenu(item, more), 'fg-square', 'more');
        actions.append(more); wrap.append(actions);
      }
      return wrap;
    }
    let stage, rail, caption, gridSignature;
    function renderGallery(index, state) {
      if (!stage) {
        stage = el('div','fg-gallery-stage fg-gallery-' + kind);
        rail = el('div','fg-gallery-rail');
        caption = el('div','fg-caption');
        stage.append(button('上一个', () => moveSlide(-1),'fg-step','previous'), rail,
          button('下一个', () => moveSlide(1),'fg-step','next'));
        grid.replaceChildren(stage,caption);
      }
      const current = list[index];
      stage.firstElementChild.disabled = index === 0;
      stage.lastElementChild.disabled = index === list.length - 1;
      const keep = new Set();
      for (let i = Math.max(0,index - 2); i <= Math.min(list.length - 1,index + 2); i++) {
        const item = list[i], offset = i - index;
        let slide = Array.from(rail.children).find(node => node.dataset.id === item.id);
        if (!slide) {
          slide = card(item,true);
          slide.dataset.id = item.id;
          if (item.cover) slide.style.setProperty('--glow-image','url(' + JSON.stringify(item.cover) + ')');
          rail.append(slide);
        }
        keep.add(slide);
        const distance = Math.abs(offset);
        // The spaces between centers include half of each card plus the gallery gap.
        slide.style.setProperty('--offset',offset);
        slide.style.setProperty('--shift', (Math.sign(offset) * (19.5 + distance * 61)) + '%');
        slide.style.setProperty('--scale',distance === 0 ? 1 : distance === 1 ? .82 : .7);
        slide.style.opacity = distance === 0 ? '1' : distance === 1 ? '.8' : '.6';
        slide.style.zIndex = String(3 - distance);
        slide.classList.toggle('is-center',offset === 0);
        slide.querySelector('.fg-pick').setAttribute('aria-pressed',String(offset === 0));
        const video = slide.querySelector('video');
        if (video) {
          if (distance <= 1 && video.paused) video.play().catch(() => {});
          else if (distance > 1) video.pause();
        }
      }
      for (const slide of Array.from(rail.children)) if (!keep.has(slide)) slide.remove();
      const starred = state.favorites.includes(token(current.id));
      const star = button(starred ? '取消收藏' : '收藏', () => favorite(current), 'fg-square fg-star', 'star');
      star.setAttribute('aria-pressed',String(starred));
      caption.replaceChildren(el('strong','',current.name),star);
    }
    function paint() {
      closeMenu();
      const state = shelf();
      for (const b of tabs.children) b.setAttribute('aria-selected', String(b.dataset.tab === tab));
      const rows = all();
      if (tab === 'recent') list = state.recent.map(id => rows.find(item => token(item.id) === id)).filter(Boolean);
      else if (tab === 'mine') list = rows.filter(item => custom().some(x => x.id === item.id) || state.favorites.includes(token(item.id)));
      else list = builtIn();
      list = list.filter(item => (!category || tab !== 'builtIn' || item.category === category) && (!term || [item.name,item.category,item.prompt].some(t => String(t || '').toLowerCase().includes(term))));
      types.hidden = types.options.length < 3 || tab !== 'builtIn';
      views.hidden = kind === 'style' && tab !== 'builtIn';
      grid.classList.toggle('is-gallery',isGallery());
      if (isGallery() && list.length && !list.some(item => item.id === selected)) selected = list[0].id;
      const pick = list.find(x => x.id === selected);
      if (isGallery() && list.length) {
        gridSignature = null;
        renderGallery(Math.max(0,list.indexOf(pick)),state);
      } else {
        stage = null;
        const signature = JSON.stringify([view,tab,list.map(item => item.id),state.custom,state.favorites,term]);
        if (gridSignature !== signature) {
          gridSignature = signature;
          grid.replaceChildren(...list.map(item => card(item)));
          if (!list.length) {
            const empty = el('div','fg-empty');
            empty.append(el('p','',term ? '没有匹配的' + label : '暂无' + label));
            if (tab === 'mine' && !term && kind !== 'palette') {
              if (kind === 'rhythm') empty.append(el('p','','收藏官方节奏后，可在这里使用。'));
              empty.append(button('浏览' + title, () => { tab = 'builtIn'; paint(); }));
            }
            grid.append(empty);
          }
        }
        grid.querySelectorAll('.fg-pick').forEach((btn,i) => btn.setAttribute('aria-pressed',String(list[i].id === selected)));
      }
      const candidate = pick;
      foot.replaceChildren();
      if (candidate) {
        const selectedThumb = el('span','fg-chosen');
        selectedThumb.setAttribute('role','img');
        selectedThumb.setAttribute('aria-label','已选' + label + ' · ' + candidate.name);
        selectedThumb.append(thumb(kind,candidate)); foot.append(selectedThumb);
      }
      foot.append(button('取消', () => dialog.close()));
      const confirm = button('确定', () => apply(candidate), 'fg-primary');
      confirm.disabled = !candidate; foot.append(confirm);
    }
    tabs.setAttribute('role','tablist');
    for (const [id, text] of [['mine',kind === 'style' ? '我的风格库' : '我的' + label],['builtIn',title],...(kind === 'style' ? [['recent','最近使用']] : [])]) {
      const b = button(text, () => { tab = id; paint(); });
      b.dataset.tab = id; b.setAttribute('role','tab'); tabs.append(b);
    }
    header.append(tabs);
    addPromptEditor(header,dialog,kind,all,() => ({selectedKey:token(selected)}));
    header.append(button('关闭', () => dialog.close(), 'fg-square', 'close'));
    query.type = 'search'; query.placeholder = '搜索' + label; query.setAttribute('aria-label',query.placeholder);
    query.oninput = () => {term = query.value.trim().toLowerCase(); paint();};
    field.append(icon('search'),query);
    types.setAttribute('aria-label', label + '分类');
    types.add(new Option('全部分类',''));
    new Set(builtIn().map(x=>x.category).filter(Boolean)).forEach(c => types.add(new Option(c,c)));
    types.onchange = () => {category = types.value; paint();};
    tools.append(field,types);
    if (kind === 'palette') {
      const create = button('创建配色', () => editPalette(null), 'fg-create');
      create.setAttribute('aria-label','创建配色');
      tools.append(create);
    }
    if (canSwitchView) {
      const viewButton = button('视图', () => {
        const wasOpen = menu?.parentElement === views;
        closeMenu();
        if (wasOpen) return;
        menu = el('div','fg-menu fg-view-menu');
        menu.setAttribute('role','group');
        menu.append(el('small','fg-view-title','视图'));
        for (const [format, name] of [['gallery','画廊'],['grid','宫格']]) {
          const option = button(name, () => {
            view = format;
            save(s => { s.views[kind] = format; });
            paint();
            viewButton.focus();
          });
          option.setAttribute('aria-pressed', String(view === format));
          option.prepend(icon(format));
          menu.append(option);
        }
        views.append(menu);
        viewButton.setAttribute('aria-expanded','true');
        menu.querySelector('[aria-pressed=true]').focus();
      }, 'fg-square','view');
      viewButton.setAttribute('aria-expanded','false');
      views.append(viewButton); tools.append(views);
    }
    dialog.append(header,tools,grid,foot);
    dialog.addEventListener('click', e => {
      if (menu && !menu.contains(e.target) && !views.contains(e.target) && !e.target.closest('[aria-label="更多操作"]')) closeMenu();
    });
    function moveSlide(offset) {
      const index = Math.max(0,list.findIndex(item => item.id === selected));
      const next = list[index + offset];
      if (next) { selected = next.id; paint(); }
    }
    dialog.addEventListener('keydown', e => {
      if (menu && e.key === 'Escape') {
        e.preventDefault();
        const isViewMenu = views.contains(menu);
        closeMenu();
        if (isViewMenu) views.firstElementChild.focus();
      } else if (isGallery() && !menu && !e.target.closest('input, select, [role=tablist]') && ['ArrowLeft','ArrowRight'].includes(e.key)) {
        e.preventDefault(); moveSlide(e.key === 'ArrowLeft' ? -1 : 1);
      }
    });
    let drag, suppressClick = false;
    grid.addEventListener('pointerdown', e => {
      suppressClick = false;
      if (e.button === 0 && e.isPrimary && e.target.closest('.fg-pick,.fg-neighbor') && view === 'gallery')
        drag = { id:e.pointerId, x:e.clientX };
    });
    grid.addEventListener('pointermove', e => {
      if (drag?.id !== e.pointerId || !(e.buttons & 1)) return;
      const delta = e.clientX - drag.x;
      if (Math.abs(delta) >= 4) {
        grid.setPointerCapture(e.pointerId);
        grid.classList.add('is-dragging');
        grid.style.setProperty('--fg-drag', delta + 'px');
        suppressClick = true;
      }
    });
    function endDrag(e) {
      if (drag?.id !== e.pointerId) return;
      const delta = e.clientX - drag.x;
      drag = null; grid.classList.remove('is-dragging'); grid.style.removeProperty('--fg-drag');
      if (e.type === 'pointerup' && Math.abs(delta) > 80) moveSlide(delta < 0 ? 1 : -1);
    }
    let wheelTravel = 0, lastWheel = 0, wheelDone = false, wheelDirection = 0, wheelTimer;
    grid.addEventListener('wheel', e => {
      if (!stage || !e.deltaX || Math.abs(e.deltaX) < Math.abs(e.deltaY)) return;
      e.preventDefault();
      const now = performance.now(), direction = Math.sign(e.deltaX);
      if (now - lastWheel > 180 || direction !== wheelDirection) { wheelDone = false; wheelTravel = 0; }
      wheelDirection = direction; lastWheel = now;
      if (wheelDone) return;
      wheelTravel += e.deltaX * (e.deltaMode ? 16 : 1);
      grid.classList.add('is-dragging');
      grid.style.setProperty('--fg-drag',Math.max(-96,Math.min(96,-wheelTravel)) + 'px');
      clearTimeout(wheelTimer);
      function releaseWheel() {
        grid.classList.remove('is-dragging'); grid.style.removeProperty('--fg-drag');
      }
      if (Math.abs(wheelTravel) > 24) { wheelDone = true; releaseWheel(); moveSlide(direction); }
      else wheelTimer = setTimeout(releaseWheel,180);
    },{passive:false});
    grid.addEventListener('pointerup',endDrag);
    grid.addEventListener('pointercancel',endDrag);
    grid.addEventListener('dragstart', e => { if (view === 'gallery') e.preventDefault(); });
    grid.addEventListener('click', e => {
      if (suppressClick && e.detail) { e.preventDefault(); e.stopImmediatePropagation(); suppressClick = false; }
    },true);
    dialog.addEventListener('close', () => {detail?.close();}, {once:true});
    paint();
  }
  window.CanvasFlowFilmGuide = { sync };
})();
