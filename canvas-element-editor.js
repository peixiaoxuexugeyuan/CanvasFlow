(() => {
  'use strict';
  const instances = new WeakMap();
  const guidePages = [
    {title:'元素替换', description:'只替换参考视频中你指定的部分，其余保持不变。', image:'assets/element-editor/element-replacement.webp'},
    {title:'动作迁移', description:'只保持参考视频的动作，其余内容根据替换的素材重新生成。', image:'assets/element-editor/motion-transfer.webp'},
  ];
  const make = (tag, text, className) => {
    const element = document.createElement(tag);
    if (text) element.textContent = text;
    if (className) element.className = className;
    return element;
  };

  function mount(root, options) {
    if (instances.has(root)) {
      const existing = instances.get(root);
      existing.refresh();
      return existing;
    }
    root.classList.add('ve-editor', 'nodrag', 'nopan', 'nowheel');
    const icon = (paths, size = 18) => `<svg aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${paths}</svg>`;
    const remixIcon = icon('<path d="m13 18-6 1a2 2 0 0 1-2.4-1.7L3 6a2 2 0 0 1 1.7-2.3l9.6-1.4a2 2 0 0 1 2.3 1.7l.8 4.3"/><path d="M18 12v9m-4.5-4.5h9"/>',20);
    const face = icon('<circle cx="12" cy="12" r="9"/><path d="M8 10h.01M16 10h.01M8 14c2 3 6 3 8 0"/>',22);
    const shirt = icon('<path d="m8 3-6 4 3 5 3-1v10h8V11l3 1 3-5-6-4c-1 3-7 3-8 0Z"/>',22);
    const box = icon('<path d="m12 2 9 5v10l-9 5-9-5V7l9-5ZM3 7l9 5 9-5M12 12v10"/>',22);
    const adjust = icon('<path d="M3 7h4m5 0h9M3 17h9m5 0h4"/><circle cx="9.5" cy="7" r="2.5"/><circle cx="14.5" cy="17" r="2.5"/>',16);
    const next = icon('<path d="m9 6 6 6-6 6"/>',15);
    const swap = icon('<path d="M3 8h17l-4-4m5 12H4l4 4"/>',15);
    const film = icon('<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m10 9 5 3-5 3V9Z"/>',22);
    const info = icon('<circle cx="12" cy="12" r="9.5"/><path d="M12 11v5m0-9v.2"/>',20);
    const title = root.parentElement.querySelector('.media-heading');
    if (title) title.insertAdjacentHTML('afterbegin', remixIcon);
    root.innerHTML = `
      <button type="button" class="ve-info" data-ve="help" aria-label="查看使用说明" title="查看使用说明" aria-expanded="false">${info}</button>
      <aside class="ve-help" data-ve="guide" role="dialog" aria-label="使用说明" hidden>
        <div class="ve-help-media" data-ve="guide-media"></div>
        <div class="ve-help-content"><strong></strong><p></p></div>
        <div class="ve-help-nav"><span data-ve="guide-index"></span><button type="button" data-ve="prev-guide">上一步</button><button type="button" data-ve="next-guide">下一步</button></div>
      </aside>
      <div class="ve-tabs" role="tablist" aria-label="视频编辑模式">
        <button type="button" role="tab" data-mode="replace">元素替换</button>
        <button type="button" role="tab" data-mode="motion">动作迁移</button>
      </div>
      <section><h4>参考视频 <small data-ve="meta"></small></h4>
        <div class="ve-source"><video playsinline muted loop disablepictureinpicture preload="metadata" tabindex="0" aria-label="参考视频预览" hidden></video>
          <button type="button" data-ve="source" aria-label="选择参考视频"><span class="ve-source-swap">${swap}</span><span class="ve-source-empty">${film}<span data-ve="source-hint"></span></span></button>
          <button type="button" data-ve="trim" class="ve-trim" hidden>截取片段</button>
        </div>
        <div data-ve="video-picker" class="ve-picker" hidden></div>
      </section>
      <section><h4>替换素材 <small data-ve="count"></small></h4>
        <div class="ve-materials"><button type="button" data-ve="images" class="ve-upload" aria-label="添加替换素材"><span class="ve-upload-icons">${face}${shirt}${box}</span><span class="ve-upload-hint">上传你的人物、产品或衣服进行替换<small data-ve="limit"></small></span><span class="ve-plus" aria-hidden="true">＋</span></button>
          <div class="ve-thumbs" data-ve="thumbs"></div></div>
        <div data-ve="image-picker" class="ve-picker" hidden></div>
      </section>
      <section><h4>生成设置</h4>
        <button type="button" data-ve="settings" aria-expanded="false">${adjust}<span data-ve="summary"></span>${next}</button>
        <div class="ve-params" data-ve="params" role="dialog" aria-label="生成设置" hidden>
          <div class="ve-setting-group"><h4>模型</h4><div class="ve-models" data-ve="model" role="group" aria-label="模型"></div></div>
          <div class="ve-setting-group ve-preset">
            <h4><span data-ve="preset-title"></span><button type="button" data-ve="reset-preset">恢复默认</button></h4>
            <textarea rows="3" maxlength="4000" data-ve="preset" aria-label="生成提示词"></textarea>
            <small data-ve="preset-status" role="status"></small>
          </div>
          <div class="ve-setting-group"><h4>分辨率</h4><div class="ve-options" data-ve="resolution" role="group" aria-label="分辨率"></div></div>
          <div class="ve-setting-group"><h4>时长</h4><div class="ve-options" data-ve="duration" role="group" aria-label="时长"></div></div>
        </div>
      </section>
      <section class="ve-description"><h4>描述</h4><textarea rows="3" data-ve="prompt" aria-label="描述" placeholder="描述你的新场景，输入 @ 可引用已添加的图片或视频"></textarea>
        <div data-ve="mentions" class="ve-mentions" hidden></div>
      </section>
      <footer><p data-ve="status" role="status"></p><button type="button" data-ve="run" disabled>开始生成</button></footer>
      <input type="file" data-ve="file" hidden>`;
    const el = key => root.querySelector('[data-ve="'+key+'"]');
    const player = root.querySelector('video');
    const sourceBox = player.parentElement;
    const updatePreview = options.bindPreview(player);
    const prompt = el('prompt');
    const preset = el('preset');
    const prompts = window.CanvasFlowToolPrompts;
    function showPreset() {
      const title = draft.mode === 'motion' ? '动作迁移提示词' : '元素替换提示词';
      el('preset-title').textContent = title;
      preset.setAttribute('aria-label', title);
      preset.value = prompts.get(draft.mode);
      el('preset-status').textContent = '自动保存到本机，生成时会附加本次描述。';
    }
    function savePreset() {
      try {
        prompts.save(draft.mode, preset.value);
        el('preset-status').textContent = preset.value.trim() ? '已保存，生成时会附加本次描述。' : '已恢复默认提示词。';
      } catch { el('preset-status').textContent = '提示词保存失败，请检查本机存储。'; }
    }
    preset.addEventListener('input', savePreset);
    preset.addEventListener('blur', () => { if (!preset.value.trim()) preset.value = prompts.defaults[draft.mode]; });
    const run = el('run');
    let draft, models = [], modelReady = false, modelError = '', notice = '';
    let waiting = false, uploading = false, pickerVersion = 0, catalogVersion = 0;
    let guideStep = 0;
    let mediaSignature = '', uploadKind = '', mentionIndex = 0, canvasPick = null, requestedMode = '';
    function read() {
      const data = options.read() || {};
      return {...data, mode:data.mode === 'motion' ? 'motion' : 'replace', images:Array.isArray(data.images) ? data.images : [], prompt:String(data.prompt || '')};
    }
    function save(change) {
      draft = {...draft, ...change};
      options.write(draft);
    }
    const source = () => draft.video || options.getSource() || null;
    function constrainPlayback() {
      const media = source();
      if (!media || media.end == null || !player.readyState) return;
      const start = Number(media.start || 0), end = Math.min(Number(media.end), player.duration);
      if (!(end > start)) return;
      if (player.currentTime < start - 0.002) player.currentTime = start;
      else if (player.currentTime >= end) {
        if (!player.paused && sourceBox.matches(':hover, :focus-within')) {
          player.currentTime = start;
          return;
        }
        player.pause();
        if (player.currentTime > end + 0.002) player.currentTime = end;
      }
    }
    const chosen = () => models.find(model => model.id === draft.modelId);
    function paintOptions(key, items, value, emptyText) {
      const group = el(key);
      if (key !== 'model') group.parentElement.hidden = !items.length;
      const signature = JSON.stringify([items, emptyText]);
      if (group.dataset.options !== signature) {
        group.dataset.options = signature;
        group.replaceChildren(...items.map(item => {
          const button = make('button');
          button.type = 'button';
          button.value = item.value;
          button.dataset.option = key;
          if (key === 'model') {
            const badge = make('span', '', 've-model-icon');
            badge.innerHTML = box;
            const label = make('span', '', 've-model-label');
            label.append(make('strong',item.label));
            if (item.provider) label.append(make('small',item.provider));
            button.append(badge, label);
          } else button.textContent = item.label;
          return button;
        }));
        if (!items.length && key === 'model') group.append(make('p',emptyText));
      }
      for (const button of group.querySelectorAll('button')) {
        button.setAttribute('aria-pressed', String(button.value === value));
      }
    }
    function applyDefaults(model) {
      const resolutions = model.resolutions || [];
      const resolution = resolutions.includes(draft.resolution) ? draft.resolution : model.defaultResolution || resolutions[0] || '';
      const durations = model.durationsByResolution?.[resolution] || model.durations || [];
      const duration = durations.includes(draft.duration) ? draft.duration
        : durations.includes(model.defaultDuration) ? model.defaultDuration : durations[0] || '';
      if (draft.modelId !== model.id || draft.resolution !== resolution || draft.duration !== duration) {
        save({modelId:model.id, resolution, duration});
      }
    }
    function paintSettings() {
      if (!draft.modelId && models.length) applyDefaults(models[0]);
      const model = chosen();
      if (model) applyDefaults(model);
      const empty = !modelReady ? '正在读取模型…' : modelError ? '模型目录读取失败'
        : !models.length ? '暂无已启用的视频模型' : '请重新选择模型';
      paintOptions('model', models.map(m => ({value:m.id, label:m.name, provider:m.provider})), draft.modelId, empty);
      paintOptions('resolution', (model?.resolutions || []).map(s => ({value:s,label:s})), draft.resolution);
      const durations = model?.durationsByResolution?.[draft.resolution] || model?.durations || [];
      paintOptions('duration', durations.map(s => ({value:s,label:/^\d+(\.\d+)?$/.test(s) ? s+' 秒' : s})), draft.duration);
      el('summary').textContent = model ? [model.name,draft.resolution].filter(Boolean).join(' · ') : empty;
    }
    function invalidReason() {
      if (!modelReady) return '正在读取可用视频模型…';
      if (modelError) return modelError;
      const model = chosen();
      if (!model) return models.length ? '请重新选择视频模型。' : '请在供应商设置中启用视频模型。';
      if (!source()?.url) return '请选择参考视频。';
      const media = source();
      if (model.videoUrlOnly && (media.end != null || media.url.startsWith('/media/') || media.url.startsWith(location.origin+'/media/'))) {
        return '此模型需要公网视频地址。可配置视频中转存储，或选择支持本地参考视频的模型。';
      }
      const duration = media.end != null ? Number(media.end) - Number(media.start || 0) : player.duration;
      if (duration > 0 && Number.isFinite(duration)) {
        if (model.maxVideoSeconds && duration > model.maxVideoSeconds + 0.05) return '此模型的参考视频最长为 '+model.maxVideoSeconds+' 秒。';
        if (model.minVideoSeconds && duration + 0.05 < model.minVideoSeconds) return '此模型的参考视频至少需要 '+model.minVideoSeconds+' 秒。';
      }
      if (!draft.images.length) return '请至少添加 1 张替换素材。';
      if (draft.images.length < (model.minImages || 1)) return '此模型至少需要 '+model.minImages+' 张图片。';
      if (!prompt.value.trim()) return '请描述要替换的元素或迁移的动作。';
      return '';
    }
    function paintRun() {
      const reason = invalidReason();
      run.disabled = Boolean(reason || waiting || uploading);
      run.textContent = waiting ? '提交中…' : '开始生成';
      run.title = reason || '提交给所选视频模型';
      el('status').textContent = notice || (uploading ? '正在导入素材…' : modelError);
      el('images').disabled = uploading || waiting;
      el('source').disabled = uploading || waiting;
    }
    let activePanel = null;
    function hidePanel() {
      if (!activePanel) return;
      const {panel, anchor, events, resize} = activePanel;
      activePanel = null;
      events.abort();
      resize.disconnect();
      if (panel.matches(':popover-open')) panel.hidePopover();
      panel.hidden = true;
      if (panel === el('guide')) el('guide-media').replaceChildren();
      anchor.setAttribute('aria-expanded', 'false');
    }
    function showPanel(panel, anchor, side = false) {
      hidePanel();
      panel.setAttribute('popover', 'manual');
      panel.hidden = false;
      panel.showPopover();
      anchor.setAttribute('aria-expanded', 'true');
      const position = () => {
        if (!panel.isConnected || !anchor.isConnected) return hidePanel();
        const rect = anchor.getBoundingClientRect();
        const width = panel.offsetWidth;
        const height = panel.offsetHeight;
        const right = rect.right + 10;
        const left = side && right + width <= innerWidth - 8 ? right
          : side && rect.left - 10 - width >= 8 ? rect.left - 10 - width : rect.left;
        const top = side ? rect.top : rect.bottom + height + 14 <= innerHeight ? rect.bottom + 6 : rect.top - height - 6;
        panel.style.left = Math.max(8, Math.min(innerWidth - width - 8, left)) + 'px';
        panel.style.top = Math.max(8, Math.min(innerHeight - height - 8, top)) + 'px';
      };
      const events = new AbortController();
      const resize = new ResizeObserver(position);
      activePanel = {panel, anchor, events, resize};
      resize.observe(panel);
      resize.observe(root);
      position();
      const listener = {capture:true, signal:events.signal};
      document.addEventListener('pointerdown', e => {
        if (!panel.contains(e.target) && !anchor.contains(e.target) && !canvasPick) {
          hidePanel();
          if (panel.classList.contains('ve-picker')) closePickers();
        }
      }, listener);
      document.addEventListener('keydown', e => {
        if (e.key !== 'Escape') return;
        e.stopPropagation();
        hidePanel();
        if (panel.classList.contains('ve-picker')) closePickers();
        anchor.focus({preventScroll:true});
      }, listener);
      window.addEventListener('resize', position, listener);
      document.addEventListener('wheel', e => {
        if (!root.contains(e.target)) requestAnimationFrame(position);
      }, listener);
      panel.addEventListener('toggle', () => {
        if (!panel.matches(':popover-open')) hidePanel();
      }, {signal:events.signal});
    }
    function closePickers() {
      if (activePanel?.panel.classList.contains('ve-picker')) hidePanel();
      pickerVersion++;
      canvasPick?.abort();
      canvasPick = null;
      for (const kind of ['video','image']) el(kind+'-picker').hidden = true;
    }
    function readMetadata() {
      if (!draft) return;
      const media = source();
      const seconds = Number(media?.end != null ? media.end - (media.start || 0) : player.duration);
      const time = Number.isFinite(seconds) && seconds > 0 ? String(Math.floor(seconds / 60)).padStart(2, '0')+':'+String(Math.floor(seconds)%60).padStart(2,'0') : '';
      el('meta').textContent = [time,player.videoWidth ? player.videoWidth+'×'+player.videoHeight : ''].filter(Boolean).join(' · ');
      paintRun();
    }
    function paintMedia() {
      const media = source();
      updatePreview(media);
      el('source').setAttribute('aria-label', media?.url ? '替换视频' : '选择参考视频');
      el('source').title = media?.url ? '替换视频' : '选择参考视频';
      el('source-hint').textContent = draft.mode === 'motion' ? '上传视频进行动作迁移' : '上传视频进行元素替换';
      el('source').classList.toggle('ve-overlay-action', Boolean(media?.url));
      el('trim').hidden = !media?.nodeId || !options.trimSource;
      el('count').textContent = draft.images.length ? String(draft.images.length) : '';
      el('limit').textContent = '可添加多张图片';
      el('thumbs').parentElement.classList.toggle('has-images', draft.images.length > 0);
      const signature = JSON.stringify(draft.images.map(i => [i.url,i.name]));
      if (signature !== mediaSignature) {
        mediaSignature = signature;
        el('thumbs').replaceChildren(...draft.images.map((item, i) => {
          const chip = make('div','','ve-thumb'); chip.title = item.name || '图片'+(i+1);
          const img = make('img'); img.src = item.url; img.alt = item.name || '图片'+(i+1);
          const remove = make('button','×'); remove.type = 'button';
          remove.setAttribute('aria-label','删除图片'+(i+1)); remove.dataset.remove = String(i);
          chip.append(img, make('span','图片'+(i+1)), remove);
          return chip;
        }));
      }
      readMetadata();
      constrainPlayback();
    }
    function refresh() {
      draft = read();
      const changedMode = requestedMode !== draft.mode;
      if (changedMode) { models = []; modelReady = false; modelError = ''; if (!el('params').hidden) showPreset(); }
      if (prompt.value !== draft.prompt) prompt.value = draft.prompt;
      for (const button of root.querySelectorAll('[role=tab]')) button.setAttribute('aria-selected', String(draft.mode === button.dataset.mode));
      paintSettings(); paintMedia();
      if (changedMode) void loadModels();
    }
    async function loadModels() {
      requestedMode = draft.mode;
      const version = ++catalogVersion;
      try {
        const entries = await options.models(draft.mode);
        if (version !== catalogVersion || !root.isConnected) return;
        models = entries; modelError = '';
      } catch (error) {
        if (version !== catalogVersion || !root.isConnected) return;
        models = []; modelError = error.message || '无法读取视频模型，请重新打开生成设置。';
      }
      modelReady = true;
      refresh();
    }
    function queueMedia(kind, items) {
      if (kind === 'video') save({video:items[0]});
      else {
        if (items.some(item => item.nodeId && draft.images.some(existing => existing.nodeId === item.nodeId))) throw new Error('这张画布图片已经添加。');
        save({images:[...draft.images, ...items]});
      }
      notice = '';
      closePickers(); refresh();
    }
    function openUpload(kind) {
      const input = el('file');
      uploadKind = kind; input.multiple = kind === 'image';
      input.accept = kind === 'image' ? 'image/*' : 'video/*'; input.value = ''; input.click();
    }
    async function importFiles(kind, files) {
      if (waiting || uploading || !files.length) return;
      let imported = [];
      try {
        if (files.some(f => !f.type.startsWith(kind+'/'))) throw new Error('请选择'+(kind === 'image' ? '图片' : '视频')+'文件。');
        if (kind === 'video' && files.length !== 1) throw new Error('每次请选择一个参考视频。');
        uploading = true; notice = ''; paintRun();
        for (const file of files) {
          const result = await options.upload(file);
          if (!root.isConnected) return;
          if (!result?.url) throw new Error('素材导入失败。');
          imported.push({...result,name:result.name || file.name});
        }
      } catch (error) { notice = error.message; }
      finally {
        uploading = false;
        if (root.isConnected) {
          const problem = notice;
          if (imported.length) {
            try { queueMedia(kind, imported); }
            catch (error) { draft = read(); notice = error.message; }
          }
          if (problem) notice = problem;
          paintRun();
        }
      }
    }
    async function showPicker(kind) {
      const box = el(kind+'-picker');
      const wasOpen = !box.hidden;
      closePickers();
      if (wasOpen) return;
      showPanel(box, kind === 'video' ? el('source') : el('images'));
      const version = pickerVersion;
      const upload = make('button',kind === 'image' ? '上传图片' : '上传视频');
      const canvas = make('button','从画布选择');
      upload.type = canvas.type = 'button'; box.replaceChildren(upload,canvas);
      upload.onclick = () => openUpload(kind);
      canvas.onclick = async () => {
        canvas.disabled = true;
        try {
          canvasPick = options.pickCanvas?.(kind, item => queueMedia(kind, [item]), message => {
            notice = message; paintRun();
          });
          canvasPick?.signal.addEventListener('abort', () => { canvasPick = null; }, {once:true});
          const items = await options.listMedia(kind);
          if (version !== pickerVersion || !root.isConnected) return;
          const list = make('div','','ve-assets');
          for (const item of items.filter(i => i.url)) {
            const button = make('button'); button.type = 'button'; button.title = item.name || '';
            const preview = make(kind === 'image' ? 'img' : 'video');
            if (kind === 'video') { preview.muted = true; preview.preload = 'metadata'; }
            preview.src = item.url;
            button.append(preview, make('span',item.name || (kind === 'image' ? '画布图片' : '画布视频')));
            button.onclick = () => { try { queueMedia(kind,[item]); } catch(error) { notice = error.message; paintRun(); } };
            list.append(button);
          }
          if (!list.childElementCount) list.textContent = '当前画布没有可选素材。';
          const cancel = make('button','取消选择'); cancel.type = 'button'; cancel.onclick = closePickers;
          box.replaceChildren(upload, cancel, list);
        } catch(error) { notice = error.message; canvas.disabled = false; paintRun(); }
      };
    }
    const mentionMatches = () => {
      const before = prompt.value.slice(0, prompt.selectionStart);
      const found = before.match(/@([^@\s，。；、]*)$/);
      if (!found) return [];
      const tokens = [...(source()?.url ? ['视频1'] : []),...draft.images.map((_,i) => '图片'+(i+1))];
      return tokens.filter(name => name.startsWith(found[1]));
    };
    function insertMention(name) {
      const start = prompt.value.slice(0, prompt.selectionStart).lastIndexOf('@');
      if (start < 0) return;
      prompt.setRangeText('@'+name+' ', start, prompt.selectionEnd, 'end');
      prompt.focus(); prompt.dispatchEvent(new Event('input',{bubbles:true}));
    }
    function mentions() {
      const box = el('mentions'), names = mentionMatches();
      box.hidden = !names.length;
      mentionIndex = Math.max(0, Math.min(names.length-1,mentionIndex));
      box.replaceChildren(...names.map((n,i) => {
        const b = make('button','@'+n); b.type='button'; b.classList.toggle('is-active', i===mentionIndex);
        b.onpointerdown = e => e.preventDefault(); b.onclick = () => insertMention(n); return b;
      }));
    }
    root.addEventListener('click', event => {
      const button = event.target.closest('button');
      if (!button || waiting || uploading) return;
      const key = button.dataset.ve;
      if (button.dataset.mode && button.dataset.mode !== draft.mode) {
        closePickers(); notice = '';
        save({mode:button.dataset.mode}); refresh();
      } else if (key === 'source' || key === 'images') void showPicker(key === 'source' ? 'video' : 'image');
      else if (key === 'trim') options.trimSource?.(source());
      else if (key === 'help' || key === 'prev-guide' || key === 'next-guide') {
        const guide = el('guide');
        if (key === 'help') {
          if (!guide.hidden) { hidePanel(); return; }
          closePickers(); guideStep = 0; showPanel(guide, button, true);
        }
        else if (key === 'next-guide' && guideStep === guidePages.length - 1) {
          hidePanel(); el('help').focus({preventScroll:true}); return;
        } else guideStep += key === 'prev-guide' ? -1 : 1;
        const page = guidePages[guideStep];
        const image = make('img');
        image.alt = page.title + '演示';
        image.src = page.image;
        el('guide-media').replaceChildren(image);
        guide.querySelector('strong').textContent = page.title;
        guide.querySelector('p').textContent = page.description;
        el('guide-index').textContent = (guideStep + 1) + ' / ' + guidePages.length;
        el('prev-guide').hidden = guideStep === 0;
        el('next-guide').textContent = guideStep === guidePages.length - 1 ? '知道了' : '下一步';
      } else if (key === 'settings') {
        const panel = el('params');
        if (!panel.hidden) hidePanel();
        else { closePickers(); showPreset(); showPanel(panel, button, true); void loadModels(); }
      } else if (key === 'reset-preset') {
        preset.value = prompts.defaults[draft.mode];
        savePreset();
      } else if (button.dataset.option) {
        const key = button.dataset.option;
        notice = '';
        save(key === 'model' ? {modelId:button.value,resolution:'',duration:''} : {[key]:button.value});
        refresh();
      } else if (button.dataset.remove != null) {
        const index = Number(button.dataset.remove);
        const updated = prompt.value.replace(/@图片(\d+)/g,(token,num) => Number(num) === index+1 ? '' : Number(num) > index+1 ? '@图片'+(Number(num)-1) : token);
        save({images:draft.images.filter((_,i)=>i!==index),prompt:updated}); notice=''; refresh();
      }
    });
    root.addEventListener('change', event => {
      const key = event.target.dataset.ve;
      if (key === 'file') return void importFiles(uploadKind,Array.from(event.target.files));
    });
    prompt.addEventListener('input',()=>{notice=''; mentionIndex=0; save({prompt:prompt.value}); mentions(); paintRun();});
    prompt.addEventListener('blur',()=>{el('mentions').hidden=true;});
    prompt.addEventListener('keydown',event=>{
      if (el('mentions').hidden) return;
      const names = mentionMatches();
      if (event.key==='Escape') { el('mentions').hidden=true; event.stopPropagation(); }
      if (['ArrowDown','ArrowUp','Enter'].includes(event.key) && names.length) {
        event.preventDefault(); event.stopPropagation();
        if(event.key==='Enter') insertMention(names[mentionIndex]);
        else { mentionIndex=(mentionIndex+(event.key==='ArrowDown'?1:-1)+names.length)%names.length; mentions(); }
      }
    });
    const playPreview = () => {
      if (!player.hasAttribute('src') || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
      player.play().catch(() => {});
    };
    const pausePreview = () => {
      player.pause();
      if (player.readyState >= 1) player.currentTime = Number(source()?.start || 0);
    };
    sourceBox.addEventListener('pointerenter', playPreview);
    sourceBox.addEventListener('pointerleave', pausePreview);
    player.addEventListener('focus', playPreview);
    player.addEventListener('blur', pausePreview);
    for (const [zone,kind] of [[el('thumbs').parentElement,'image'],[sourceBox,'video']]) {
      zone.addEventListener('dragover',e=>{if(e.dataTransfer.types.includes('Files')){e.preventDefault(); e.stopPropagation();}});
      zone.addEventListener('drop',e=>{if(!e.dataTransfer.files.length)return;e.preventDefault();e.stopPropagation();void importFiles(kind,Array.from(e.dataTransfer.files));});
    }
    player.addEventListener('loadedmetadata',() => { readMetadata(); constrainPlayback(); });
    player.addEventListener('play',() => {
      const media = source();
      if (media?.end != null && player.currentTime >= media.end - 0.01) player.currentTime = Number(media.start || 0);
    });
    player.addEventListener('seeked',constrainPlayback);
    player.addEventListener('timeupdate',constrainPlayback);
    run.addEventListener('click',async()=>{
      if (waiting || uploading || invalidReason()) return;
      const media = source();
      const submission = {mode:draft.mode,modelId:draft.modelId,resolution:draft.resolution,duration:draft.duration,prompt:prompt.value.trim(),
        sourceVideo:media.url,images:draft.images.map(item=>item.url),sourceDuration:Number.isFinite(player.duration) ? player.duration : undefined,
        inputTrim:media.end!=null ? {start:Number(media.start || 0),end:Number(media.end)} : undefined};
      waiting = true; notice=''; paintRun();
      try { await options.submit(submission); notice='已提交，可在输出节点查看进度。'; }
      catch(error){notice=error.message || '视频生成失败。';}
      finally {waiting=false;if(root.isConnected)paintRun();}
    });
    root.addEventListener('pointerdown',e=>e.stopPropagation());
    root.addEventListener('keydown',e=>e.stopPropagation());
    root.addEventListener('wheel',e=>e.stopPropagation(),{passive:true});
    const api = {refresh, reloadModels:loadModels};
    instances.set(root,api); refresh();
    return api;
  }
  window.CanvasElementEditor = {mount};
})();
