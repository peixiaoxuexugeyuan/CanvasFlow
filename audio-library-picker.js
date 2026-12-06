(() => {
  'use strict';

  const peaks = new Map();
  const pageSize = 12;

  function element(tag, className, content) {
    const item = document.createElement(tag);
    if (className) item.className = className;
    if (content != null) item.textContent = content;
    return item;
  }

  function button(text, label, handler) {
    const item = element('button', '', text);
    item.type = 'button';
    if (label) item.setAttribute('aria-label', label);
    item.onclick = handler;
    return item;
  }

  async function waveform(url, signal) {
    if (peaks.has(url)) return peaks.get(url);
    const response = await fetch(url, {signal, credentials:'same-origin'});
    if (!response.ok) throw Error('preview');
    const bytes = await response.arrayBuffer();
    if (signal.aborted || !bytes.byteLength || bytes.byteLength > 12 * 1024 * 1024) return [];
    const context = new OfflineAudioContext(1, 1, 22050);
    const audio = await context.decodeAudioData(bytes);
    const data = audio.getChannelData(0), values = [];
    for (let i = 0; i < 48; i++) {
      const start = Math.floor(data.length * i / 48), end = Math.floor(data.length * (i+1) / 48);
      let peak = 0;
      for (let j = start; j < end; j += Math.max(1, Math.floor((end-start)/512))) peak = Math.max(peak, Math.abs(data[j]));
      values.push(peak);
    }
    const max = Math.max(.01,...values);
    const normalized = values.map(value => value/max);
    if (peaks.size >= 240) peaks.delete(peaks.keys().next().value);
    peaks.set(url, normalized);
    return normalized;
  }

  window.openCanvasFlowAudioLibrary = function openCanvasFlowAudioLibrary({
    kind, library, mine, selected, limit, multiple = true, confirm, icons, loadLibrary, loadMine
  }) {
    const style = kind === 'style', noun = style ? '风格' : '音色', title = style ? '音乐风格' : '音色';
    const draft = new Map(selected.map(item => [item.id,item]));
    const lists = {library, mine:mine || []};
    const dialog = element('dialog','cf-audio-picker');
    dialog.setAttribute('aria-label',title);
    const header = element('header');
    const close = button('×','关闭' + title + '选择',() => dialog.close());
    header.append(element('h2','',title),close);
    const tools = element('div','cap-tools'), tabs = element('div','cap-tabs');
    let tab = 'library', view = 'cards', page = 1, focused = '';
    const tabButtons = new Map(), viewButtons = new Map();
    const search = element('input'); search.type = 'search'; search.placeholder = '搜索' + noun;
    search.setAttribute('aria-label',search.placeholder);
    let player = null, playingId = '', error = false, pendingSeek = null;
    function stop() {
      if (player) {player.onerror = player.onended = player.onpause = player.onplay = player.ontimeupdate = player.onloadedmetadata = null; player.pause(); player.removeAttribute('src'); player.load();}
      player = null; playingId = ''; pendingSeek = null;
    }
    function switchPage(next) { stop(); error = false; page = next; focused = ''; area.scrollTop = 0; render(); }
    if (!style) {
      tabs.setAttribute('role','tablist'); tabs.setAttribute('aria-label','音色来源');
      for (const [key,label] of [['library','音色库'],['mine','我的音色']]) {
        const item = button(label,null,() => {
          tab = key; search.value = ''; switchPage(1);
          if (key === 'mine' && loadMine && !mineRequested) {
            mineRequested = true;
            loadMine().then(items => {if (dialog.open) { lists.mine = items; if (tab === key) render(); }}).catch(() => {mineRequested = false;});
          }
        });
        item.setAttribute('role','tab'); tabButtons.set(key,item); tabs.append(item);
      }
      tools.append(tabs);
    }
    const searchBox = element('label','cap-search'); searchBox.innerHTML = icons.search; searchBox.append(search); tools.append(searchBox);
    const views = element('div','cap-views');
    for (const [key,label,path] of [
      ['record','唱片视图','<path d="M5 5h14v14H5zM2 7v10m20-10v10"/>'],
      ['cards','卡片视图','<rect x="3" y="3" width="18" height="18" rx="3"/><path d="M3 12h18M12 3v18"/>']
    ]) {
      const item = button('',label,() => {view = key; render();});
      item.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">'+path+'</svg>';
      viewButtons.set(key,item); views.append(item);
    }
    tools.append(views);
    const area = element('div','cap-area'), pager = element('nav','cap-pages'), footer = element('footer');
    pager.setAttribute('aria-label',noun+'分页');
    const notice = element('span','cap-notice'), count = element('output'), apply = button('确认',null,() => {confirm([...draft.values()]); dialog.close();});
    footer.append(notice,count,apply); dialog.append(header,tools,area,pager,footer);

    let mineRequested = false, visible = [], observer = null;
    const abort = new AbortController(), started = new Map();
    function updateProgress() {
      const fraction = player && Number.isFinite(player.duration) && player.duration ? player.currentTime/player.duration : 0;
      for (const control of area.querySelectorAll('[data-wave]')) {
        const progress = control.dataset.wave === playingId ? fraction : 0;
        control.style.setProperty('--progress', (100*progress)+'%');
        const seek = control.querySelector('input');
        if (seek) seek.value = String(progress);
      }
      for (const item of area.querySelectorAll('[data-preview]')) {
        const active = playingId === item.dataset.preview && player && !player.paused;
        item.textContent = active ? 'Ⅱ' : '▶';
        item.setAttribute('aria-label',(active?'暂停 ':'播放 ')+item.title);
      }
      notice.textContent = error ? '试听暂不可用，请重试' : !multiple ? '请选择一个' + noun : limit ? '最多可选择 ' + limit + ' 个' + noun +
        (draft.size >= limit ? '，取消已选后可再选' : '') : '可支持选择多个' + noun;
    }
    function usePlayer(item) {
      if (!item.preview) return null;
      if (playingId === item.id && player) return player;
      stop(); error = false; playingId = item.id;
      player = new Audio(item.preview); player.preload = 'metadata';
      player.onloadedmetadata = () => {
        if (pendingSeek != null && Number.isFinite(player.duration)) player.currentTime = pendingSeek * player.duration;
        pendingSeek = null; updateProgress();
      };
      player.ontimeupdate = player.onplay = player.onpause = updateProgress;
      player.onended = () => { stop(); updateProgress(); };
      player.onerror = () => { stop(); error = true; updateProgress(); };
      return player;
    }
    function toggle(item) {
      focused = item.id; error = false;
      const active = usePlayer(item);
      if (!active) return;
      if (!active.paused) active.pause();
      else active.play().catch(() => {if (active === player) {error = true; updateProgress();}});
    }
    function playback(item) {
      const bar = element('div','cap-playbar'), play = button('▶','播放 '+item.name,() => toggle(item));
      play.title = item.name; play.dataset.preview = item.id; play.disabled = !item.preview;
      bar.append(play);
      const wave = element('div','cap-wave'); wave.dataset.wave = item.id;
      if (item.preview) wave.dataset.src = item.preview;
      wave.append(element('div','cap-bars'));
      if (style && item.preview) {
        const seek = element('input'); seek.type = 'range'; seek.min = 0; seek.max = 1; seek.step = .001;
        seek.setAttribute('aria-label','调整 '+item.name+' 试听进度');
        seek.oninput = () => {
          const active = usePlayer(item), fraction = Number(seek.value);
          if (Number.isFinite(active.duration)) active.currentTime = fraction*active.duration;
          else pendingSeek = fraction;
        }; wave.append(seek);
      }
      bar.append(wave); return bar;
    }
    function avatar(item) {
      const img = item.image ? element('img','cap-avatar') : element('span','cap-avatar cap-default-avatar','♪');
      if (item.image) {img.src = item.image; img.alt = ''; img.loading = 'lazy';}
      return img;
    }
    function select(item) {
      focused = item.id;
      if (draft.has(item.id)) draft.delete(item.id);
      else if (!multiple) {
        draft.clear();
        draft.set(item.id,item);
      } else if (!limit || draft.size < limit) draft.set(item.id,item);
      render();
    }
    function pickButton(item) {
      const pick = button('','选择 '+item.name,() => select(item));
      pick.setAttribute('aria-pressed',String(draft.has(item.id)));
      pick.setAttribute('aria-disabled',String(multiple && !draft.has(item.id) && !!limit && draft.size >= limit));
      return pick;
    }
    function card(item) {
      const article = element('article','cap-card'), pick = pickButton(item);
      article.classList.toggle('is-picked',draft.has(item.id)); article.append(pick);
      const meta = element('div','cap-meta'), copy = element('div','cap-copy');
      const name = element('strong','',item.name);
      const description = element('small','',item.description); description.title = item.description || '';
      copy.append(name,description); meta.append(avatar(item),copy);
      if (draft.has(item.id)) meta.append(element('span','cap-mark','✓'));
      article.append(meta,playback(item));
      return article;
    }
    function record(item) {
      const frame = element('div','cap-record'), preview = element('div','cap-plate'), disk = element('div','cap-vinyl');
      disk.append(avatar(item)); preview.append(disk,element('strong','',item.name),playback(item));
      const rows = element('div','cap-tracks');
      for (const option of visible) {
        const row = pickButton(option); row.classList.toggle('is-focus',option.id === item.id);
        row.append(element('span','cap-check',draft.has(option.id)?'✓':''),avatar(option),element('span','',option.name)); rows.append(row);
      }
      const arrows = element('div','cap-steps'), current = visible.indexOf(item);
      for (const [step,label] of [[-1,'上一个'],[1,'下一个']]) {
        const next = button(step < 0 ? '⌃' : '⌄',label+noun,() => {focused = visible[current+step].id; render();});
        next.disabled = !visible[current+step]; arrows.append(next);
      }
      frame.append(preview,rows,arrows);
      const previousTop = area.querySelector('.cap-tracks')?.scrollTop || 0;
      const alignTracks = () => {
        const middle = rows.scrollTop + rows.clientHeight / 2;
        for (const row of rows.children) {
          const distance = Math.min(1, Math.abs(row.offsetTop + row.offsetHeight / 2 - middle) / 156);
          row.style.paddingLeft = Math.round(27 * (1-distance*distance))+'px';
        }
        rows.style.setProperty('--fade-top', String(Math.max(0, 1-rows.scrollTop/52)));
        rows.style.setProperty('--fade-bottom', String(Math.max(0, 1-(rows.scrollHeight-rows.clientHeight-rows.scrollTop)/52)));
      };
      rows.addEventListener('scroll',alignTracks,{passive:true});
      requestAnimationFrame(() => {
        if (!rows.isConnected) return;
        rows.scrollTop = previousTop;
        const active = rows.querySelector('.is-focus');
        if (active) rows.scrollTo({top:active.offsetTop+(active.offsetHeight-rows.clientHeight)/2,
          behavior:matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth'});
        alignTracks();
      });
      return frame;
    }
    function observeWaves() {
      observer?.disconnect();
      observer = new IntersectionObserver(entries => {
        entries.filter(entry => entry.isIntersecting).forEach(({target}) => {
          observer.unobserve(target);
          const url = target.dataset.src;
          if (!started.has(url)) started.set(url,waveform(url,abort.signal).catch(() => []));
          started.get(url).then(values => {
            if (!target.isConnected || !values.length) return;
            const bars = target.querySelector('.cap-bars');
            const mask = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 144 24"><g stroke="white" stroke-width="2" stroke-linecap="round">'+values.map((peak,i) => {
              const h = Math.max(1,peak*11), x=i*3+1;
              return '<path d="M'+x+' '+(12-h)+'v'+2*h+'"/>';
            }).join('')+'</g></svg>';
            bars.style.maskImage = 'url("data:image/svg+xml,'+encodeURIComponent(mask)+'")';
          });
        });
      }, {root:area});
      area.querySelectorAll('.cap-wave[data-src]').forEach(wave => observer.observe(wave));
    }
    function render() {
      if (!dialog.open) return;
      for (const [key,item] of tabButtons) item.setAttribute('aria-selected',String(key === tab));
      for (const [key,item] of viewButtons) item.setAttribute('aria-pressed',String(key === view));
      const q = search.value.trim().toLowerCase();
      const matches = lists[tab].filter(item => (item.name+' '+(item.description||'')).toLowerCase().includes(q));
      const pages = Math.max(1,Math.ceil(matches.length/pageSize));
      page = Math.min(page,pages);
      visible = matches.slice((page-1)*pageSize,page*pageSize);
      const active = visible.find(item => item.id === focused) || visible[0];
      area.classList.toggle('has-pages',pages > 1);
      if (!active) area.replaceChildren(element('div','cap-empty',q ? '没有匹配结果' : '暂无'+noun));
      else if (view === 'record') area.replaceChildren(record(active));
      else {const grid = element('div','cap-grid'); grid.append(...visible.map(card)); area.replaceChildren(grid);}
      pager.replaceChildren(); pager.hidden = pages < 2;
      if (pages > 1) {
        for (const [n,label] of [[page-1,'上一页'], ...Array.from({length:pages},(_,i)=>[i+1,String(i+1)]), [page+1,'下一页']]) {
          const numbered = label === String(n), b = button(numbered?label:label==='上一页'?'‹':'›',label,() => switchPage(n));
          if (numbered && n === page) b.setAttribute('aria-current','page');
          b.disabled = n < 1 || n > pages; pager.append(b);
        }
      }
      count.textContent = '已选 '+draft.size+' 个'; apply.disabled = !!limit && draft.size > limit;
      observeWaves(); updateProgress();
    }
    dialog.addEventListener('keydown',event => {
      if (event.code === 'Space' && !event.repeat && !event.target.closest('input,textarea')) {
        const item = (player && !player.paused ? visible.find(v => v.id === playingId) : null) || visible.find(v => v.id === focused) || visible[0];
        if (item) {event.preventDefault(); event.stopPropagation(); toggle(item);}
      }
    });
    dialog.addEventListener('click',event => {
      if (event.target !== dialog) return;
      const rect = dialog.getBoundingClientRect();
      if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) dialog.close();
    });
    dialog.addEventListener('close',() => {stop(); abort.abort(); observer?.disconnect(); dialog.remove();},{once:true});
    search.oninput = () => switchPage(1);
    document.body.append(dialog); dialog.showModal(); render();
    if (loadLibrary) loadLibrary().then(items=>{if (dialog.open && items.length) {lists.library = items; render();}}).catch(()=>{});
    return dialog;
  };
})();
