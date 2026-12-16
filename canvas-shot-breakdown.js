(() => {
  'use strict';
  const dimensions = [['storyboard', '分镜'], ['cameraMoves', '动态'], ['musicRef', '音乐']];
  const controllers = new WeakMap();
  const keys = dimensions.map(([key]) => key);

  const modelKey = 'canvasflow-shot-breakdown-model-v1';
  function readModelId() {
    try { return localStorage.getItem(modelKey) || ''; }
    catch { return ''; }
  }
  function saveModelId(value) {
    if (value) localStorage.setItem(modelKey, value);
    else localStorage.removeItem(modelKey);
    refreshModelSettings();
  }
  function refreshModelSettings() {
    for (const node of document.querySelectorAll('.cf-shot-node')) controllers.get(node)?.refresh();
  }
  window.addEventListener('storage', event => {
    if (event.key === modelKey || event.key === null) refreshModelSettings();
  });

  function read(node) {
    const value = node.dataset.breakdownDimensions;
    return {breakdownDimensions: value === undefined ? keys.slice() : keys.filter(key => value.split(',').includes(key)),
      ...(node.dataset.breakdownRequest ? {breakdownRequest:JSON.parse(node.dataset.breakdownRequest)} : {})};
  }
  function restore(node, item) {
    if (Array.isArray(item.breakdownDimensions)) node.dataset.breakdownDimensions = keys.filter(key => item.breakdownDimensions.includes(key)).join(',');
    if (item.breakdownRequest?.id) node.dataset.breakdownRequest = JSON.stringify(item.breakdownRequest);
    else delete node.dataset.breakdownRequest;
    controllers.get(node)?.refresh();
  }
  function buildGraph(groups, ownerId, at, runId) {
    const result = {nodes:[], groups:[], edges:[]};
    let top = at.top;
    const left = at.left;
    groups.forEach((group, index) => {
      const groupId = 'group-' + runId + '-' + index;
      result.groups.push({id:groupId, name:group.title, color:'#262626', collapsed:false});
      result.edges.push({id:'edge-' + runId + '-' + index, source:ownerId, target:groupId});
      const place = (type, title, fields, column, row) => {
        const id = 'shot-' + runId + '-' + result.nodes.length;
        result.nodes.push({id, type, title, titleCustom:true, groupId, left:left + column * 370,
          top:top + row * 375, ...fields});
      };
      if (group.audioUrl) place('audio', '原片音轨', {audioUrl:group.audioUrl, audioName:'原片音轨', generated:true}, 0, 0);
      group.items.forEach((item, i) => {
        const time = item.start.toFixed(2) + '–' + item.end.toFixed(2) + ' 秒';
        const title = group.title + ' ' + (i + 1);
        const col = i % 3, row = Math.floor(i / 3) * 2;
        if (item.imageUrl) place('image', title + ' · 画面', {previewMedia:item.imageUrl, previewName:title, filmGuideClosed:true}, col, row);
        if (item.videoUrl) place('model', title + ' · 片段', {videoUrl:item.videoUrl, trimStart:item.start, trimEnd:item.end,
          generated:true, jobStatus:'completed', filmGuideClosed:true}, col, row);
        const hasMedia = Boolean(item.imageUrl || item.videoUrl || group.audioUrl);
        place('prompt', title, {copy:time + '\n' + item.text}, col, row + Number(hasMedia));
      });
      top = Math.max(...result.nodes.filter(n => n.groupId === groupId).map(n => n.top)) + 450;
    });
    return result;
  }

  function create(host, item = {}) {
    const node = document.createElement('article');
    node.className = 'flow-node cf-shot-node';
    node.dataset.node = 'shot-breakdown';
    node.dataset.nodeId = item.id || 'shot-breakdown-' + crypto.randomUUID();
    node.style.left = (Number(item.left) || 0) + 'px';
    node.style.top = (Number(item.top) || 0) + 'px';
    node.innerHTML = '<div class="cf-shot-heading"><span aria-hidden="true">▤</span><strong class="node-title"></strong></div>'
      + '<div class="cf-shot-controls"><div class="cf-shot-source-label">视频素材 <span></span></div>'
      + '<div class="cf-shot-preview"><video muted playsinline loop preload="metadata" hidden></video><button type="button" class="cf-shot-replace"></button></div>'
      + '<div class="cf-shot-replace-menu" hidden><button type="button" data-choose="upload">上传视频</button><button type="button" data-choose="canvas">从画布选择</button></div>'
      + '<input type="file" accept="video/*" hidden><fieldset><legend>拆解维度</legend><div class="cf-shot-dimensions"></div></fieldset>'
      + '<p class="cf-shot-note">开始后会将所选视频片段和音轨发送给模型，供应商可能收费。</p>'
      + '<div class="cf-shot-config" hidden><span></span> <button type="button">前往配置</button></div>'
      + '<p class="cf-shot-status" role="status" aria-live="polite"></p><div class="cf-shot-submit"><button type="button" data-start>开始拉片</button><button type="button" data-cancel hidden>取消</button></div></div>'
      + '<span class="port port-left" data-port="in" title="输入端"></span><span class="port port-right" data-port="out" title="输出端"></span>';
    const find = selector => node.querySelector(selector);
    find('.node-title').textContent = item.title || '逐帧拉片';
    const config = find('.cf-shot-config'), status = find('.cf-shot-status'), replace = find('.cf-shot-replace');
    const preview = find('video'), start = find('[data-start]'), cancel = find('[data-cancel]');
    const previewBox = preview.parentElement, updatePreview = host.bindPreview(preview);
    const menu = find('.cf-shot-replace-menu'), fileInput = find('input[type=file]');
    let source = null, catalog = [], modelsLoaded = false, loadingModels = false, running = null, retained = null;
    let modelError = '', modelVersion = 0;
    let sourceKey = '', picking = null, uploading = false, observedRun = '', failedRun = '', missingRun = '', recoverTimer = null;
    restore(node, item);
    for (const [key, label] of dimensions) {
      const button = document.createElement('button');
      button.type = 'button'; button.textContent = label; button.dataset.dimension = key;
      find('.cf-shot-dimensions').append(button);
    }
    let pendingDisconnect = false;
    function refresh(checkDisconnect = false) {
      const prefs = read(node);
      const run = prefs.breakdownRequest;
      const nextSource = host.source(node);
      // Restoring another tab's saved result clears and reattaches edges synchronously.
      // Only invalidate the running task if its source is still missing after that update.
      if (!nextSource && sourceKey && (running || retained) && !checkDisconnect) {
        if (!pendingDisconnect) {
          pendingDisconnect = true;
          queueMicrotask(() => { pendingDisconnect = false; refresh(true); });
        }
        return;
      }
      source = nextSource;
      const key = source ? JSON.stringify([source.id, source.url, source.trim]) : '';
      if (sourceKey !== key) {
        sourceKey = key; retained = null;
        if (running) { running.abort(); running = null; status.textContent = '素材已更换，上一次分析已停止等待。'; }
      }
      updatePreview(source);
      replace.classList.toggle('has-source', Boolean(source));
      replace.textContent = source ? '替换素材' : '＋ 上传视频后开始';
      find('.cf-shot-source-label span').textContent = source?.name || '';
      const busy = Boolean(running || uploading);
      for (const button of node.querySelectorAll('[data-dimension]')) {
        button.setAttribute('aria-pressed', String(prefs.breakdownDimensions.includes(button.dataset.dimension)));
        button.disabled = busy;
      }
      replace.disabled = busy;
      const modelId = readModelId();
      const available = catalog.some(model => model.id === modelId);
      config.hidden = busy || available || (!modelsLoaded && !modelError);
      config.querySelector('span').textContent = modelError || (modelId ? '已配置的拉片模型不可用。' : '请先设置拉片模型。');
      const matching = Boolean(run && source && run.sourceId === source.id && run.videoUrl === source.url
        && (run.trimEnd ?? null) === (source.trim?.end ?? null) && (run.trimStart || 0) === (source.trim?.start || 0));
      start.disabled = busy || (!retained && !(matching && failedRun !== run?.id)
        && (!source || !prefs.breakdownDimensions.length || !available));
      start.textContent = running ? '拉片中…' : retained ? '重新保存结果' : matching
        ? (failedRun === run.id ? '重新拉片' : missingRun === run.id ? '继续提交拉片' : '取回拉片结果') : '开始拉片';
      cancel.hidden = !running;
      if (matching && run.id !== observedRun && !busy && node.isConnected && !recoverTimer) {
        recoverTimer = setTimeout(() => {
          recoverTimer = null;
          if (!node.isConnected) return;
          if (!host.ready()) { refresh(); return; }
          const current = read(node).breakdownRequest;
          if (current?.id === run.id && !running && observedRun !== run.id) execute(true);
        }, 100);
      }
    }
    async function models() {
      if (loadingModels || modelsLoaded) return;
      loadingModels = true;
      const version = ++modelVersion;
      try {
        const response = await host.models();
        if (version !== modelVersion) return;
        catalog = response?.models?.shotBreakdown || response?.models?.videoUnderstanding || [];
        modelsLoaded = true;
        modelError = '';
      } catch {
        if (version === modelVersion) { catalog = []; modelError = '拉片模型列表读取失败。'; }
      } finally { if (version === modelVersion) { loadingModels = false; refresh(); } }
    }
    const controls = find('.cf-shot-controls');
    controls.addEventListener('pointerdown', event => event.stopPropagation());
    controls.addEventListener('dblclick', event => event.stopPropagation());
    controls.addEventListener('click', event => event.stopPropagation());
    node.addEventListener('pointerenter', models);
    node.addEventListener('focusin', models);
    previewBox.addEventListener('pointerenter', () => {
      if (source && !matchMedia('(prefers-reduced-motion: reduce)').matches) preview.play().catch(() => {});
    });
    previewBox.addEventListener('pointerleave', () => {
      preview.pause();
      if (preview.readyState >= 1) preview.currentTime = source?.trim?.start || 0;
    });
    preview.addEventListener('timeupdate', () => { if (source?.trim && preview.currentTime >= source.trim.end) preview.currentTime = source.trim.start; });
    replace.onclick = () => { menu.hidden = !menu.hidden; };
    find('[data-choose="upload"]').onclick = () => { menu.hidden = true; fileInput.click(); };
    find('[data-choose="canvas"]').onclick = () => {
      menu.hidden = true; picking?.abort();
      picking = host.pick(node, message => { status.textContent = message; });
    };
    fileInput.onchange = async () => {
      menu.hidden = true;
      const file = fileInput.files[0]; fileInput.value = '';
      if (!file || running || uploading) return;
      uploading = true; status.textContent = '正在上传视频…'; refresh();
      try { await host.upload(node, file); status.textContent = ''; }
      catch (error) { status.textContent = error.message || '上传失败'; }
      finally { uploading = false; refresh(); }
    };
    find('.cf-shot-dimensions').onclick = event => {
      const key = event.target.closest('[data-dimension]')?.dataset.dimension;
      if (!key || running || uploading) return;
      const previous = read(node).breakdownDimensions;
      node.dataset.breakdownDimensions = keys.filter(k => k === key ? !previous.includes(k) : previous.includes(k)).join(',');
      delete node.dataset.breakdownRequest;
      retained = null; host.changed(); refresh();
    };
    config.querySelector('button').onclick = () => window.CanvasFlowSettings.open('shotBreakdown');
    cancel.onclick = () => {
      observedRun = read(node).breakdownRequest?.id || observedRun;
      running?.abort(); running = null; status.textContent = '已取消等待，可取回原任务。已提交给供应商的分析可能仍会计费。'; refresh();
    };
    async function execute(recover = false) {
      refresh();
      if (start.disabled) return;
      const previous = read(node).breakdownRequest;
      if (previous) {
        if (!recover && (failedRun === previous.id || previous.sourceId !== source.id
            || previous.videoUrl !== source.url || (previous.trimEnd ?? null) !== (source.trim?.end ?? null)
            || (previous.trimStart || 0) !== (source.trim?.start || 0))) delete node.dataset.breakdownRequest;
        observedRun = previous.id;
      }
      const controller = new AbortController();
      running = controller; status.textContent = retained ? '正在保存结果…' : node.dataset.breakdownRequest ? '正在取回拉片结果…' : '正在分析视频…'; refresh();
      try {
        if (!retained) {
          const pending = host.analyze(node, source, read(node).breakdownDimensions, readModelId(), controller.signal,
            Boolean(!recover && previous && previous.id === missingRun));
          observedRun = read(node).breakdownRequest?.id || observedRun;
          const result = await pending;
          if (controller.signal.aborted) return;
          retained = result;
        }
        await retained.save(controller.signal);
        if (!controller.signal.aborted) { status.textContent = ['已将拆解分组添加到画布。', ...(retained.warnings || [])].join(' '); retained = null; }
      } catch (error) {
        if (!controller.signal.aborted) {
          if (error.breakdownMissing) missingRun = read(node).breakdownRequest?.id || '';
          if (error.breakdownTerminal || (error.status >= 400 && error.status < 500 && error.status !== 429)) {
            failedRun = read(node).breakdownRequest?.id || '';
          }
          status.textContent = error.message || '拉片失败，请重试。';
        }
      } finally { if (running === controller) running = null; refresh(); }
    }
    start.onclick = () => execute(false);
    controllers.set(node, {refresh, reloadModels() {
      modelsLoaded = false; loadingModels = false; catalog = []; modelError = '';
      refresh(); return models();
    }});
    queueMicrotask(() => { if (node.isConnected) { refresh(); models(); } });
    return node;
  }
  function reloadModelCatalog() {
    for (const node of document.querySelectorAll('.cf-shot-node')) controllers.get(node)?.reloadModels();
  }
  document.addEventListener('canvasflow:settings-closed', reloadModelCatalog, true);
  window.addEventListener('canvasflow:models-changed', reloadModelCatalog);
  window.CanvasShotBreakdown = {readModelId, saveModelId, create, read, restore, buildGraph, refresh: node => controllers.get(node)?.refresh()};
})();
