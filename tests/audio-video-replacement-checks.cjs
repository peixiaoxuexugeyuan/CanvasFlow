const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

async function exerciseMediaReplacement(page, origin, access) {
  const headers = access.headers;
  const samples = {
    video:{mime:'video/webm',dir:'film-guidance',files:['rhythm-01.webm','rhythm-02.webm','rhythm-03.webm']},
    audio:{mime:'audio/mpeg',dir:'role-studio/voices',files:['young.mp3','campus.mp3','elite.mp3']},
  };
  const jobs = [];
  const nodes = [], edges = [];
  for (const [kind,sample] of Object.entries(samples)) {
    const dir = path.join(__dirname,'../assets',sample.dir);
    sample.local = path.join(dir,sample.files[1]);
    const urls = [];
    for (const file of [sample.files[0],sample.files[2]]) {
      const response = await page.request.post(origin + '/api/media',{headers:{
        ...headers,'Content-Type':sample.mime,'X-Media-Type':sample.mime,'X-Media-Name':file,
      },data:fs.readFileSync(path.join(dir,file))});
      assert.ok(response.ok(),await response.text());
      urls.push((await response.json()).media.url);
    }
    [sample.before,sample.history] = urls;
    const field = kind + 'Url';
    jobs.push({id:kind + '-completed',kind,status:'completed',[field]:sample.history,prompt:kind + ' 历史素材'});
    const common = {id:kind,top:110,[field]:sample.before};
    nodes.push(kind === 'video'
      ? {...common,type:'output',left:60,jobStatus:'completed',title:'替换成片'}
      : {...common,type:'audio',left:750,trackId:'replacement-test-initial',audioName:'音轨',title:'替换声音'});
    edges.push({id:kind + '-reference',source:kind,target:'downstream'});
  }
  nodes.push({id:'downstream',type:'model',title:'读取替换素材',left:60,top:730},
    {id:'model',type:'model',title:'视频模型成片',videoUrl:samples.video.before,left:750,top:730});
  const create = await page.request.post(origin + '/api/projects',{headers,data:{
    projectName:'原位替换音视频',zoom:.5,nodes,edges,
  }});
  assert.ok(create.ok());
  const {project} = await create.json();
  await page.route('**/*',route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === '/api/ai/models') return route.fulfill({json:{models:{video:[
      {id:'fixture-video',model:'fixture-video',name:'本地参考测试',videoLocalReferences:true},
    ]}}});
    if (url.pathname === '/api/jobs' && url.searchParams.get('view') === 'media-results') {
      const kind = url.searchParams.get('kind');
      assert.ok(['video','audio'].includes(kind));
      assert.equal(url.searchParams.get('status'),'completed');
      assert.equal(url.searchParams.has('projectId'),false);
      return route.fulfill({json:{jobs}});
    }
    if (url.pathname === '/api/generate') return route.fulfill({status:422,json:{error:'仅验证引用'}});
    return route.continue();
  });
  // Audio nodes play a detached Audio element. Observe its real playback and URL.
  await page.addInitScript(() => {
    const NativeAudio = window.Audio;
    window.Audio = class extends NativeAudio {
      constructor(...args) {
        super(...args);
        this.addEventListener('playing', () => { window.lastPlayingAudio = this; });
      }
    };
  });
  const node = id => page.locator('.flow-node[data-node-id="' + id + '"]');
  const trigger = id => node(id).locator('.media-replace-trigger');
  const select = async id => {
    // Adjacent cards in this fixture share a baseline. Dismiss the previous floating
    // toolbar before targeting a title underneath its right-hand extension.
    await page.locator('#canvasWrap').click({position:{x:12,y:120}});
    await node(id).locator('.node-title').click();
  };
  const menu = page.getByRole('menu');
  const historyPicker = page.locator('.ftv-history-picker');
  const pageUrl = origin + '/?project=' + project.id;
  await page.goto(pageUrl);
  await select('downstream');
  assert.equal(await trigger('downstream').isVisible(),false);
  await select('model');
  assert.equal(await trigger('model').isVisible(),true);
  for (const [kind,sample] of Object.entries(samples)) {
    const target = node(kind), corner = trigger(kind);
    const attribute = 'data-' + kind + '-url';
    await select(kind);
    await corner.click();
    await menu.getByRole('menuitem',{name:'选择生成历史'}).click();
    const pick = historyPicker.locator('[data-history-picker-pick="' + kind + '-completed"]');
    await pick.waitFor();
    assert.equal(await historyPicker.locator('[data-history-picker-pick]').count(),1);
    await historyPicker.locator('[data-history-picker-close]').click();
    assert.equal(await target.getAttribute(attribute),sample.before);
    async function choose(file) {
      await corner.click();
      const [chooser] = await Promise.all([page.waitForEvent('filechooser'),
        menu.getByRole('menuitem',{name:'本地上传'}).click()]);
      assert.equal(await chooser.element().getAttribute('accept'),kind + '/*');
      await chooser.setFiles(file);
    }
    await choose([]);
    assert.equal(await target.getAttribute(attribute),sample.before);
    await choose(sample.local);
    await page.waitForFunction(({kind,prev}) => {
      const url = document.querySelector('[data-node-id="' + kind + '"]').dataset[kind + 'Url'];
      return url && url.startsWith('/media/') && url !== prev;
    },{kind,prev:sample.before});
    const uploaded = await target.getAttribute(attribute);
    const bytes = await page.request.get(origin + uploaded,{headers});
    assert.deepEqual(await bytes.body(),fs.readFileSync(sample.local));
    await checkPlayback(uploaded);
    await corner.click();
    await menu.getByRole('menuitem',{name:'选择生成历史'}).click();
    await pick.click();
    await page.waitForFunction(({kind,url}) =>
      document.querySelector('[data-node-id="' + kind + '"]').dataset[kind + 'Url'] === url,{kind,url:sample.history});
    await checkPlayback(sample.history);

    async function checkPlayback(url) {
      if (kind === 'audio') {
        await target.locator('.audio-play-button').click();
        await page.waitForFunction(expected => {
          const audio = window.lastPlayingAudio;
          return audio && audio.currentSrc === expected && !audio.paused && audio.currentTime > 0;
        },origin + url);
        await target.locator('.audio-play-button').click();
      } else {
        await target.locator('video').evaluate(async (video,expected) => {
          video.muted = true;
          await video.play();
          if (video.currentSrc !== expected || !video.videoWidth) throw new Error('替换后的视频没有播放');
          video.pause();
        },origin + url);
      }
    }
  }
  const deadline = Date.now() + 10000;
  let saved;
  do {
    const read = await page.request.get(origin + '/api/projects/' + project.id,{headers});
    saved = (await read.json()).project;
    if (saved.nodes.find(n => n.id === 'audio').audioUrl === samples.audio.history) break;
    await new Promise(resolve => setTimeout(resolve,100));
  } while (Date.now() < deadline);
  assert.equal(saved.nodes.length,nodes.length);
  assert.deepEqual(saved.edges.map(e => e.source).sort(),['audio','video']);
  for (const kind of ['video','audio']) assert.equal(saved.nodes.find(n => n.id === kind)[kind + 'Url'],samples[kind].history);
  await page.reload();
  await select('downstream');
  await page.locator('#promptInput').fill('使用上游的新素材');
  const [req] = await Promise.all([page.waitForRequest(origin + '/api/generate'),page.locator('#generateBtn').click()]);
  assert.deepEqual(req.postDataJSON().sourceVideos,[samples.video.history]);
  assert.deepEqual(req.postDataJSON().sourceAudios,[samples.audio.history]);
}

module.exports = {exerciseMediaReplacement};
