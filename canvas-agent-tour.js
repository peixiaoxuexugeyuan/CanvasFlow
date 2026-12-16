/* The tutorial uses a temporary scene. It never edits the current canvas graph. */
(function () {
  'use strict';
  const media = 'assets/film-guidance/';
  const example = '用这张图，拍一段荒原上的悬疑短片';
  const roles = {
    director: {name:'CanvasFlow Agent', icon:'#canvasAgentDirectorSprite'},
    artist: {name:'画角色', icon:'#canvasAgentArtistSprite', offset:-46},
    writer: {name:'写剧本', icon:'#canvasAgentWriterSprite', offset:0},
    camera: {name:'镜头制作', icon:'#canvasAgentCameraSprite', offset:46},
  };
  const cast = [
    ['追踪者', 'rhythm-07.webp', '沿着车辙寻找一封失落的信。'],
    ['信使', 'rhythm-05.webp', '天黑前必须赶到旧驿站。'],
    ['来客', 'rhythm-09.webp', '始终保持距离，没人知道他在帮谁。'],
  ];
  const endings = {
    keep: {title:'找到线索', text:'追踪者在旧驿站发现一张地图。风掀起纸角，露出一个被圈起来的坐标。', clip:'rhythm-08'},
    gift: {title:'意外礼物', text:'他拆开纸包，发现旧友留下的银色哨子。下一刻，荒原另一端传来同样的哨音。', clip:'rhythm-09'},
  };
  const steps = [['角色', 'cast', '3'], ['剧本', 'script', '1'], ['开场', 'opening', '1'], ['结局', 'ending', '1']];
  const images = {reference:'rhythm-03.webp'};
  const svgNS = 'http://www.w3.org/2000/svg';
  const layout = {
    reference:[0, 190, 450, 195], cast:[587, 41, 320, 492], script:[1041, 96, 310, 382],
    opening:[1493, 169, 365, 205], ending:[1990, 169, 365, 205],
  };

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }
  function makeButton(label, action, className = '') {
    const node = el('button', className, label);
    node.type = 'button';
    node.addEventListener('click', action);
    return node;
  }
  function photo(file, alt = '') {
    const image = el('img');
    image.src = media + file;
    image.alt = alt;
    image.draggable = false;
    return image;
  }

  window.CanvasFlowAgentTour = ({wrap, dock, buddy, motionOff, onPhase, onClose, playSound}) => {
    let run;
    function open() {
      if (run) return;
      const abort = new AbortController();
      const layer = el('section', 'agent-tour');
      layer.setAttribute('aria-label', 'Agent 新手教程');
      layer.tabIndex = -1;
      const world = el('div', 'agent-tour-world');
      const hud = el('header', 'agent-tour-hud');
      const progress = el('ol', 'agent-tour-progress');
      progress.setAttribute('aria-label', '教程进度');
      const heading = el('span', 'agent-tour-title', '新手教程');
      const exit = makeButton('退出教程 ×', requestExit);
      const activity = el('div', 'agent-tour-activity');
      activity.setAttribute('role', 'status');
      activity.hidden = true;
      const cues = el('div', 'agent-tour-cues');
      const flights = el('div', 'agent-tour-flights');
      const crewLayer = el('div', 'agent-tour-crew');
      const screening = el('div', 'agent-tour-screening');
      screening.hidden = true;
      const wires = document.createElementNS(svgNS, 'svg');
      wires.classList.add('agent-tour-wires');
      wires.setAttribute('aria-hidden', 'true');
      world.append(wires);
      const cards = Object.fromEntries(Object.entries(layout).map(([id, [x, y, width, height]]) => {
        const card = el('article', 'agent-tour-card');
        card.dataset.card = id;
        card.hidden = id !== 'reference';
        Object.assign(card.style, {left:x + 'px', top:y + 'px', width:width + 'px', minHeight:height + 'px'});
        world.append(card);
        return [id, card];
      }));
      const crew = Object.fromEntries(Object.entries(roles).filter(([, role]) => 'offset' in role).map(([key, role]) => {
        const actor = el('div', 'agent-tour-actor');
        actor.dataset.role = key;
        actor.hidden = true;
        const line = el('span', 'agent-tour-actor-line');
        line.hidden = true;
        actor.append(line, sprite(key));
        crewLayer.append(actor);
        return [key, {actor, line, seat:dock, shift:role.offset, moving:false, timer:0}];
      }));
      hud.append(heading, progress, exit);
      const voiceNotice = el('p', 'agent-tour-voice-notice');
      voiceNotice.setAttribute('role', 'status');
      voiceNotice.hidden = true;
      layer.append(world, hud, flights, crewLayer, cues, activity, voiceNotice, screening);
      const inert = [...wrap.children].filter(child => child !== dock && !child.contains(buddy) && !child.inert);
      if (!buddy.inert) inert.push(buddy);
      inert.forEach(child => { child.inert = true; });
      const previous = run = {
        abort, layer, world, heading, progress, cards, cues, flights, crew, screening, activity, voiceNotice, wires, inert,
        phase:'intro', view:['reference'], status:{}, idea:'', ending:'keep',
      };
      wrap.classList.add('is-agent-tour');
      wrap.append(layer);
      for (const name of ['pointerdown', 'pointerup', 'click', 'dblclick', 'contextmenu', 'wheel', 'keydown']) {
        layer.addEventListener(name, event => event.stopPropagation());
      }
      fillCard('reference', '视觉参考 · 荒原', photo(images.reference, '暮色中的荒原'));
      cards.reference.addEventListener('click', selectReference);
      const resize = new ResizeObserver(() => { if (run === previous) fitScene(); });
      resize.observe(layer);
      resize.observe(dock);
      abort.signal.addEventListener('abort', () => {
        resize.disconnect();
        cancelAnimationFrame(previous.layoutFrame);
        for (const member of Object.values(crew)) clearTimeout(member.timer);
      }, {once:true});
      setPhase('intro');
      showProgress();
      showCue('director', '用这个画面做视觉参考，拍一部悬疑短片？点一下选用。', [
        ['就用这个画面', selectReference, true],
      ], {focus:true});
      setCamera(['reference']);
    }

    function selectReference() {
      if (run?.phase !== 'intro') return;
      run.cards.reference.classList.add('is-reference-picked');
      setPhase('compose');
      showCue('director', '拍摄的灵感已经备好了，发出去我就安排团队开拍，或按住空格说你的想法。', []);
      fitScene();
    }

    function requestExit() {
      if (!run || run.layer.querySelector('dialog')) return;
      const dialog = el('dialog', 'agent-tour-exit');
      dialog.setAttribute('aria-label', '退出教程？');
      const video = run.screening.querySelector('video');
      const resume = video && !video.paused;
      video?.pause();
      const footer = el('footer');
      footer.append(makeButton('继续体验', () => dialog.close()), makeButton('回到原画布', () => close(), 'primary'));
      dialog.append(el('strong', '', '退出教程？'), el('p', '', '演示不会修改你的画布。之后可以从顶部的「重看新手教程」重新开始。'), footer);
      run.layer.append(dialog);
      dialog.addEventListener('close', () => {
        dialog.remove();
        if (resume && video.isConnected) void video.play().catch(() => {});
      }, {once:true});
      dialog.showModal();
    }

    function activity(text = '') {
      run.activity.hidden = !text;
      run.activity.replaceChildren(sprite('director'), el('span', '', text));
      run.layer.classList.toggle('is-working', Boolean(text));
    }

    function close(useIdea = false, restoreFocus = true) {
      if (!run) return;
      const previous = run;
      run = null;
      previous.abort.abort();
      previous.screening.querySelector('video')?.pause();
      previous.layer.remove();
      previous.inert.forEach(child => { child.inert = false; });
      wrap.classList.remove('is-agent-tour');
      onClose(useIdea ? previous.idea : null, restoreFocus);
    }

    function setPhase(phase) {
      run.phase = phase;
      run.layer.dataset.phase = phase;
      run.voiceNotice.hidden = true;
      onPhase(phase);
    }
    function setCamera(view) { run.view = view; fitScene(); }
    function fitScene() {
      const current = run;
      const {layer, world, view} = current;
      const box = view.map(id => layout[id]);
      const minX = Math.min(...box.map(([x]) => x));
      const minY = Math.min(...box.map(([, y]) => y));
      const maxX = Math.max(...box.map(([x,,width]) => x + width));
      const maxY = Math.max(...box.map(([,y,,height]) => y + height));
      const w = layer.clientWidth, h = layer.clientHeight;
      const intro = ['intro','compose','offer'].includes(current.phase);
      const review = current.phase === 'review';
      const side = review ? (current.cues.firstElementChild?.offsetWidth || 248) + 16 : 0;
      const fold = review && w < side + 320;
      const sceneWidth = w - (fold ? 0 : side);
      const top = current.phase === 'ready' ? Math.min(240, h * .38) : Math.min(112, h * .22);
      const controls = dock.offsetHeight + 40;
      const reserved = (intro || fold) ? (current.cues.firstElementChild?.offsetHeight || 0) + (intro ? 48 : 12) : 0;
      const bottom = current.phase === 'assembling' || current.phase === 'closing' ? h * .47 : Math.min(h * .63, controls + reserved);
      const x = maxX - minX, y = maxY - minY;
      const zoom = Math.max(.07, Math.min(intro ? 1.24 : view.length === 1 ? 1.32 : 1.12, (sceneWidth - Math.min(sceneWidth * .18, 100)) / x, (h - top - bottom) / y));
      world.style.transform = 'translate(' + ((sceneWidth - x * zoom) / 2 - minX * zoom) + 'px,'
        + (top + (h - top - bottom - y * zoom) / 2 - minY * zoom) + 'px) scale(' + zoom + ')';
      cancelAnimationFrame(current.layoutFrame);
      const until = performance.now() + (motionOff() ? 0 : 660);
      function followScene(now) {
        if (run !== current) return;
        placeCrew();
        placeCue();
        if (now < until) current.layoutFrame = requestAnimationFrame(followScene);
      }
      followScene(performance.now());
    }
    function showProgress() {
      const {phase, status, heading, progress} = run;
      const running = !['intro', 'compose', 'offer'].includes(phase);
      heading.hidden = running;
      progress.hidden = !running;
      const items = steps.map(([text, id, count]) => {
        const item = el('li', 'agent-tour-step');
        const state = status[id] || 'pending';
        item.dataset.step = id;
        item.dataset.state = state;
        if (state === 'active') item.setAttribute('aria-current', 'step');
        item.setAttribute('aria-label', text + '，' + ({pending:'未开始', active:'进行中', done:'已完成'})[state]);
        const waiting = id === 'script' && ['question','review'].includes(phase);
        item.append(el('i', '', state === 'done' ? '✓' : ''), el('span', '', text), el('small', '', state === 'done' || waiting ? count : id === 'cast' && run.castCount ? String(run.castCount) : ''));
        return item;
      });
      progress.replaceChildren(...items);
    }

    function sprite(role) {
      const node = el('span', 'agent-tour-sprite');
      node.setAttribute('aria-hidden', 'true');
      const icon = document.createElementNS(svgNS, 'svg');
      icon.setAttribute('viewBox', '0 0 18 19');
      const art = document.createElementNS(svgNS, 'use');
      art.setAttribute('href', roles[role].icon);
      icon.append(art);
      node.append(icon);
      return node;
    }
    function showCue(role, message, actions = [], {anchor, focus = false} = {}) {
      if (!message) {
        run.cues.replaceChildren();
        return;
      }
      const cue = el('section', 'agent-tour-cue');
      cue.dataset.role = role;
      const heading = el('header');
      heading.append(sprite(role), el('strong', '', roles[role].name));
      if (anchor) heading.append(el('span', '', '回复了'));
      const body = el('p', '', message);
      if (message.includes('按住空格')) {
        const [before, after] = message.split('按住空格');
        body.replaceChildren(before + '按住', el('kbd', '', '空格'), after);
      }
      body.setAttribute('role', 'status');
      const choices = el('footer');
      for (const [label, callback, primary] of actions) choices.append(makeButton(label, callback, primary ? 'primary' : ''));
      cue.append(heading, body, choices);
      run.cues.replaceChildren(cue);
      run.cueAnchor = anchor;
      placeCue();
      if (focus && actions.length) cue.querySelector('button.primary, button:last-child')?.focus({preventScroll:true});
    }
    function placeCue() {
      const cue = run.cues.firstElementChild;
      if (!cue || !run.cueAnchor) return;
      const bounds = run.layer.getBoundingClientRect();
      if (run.phase === 'review' && bounds.width < cue.offsetWidth + 16 + 320) {
        for (const property of ['left', 'top', 'bottom']) cue.style.removeProperty(property);
        return;
      }
      const rect = run.cards[run.cueAnchor].getBoundingClientRect();
      const beside = run.phase === 'review';
      const x = rect.right - bounds.left + (beside ? 16 : 28 - cue.offsetWidth);
      const left = Math.max(12, Math.min(bounds.width - cue.offsetWidth - 12, x));
      const top = Math.max(64, Math.min(bounds.height - cue.offsetHeight - 100, rect.top - bounds.top - (beside ? 0 : cue.offsetHeight + 35)));
      Object.assign(cue.style, {left:left + 'px', top:top + 'px', bottom:'auto'});
    }
    function fillCard(key, title, content) {
      const card = run.cards[key];
      const header = el('header', '', title);
      const body = el('div', 'agent-tour-card-body');
      body.append(content);
      card.hidden = false;
      card.classList.remove('is-loading');
      card.replaceChildren(header, body);
    }
    function skeleton(key, title) {
      const lines = el('div', 'agent-tour-skeleton');
      for (let i = 0; i < 3; i++) lines.append(el('i'));
      fillCard(key, title + ' · 生成中', lines);
      run.cards[key].classList.add('is-loading');
    }
    function drawWires(pairs) {
      for (const [from, to] of pairs) {
        const [x, y, width, height] = layout[from];
        const [left, top,, targetHeight] = layout[to];
        const start = x + width, ay = y + height / 2, by = top + targetHeight / 2, mid = (start + left) / 2;
        const path = document.createElementNS(run.wires.namespaceURI, 'path');
        path.setAttribute('d', 'M' + start + ' ' + ay + ' C' + mid + ' ' + ay + ' ' + mid + ' ' + by + ' ' + left + ' ' + by);
        run.wires.append(path);
      }
    }
    function seatPoint(target, shift) {
      const area = run.layer.getBoundingClientRect();
      const rect = target.getBoundingClientRect();
      const atDock = target === dock;
      const left = atDock ? rect.left + rect.width / 2 - 19 : rect.right - 24;
      const top = rect.top - (atDock && run.phase === 'building' ? 72 : 34);
      return {x:left - area.left + shift, y:top - area.top};
    }
    function placeCrew() {
      for (const {actor, seat, shift, moving} of Object.values(run.crew)) {
        if (moving || actor.hidden) continue;
        const {x, y} = seatPoint(seat, shift);
        Object.assign(actor.style, {left:x + 'px', top:y + 'px'});
      }
    }
    function actorLine(role, text = '', hop = false) {
      const {actor, line} = run.crew[role];
      clearTimeout(run.crew[role].timer);
      line.hidden = !text;
      line.textContent = text;
      actor.classList.toggle('is-landing', hop);
      if (text || hop) run.crew[role].timer = setTimeout(() => {
        line.hidden = true;
        actor.classList.remove('is-landing');
      }, 1500);
    }
    function activeCard(card, role) {
      for (const node of Object.values(run.cards)) {
        if (node.dataset.crew === role) delete node.dataset.crew;
      }
      if (card) run.cards[card].dataset.crew = role;
    }
    async function fly(role, to, {arc = 84, shift = 0} = {}) {
      const current = run;
      const member = run.crew[role];
      const {actor, seat, shift:offset} = member;
      const from = seatPoint(seat, offset), dest = seatPoint(to, shift);
      member.seat = to;
      member.shift = shift;
      actor.hidden = false;
      actorLine(role);
      if (motionOff()) {
        placeCrew();
        return true;
      }
      member.moving = true;
      actor.classList.add('is-flying');
      const dx = dest.x - from.x, dy = dest.y - from.y;
      const duration = Math.round(Math.min(975, 535 + Math.hypot(dx, dy) * .52));
      const point = t => ({x:dx * t, y:dy * t - 4 * arc * t * (1 - t)});
      const flight = el('div', 'canvas-agent-flight');
      flight.dataset.role = role;
      Object.assign(flight.style, {left:from.x + 'px', top:from.y + 'px'});
      flight.setAttribute('aria-hidden', 'true');
      const count = Math.max(18, Math.min(140, Math.round((Math.hypot(dx, dy) + arc * .45) / 6.2)));
      for (let i = 1; i < count; i++) {
        const t = i / count;
        const {x, y} = point(t);
        const dot = el('i');
        dot.style.transform = 'translate(' + x + 'px,' + y + 'px)';
        dot.style.animationDelay = (t * duration).toFixed(0) + 'ms';
        flight.append(dot);
      }
      run.flights.append(flight);
      Object.assign(actor.style, {left:from.x + 'px', top:from.y + 'px'});
      actor.classList.toggle('faces-right', dx > 0);
      const frames = Array.from({length:25}, (_, i) => {
        const {x, y} = point(i / 24);
        return {transform:'translate(' + x + 'px,' + y + 'px)'};
      });
      const animation = actor.animate(frames, {duration, fill:'forwards'});
      const {signal} = run.abort;
      const cancel = () => animation.cancel();
      signal.addEventListener('abort', cancel, {once:true});
      try { await animation.finished; }
      catch { return false; }
      finally { signal.removeEventListener('abort', cancel); }
      if (run !== current) return false;
      member.moving = false;
      actor.classList.remove('is-flying', 'faces-right');
      placeCrew();
      animation.cancel();
      actorLine(role, '', true);
      flight.lastElementChild.addEventListener('animationend', () => flight.remove(), {once:true, signal});
      // Animation may be disabled if the system motion preference changes mid-flight.
      flight.lastElementChild.addEventListener('animationcancel', () => flight.remove(), {once:true, signal});
      if (motionOff()) flight.remove();
      return true;
    }
    function wait(ms, reduced = 115) {
      const {signal} = run.abort;
      return new Promise(resolve => {
        const skip = () => { clearTimeout(timer); resolve(false); };
        const timer = setTimeout(() => { signal.removeEventListener('abort', skip); resolve(true); }, motionOff() ? Math.min(ms, reduced) : ms);
        signal.addEventListener('abort', skip, {once:true});
      });
    }
    async function handoff(from, to, card, line) {
      if (!await fly(to, run.cards[card], {arc:108, shift:34})) return false;
      actorLine(from, line);
      actorLine(to);
      for (const role of [from, to]) run.crew[role].actor.classList.add('is-greeting');
      if (!await wait(650)) return false;
      for (const role of [from, to]) run.crew[role].actor.classList.remove('is-greeting');
      return true;
    }
    async function castCard() {
      const gallery = el('div', 'agent-tour-cast');
      fillCard('cast', '角色设定', gallery);
      for (const [name, url, detail] of cast) {
        const row = el('figure');
        const caption = el('figcaption');
        caption.append(el('strong', '', name), el('span', '', detail));
        row.append(photo(url), caption);
        gallery.append(row);
        run.castCount = gallery.children.length;
        showProgress();
        if (!await wait(820, 0)) return false;
      }
      return true;
    }
    async function writeLine(line, text) {
      if (motionOff()) {
        line.textContent = text;
        return true;
      }
      line.classList.add('is-writing');
      line.replaceChildren();
      const characters = Array.from(text);
      for (const character of characters) {
        line.append(el('span', 'agent-tour-script-ink', character));
        if (!await wait(19, 0)) return false;
      }
      line.classList.remove('is-writing');
      return true;
    }
    async function scriptCard() {
      const script = el('div', 'agent-tour-script');
      const lines = [
        ['故事设定', '荒原入夜前，追踪者在旧驿站附近发现一串新鲜马蹄印。'],
        ['开场 · 接近驿站', '追踪者压低帽檐，沿山脊拐进无人看守的岔路。远处，一个人刚刚离开。'],
        ['结局 · ' + endings.keep.title, endings.keep.text],
      ];
      fillCard('script', '剧本', script);
      for (const [title, text] of lines) {
        const heading = el('h3', '', title);
        const line = el('p');
        script.append(heading, line);
        run.lastSection = {heading, line};
        if (!await writeLine(line, text) || !await wait(105, 0)) return false;
      }
      return true;
    }
    function openChoices() {
      if (run?.phase !== 'question') return;
      setPhase('review');
      run.crew.writer.actor.querySelector('button')?.remove();
      run.crew.writer.shift = 0;
      activeCard('script', 'writer');
      showCue('writer', '剧本写好了，想换个结局吗？\n按住空格，告诉我怎么改。', [
        ['保留这个结局', () => void shoot('keep')], ['换成意外礼物', () => void shoot('gift'), true],
      ], {anchor:'script', focus:true});
      setCamera(['script']);
    }
    async function demonstrate() {
      if (!['compose', 'offer'].includes(run?.phase)) return;
      setPhase('building');
      playSound?.('heard');
      activity('正在处理  画角色 · 写剧本');
      run.cards.reference.classList.remove('is-reference-picked');
      Object.assign(run.status, {cast:'active', script:'active'});
      showProgress();
      showCue(null);
      for (const role of ['artist','writer']) {
        const member = run.crew[role];
        member.actor.hidden = false;
        member.shift = role === 'artist' ? -46 : 46;
      }
      placeCrew();
      actorLine('artist', '我来画角色。', true);
      if (!await wait(720)) return;
      actorLine('artist');
      actorLine('writer', '剧本我来写。', true);
      if (!await wait(960)) return;
      skeleton('cast', '角色设定');
      skeleton('script', '剧本');
      drawWires([['reference','cast'],['cast','script']]);
      setCamera(['reference','cast','script']);
      if (!await wait(625)) return;
      async function produce(role, key, render) {
        if (!await fly(role, run.cards[key])) return false;
        activeCard(key, role);
        if (!await render()) return false;
        run.status[key] = 'done';
        showProgress();
        return true;
      }
      const finished = await Promise.all([produce('artist', 'cast', castCard), produce('writer', 'script', scriptCard)]);
      if (!finished.every(Boolean)) return;
      activeCard(null, 'artist');
      activeCard(null, 'writer');
      run.crew.artist.actor.hidden = true;
      activity();
      setPhase('question');
      playSound?.('ask');
      run.status.script = 'active';
      showProgress();
      const question = makeButton('我有个问题', openChoices, 'agent-tour-question');
      run.crew.writer.shift = -44;
      run.crew.writer.actor.append(question);
      placeCrew();
      question.focus({preventScroll:true});
    }
    function shotCard(key, title, stem) {
      const video = el('video');
      video.src = media + stem + '.webm';
      video.poster = media + stem + '.webp';
      video.preload = 'none';
      video.controls = true;
      video.playsInline = true;
      video.setAttribute('aria-label', title);
      fillCard(key, title, video);
    }
    async function shoot(ending) {
      if (!['question', 'review'].includes(run?.phase)) return;
      if (run.phase === 'question') openChoices();
      run.ending = ending;
      setPhase('shooting');
      showCue(null);
      activity('正在处理  镜头制作');
      if (ending !== 'keep') {
        actorLine('writer', '我改一下结局', true);
        const {heading, line} = run.lastSection;
        heading.textContent = '结局 · ' + endings[ending].title;
        if (!await writeLine(line, endings[ending].text) || !await wait(260)) return;
      }
      Object.assign(run.status, {script:'done', opening:'active'});
      showProgress();
      setCamera(['cast','script','opening']);
      showCue('writer', '「' + endings[ending].title + '」的结局定好了。角色和剧本交给镜头助手，接着拍开场。', [], {anchor:'script'});
      if (!await wait(1450)) return;
      showCue(null);
      if (!await handoff('writer', 'camera', 'script', '交给你了')) return;
      run.crew.writer.actor.hidden = true;
      activeCard(null, 'writer');
      skeleton('opening', '开场镜头');
      drawWires([['script','opening']]);
      setCamera(['script','opening']);
      if (!await wait(625) || !await fly('camera', run.cards.opening, {arc:102})) return;
      activeCard('opening', 'camera');
      showCue('camera', '我先拍追踪者走向旧驿站的开场，再接上你选的结局。', [], {anchor:'opening'});
      if (!await wait(1960)) return;
      showCue(null);
      shotCard('opening', '开场镜头', 'rhythm-05');
      Object.assign(run.status, {opening:'done', ending:'active'});
      showProgress();
      skeleton('ending', '结局镜头');
      drawWires([['opening','ending']]);
      setCamera(['opening','ending']);
      if (!await wait(625) || !await fly('camera', run.cards.ending, {arc:102})) return;
      activeCard('ending', 'camera');
      showCue('camera', '正在制作「' + endings[ending].title + '」，接着把它和开场剪在一起。', [], {anchor:'ending'});
      if (!await wait(1960)) return;
      shotCard('ending', '结局镜头 · ' + endings[ending].title, endings[ending].clip);
      run.status.ending = 'done';
      setPhase('ready');
      activity();
      playSound?.('complete');
      activeCard(null, 'camera');
      showProgress();
      setCamera(['ending']);
      showCue('camera', '短片做好了，去看看吧。', [['去看成片', screen, true]], {anchor:'ending', focus:true});
    }
    async function finishScreening() {
      if (run?.phase !== 'screening') return;
      run.screening.querySelector('video')?.pause();
      run.screening.replaceChildren();
      run.screening.hidden = true;
      setPhase('assembling');
      run.progress.parentElement.hidden = true;
      run.layer.classList.add('is-regrouping');
      setCamera(Object.keys(layout));
      if (!await wait(625)) return;
      const reunion = await Promise.all(['artist','writer','camera'].map(async (role, index) => {
        if (!await wait(index * 115, 0)) return false;
        return fly(role, dock, {arc:[96, 138, 121][index], shift:roles[role].offset});
      }));
      if (!reunion.every(Boolean)) return;
      setPhase('closing');
      const ending = el('section', 'agent-tour-ending');
      const start = makeButton('开始自己的创作', () => close(true), 'primary');
      ending.append(el('strong', '', '轮到你来导演了。'), el('p', '', '剧组回到了起点，等你的下一个想法。'),
        makeButton('再看一遍', screen), start);
      run.cues.replaceChildren(ending);
      start.focus({preventScroll:true});
    }
    function screen() {
      if (!['ready','closing'].includes(run?.phase)) return;
      const previous = run;
      const {screening, cards} = run;
      for (const card of Object.values(cards)) card.querySelector('video')?.pause();
      showCue(null);
      run.progress.parentElement.hidden = false;
      for (const [role, id] of [['artist','cast'],['writer','script'],['camera','ending']]) {
        Object.assign(run.crew[role], {seat:cards[id], shift:0});
      }
      setPhase('screening');
      const video = el('video');
      video.controls = true;
      video.playsInline = true;
      video.setAttribute('aria-label', '教程成片');
      const captions = el('p', 'agent-tour-screening-caption');
      const skip = makeButton('跳过这段', finishScreening);
      const story = [['rhythm-05', '开场 · 追踪者赶去旧驿站'], [endings[run.ending].clip, '结局 · ' + endings[run.ending].text]];
      let index = 0;
      function play() {
        const [stem, text] = story[index];
        captions.textContent = text;
        video.poster = media + stem + '.webp';
        video.src = media + stem + '.webm';
        void video.play().catch(() => {});
      }
      video.addEventListener('ended', () => {
        if (run !== previous || !video.isConnected) return;
        if (++index < story.length) play();
        else void finishScreening();
      });
      video.addEventListener('error', () => { captions.textContent = '片段加载失败，可以跳过这段。'; });
      screening.replaceChildren(video, captions, skip);
      screening.hidden = false;
      skip.focus({preventScroll:true});
      play();
    }

    function submit(value) {
      if (!run || !value.trim()) return;
      const text = value.trim();
      if (['compose', 'offer'].includes(run.phase)) {
        if (text === example) return void demonstrate();
        run.idea = text;
        setPhase('offer');
        showCue('director', '可以先看示范，也可以把你的想法带回当前画布继续。', [
          ['直接做我的', () => close(true)], ['先看示范', () => void demonstrate(), true],
        ], {focus:true});
      } else if (run.phase === 'review' || run.phase === 'question') {
        if (/礼物|换|重写/.test(text)) void shoot('gift');
        else if (/保留|原来|线索|继续|不用改/.test(text)) void shoot('keep');
        else {
          if (run.phase === 'question') openChoices();
          const status = run.cues.querySelector('[role="status"]');
          if (status) status.textContent = '这段示范有两个可选结局。说「保留这个结局」或「换成意外礼物」，也可以点下面的按钮。';
          placeCue();
        }
      }
    }
    function notice(message) {
      if (!run) return;
      run.voiceNotice.textContent = message;
      run.voiceNotice.hidden = false;
    }
    return {open, close, requestExit, submit, notice, example, thumbnail:media + images.reference,
      get active() { return Boolean(run); }, get phase() { return run?.phase; },
      get hasReference() { return ['compose','offer'].includes(run?.phase); },
      get acceptsInput() { return ['compose','offer','question','review'].includes(run?.phase); }};
  };
})();
