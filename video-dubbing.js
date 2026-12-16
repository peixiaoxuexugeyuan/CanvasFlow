(() => {
  'use strict';

  const entries = [
    ['zh','中文','你想喝点什么吗？咖啡、牛奶，还是茶？'],
    ['en','英语','Do you want something to drink? Coffee, milk, or tea?'],
    ['ja','日语','何か飲みますか？コーヒー、牛乳、それともお茶？'],
    ['ko','韩语','뭐 마실래요? 커피, 우유, 아니면 차?'],
    ['es-MX','墨西哥西班牙语','¿Quieres algo de tomar? ¿Café, leche o té?'],
    ['es-ES','西班牙西班牙语','¿Quieres algo de beber? ¿Café, leche o té?'],
    ['de','德语','Möchtest du etwas trinken? Kaffee, Milch oder Tee?'],
    ['fr','法语','Tu veux boire quelque chose ? Du café, du lait ou du thé ?'],
    ['pt-BR','巴西葡萄牙语','Quer beber alguma coisa? Café, leite ou chá?'],
    ['pt-PT','葡萄牙葡萄牙语','Queres beber alguma coisa? Café, leite ou chá?'],
    ['th','泰语','อยากดื่มอะไรไหม กาแฟ นม หรือชา?'],
    ['id','印尼语','Mau minum sesuatu? Kopi, susu, atau teh?'],
    ['vi','越南语','Bạn muốn uống gì không? Cà phê, sữa hay trà?'],
    ['ms','马来语','Nak minum apa-apa? Kopi, susu atau teh?'],
    ['ar','阿拉伯语','هل تريد شيئًا تشربه؟ قهوة أم حليبًا أم شايًا؟'],
    ['fil','菲律宾语','May gusto ka bang inumin? Kape, gatas, o tsaa?'],
    ['it','意大利语','Vuoi qualcosa da bere? Caffè, latte o tè?'],
    ['ru','俄语','Хочешь что-нибудь выпить? Кофе, молоко или чай?'],
    ['nl','荷兰语','Wil je iets drinken? Koffie, melk of thee?'],
    ['pl','波兰语','Masz ochotę się czegoś napić? Kawy, mleka czy herbaty?'],
    ['tr','土耳其语','Bir şey içmek ister misin? Kahve, süt veya çay?'],
    ['sv','瑞典语','Vill du ha något att dricka? Kaffe, mjölk eller te?'],
    ['fi','芬兰语','Haluaisitko juotavaa? Kahvia, maitoa vai teetä?'],
    ['da','丹麦语','Vil du have noget at drikke? Kaffe, mælk eller te?'],
    ['no','挪威语','Vil du ha noe å drikke? Kaffe, melk eller te?'],
    ['cs','捷克语','Dáš si něco k pití? Kávu, mléko nebo čaj?'],
    ['hu','匈牙利语','Kérsz valamit inni? Kávét, tejet vagy teát?'],
    ['el','希腊语','Θέλεις κάτι να πιεις; Καφέ, γάλα ή τσάι;'],
    ['ro','罗马尼亚语','Vrei ceva de băut? Cafea, lapte sau ceai?'],
    ['hi','印地语','कुछ पियोगे? कॉफ़ी, दूध या चाय?'],
  ];
  const languages = entries.map(([code,label,example]) => ({code,label,example}));
  const leadingCarouselLanguages = ['es-ES','fr','zh','en','de'];
  let lastSession = null;
  const assetPath = (lang, ext) => 'assets/video-dubbing/' + lang.code + '.' + ext;
  const maxSelected = 8;
  const symbols = {
    close:'<path d="m5 5 14 14M19 5 5 19"/>',
    carousel:'<rect x="7" y="4" width="10" height="16" rx="3"/><path d="M6 6H5a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h1m12-12h1a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-1"/>',
    list:'<path d="M9 6h12M9 12h12M9 18h12"/><circle cx="4" cy="6" r=".8"/><circle cx="4" cy="12" r=".8"/><circle cx="4" cy="18" r=".8"/>',
    search:'<circle cx="10.5" cy="10.5" r="7"/><path d="m16 16 5 5"/>',
    check:'<path d="m5 12 4 4L20 6"/>',
    prev:'<path d="m14 7-5 5 5 5"/>', next:'<path d="m10 7 5 5-5 5"/>',
    info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-9v1"/>',
    quiet:'<path d="M3 9h4l5-4v14l-5-4H3zM16 9l5 6m0-6-5 6"/>',
    loud:'<path d="M3 9h4l5-4v14l-5-4H3zM16 8a6 6 0 0 1 0 8m3-11a10 10 0 0 1 0 14"/>',
  };
  function icon(key) {
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+symbols[key]+'</svg>';
  }
  function element(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function iconButton(name, key, cls) {
    const btn = element('button', 'vd-icon ' + (cls || ''));
    btn.type = 'button';
    btn.title = name;
    btn.setAttribute('aria-label', name);
    btn.innerHTML = icon(key);
    return btn;
  }

  function flag(lang) {
    const el = element('img','vd-flag');
    el.alt = '';
    el.src = assetPath(lang,'png');
    return el;
  }

  function drawWaveform(wave, width) {
    if (!width) return;
    const bars = Math.max(1, Math.floor((width + 2) / 4));
    if (Number(wave.dataset.bars) === bars) return;
    wave.dataset.bars = bars;
    const code = wave.closest('.vd-list-row').dataset.code;
    const peaks = window.CanvasFlowDubbingPeaks?.[code] || [];
    const lines = [];
    for (let i = 0; i < bars; i++) {
      const start = Math.floor(i * peaks.length / bars);
      const end = Math.max(start + 1, Math.floor((i + 1) * peaks.length / bars));
      let peak = 0;
      for (let j = start; j < end; j++) peak = Math.max(peak, peaks[j] || 0);
      const height = Math.max(2, Math.round(20 * peak));
      lines.push('M' + (i * 4 + 1) + ' ' + (10 - height / 2) + 'v' + height);
    }
    const path = lines.join('');
    wave.innerHTML = '<svg aria-hidden="true" viewBox="0 0 ' + (bars * 4 - 2) + ' 20" preserveAspectRatio="none" fill="none" stroke-width="2"><path class="vd-wave-base" d="' + path + '"/><path class="vd-wave-fill" d="' + path + '"/></svg>';
  }

  const translationKey = 'canvasflow-dubbing-translation-v1';
  const defaultTranslation = '忠实传达原意与人物语气，使用自然、适合口播的译文。';
  function savedTranslation() {
    try { return localStorage.getItem(translationKey)?.trim() || ''; } catch { return ''; }
  }

  function open(options) {
    const existing = document.querySelector('dialog.vd-dialog[open]');
    if (existing) return existing;
    const choices = Array.isArray(options.languages)
      ? languages.filter(lang => options.languages.includes(lang.code))
      : languages;
    const carouselLanguages = [
      ...leadingCarouselLanguages.map(code => choices.find(lang => lang.code === code)).filter(Boolean),
      ...choices.filter(lang => !leadingCarouselLanguages.includes(lang.code))
    ];
    const draft = options.sessionKey && lastSession?.key === options.sessionKey ? lastSession : null;
    const glossaries = options.supportsGlossaries ? (draft?.glossaries || {}) : {};
    const session = options.sessionKey ? {key:options.sessionKey,selected:[],view:draft?.view || 'carousel'} : null;
    if (session) session.glossaries = glossaries;
    lastSession = session;
    const dialog = element('dialog','vd-dialog');
    dialog.setAttribute('aria-labelledby','vd-heading');
    dialog.innerHTML = `<header class="vd-header"><h2 id="vd-heading" tabindex="-1" autofocus>多语种翻配</h2></header>
      <div class="vd-views" role="group" aria-label="语言视图"></div>
      <section class="vd-gallery" aria-label="语言预览"><div class="vd-stage"><div class="vd-deck"></div></div><div class="vd-strip" role="group" aria-label="目标语言"></div></section>
      <section class="vd-list" aria-label="目标语言列表" hidden><div class="vd-list-grid"></div></section>
      <section class="vd-glossary" aria-label="翻配术语表" hidden>
        <button type="button" class="vd-back">‹ 返回语言选择</button>
        <p>为人名、品牌名指定译法。每种语言最多 20 组，原文与译文相同可保留原名。</p>
        <div class="vd-fields"></div>
      </section>
      <p class="vd-term-error" role="status" hidden></p>
      <p class="vd-message" role="status" hidden><span class="vd-message-text"></span><button type="button" class="vd-configure" hidden>前往设置</button></p>
      <footer class="vd-footer"><p class="vd-help">${icon('info')}可支持选择 1–8 个目标语言</p><div class="vd-actions"><span class="vd-count" aria-live="polite"></span><button type="button" class="vd-submit">生成</button></div></footer>`;
    const get = name => dialog.querySelector('.vd-'+name);
    const gallery = get('gallery'), list = get('list'), strip = get('strip'), deck = get('deck');
    const submit = get('submit');
    const message = get('message');
    const messageText = get('message-text'), configure = get('configure');
    configure.addEventListener('click',() => {
      dialog.close();
      options.onConfigure();
    });
    const selected = new Set(draft?.selected.filter(code => choices.some(lang => lang.code === code)));
    const glossary = get('glossary'), fields = get('fields'), termError = get('term-error');
    const glossaryBtn = element('button','vd-glossary-btn','术语表');
    glossaryBtn.type = 'button';
    get('actions').prepend(glossaryBtn);
    let editingTerms = false;
    const visibleCards = new Map();
    const waveObserver = new ResizeObserver(entries => {
      for (const entry of entries) drawWaveform(entry.target, entry.contentRect.width);
    });
    let listAudio = null;
    let active = Math.max(0,carouselLanguages.findIndex(lang => lang.code === 'zh'));
    let view = draft?.view || 'carousel', muted = true, busy = false;
    function report(text) {
      messageText.textContent = text || '';
      configure.hidden = !options.onConfigure || !text || text !== options.unavailableReason;
      message.hidden = !text;
    }
    function releaseCard(card) {
      const video = card.querySelector('video');
      if (video) { video.pause(); video.removeAttribute('src'); video.load(); }
      card.remove();
    }
    function toggleSound() {
      muted = !muted;
      const card = visibleCards.get(active);
      const video = card.querySelector('video');
      video.muted = muted;
      if (!muted) video.play().catch(() => report('预览视频播放失败'));
      syncSound(card);
    }
    function syncSound(card) {
      const btn = card.querySelector('.vd-sound');
      if (!btn) return;
      btn.innerHTML = icon(muted ? 'quiet' : 'loud');
      btn.title = muted ? '开启试听' : '静音';
      btn.setAttribute('aria-label',btn.title);
      btn.setAttribute('aria-pressed',String(!muted));
    }
    function languageCheckbox(lang) {
      const input = element('input');
      input.type = 'checkbox';
      input.value = lang.code;
      input.setAttribute('aria-label',lang.label);
      input.addEventListener('change',() => {
        if (!input.checked) selected.delete(lang.code);
        else if (selected.size < maxSelected) selected.add(lang.code);
        report(options.unavailableReason);
        syncSelection();
      });
      return input;
    }
    function languageControl(lang, index) {
      const chip = element('div','vd-language');
      chip.dataset.code = lang.code;
      const preview = element('button','vd-chip-preview');
      preview.type = 'button';
      preview.setAttribute('aria-label','预览'+lang.label);
      preview.append(flag(lang),element('span','vd-language-name',lang.label));
      preview.addEventListener('click',() => navigate(index));
      chip.append(preview,languageCheckbox(lang));
      return chip;
    }
    function syncSelection() {
      if (session) session.selected = [...selected];
      for (const input of dialog.querySelectorAll('input[type=checkbox]')) {
        input.checked = selected.has(input.value);
        input.disabled = busy || (!input.checked && selected.size >= maxSelected);
      }
      get('count').textContent = '已选 ' + selected.size + ' 个';
      const termProblem = glossaryProblem();
      termError.hidden = !termProblem;
      termError.textContent = termProblem;
      glossaryBtn.hidden = !options.supportsGlossaries || editingTerms;
      glossaryBtn.disabled = busy || !selected.size;
      glossary.inert = busy;
      submit.disabled = busy || !selected.size || Boolean(options.unavailableReason) || Boolean(termProblem);
      submit.textContent = busy ? '生成中…' : '生成';
      submit.setAttribute('aria-busy',String(busy));
      close.disabled = edit.disabled = busy;
    }
    function glossaryProblem() {
      for (const code of selected) {
        for (const pair of glossaries[code] || []) {
          const terms = [pair.source.trim(), pair.target.trim()];
          if (terms.every(term => !term)) continue;
          if (terms.some(term => !term)) return '请补全术语表里的原文和译文，或移除这组术语。';
          if (terms.some(term => [...term].length > 50 || term.split(/\s+/u).length > 5)) return '每个术语最多 50 个字符、5 个单词。';
        }
      }
      return '';
    }
    function renderTerms() {
      fields.replaceChildren();
      for (const lang of choices.filter(lang => selected.has(lang.code))) {
        const pairs = glossaries[lang.code] ||= [];
        const group = element('fieldset');
        group.append(element('legend','',lang.label));
        pairs.forEach((pair,index) => {
          const row = element('div','vd-term-row');
          for (const [key,label] of [['source','原文'],['target','译文']]) {
            const input = element('input');
            input.placeholder = label;
            input.setAttribute('aria-label', lang.label + ' ' + label + ' ' + (index+1));
            input.value = pair[key];
            input.addEventListener('input', () => { pair[key] = input.value; syncSelection(); });
            row.append(input);
          }
          const remove = iconButton('移除'+lang.label+'术语 '+(index+1),'close');
          remove.addEventListener('click', () => {
            pairs.splice(index,1);
            renderTerms();
            fields.querySelector('[data-add-term="'+lang.code+'"]').focus();
            syncSelection();
          });
          row.append(remove);
          group.append(row);
        });
        const add = element('button','vd-add-term','＋ 添加术语');
        add.type = 'button';
        add.dataset.addTerm = lang.code;
        add.disabled = pairs.length >= 20;
        add.addEventListener('click', () => {
          pairs.push({source:'',target:''});
          renderTerms();
          fields.querySelector('[data-add-term="'+lang.code+'"]').closest('fieldset').querySelector('.vd-term-row:last-of-type input').focus();
        });
        group.append(add);
        fields.append(group);
      }
    }
    glossaryBtn.addEventListener('click', () => {
      editingTerms = true;
      stopListAudio();
      for (const card of visibleCards.values()) releaseCard(card);
      visibleCards.clear();
      gallery.hidden = list.hidden = get('views').hidden = true;
      glossary.hidden = false;
      dialog.dataset.view = 'glossary';
      renderTerms();
      syncSelection();
      get('back').focus();
    });
    get('back').addEventListener('click', () => {
      editingTerms = false;
      glossary.hidden = true;
      get('views').hidden = false;
      switchView(view);
      syncSelection();
      glossaryBtn.focus();
    });
    function pauseListAudio(row) {
      if (listAudio?.parentElement !== row) return;
      listAudio.pause();
      row.dataset.playing = 'false';
    }
    function stopListAudio() {
      if (!listAudio) return;
      const audio = listAudio;
      listAudio = null;
      const row = audio.parentElement;
      audio.pause();
      audio.removeAttribute('src');
      audio.load();
      audio.remove();
      row.dataset.playing = 'false';
      row.style.removeProperty('--vd-progress');
    }
    function previewLanguage(row, lang) {
      if (busy) return;
      if (listAudio?.parentElement !== row) {
        stopListAudio();
        const audio = element('audio','vd-list-audio');
        listAudio = audio;
        audio.hidden = true;
        audio.src = assetPath(lang,'mp3');
        audio.addEventListener('timeupdate',() => {
          if (listAudio === audio && audio.duration > 0) {
            row.style.setProperty('--vd-progress', (100 * audio.currentTime / audio.duration) + '%');
          }
        });
        audio.addEventListener('ended',() => { if (listAudio === audio) stopListAudio(); });
        row.append(audio);
      } else if (!listAudio.paused) return;
      const audio = listAudio;
      row.dataset.playing = 'true';
      audio.play().catch(error => {
        if (listAudio !== audio || error.name === 'AbortError') return;
        stopListAudio();
        if (error.name !== 'NotAllowedError') report('试听失败，请重新播放。');
      });
    }
    function listRow(lang) {
      const row = element('label','vd-list-row');
      row.dataset.code = lang.code;
      const input = languageCheckbox(lang);
      input.addEventListener('change',() => { active = carouselLanguages.indexOf(lang); });
      const preview = element('span','vd-list-play');
      preview.append(flag(lang));
      const detail = element('span','vd-list-detail');
      const check = element('span','vd-list-check');
      check.setAttribute('aria-hidden','true');
      check.innerHTML = icon('check');
      const wave = element('span','vd-wave');
      waveObserver.observe(wave);
      detail.append(element('span','vd-language-name',lang.label), check, wave);
      row.append(input, preview, detail);
      row.addEventListener('mouseenter',() => previewLanguage(row, lang));
      row.addEventListener('mouseleave',() => pauseListAudio(row));
      input.addEventListener('focus',() => { if (input.matches(':focus-visible')) previewLanguage(row, lang); });
      input.addEventListener('blur',() => pauseListAudio(row));
      return row;
    }
    const wrapIndex = i => (i % carouselLanguages.length + carouselLanguages.length) % carouselLanguages.length;
    function navigate(i) {
      if (!carouselLanguages.length) return;
      const next = wrapIndex(i);
      if (active === next) return;
      active = next;
      report(options.unavailableReason);
      renderCarousel();
    }
    function makeCard(index) {
      const lang = carouselLanguages[index];
      const card = element('div','vd-card'), frame = element('div','vd-frame');
      const poster = element('img');
      poster.alt = '';
      poster.src = assetPath(lang,'webp');
      const caption = element('span','vd-caption',lang.example);
      caption.dir = 'auto';
      frame.append(poster,caption);
      const focus = element('button','vd-focus-card');
      focus.type = 'button';
      focus.setAttribute('aria-label','预览' + lang.label);
      focus.addEventListener('click',() => navigate(index));
      const sound = iconButton('开启试听','quiet','vd-sound');
      sound.addEventListener('click',toggleSound);
      frame.append(focus,sound);
      card.append(frame);
      return card;
    }
    const chips = carouselLanguages.map(languageControl);
    function centerLanguage() {
      const chip = chips[active];
      if (chip && strip.clientWidth) strip.scrollLeft = chip.offsetLeft - (strip.clientWidth-chip.offsetWidth)/2;
    }
    const stripObserver = new ResizeObserver(centerLanguage);
    stripObserver.observe(strip);
    function renderCarousel() {
      if (!chips.length) return;
      const visible = new Set();
      for (const offset of [0,-1,1,-2,2]) {
        const index = wrapIndex(active+offset), lang = carouselLanguages[index];
        if (visible.has(index)) continue;
        visible.add(index);
        let card = visibleCards.get(index);
        if (!card) { card = makeCard(index); visibleCards.set(index,card); deck.append(card); }
        card.dataset.position = String(offset);
        card.querySelector('.vd-caption').hidden = Math.abs(offset) > 1;
        card.querySelector('.vd-focus-card').hidden = offset === 0;
        card.querySelector('.vd-sound').hidden = offset !== 0;
        let video = card.querySelector('video');
        if (offset === 0) {
          if (!video) {
            video = element('video');
            video.playsInline = true;
            video.loop = true;
            video.poster = assetPath(lang,'webp');
            video.src = assetPath(lang,'webm');
            card.querySelector('.vd-frame').prepend(video);
          }
          video.muted = muted;
          video.play().catch(() => { if (!muted && visibleCards.get(active) === card) { muted = true; video.muted = true; syncSound(card); } });
        } else if (video) { video.pause(); video.removeAttribute('src'); video.load(); video.remove(); }
        if (!offset) syncSound(card);
      }
      for (const [index,card] of visibleCards) {
        if (!visible.has(index)) { releaseCard(card); visibleCards.delete(index); }
      }
      const focused = strip.contains(document.activeElement) ? document.activeElement : null;
      const start = wrapIndex(active-2);
      strip.replaceChildren(...chips.slice(start), ...chips.slice(0,start));
      chips.forEach((chip,index) => { chip.dataset.active = String(index === active); });
      focused?.focus({preventScroll:true});
      centerLanguage();
      syncSelection();
    }
    function switchView(value) {
      view = value;
      if (session) session.view = view;
      dialog.dataset.view = view;
      gallery.hidden = view !== 'carousel';
      list.hidden = !gallery.hidden;
      search.hidden = list.hidden;
      carouselBtn.setAttribute('aria-pressed',String(!gallery.hidden));
      listBtn.setAttribute('aria-pressed',String(!list.hidden));
      if (!gallery.hidden) { stopListAudio(); renderCarousel(); }
      else {
        for (const card of visibleCards.values()) releaseCard(card);
        visibleCards.clear();
      }
    }
    const carouselBtn = iconButton('轮播视图','carousel');
    const listBtn = iconButton('列表视图','list');
    carouselBtn.addEventListener('click',() => switchView('carousel'));
    listBtn.addEventListener('click',() => switchView('list'));
    const search = element('label','vd-search');
    search.innerHTML = icon('search');
    const query = element('input');
    query.type = 'search';
    query.placeholder = '搜索';
    query.setAttribute('aria-label','搜索语言');
    search.append(query);
    get('views').append(search,carouselBtn,listBtn);
    const close = iconButton('关闭','close');
    close.addEventListener('click',() => { if (!busy) dialog.close(); });
    const edit = element('button','vd-edit-prompt');
    edit.type = 'button';
    edit.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 4H5a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h13a2 2 0 0 0 2-2v-7M16 4l4 4M8 16l4-1L22 5l-4-4L8 11Z"/></svg>提示词编辑';
    edit.setAttribute('aria-haspopup','dialog');
    get('header').append(edit,close);
    const editor = element('dialog','vd-prompt');
    editor.setAttribute('aria-labelledby','vd-prompt-label');
    editor.innerHTML = '<h3 id="vd-prompt-label">翻配提示词</h3><p></p>'
      + '<textarea aria-label="翻配提示词" maxlength="4000" rows="6" autofocus></textarea>'
      + '<div role="status"></div><footer><button type="button">恢复默认</button>'
      + '<button type="button">取消</button><button type="button">保存</button></footer>';
    dialog.append(editor);
    const text = editor.querySelector('textarea');
    const [reset, cancel, save] = editor.querySelectorAll('button');
    const status = editor.querySelector('[role=status]');
    editor.querySelector('p').textContent = options.provider === 'local'
      ? '用于本机翻配的对白翻译。目标语言、术语表和每段时长会自动附加。'
      : (options.provider ? '当前翻配服务不支持自定义提示词。' : '当前未连接翻配服务。') + '可先保存，切换到本机翻配后生效。';
    edit.addEventListener('click', () => {
      stopListAudio();
      deck.querySelector('video')?.pause();
      text.value = savedTranslation() || defaultTranslation;
      status.textContent = '';
      editor.showModal();
    });
    reset.addEventListener('click', () => { text.value = defaultTranslation; text.focus(); });
    cancel.addEventListener('click', () => editor.close());
    save.addEventListener('click', () => {
      try {
        const value = text.value.trim();
        if (value && value !== defaultTranslation) localStorage.setItem(translationKey, value);
        else localStorage.removeItem(translationKey);
        editor.close();
      } catch { status.textContent = '无法保存提示词，请检查本机存储。'; }
    });
    editor.addEventListener('keydown', event => event.stopPropagation());
    editor.addEventListener('close', () => {
      if (dialog.open && !editor.open && !gallery.hidden) renderCarousel();
    });
    const prev = iconButton('上一种语言','prev','vd-prev'), next = iconButton('下一种语言','next','vd-next');
    prev.addEventListener('click',() => navigate(active-1));
    next.addEventListener('click',() => navigate(active+1));
    get('stage').append(prev,next);
    let swipe = null;
    deck.addEventListener('pointerdown',event => {
      if (!event.isPrimary || event.button !== 0 || event.target.closest('.vd-sound')) return;
      swipe = {id:event.pointerId, x:event.clientX, y:event.clientY};
    });
    deck.addEventListener('pointermove',event => {
      if (swipe?.id !== event.pointerId) return;
      if (Math.abs(event.clientY - swipe.y) > 32 || !event.buttons) { swipe = null; return; }
      if (Math.abs(event.clientX - swipe.x) > 16 && !deck.hasPointerCapture(event.pointerId)) deck.setPointerCapture(event.pointerId);
    });
    deck.addEventListener('pointerup',event => {
      if (swipe?.id !== event.pointerId) return;
      const dx = event.clientX - swipe.x;
      swipe = null;
      if (Math.abs(dx) >= 36) navigate(active + (dx < 0 ? 1 : -1));
    });
    deck.addEventListener('pointercancel',() => { swipe = null; });
    const rows = choices.map(listRow);
    get('list-grid').append(...rows);
    const empty = element('p','vd-list-empty','未找到匹配的语言');
    empty.hidden = true;
    list.append(empty);
    query.addEventListener('input',() => {
      const term = query.value.trim().toLowerCase();
      let matches = 0;
      for (const row of rows) {
        row.hidden = !row.querySelector('.vd-language-name').textContent.includes(term) && !row.dataset.code.toLowerCase().includes(term);
        if (!row.hidden) matches++;
        else if (row === listAudio?.parentElement) stopListAudio();
      }
      empty.hidden = matches !== 0;
      list.scrollTop = 0;
    });
    dialog.addEventListener('keydown',event => {
      if (event.key !== 'Tab') event.stopPropagation();
      if (editingTerms || view !== 'carousel' || !['ArrowLeft','ArrowRight'].includes(event.key) || event.altKey || event.ctrlKey || event.metaKey) return;
      event.preventDefault();
      const usedStrip = strip.contains(document.activeElement);
      const usedPreview = document.activeElement?.classList.contains('vd-chip-preview');
      navigate(active + (event.key === 'ArrowRight' ? 1 : -1));
      if (usedStrip) chips[active]?.querySelector(usedPreview ? 'button' : 'input')?.focus({preventScroll:true});
    });
    let downOnBackdrop = false;
    dialog.addEventListener('pointerdown',event => { downOnBackdrop = event.target === dialog; });
    dialog.addEventListener('click',event => {
      if (!busy && downOnBackdrop && event.target === dialog) {
        const rect = dialog.getBoundingClientRect();
        if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) dialog.close();
      }
      downOnBackdrop = false;
    });
    dialog.addEventListener('cancel',event => { if (busy) event.preventDefault(); });
    submit.addEventListener('click',async () => {
      if (submit.disabled) return;
      stopListAudio();
      busy = true;
      syncSelection();
      report('');
      try {
        const terms = {};
        for (const code of selected) {
          const pairs = (glossaries[code] || []).filter(pair => pair.source.trim()).map(pair =>
            ({source:pair.source.trim(), target:pair.target.trim()}));
          if (pairs.length) terms[code] = pairs;
        }
        await options.onGenerate([...selected], terms, options.provider === 'local' ? savedTranslation() : '');
        if (dialog.open) dialog.close();
      } catch (error) {
        busy = false;
        syncSelection();
        report(error?.message || '提交失败，请重试');
      }
    });
    dialog.addEventListener('close',() => {
      stripObserver.disconnect();
      waveObserver.disconnect();
      stopListAudio();
      for (const card of visibleCards.values()) releaseCard(card);
      dialog.remove();
    },{once:true});
    document.body.append(dialog);
    dialog.showModal();
    switchView(view);
    syncSelection();
    report(options.unavailableReason);
    return dialog;
  }

  window.CanvasFlowVideoDubbing = {open,languages};
})();

