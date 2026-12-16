// CanvasFlow Agent: shared personal settings and sound cues for the canvas and the Agent hub.
(() => {
  'use strict';
  const modes = [
    { id: 'smart', label: '智能生成', desc: '明确的单张普通出图可直接提交；指令不清、多张或复杂生成会先确认。', icon: 'wand' },
    { id: 'auto', label: '自动生成', desc: '图片、视频、音频生成直接提交；Agent 仍可因缺少关键信息而追问。', icon: 'bolt' },
    { id: 'manual', label: '手动生成', desc: 'Agent 整理节点和提示词；图片、视频、音频由你点击生成。', icon: 'hand' },
  ];
  let userId = () => '';
  const key = () => 'canvasflow-agent-preferences:' + encodeURIComponent(userId() || 'local');
  const get = name => { try { return localStorage.getItem(name); } catch { return null; } };
  const unsaved = new Map();
  function read() {
    let prefs;
    const id = key();
    try { prefs = unsaved.get(id) || JSON.parse(get(id)) || {}; } catch { prefs = {}; }
    const mode = prefs.mode || get('canvasflow-agent-gen-mode');
    return {
      mode: modes.some(m => m.id === mode) ? mode : 'smart',
      sound: prefs.sound ?? (get('canvasflow-agent-sound') !== '0'),
      voice: [1,2,3].includes(prefs.voice) ? prefs.voice : 1,
      practice: typeof prefs.practice === 'string' ? prefs.practice.slice(0, 3000) : '',
      memories: Array.isArray(prefs.memories) ? prefs.memories.filter(m => typeof m === 'string').slice(0, 24) : [],
    };
  }
  function save(change) {
    const id = key(), prefs = { ...read(), ...change };
    try { localStorage.setItem(id, JSON.stringify(prefs)); unsaved.delete(id); }
    catch { unsaved.set(id, prefs); }
    if (change.mode) window.dispatchEvent(new Event('canvasflow-agent-mode'));
    const warning = document.querySelector('.agent-prefs [role=status]');
    if (warning) warning.textContent = unsaved.has(id) ? '本机存储不可用，更改仅在当前页面生效。' : '';
  }
  // Only direct, explicit statements from the composer qualify; never read model replies or files.
  function remember(raw) {
    if (!raw || typeof raw !== 'string' || raw.length > 1000) return;
    const { memories } = read();
    let next = [...memories];
    for (const line of raw.split(/[。！!\n]/)) {
      const match = line.trim().match(/^(?:请你?|帮我)?(?:记住[：:，, ]*)?((?:以后(?:都|一律|默认)|我习惯(?:于)?|我喜欢|我的(?:习惯|偏好)是|今后都).{2,180})$/u);
      if (!match || /[?？「」“”]|这(?:个|次|一轮)|本项目|仅限|密钥|密码|令牌|token|api[ _-]?key/i.test(match[1])) continue;
      const text = match[1].trim();
      if (!next.includes(text)) next.unshift(text);
    }
    if (next.length !== memories.length) save({memories:next.slice(0,24)});
  }

  // All three sound families are synthesized locally. The preview and waveform use the same audio buffer.
  const clips = new Map();
  let output, preview, cue;
  function synth(ctx, voice, event, start) {
    function tone(hz, at, length, level, attack = .006, endHz = hz) {
      const osc = ctx.createOscillator(), env = ctx.createGain(), t = start + at;
      osc.frequency.setValueAtTime(hz, t);
      osc.frequency.exponentialRampToValueAtTime(endHz, t + length);
      env.gain.setValueAtTime(0, t).linearRampToValueAtTime(level, t + attack)
        .exponentialRampToValueAtTime(.00001, t + length);
      osc.connect(env).connect(ctx.destination);
      osc.start(t); osc.stop(t + length);
    }
    if (voice === 1) {
      const harmonics = Float32Array.from({length:32}, (_, n) => n ? n ** -1.25 : 0);
      const wave = ctx.createPeriodicWave(new Float32Array(32), harmonics);
      function hum(at, length, from, middle, to, vowel = false) {
        const t = start + at, osc = ctx.createOscillator(), env = ctx.createGain();
        osc.setPeriodicWave(wave);
        osc.frequency.setValueAtTime(from,t).linearRampToValueAtTime(middle,t+length*.55).linearRampToValueAtTime(to,t+length);
        const lfo = ctx.createOscillator(), vibrato = ctx.createGain();
        lfo.frequency.value = 5.5; vibrato.gain.value = from * .012;
        lfo.connect(vibrato).connect(osc.frequency);
        env.gain.setValueAtTime(0,t).linearRampToValueAtTime(.48,t+.025)
          .setValueAtTime(.4,t+length*.65).linearRampToValueAtTime(0,t+length);
        for (const [m, e, gain] of [[260,440,1],[1000,1900,.5],[2300,2650,.2]]) {
          const band = ctx.createBiquadFilter(), volume = ctx.createGain();
          band.type = 'bandpass'; band.Q.value = 2.1;
          band.frequency.setValueAtTime(m,t);
          if (vowel) band.frequency.linearRampToValueAtTime(e,t+length*.65);
          volume.gain.value = gain;
          osc.connect(band).connect(volume).connect(env);
        }
        env.connect(ctx.destination);
        for (const source of [osc,lfo]) { source.start(t); source.stop(t+length); }
      }
      if (event === 'heard') { hum(0,.11,220,220,216); hum(.17,.15,242,252,264); }
      if (event === 'ask') hum(0,.26,372,380,533,true);
      if (event === 'complete') { hum(0,.30,265,335,250,true); hum(.5,.18,245,237,220); }
    } else if (voice === 2) {
      if (event === 'heard') {
        tone(523,0,.72,.16,.22); tone(784,.03,.78,.11,.28); tone(2093,0,.4,.018,.14);
      } else if (event === 'ask') {
        for (const [freq,at] of [[659,0],[880,.17]]) {
          for (const [ratio,amp] of [[1,1],[2.32,.32],[4.25,.1],[6.63,.04]]) tone(freq*ratio,at,1.2,.22*amp);
        }
      } else { tone(523,0,1.6,.21,.055); tone(131,0,1.6,.17,.07); }
    } else if (event === 'heard') {
      tone(660,0,.2,.42); tone(660*2.58,0,.12,.14); tone(660*4.1,0,.08,.08);
    } else if (event === 'ask') {
      tone(2500,0,.13,.1,.05,3900); tone(3600,.22,.04,.065,.015,3900);
    } else {
      [1046,1318,1175,1568,1760,1318].forEach((hz,i) => {
        tone(hz,i*.14,1.25,.11); tone(hz*1.003,i*.14+.047,1.5,.042,.02);
      });
    }
  }
  function clip(voice, event) {
    const id = voice + ':' + event;
    if (!clips.has(id)) {
      const offline = new OfflineAudioContext(1, 43200, 16000);
      if (event === 'preview') {
        synth(offline, voice, 'heard', 0);
        synth(offline, voice, 'ask', .7);
      } else synth(offline, voice, event, 0);
      clips.set(id, offline.startRendering().then(buffer => {
        // Keep a short release after the last audible sample, not the silent render tail.
        const data = buffer.getChannelData(0);
        let peak = 0, end = data.length;
        for (const value of data) peak = Math.max(peak, Math.abs(value));
        while (end > 1 && Math.abs(data[end - 1]) < peak * .02) end--;
        end = Math.min(data.length, end + Math.round(.08 * buffer.sampleRate));
        const trimmed = offline.createBuffer(1, end, buffer.sampleRate);
        trimmed.copyToChannel(data.subarray(0, end), 0);
        return trimmed;
      }));
    }
    return clips.get(id);
  }
  function stop(track) {
    if (!track) return;
    track.cancelled = true;
    cancelAnimationFrame(track.frame);
    track.source?.stop();
    track.button?.classList.remove('playing');
    track.button?.style.removeProperty('--played');
  }
  function stopPreview() { stop(preview); preview = null; }
  async function play(event, button) {
    const {voice, sound} = read();
    if (!button && !sound) return;
    const track = {button};
    if (button) { stopPreview(); preview = track; }
    else { stop(cue); cue = track; }
    try {
      output ||= new AudioContext();
      const [buffer] = await Promise.all([clip(voice,event), output.resume()]);
      if (track.cancelled) return;
      const source = track.source = output.createBufferSource();
      source.buffer = buffer;
      source.connect(output.destination);
      source.start();
      if (button) {
        button.classList.add('playing');
        const started = output.currentTime;
        const update = () => {
          button.style.setProperty('--played', ((output.currentTime-started)/buffer.duration)*100 + '%');
          track.frame = requestAnimationFrame(update);
        };
        update();
        source.onended = () => { if (track === preview) stopPreview(); };
      }
    } catch {
      if (button && !track.cancelled) {
        const msg = button.closest('.agent-prefs')?.querySelector('[role=status]');
        if (msg) msg.textContent = '当前设备无法试听，请检查音频输出。';
      }
    }
  }
  async function waveform(container, voice) {
    try {
      const samples = (await clip(voice,'preview')).getChannelData(0);
      const peaks = new Float32Array(45);
      for (let i=0; i<samples.length; i++) {
        const j = Math.floor(i*peaks.length/samples.length);
        peaks[j] = Math.max(peaks[j], Math.abs(samples[i]));
      }
      const max = Math.max(...peaks) || 1;
      const bars = Array.from(peaks, (v,i) => {
        const h = 3 + Math.round(21*Math.sqrt(v/max));
        return '<rect x="'+(i*4)+'" y="'+((24-h)/2)+'" width="2" height="'+h+'"/>';
      }).join('');
      const svg = '<svg aria-hidden="true" viewBox="0 0 178 24" preserveAspectRatio="none">'+bars+'</svg>';
      container.innerHTML = svg + svg;
    } catch { container.textContent = '试听'; }
  }

  function render(pane) {
    const p = read();
    pane.innerHTML = '<div class="agent-prefs">' +
      '<h2 id="settingsPaneTitle" class="ap-sr-only">Agent 设置</h2>' +
      '<section><h3>Agent 声音</h3><div class="ap-sound"><p>收到你的话、做好了、需要你的时候，Agent 会出声。</p>' +
      '<button type="button" role="switch" aria-label="Agent 声音"><i></i></button></div>' +
      '<div class="ap-voices" role="group" aria-label="选择并试听声音"></div><div role="status"></div></section>' +
      '<section><h3>生成方式</h3><p>确认规则只作用于图片、视频、音频提交；智能模式按原始请求与生成操作校验。普通聊天、文案和提示词编辑不受此确认设置限制。本机所有项目通用。</p>' +
      '<div class="ap-generation ap-card"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="7" width="16" height="13" rx="3"/><path d="M12 7V3H9M9 12v3m6-3v3M2 12v3m20-3v3"/></svg>' +
      '<div class="ap-mode-desc" aria-live="polite"><strong></strong><p></p></div><div class="ap-modes" role="group" aria-label="生成方式"></div></div></section>' +
      '<section><h3>我的规范</h3><p>你习惯的做法，每个项目都会用上；和项目里的说法冲突时，以项目为准。</p>' +
      '<div class="ap-rules ap-card"><label for="agentPractices">我的做法</label>' +
      '<textarea id="agentPractices" maxlength="3000" placeholder="比如：人物资产先出三视图，再做表情；提示词先写镜头，再写光线。"></textarea>' +
      '<p>Agent 记下的</p><div class="ap-memories"></div></div></section></div>';
    const root = pane.querySelector('.agent-prefs');
    const find = selector => root.querySelector(selector);
    const toggle = find('[role=switch]');
    toggle.setAttribute('aria-checked', String(p.sound));
    toggle.onclick = () => {
      const sound = !read().sound;
      save({ sound }); toggle.setAttribute('aria-checked', String(sound));
      if (!sound) { stopPreview(); stop(cue); }
    };
    for (const voice of [1,2,3]) {
      const b = document.createElement('button');
      b.type = 'button';
      b.setAttribute('aria-label','选择并试听声音 '+voice);
      b.setAttribute('aria-pressed',String(voice === p.voice));
      b.innerHTML = '<i></i>'+voice+'<span class="ap-wave"></span><span class="ap-play"></span>';
      b.onclick = () => {
        for (const item of b.parentElement.children) item.setAttribute('aria-pressed', String(item === b));
        save({voice});
        if (preview?.button === b && !preview.cancelled) stopPreview();
        else void play('preview',b);
      };
      find('.ap-voices').append(b);
      void waveform(b.querySelector('.ap-wave'),voice);
    }
    function selectMode(id) {
      const selected = modes.find(m => m.id === id);
      find('.ap-mode-desc strong').textContent = selected.label;
      find('.ap-mode-desc p').textContent = selected.desc;
      for (const b of find('.ap-modes').children) b.setAttribute('aria-pressed', String(b.value === id));
    }
    for (const m of modes) {
      const b = document.createElement('button');
      b.type = 'button'; b.value = m.id; b.textContent = m.label.slice(0,2);
      b.onclick = () => { save({mode:m.id}); selectMode(m.id); };
      find('.ap-modes').append(b);
    }
    selectMode(p.mode);
    const field = find('textarea');
    field.value = p.practice;
    field.oninput = () => save({practice:field.value});
    function renderMemories() {
      const list = find('.ap-memories'), {memories} = read();
      list.textContent = memories.length ? '' : '还没有。在对话里说「以后都…」「我习惯…」，Agent 会记在这里。';
      for (const memory of memories) {
        const row = document.createElement('div'), remove = document.createElement('button');
        row.textContent = memory;
        remove.type = 'button'; remove.textContent = '删除';
        remove.onclick = () => { save({memories:read().memories.filter(m=>m!==memory)}); renderMemories(); };
        row.append(remove); list.append(row);
      }
    }
    renderMemories();
  }
  window.CanvasFlowAgentPreferences = {
    modes, read, save, render, remember, stopPreview, play,
    identify(fn) { userId = fn; },
  };
})();
