(() => {
  'use strict';
  const limit = 12;
  const clamp = (n, lo = 0, hi = 1) => Math.min(hi, Math.max(lo, n));
  const hue = value => (value % 360 + 360) % 360;
  const hex = rgb => '#' + rgb.map(v => Math.round(v).toString(16).padStart(2, '0')).join('').toUpperCase();
  const rgb = color => [1, 3, 5].map(i => parseInt(color.slice(i, i + 2), 16));
  const valid = value => /^#[0-9a-f]{6}$/i.test(value || '');
  const clone = data => JSON.parse(JSON.stringify(data));
  function hsv(color) {
    const [r,g,b] = rgb(color).map(n => n / 255);
    const max = Math.max(r,g,b), min = Math.min(r,g,b), d = max-min;
    const h = !d ? 0 : max === r ? (g-b)/d : max === g ? (b-r)/d+2 : (r-g)/d+4;
    return {h:hue(60*h), s:max ? d/max : 0, v:max};
  }
  function fromHsv(h,s,v) {
    const channel = n => {
      const k = (n + hue(h)/60) % 6;
      return 255*v*(1-s*Math.max(0,Math.min(k,4-k,1)));
    };
    return hex([5,3,1].map(channel));
  }
  function harmony(rule, h) {
    const offsets = {adjacent:[0,15,30,45,60], complementary:[0,180], triadic:[0,120,240]};
    const hues = offsets[rule]?.map(delta => h+delta) || Array.from({length:5}, () => Math.random()*360);
    return hues.map(angle => ({color:fromHsv(angle,.72,1)}));
  }
  const rules = {custom:'自定义', adjacent:'临近色', complementary:'互补色', triadic:'三等分'};
  function paletteCover(colors) {
    const canvas = document.createElement('canvas');
    canvas.width = 512; canvas.height = 288;
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = colors[0];
    ctx.fillRect(0,0,canvas.width,canvas.height);
    colors.forEach((color,i) => {
      const angle = 2 * Math.PI * i / colors.length;
      const x = 256 + 176 * Math.cos(angle), y = 144 + 94 * Math.sin(angle);
      const blend = ctx.createRadialGradient(x,y,0,x,y,242);
      blend.addColorStop(0,color); blend.addColorStop(1,color + '00');
      ctx.fillStyle = blend; ctx.fillRect(0,0,canvas.width,canvas.height);
    });
    return canvas.toDataURL('image/webp',.86);
  }
  function initialState(item) {
    const colors = (Array.isArray(item?.colors) ? item.colors : []).filter(valid).slice(0,limit)
      .map(color => ({color:color.toUpperCase()}));
    const source = item?.sourceImageUrl || '';
    const points = Array.isArray(item?.samplePoints) ? item.samplePoints : [];
    return {name:item?.name || '', mode:source ? 'image' : 'custom', source,
      rule:Object.hasOwn(rules,item?.paletteRule) ? item.paletteRule : 'custom',
      custom:!source && colors.length ? colors : harmony('custom',0),
      image:source ? colors.map((swatch,i) => ({...swatch,...pointOf(points[i])})) : []};
  }
  function pointOf(point) {
    return point && Number.isFinite(point.x) && Number.isFinite(point.y)
      ? {x:clamp(point.x), y:clamp(point.y)} : {};
  }
  function extract(source) {
    const context = source.getContext('2d',{willReadFrequently:true});
    const {width,height}=source, pixels=context.getImageData(0,0,width,height).data;
    const at = (x,y) => {
      const i=4*(Math.min(height-1,Math.floor(clamp(y)*height))*width+Math.min(width-1,Math.floor(clamp(x)*width)));
      return pixels[i+3] < 128 ? null : hex([pixels[i],pixels[i+1],pixels[i+2]]);
    };
    const reduced=document.createElement('canvas'), scale=Math.min(1,96/Math.max(width,height));
    reduced.width=Math.max(1,Math.round(width*scale)); reduced.height=Math.max(1,Math.round(height*scale));
    const sample=reduced.getContext('2d',{willReadFrequently:true});
    sample.drawImage(source,0,0,reduced.width,reduced.height);
    const data=sample.getImageData(0,0,reduced.width,reduced.height).data, histogram=new Map();
    for (let offset=0; offset<data.length; offset+=4) {
      if (data[offset+3]<128) continue;
      const [r,g,b]=data.subarray(offset,offset+3);
      const id=((r>>4)<<8) | ((g>>4)<<4) | (b>>4);
      let entry=histogram.get(id);
      if (!entry) { entry={count:0,total:[0,0,0]}; histogram.set(id,entry); }
      entry.count++; entry.total[0]+=r; entry.total[1]+=g; entry.total[2]+=b;
    }
    const choices=[], similar=[];
    const ranked=[...histogram.values()].sort((a,b)=>b.count-a.count);
    for (const entry of ranked) {
      const mean=entry.total.map(channel=>channel/entry.count);
      const distinct=choices.every(other=>other.reduce((sum,channel,i)=>sum+Math.abs(channel-mean[i]),0)>=96);
      (distinct ? choices : similar).push(mean);
      if (choices.length===5) break;
    }
    const samples=choices.concat(similar).slice(0,5).map(channels=>{
      let closest=Infinity,best=0;
      for (let i=0;i<data.length;i+=4) {
        if (data[i+3]<128) continue;
        const distance=(channels[0]-data[i])**2+(channels[1]-data[i+1])**2+(channels[2]-data[i+2])**2;
        if (distance<closest) {closest=distance; best=i/4;}
      }
      return {color:hex(channels), x:(best%reduced.width+.5)/reduced.width, y:(Math.floor(best/reduced.width)+.5)/reduced.height};
    });
    return {at,samples};
  }
  async function readImage(value) {
    const file = value instanceof Blob;
    const url = file ? URL.createObjectURL(value) : new URL(value,document.baseURI).href;
    if (!file && !/^(https?:|blob:|data:image\/|file:)/i.test(url)) throw Error('图片地址无效');
    const image = new Image();
    if (/^https?:/i.test(url)) image.crossOrigin = 'anonymous';
    try {
      image.src = url;
      await image.decode();
      const scale = Math.min(1,640/Math.max(image.naturalWidth,image.naturalHeight));
      const canvas = document.createElement('canvas');
      canvas.width = Math.max(1,Math.round(image.naturalWidth*scale));
      canvas.height = Math.max(1,Math.round(image.naturalHeight*scale));
      canvas.getContext('2d',{willReadFrequently:true}).drawImage(image,0,0,canvas.width,canvas.height);
      const {at,samples} = extract(canvas);
      if (!samples.length) throw Error('图片中没有可取样的颜色');
      const preview=canvas.toDataURL('image/webp',.87);
      const stable = !file && new URL(url).origin===location.origin && /^(https?:|file:)/i.test(url);
      return {at,samples,width:canvas.width,height:canvas.height,preview,source:stable ? value : preview};
    } finally { if (file) URL.revokeObjectURL(url); }
  }
  function makeButton(label, action, text = label) {
    const button = document.createElement('button');
    button.type = 'button';
    button.setAttribute('aria-label', label);
    button.title = label;
    button.textContent = text;
    button.addEventListener('click',action);
    return button;
  }
  function pointerPosition(event, element) {
    const box = element.getBoundingClientRect();
    return {x:clamp((event.clientX-box.left)/box.width),y:clamp((event.clientY-box.top)/box.height)};
  }
  function colorContrast(color) {
    const [r,g,b] = rgb(color);
    return (.299*r+.587*g+.114*b) > 150 ? '#201F21' : '#FFFFFF';
  }
  let openEditor;
  function edit(initial, {onSave, pickImage} = {}) {
    openEditor?.close();
    const dialog = document.createElement('dialog');
    openEditor = dialog;
    dialog.className = 'cf-guide-palette';
    dialog.setAttribute('aria-label',initial ? '编辑配色' : '创建配色');
    dialog.innerHTML = `<header><input data-name aria-label="配色名称" maxlength="100" placeholder="新色板"><button type="button" data-reset>↺ 全部重置</button><button type="button" data-close title="关闭" aria-label="关闭">×</button></header>
      <div class="cgp-body"><section class="cgp-left"><div class="cgp-tabs" role="tablist" aria-label="色板创建方式"><button role="tab" type="button" data-mode="image">从图片创建</button><button role="tab" type="button" data-mode="custom">自定义色板</button></div>
        <div class="cgp-surface" data-surface><section class="cgp-custom"><div class="cgp-wheel" data-wheel aria-label="色轮"></div><div class="cgp-rules" role="tablist" aria-label="色板配色规则">${Object.entries(rules).map(([key,label]) => `<button role="tab" type="button" data-rule="${key}" title="${label}" aria-label="${label}"><img alt="" src="assets/film-guidance/rule-${key}.png"><span>${label}</span></button>`).join('')}</div></section>
        <section class="cgp-image"><div class="cgp-stage"><div class="cgp-source" data-source><img alt="配色来源图" draggable="false"><div class="cgp-markers"></div></div></div>
          <div class="cgp-upload"><button type="button" data-upload aria-expanded="false">上传图片</button><div data-origins hidden><button type="button" data-local>本地上传</button><button type="button" data-library>资产库上传</button></div></div>
          <input type="file" accept="image/*" hidden></section></div></section>
        <section class="cgp-right"><div class="cgp-swatches-title"><strong>色板</strong><span data-count></span></div><div class="cgp-tiles"></div>
          <div class="cgp-color-editor" role="dialog" aria-label="编辑颜色" hidden>
            <div data-sv aria-label="饱和度和明度"><i></i></div>
            <input type="range" min="0" max="359" data-hue aria-label="色相">
            <div class="cgp-inputs"><button type="button" data-sample aria-label="吸管取色" title="吸管取色">⌖</button>
            <label># <input data-hex maxlength="7" aria-label="十六进制色值" spellcheck="false"></label>
            <button type="button" data-main>设为主色</button></div></div></section></div>
      <footer><span role="status" aria-live="polite"></span><button type="button" data-cancel>取消</button><button type="button" data-save>保存色板</button></footer>`;
    document.body.append(dialog);
    const get = selector => dialog.querySelector(selector);
    const state = initialState(initial), baseline = clone(state);
    const name = get('[data-name]'), wheel = get('[data-wheel]'), source = get('[data-source]');
    const image = source.querySelector('img'), markers = get('.cgp-markers'), tiles = get('.cgp-tiles');
    const hexInput = get('[data-hex]'), hueInput = get('[data-hue]'), note = get('[role=status]');
    const origins = get('[data-origins]'), fileInput = get('[type=file]');
    let selected = 0, showColor = false, generation = 0, raster = null, saving = false, loading = false;
    let drag = null, dragTile = null, result = null;
    const swatches = () => state[state.mode];
    const dirty = () => state.name.trim() !== baseline.name.trim()
      || state.custom.map(s=>s.color).join() !== baseline.custom.map(s=>s.color).join()
      || state.image.map(s=>s.color).join() !== baseline.image.map(s=>s.color).join();
    function say(message) { note.textContent = message; }
    function closeOrigins() {
      origins.hidden = true;
      get('[data-upload]').setAttribute('aria-expanded','false');
    }
    function syncColors() {
      const list = swatches();
      tiles.querySelectorAll('[data-tile]').forEach((button,i) => {
        const {color} = list[i], tile = button.parentElement;
        tile.style.setProperty('--swatch',color);
        tile.style.setProperty('--ink',colorContrast(color));
        button.setAttribute('aria-label',`色块 ${i+1} ${color}`);
        button.setAttribute('aria-pressed',String(i===selected));
        button.querySelector('.cgp-value').textContent = color;
      });
      const host = state.mode === 'custom' ? wheel : markers;
      host.querySelectorAll('[data-pin]').forEach(pin => {
        const i = Number(pin.dataset.pin), swatch = list[i], {h,s} = hsv(swatch.color);
        const theta = h*Math.PI/180;
        pin.style.left = (100*(state.mode === 'custom' ? .5+.5*s*Math.sin(theta) : swatch.x))+'%';
        pin.style.top = (100*(state.mode === 'custom' ? .5-.5*s*Math.cos(theta) : swatch.y))+'%';
        pin.style.backgroundColor = swatch.color;
        pin.setAttribute('aria-pressed', String(i===selected));
        pin.setAttribute('aria-label',`取色点 ${i+1} ${swatch.color}`);
      });
      const current = list[selected];
      get('.cgp-color-editor').hidden = !showColor || !current;
      if (current) {
        const {h,s,v} = hsv(current.color), sv=get('[data-sv]');
        hexInput.value = current.color.slice(1); hueInput.value = Math.round(h);
        sv.style.setProperty('--hue',h); sv.firstElementChild.style.left = (s*100)+'%'; sv.firstElementChild.style.top = ((1-v)*100)+'%';
        if (showColor) positionPicker();
      }
      get('[data-main]').disabled = selected === 0;
      get('[data-sample]').hidden = state.mode==='custom' && !window.EyeDropper;
      get('[data-count]').textContent = list.length+'/'+limit;
      get('[data-reset]').hidden = !dirty();
      get('[data-save]').disabled = saving || loading || !list.length;
    }
    function positionPicker() {
      const anchor = tiles.querySelector('[data-tile="' + selected + '"]');
      const picker = get('.cgp-color-editor');
      if (!anchor || picker.hidden) return;
      const box=dialog.getBoundingClientRect(), tile=anchor.getBoundingClientRect();
      const x=clamp(tile.left-box.left,6,Math.max(6,dialog.clientWidth-picker.offsetWidth-6));
      const below = tile.bottom-box.top+6;
      picker.style.left = x+'px';
      picker.style.top = (below+picker.offsetHeight<dialog.clientHeight ? below : Math.max(6,tile.top-box.top-picker.offsetHeight-6))+'px';
    }
    function redraw() {
      const list = swatches(), custom = state.mode === 'custom';
      selected = clamp(selected,0,Math.max(0,list.length-1));
      for (const button of dialog.querySelectorAll('[data-mode]'))
        button.setAttribute('aria-selected',String(button.dataset.mode === state.mode));
      get('.cgp-custom').hidden = !custom;
      get('.cgp-image').hidden = custom;
      for (const button of dialog.querySelectorAll('[data-rule]')) {
        button.setAttribute('aria-selected',String(button.dataset.rule === state.rule));
        button.tabIndex = button.dataset.rule === state.rule ? 0 : -1;
      }
      name.value = state.name;
      source.hidden = !raster;
      get('.cgp-image').classList.toggle('has-image',!!raster);
      const upload = get('[data-upload]');
      upload.textContent = raster ? '↻' : '上传图片';
      upload.setAttribute('aria-label',raster ? '重新上传' : '上传图片');
      tiles.replaceChildren();
      wheel.replaceChildren();
      markers.replaceChildren();
      list.forEach((swatch,i) => {
        const tile = document.createElement('div');
        tile.className = 'cgp-tile';
        const button = makeButton('',() => {selected=i; showColor=true; syncColors();});
        button.dataset.tile = i;
        button.innerHTML = (i===0?'<span class="cgp-primary">主色</span>':'')+'<span class="cgp-value"></span>';
        tile.draggable = true;
        tile.ondragstart = event => {dragTile=i; event.dataTransfer.setData('text/plain',swatch.color);};
        tile.ondragover = event => {if (dragTile!==null) event.preventDefault();};
        tile.ondrop = event => {if (dragTile!==null) {event.preventDefault(); reorder(dragTile,i); dragTile=null;}};
        tile.ondragend = () => {dragTile=null;};
        const remove = makeButton('删除色块 '+(i+1),() => {list.splice(i,1); if (custom) state.rule='custom'; redraw();},'×');
        remove.className = 'cgp-remove';
        const copy = makeButton('复制色值',async () => {
          try {await navigator.clipboard.writeText(swatch.color); say('已复制 '+swatch.color);}
          catch {selected=i; showColor=true; syncColors(); hexInput.focus(); hexInput.select(); say('已选中色值，可复制。');}
        },'⧉');
        copy.className = 'cgp-copy';
        tile.append(button,remove,copy);
        tiles.append(tile);
        if (custom || Number.isFinite(swatch.x) && Number.isFinite(swatch.y)) {
          const pin = makeButton('',() => {selected=i; showColor=true; syncColors();},'');
          pin.dataset.pin=i;
          pin.className='cgp-pin';
          pin.onkeydown = event => {
            const delta = {ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[event.key];
            if (!delta) return;
            event.preventDefault(); selected=i; showColor=true;
            if (custom) {
              const {h,s,v}=hsv(swatch.color);
              changeColor(i,fromHsv(h+delta[0]*3,clamp(s-delta[1]*.025),v||1));
            } else if (raster) {
              sampleAt({x:clamp(swatch.x+delta[0]/raster.width),y:clamp(swatch.y+delta[1]/raster.height)},i);
            }
            syncColors();
          };
          (custom ? wheel : markers).append(pin);
        }
      });
      if ((custom || raster) && list.length < limit) {
        const add = makeButton('添加颜色',() => {
          const i = list.length, sample = raster?.at(.5,.5);
          if (!custom && !sample) {say('请点击图片中的不透明位置添加颜色。'); selected=list.length; return;}
          if (custom) {
            const h = list.length ? hsv(list.at(-1).color).h+15 : Math.random()*360;
            const group = state.rule === 'triadic' || state.rule === 'complementary' ? harmony(state.rule,h) : [{color:fromHsv(h,.72,1)}];
            if (i+group.length>limit) return;
            list.push(...group);
          } else list.push({color:sample,x:.5,y:.5});
          selected=i; showColor=true; redraw();
        },'+');
        add.className='cgp-add';
        add.disabled = custom && list.length + ({triadic:3,complementary:2}[state.rule]||1)>limit;
        tiles.append(add);
      }
      syncColors();
    }
    function reorder(from,to) {
      const list = swatches();
      list.splice(to,0,list.splice(from,1)[0]);
      selected=to;
      if (state.mode==='custom') state.rule='custom';
      redraw();
    }
    function changeColor(i,color) {
      const list=swatches(), swatch=list[i];
      if (!swatch || !valid(color)) return;
      if (state.mode==='custom' && state.rule!=='custom') {
        const old=hsv(swatch.color), next=hsv(color);
        if (!next.s || !next.v) next.h=old.h;
        const groupSize={adjacent:list.length,complementary:2,triadic:3}[state.rule];
        const start=Math.floor(i/groupSize)*groupSize;
        for (let j=start;j<Math.min(start+groupSize,list.length);j++) {
          list[j].color=fromHsv(hsv(list[j].color).h+next.h-old.h,next.s,next.v);
        }
      }
      swatch.color=color.toUpperCase();
    }
    function sizeSource() {
      if (!raster || state.mode!=='image') return;
      const stage = get('.cgp-stage'), scale=Math.min(stage.clientWidth/raster.width,stage.clientHeight/raster.height);
      source.style.width=Math.round(scale*raster.width)+'px';
      source.style.height=Math.round(scale*raster.height)+'px';
    }
    function sampleAt(pos,i) {
      if (!raster) return false;
      const color=raster.at(pos.x,pos.y);
      if (!color) return false;
      if (state.image[i]) Object.assign(state.image[i],pos,{color});
      else state.image[i]={...pos,color};
      return true;
    }
    function move(event) {
      if (!drag || drag.id!==event.pointerId) return;
      const pos=pointerPosition(event,drag.host);
      if (drag.host===wheel) {
        const x=pos.x-.5,y=pos.y-.5;
        if (Math.hypot(event.clientX-drag.x,event.clientY-drag.y) < 4 && !drag.moved) return;
        drag.moved=true;
        changeColor(selected,fromHsv(Math.atan2(x,-y)*180/Math.PI,clamp(Math.hypot(x,y)*2),hsv(swatches()[selected].color).v || 1));
      } else sampleAt(pos,selected);
      syncColors();
    }
    for (const host of [wheel, source]) {
      host.addEventListener('pointerdown',event => {
        if (event.button!==0 || !event.isPrimary) return;
        const pin = event.target.closest('[data-pin]');
        if (pin) selected = Number(pin.dataset.pin);
        else if (host === wheel) {
          const point = pointerPosition(event,wheel);
          const pickedHue = hue(Math.atan2(point.x-.5,.5-point.y)*180/Math.PI);
          const list = swatches();
          const angle = state.rule === 'adjacent' && list.length ? hsv(list.at(-1).color).h+15 : pickedHue;
          const additions = ['complementary','triadic'].includes(state.rule) ? harmony(state.rule,angle) : [{color:fromHsv(angle,.72,1)}];
          if (list.length + additions.length <= limit) {
            selected=list.length; list.push(...additions); showColor=false; redraw();
          }
          return;
        }
        else if (host===source && (!showColor || selected>=swatches().length)) {
          const list=swatches(), i=list.length;
          if (i>=limit) {say('色板已满，请选择一个色块后重新取色。');return;}
          if (!sampleAt(pointerPosition(event,host),i)) return;
          selected=i; showColor=true; redraw();
        } else if (!swatches().length) return;
        event.preventDefault();
        host.setPointerCapture(event.pointerId);
        drag={host,id:event.pointerId,x:event.clientX,y:event.clientY,moved:false};
        showColor = host !== wheel;
        move(event);
      });
      host.addEventListener('pointermove',move);
      host.addEventListener('pointerup',event => {
        if (host === wheel && drag?.id === event.pointerId && !drag.moved && selected>0) {
          const list=swatches();
          const size = {triadic:3,complementary:2}[state.rule] || 1;
          const start = selected - selected%size, group=list.splice(start,size);
          list.unshift(...group.slice(selected%size),...group.slice(0,selected%size));
          selected=0; showColor=false; redraw();
        }
      });
      host.addEventListener('lostpointercapture',() => {drag=null;});
    }
    async function load(value, keep=false) {
      const serial=++generation; loading=true; say('正在提取配色…'); syncColors();
      try {
        const data=await readImage(value);
        if (serial!==generation || !dialog.open) return;
        raster=data; image.src=raster.preview;
        if (!keep) {
          state.source=raster.source;
          state.image=clone(data.samples);
          if (!initial?.sourceImageUrl) {baseline.image=clone(data.samples); baseline.source=state.source;}
        }
        selected=0; showColor=false; say(''); redraw(); sizeSource();
      } catch(error) {
        if (serial===generation) say(error.message==='图片中没有可取样的颜色' ? error.message : '图片无法取色，请选择可读取的图片。');
      } finally {if (serial===generation && dialog.open) {loading=false; syncColors();}}
    }
    get('[data-library]').hidden = typeof pickImage!=='function';
    get('[data-upload]').onclick = () => {
      if (typeof pickImage!=='function') {fileInput.click();return;}
      origins.hidden=!origins.hidden;
      get('[data-upload]').setAttribute('aria-expanded',String(!origins.hidden));
    };
    get('[data-local]').onclick = () => {closeOrigins(); fileInput.click();};
    get('[data-library]').onclick = async () => {
      closeOrigins();
      try {
        const result=await pickImage();
        const picked=Array.isArray(result) ? result[0] : result;
        const value=typeof picked==='string' || picked instanceof Blob ? picked : picked?.url || picked?.previewPath || picked?.previewMedia;
        if (value && dialog.open) await load(value);
      } catch {if (dialog.open) say('素材库图片读取失败。');}
    };
    fileInput.onchange = () => {const file=fileInput.files[0]; fileInput.value=''; if (file) void load(file);};
    dialog.querySelectorAll('[data-mode]').forEach(button => {button.onclick = () => {
      state.mode=button.dataset.mode; selected=0; showColor=false; say(''); closeOrigins(); redraw(); sizeSource();
    };});
    for (const rule of dialog.querySelectorAll('[data-rule]')) rule.onclick = () => {
      if (rule.dataset.rule === state.rule) return;
      state.rule=rule.dataset.rule; state.custom=harmony(state.rule,hsv(state.custom[selected]?.color||'#FF7777').h);
      selected=0; showColor=false; redraw();
    };
    for (const group of dialog.querySelectorAll('[role=tablist]')) group.onkeydown = event => {
      const tabs = [...group.querySelectorAll('[role=tab]')], index = tabs.indexOf(event.target);
      const next = {ArrowLeft:(index+tabs.length-1)%tabs.length,ArrowRight:(index+1)%tabs.length,Home:0,End:tabs.length-1}[event.key];
      if (index >= 0 && next !== undefined) {event.preventDefault(); tabs[next].click(); tabs[next].focus();}
    };
    hueInput.oninput=() => {
      const color=hsv(swatches()[selected].color);
      changeColor(selected,fromHsv(Number(hueInput.value),color.s || 1,color.v || 1)); syncColors();
    };
    const sv=get('[data-sv]');
    function pickSaturation(event) {
      const point=pointerPosition(event,sv);
      changeColor(selected,fromHsv(Number(hueInput.value),point.x,1-point.y)); syncColors();
    }
    sv.onpointerdown = event => {
      if (event.button!==0) return;
      event.preventDefault(); sv.setPointerCapture(event.pointerId); pickSaturation(event);
    };
    sv.onpointermove = event => { if (sv.hasPointerCapture(event.pointerId)) pickSaturation(event); };
    hexInput.onkeydown = event => {if (event.key === 'Enter') hexInput.blur();};
    hexInput.onchange=() => {
      const value='#'+hexInput.value.trim().replace(/^#/,'');
      if (valid(value)) {changeColor(selected,value); say('');} else say('请输入六位十六进制色值。');
      syncColors();
    };
    get('[data-main]').onclick=() => {if (selected!==0) reorder(selected,0);};
    get('[data-sample]').onclick=async () => {
      if (state.mode==='image') {say('点击图片，为当前色块取色。'); return;}
      if (!window.EyeDropper) return;
      try {
        const {sRGBHex}=await new EyeDropper().open();
        if (dialog.open && valid(sRGBHex)) {changeColor(selected,sRGBHex);syncColors();}
      } catch(error) {if (error.name!=='AbortError') say('屏幕取色不可用，可输入色值。');}
    };
    name.oninput=() => {state.name=name.value; get('[data-reset]').hidden=!dirty();};
    get('[data-reset]').onclick=() => {
      const mode=state.mode;
      const restoreSource=baseline.source && state.source!==baseline.source;
      Object.assign(state,clone(baseline),{mode}); selected=0; showColor=false; say(''); closeOrigins(); redraw(); sizeSource();
      if (restoreSource) void load(baseline.source,true);
    };
    for (const selector of ['[data-close]','[data-cancel]']) get(selector).onclick=() => {if (!saving) dialog.close();};
    dialog.addEventListener('cancel',event => {
      if (saving || !origins.hidden || showColor) {
        event.preventDefault(); closeOrigins(); showColor=false; syncColors();
      }
    });
    get('[data-save]').onclick=async () => {
      if (saving || !swatches().length) return;
      saving=true; syncColors();
      const colors=swatches().map(s=>s.color), title=state.name.trim() || '新色板';
      const item={...initial,id:initial?.id || 'palette-'+crypto.randomUUID(),name:title,colors,
        paletteRule:state.mode==='custom' ? state.rule : 'custom',prompt:`配色「${title}」，主色 ${colors[0]}`+
          (colors.length>1 ? '，辅助色 '+colors.slice(1).join('、') : '')+'。'};
      if (state.mode==='image') {
        item.cover=state.source; item.sourceImageUrl=state.source;
        delete item.coverUrl;
        item.samplePoints=swatches().map(pointOf);
      } else {item.cover=paletteCover(colors); delete item.sourceImageUrl; delete item.coverUrl; delete item.samplePoints;}
      try {await onSave?.(item); result=item; dialog.close();}
      catch {saving=false; say('色板保存失败，请重试。'); syncColors();}
    };
    dialog.addEventListener('pointerdown',e=>{
      if (e.target === dialog && !saving) {
        const bounds=dialog.getBoundingClientRect();
        if (e.clientX<bounds.left || e.clientX>bounds.right || e.clientY<bounds.top || e.clientY>bounds.bottom) { dialog.close(); return; }
      }
      if (!e.target.closest('.cgp-upload')) closeOrigins();
      if (showColor && !e.target.closest('.cgp-color-editor,.cgp-tiles,.cgp-source')) {
        showColor=false; syncColors();
      }
    });
    get('.cgp-right').addEventListener('scroll',positionPicker);
    dialog.showModal();
    const observer=new ResizeObserver(() => {sizeSource(); positionPicker();});
    observer.observe(get('.cgp-stage'));
    redraw();
    if (state.source) void load(state.source,true);
    return new Promise(resolve => dialog.addEventListener('close',() => {
      generation++; observer.disconnect(); dialog.remove();
      if (openEditor===dialog) openEditor=null;
      resolve(result);
    },{once:true}));
  }
  window.CanvasFlowGuidePalette = {edit};
})();
