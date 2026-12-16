(function () {
  'use strict';
  const kinds = { image:'图片', video:'视频', audio:'音频' };
  const sourceTypes = new Set(['image', 'model', 'output', 'audio']);
  const maxClips = 50;
  const icon = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3.5" y="5" width="17" height="14" rx="3"/><path d="M4 10h16M9 5 7 10m7-5-2 5m7-5-2 5"/></svg>';

  function element(tag, className, content) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (content) el.textContent = content;
    return el;
  }

  function button(text, label, action) {
    const el = element('button', '', text);
    el.type = 'button';
    el.setAttribute('aria-label', label);
    el.title = label;
    el.addEventListener('click', action);
    return el;
  }

  window.CanvasFlowSequence = ({stage, edges, replaceEdges, connect, disconnect, canConnect, media, label, upload, openEditor, notify}) => {
    const controllers = new WeakMap();
    let activePlayer, dragTarget;
    const findNode = id => stage.querySelector(':scope > .flow-node[data-node-id="' + CSS.escape(id) + '"]');

    function orderedClips(node, graph) {
      return graph.filter(edge => edge.target === node.dataset.nodeId).slice(0, maxClips).map(edge => {
        const source = findNode(edge.source);
        if (!source || !sourceTypes.has(source.dataset.node)) return null;
        return {id:edge.id, nodeId:edge.source, name:label(source), ...media(source)};
      }).filter(Boolean);
    }

    function moveClip(node, from, to) {
      const graph = edges();
      const incoming = graph.filter(edge => edge.target === node.dataset.nodeId);
      const current = incoming.findIndex(edge => edge.id === from);
      const next = incoming.findIndex(edge => edge.id === to);
      if (current < 0 || next < 0 || next === current) return;
      incoming.splice(next, 0, incoming.splice(current, 1)[0]);
      let index = 0;
      replaceEdges(graph.map(edge => edge.target === node.dataset.nodeId ? incoming[index++] : edge));
    }

    function create(options) {
      const node = element('article', 'flow-node media-node sequence-node');
      node.dataset.node = 'sequence';
      node.dataset.nodeId = options.id || 'node-' + crypto.randomUUID();
      node.style.left = (options.left ?? 0) + 'px';
      node.style.top = (options.top ?? 0) + 'px';
      node.innerHTML = '<div class="media-node-head"><div class="media-heading"><span class="media-kind">' + icon + '</span><div class="node-title"></div></div></div>' +
        '<div class="media-preview sequence-panel"><div class="sequence-controls" role="toolbar" aria-label="序列播放控制"></div>' +
        '<div class="sequence-preview" hidden></div><div class="sequence-empty"><span>连接或拖入画布素材，也可以在这里添加</span></div>' +
        '<div class="sequence-rail" aria-label="序列片段"></div><div class="sequence-soundtracks" aria-label="序列配乐" hidden></div>' +
        '<div class="sequence-picker" role="dialog" aria-label="添加序列片段" hidden></div><input type="file" accept="image/*,video/*,audio/*" multiple hidden></div>' +
        '<span class="port port-left" data-port="in" title="添加片段"></span>';
      node.querySelector('.node-title').textContent = options.title ?? '序列';
      const panel = node.querySelector('.sequence-panel');
      const controls = node.querySelector('.sequence-controls');
      const preview = node.querySelector('.sequence-preview');
      const empty = node.querySelector('.sequence-empty');
      const rail = node.querySelector('.sequence-rail');
      const soundtrackRow = node.querySelector('.sequence-soundtracks');
      const file = node.querySelector('input');
      const picker = node.querySelector('.sequence-picker');
      const counter = element('span', 'sequence-counter');
      const playingControls = element('div', 'sequence-playback');
      const editControls = element('div', 'sequence-edit');
      const previous = button('‹', '上一片段', () => step(-1));
      const play = button('▶', '播放序列', () => playing ? stop() : start());
      const next = button('›', '下一片段', () => step(1));
      const earlier = button('←', '将片段前移', () => shift(-1));
      const later = button('→', '将片段后移', () => shift(1));
      const remove = button('×', '移除所选片段', () => { if (selected) disconnect(selected); });
      const edit = button('前往编辑', '前往编辑', async () => {
        openingEditor = true;
        updateControls();
        controller.pause();
        try { await openEditor(node, () => orderedClips(node, edges())); }
        finally { openingEditor = false; updateControls(); }
      });
      edit.className = 'sequence-open-editor';
      const add = button('+', '添加片段', () => picker.hidden ? openPicker() : closePicker());
      add.className = 'sequence-add';
      add.setAttribute('aria-haspopup', 'dialog');
      add.setAttribute('aria-expanded', 'false');
      playingControls.append(previous, play, next);
      editControls.append(earlier, later, remove);
      controls.append(counter, playingControls, editControls, edit);

      let clips = [], selected, cue, surface, soundtrack, imageTimer, playing = false;
      let dragged = '', pendingUpload = false, openingEditor = false;
      const audioClips = () => clips.filter(clip => clip.kind === 'audio');
      const visualClips = () => clips.filter(clip => clip.kind !== 'audio');
      const playable = () => (visualClips().length ? visualClips() : audioClips()).filter(clip => clip.url);
      const activeClip = () => clips.find(clip => clip.id === selected);
      const musicClip = () => audioClips().find(clip => clip.url);
      const isCurrent = el => playing && el === surface && node.isConnected;

      function updateControls() {
        const list = playable();
        const selectedIndex = list.findIndex(clip => clip.id === selected);
        const track = activeClip()?.kind === 'audio' ? audioClips() : visualClips();
        const editIndex = track.findIndex(clip => clip.id === selected);
        counter.textContent = clips.length + ' 段';
        previous.disabled = selectedIndex <= 0;
        next.disabled = !list.length || selectedIndex >= list.length - 1;
        play.disabled = !list.length;
        edit.disabled = openingEditor || !clips.some(clip => clip.url);
        play.textContent = playing ? 'Ⅱ' : '▶';
        play.title = playing ? '暂停序列' : '播放序列';
        play.setAttribute('aria-label', play.title);
        earlier.disabled = editIndex <= 0;
        later.disabled = editIndex < 0 || editIndex === track.length - 1;
        remove.disabled = !selected;
        empty.hidden = Boolean(clips.length);
        rail.hidden = !clips.length;
        add.disabled = clips.length >= maxClips || pendingUpload;
        const background = musicClip();
        for (const tile of node.querySelectorAll('[data-sequence-clip]')) {
          const on = tile.dataset.sequenceClip === selected;
          tile.setAttribute('aria-pressed', String(on));
          tile.classList.toggle('is-soundtrack', visualClips().length > 0 && tile.dataset.sequenceClip === background?.id);
        }
      }

      function stop({keepSoundtrack = false} = {}) {
        clearTimeout(imageTimer);
        playing = false;
        if (surface instanceof HTMLMediaElement) surface.pause();
        if (!keepSoundtrack && soundtrack) { soundtrack.pause(); soundtrack = null; }
        if (!keepSoundtrack && activePlayer === controller) activePlayer = null;
        updateControls();
      }

      function endClip() {
        const list = playable();
        const index = list.findIndex(clip => clip.id === selected);
        if (index >= 0 && list[index + 1]) showClip(list[index + 1].id, true, true);
        else stop();
      }

      function failPreview(el) {
        if (el !== surface) return;
        stop();
        const message = preview.querySelector('.sequence-preview-status');
        if (message) message.textContent = '这个片段暂时无法播放，仍可切到下一段。';
      }

      function showClip(id, autoplay = false, keepSoundtrack = false) {
        stop({keepSoundtrack});
        selected = id;
        cue = null;
        surface = null;
        preview.replaceChildren();
        const clip = activeClip();
        preview.hidden = !clip;
        if (clip) {
          const status = element('div', 'sequence-preview-status', clip.url ? clip.name : '等待素材就绪 · ' + clip.name);
          status.setAttribute('role', 'status');
          if (clip.url) {
            const tag = clip.kind === 'image' ? 'img' : clip.kind;
            const el = surface = element(tag, 'sequence-preview-media');
            if (tag === 'img') { el.alt = clip.name; el.draggable = false; }
            else {
              el.preload = 'metadata';
              el.playsInline = true;
              el.controls = tag === 'audio';
              if (tag === 'video' && clip.poster) el.poster = clip.poster;
              const checkTrim = () => {
                if (isCurrent(el) && Number.isFinite(clip.trim?.end) && el.currentTime >= clip.trim.end) endClip();
              };
              el.addEventListener('ended', () => { if (isCurrent(el)) endClip(); });
              el.addEventListener('timeupdate', checkTrim);
              el.addEventListener('loadedmetadata', () => {
                const time = clip.trim?.start;
                if (time > 0 && time < el.duration) el.currentTime = time;
              }, {once:true});
            }
            el.addEventListener('error', () => failPreview(el));
            el.src = clip.url;
            preview.append(el);
          }
          preview.append(status, button('×', '关闭片段预览', () => showClip()));
        }
        updateControls();
        if (autoplay && surface) start();
      }

      function start() {
        const list = playable();
        if (!list.length) return;
        if (!list.some(clip => clip.id === selected) || !surface) return showClip(list[0].id, true);
        if (activePlayer && activePlayer !== controller) activePlayer.pause();
        activePlayer = controller;
        playing = true;
        if (surface instanceof HTMLMediaElement) {
          const el = surface;
          const current = activeClip();
          if (el.ended || (current.trim?.end > 0 && el.currentTime >= current.trim.end)) el.currentTime = current.trim?.start || 0;
          el.play().catch(error => { if (error.name !== 'AbortError') failPreview(el); });
        } else {
          if (!cue) cue = 3000;
          const endAt = performance.now() + cue;
          imageTimer = setTimeout(endClip, cue);
          controller.imageTimeLeft = () => Math.max(0, endAt - performance.now());
        }
        const music = visualClips().length && musicClip();
        if (music && !soundtrack) {
          const player = soundtrack = new Audio(music.url);
          player.play().catch(() => {});
        }
        updateControls();
      }

      function step(direction) {
        const list = playable();
        const index = list.findIndex(clip => clip.id === selected) + direction;
        if (list[index]) showClip(list[index].id, playing);
      }
      function shift(distance) {
        const track = activeClip()?.kind === 'audio' ? audioClips() : visualClips();
        const target = track[track.findIndex(clip => clip.id === selected) + distance];
        if (selected && target) moveClip(node, selected, target.id);
      }

      function tileFor(clip, sound) {
        const tile = button('', clip.name + (clip.url ? '' : '，等待素材'), () => showClip(clip.id));
        tile.dataset.sequenceClip = clip.id;
        tile.className = 'sequence-tile';
        tile.draggable = true;
        const poster = clip.kind === 'image' ? clip.url : clip.poster;
        const visual = poster ? element('img') : element('i', '', {image:'▧', video:'▶', audio:'♪'}[clip.kind]);
        if (poster) { visual.alt = ''; visual.src = poster; visual.draggable = false; }
        tile.append(visual, element('span', '', clip.name));
        tile.addEventListener('dragstart', event => {
          dragged = clip.id;
          event.dataTransfer.setData('text/plain', clip.id);
          event.dataTransfer.effectAllowed = 'move';
        });
        tile.addEventListener('dragenter', () => {
          if (dragged && dragged !== clip.id && (clips.find(item => item.id === dragged)?.kind === 'audio') === sound) tile.classList.add('is-drop-target');
        });
        tile.addEventListener('dragleave', event => { if (!tile.contains(event.relatedTarget)) tile.classList.remove('is-drop-target'); });
        tile.addEventListener('dragover', event => { if (tile.classList.contains('is-drop-target')) event.preventDefault(); });
        tile.addEventListener('drop', event => {
          if (!dragged || dragged === clip.id || (clips.find(item => item.id === dragged)?.kind === 'audio') !== sound) return;
          event.preventDefault();
          event.stopPropagation();
          moveClip(node, dragged, clip.id);
          dragged = '';
        });
        tile.addEventListener('dragend', () => {
          dragged = '';
          for (const item of node.querySelectorAll('.sequence-tile.is-drop-target')) item.classList.remove('is-drop-target');
        });
        return tile;
      }

      function closePicker(refocus = false) {
        if (picker.hidden) return;
        picker.hidden = true;
        add.setAttribute('aria-expanded', 'false');
        if (refocus) add.focus({preventScroll:true});
      }
      function openPicker(focus = true) {
        const list = element('div', 'sequence-picker-list');
        for (const candidate of stage.querySelectorAll(':scope > .flow-node')) {
          if (!sourceTypes.has(candidate.dataset.node) || !canConnect(candidate, node)) continue;
          const source = media(candidate);
          if (!source.url) continue;
          const row = button(label(candidate), '添加' + kinds[source.kind] + '：' + label(candidate), () => {
            if (connect(candidate, node)) closePicker(true);
          });
          row.append(element('small', '', kinds[source.kind]));
          list.append(row);
        }
        if (!list.children.length) list.append(element('p', '', '画布上还没有可添加的片段'));
        const local = button('↑ 上传片段', '上传片段', () => { closePicker(); file.click(); });
        picker.replaceChildren(local, list);
        picker.hidden = false;
        add.setAttribute('aria-expanded', 'true');
        if (focus) local.focus({preventScroll:true});
      }

      async function addFiles(files) {
        if (pendingUpload || !files.length || clips.length >= maxClips) return;
        pendingUpload = true;
        updateControls();
        try { await upload(node, files.slice(0, maxClips - clips.length)); }
        catch (error) { if (node.isConnected) notify(error.message || '上传片段失败'); }
        finally { pendingUpload = false; updateControls(); }
      }
      file.addEventListener('change', () => { const files = [...file.files]; file.value = ''; void addFiles(files); });
      panel.addEventListener('dragover', event => {
        if (!event.dataTransfer.types.includes('Files')) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = 'copy';
        panel.classList.add('is-file-drop');
      });
      panel.addEventListener('dragleave', event => { if (!panel.contains(event.relatedTarget)) panel.classList.remove('is-file-drop'); });
      panel.addEventListener('drop', event => {
        panel.classList.remove('is-file-drop');
        if (!event.dataTransfer.files.length) return;
        event.preventDefault();
        event.stopPropagation();
        void addFiles([...event.dataTransfer.files]);
      });

      const controller = {
        pause() {
          if (playing && surface instanceof HTMLImageElement) cue = controller.imageTimeLeft?.() ?? null;
          stop();
        },
        closePicker,
        part:panel,
        sync(graph) {
          const nextClips = orderedClips(node, graph);
          if (JSON.stringify(nextClips) === JSON.stringify(clips) && add.isConnected) return;
          const before = activeClip();
          const previousMusic = musicClip()?.id;
          clips = nextClips;
          if (JSON.stringify(before) !== JSON.stringify(activeClip())) showClip(activeClip()?.id);
          else if (previousMusic !== musicClip()?.id && soundtrack) { soundtrack.pause(); soundtrack = null; if (playing) start(); }
          rail.replaceChildren(...visualClips().map(clip => tileFor(clip, false)));
          soundtrackRow.replaceChildren(...audioClips().map(clip => tileFor(clip, true)));
          soundtrackRow.hidden = !audioClips().length;
          (clips.length ? rail : empty).append(add);
          if (!picker.hidden) closePicker(true);
          updateControls();
        }
      };
      controllers.set(node, controller);
      return node;
    }

    function sync() {
      if (activePlayer && !activePlayer.part.isConnected) activePlayer.pause();
      const boards = stage.querySelectorAll(':scope > .sequence-node');
      if (boards.length) {
        const graph = edges();
        for (const node of boards) controllers.get(node)?.sync(graph);
      }
    }

    function pointTo(source, x, y, set = true) {
      if (dragTarget) dragTarget.classList.remove('is-card-drop');
      if (!stage.querySelector(':scope > .sequence-node')) return null;
      const hit = sourceTypes.has(source?.dataset.node) && document.elementsFromPoint(x, y).map(el => el.closest('.sequence-node'))
        .find(node => node?.parentElement === stage && canConnect(source, node));
      dragTarget = set && hit ? controllers.get(hit)?.part : null;
      dragTarget?.classList.add('is-card-drop');
      return hit || null;
    }
    function resetDrag() { dragTarget?.classList.remove('is-card-drop'); dragTarget = null; }
    function pause() { activePlayer?.pause(); }
    document.addEventListener('pointerdown', event => {
      const inside = event.target.closest('.sequence-node');
      for (const picker of stage.querySelectorAll('.sequence-picker:not([hidden])')) {
        const node = picker.closest('.sequence-node');
        if (inside !== node) controllers.get(node)?.closePicker();
      }
    }, true);
    document.addEventListener('keydown', event => {
      if (event.key !== 'Escape') return;
      const node = stage.querySelector('.sequence-picker:not([hidden])')?.closest('.sequence-node');
      if (node) { event.preventDefault(); event.stopImmediatePropagation(); controllers.get(node)?.closePicker(true); }
    }, true);
    document.addEventListener('visibilitychange', () => { if (document.hidden) pause(); });
    document.addEventListener('canvasflow:connections-change', sync);
    const observer = new MutationObserver(records => {
      if (records.some(({target}) => target === stage || target.closest?.('.image-node, .model-node, .output-node, .audio-node'))) sync();
    });
    observer.observe(stage, {subtree:true, childList:true, attributes:true, attributeFilter:[
      'data-video-url', 'data-preview-media', 'data-preview-data', 'data-trim-start',
      'data-trim-end', 'data-track-id', 'data-audio-url',
    ]});
    return {create, pointTo, resetDrag, pause};
  };
  window.CanvasFlowSequence.accepts = type => sourceTypes.has(type);
  window.CanvasFlowSequence.maxClips = maxClips;
})();
