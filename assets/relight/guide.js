// Depth and surface geometry are computed once per input, independent of the lights.
(() => {
  'use strict';
  const clamp = v => Math.min(1, Math.max(0, v));
  const workerURL = new URL('depth-worker.js?v=1', document.currentScript.src);
  async function estimate(image, signal) {
    const w = image.naturalWidth, h = image.naturalHeight;
    const size = n => Math.max(56, Math.round(30*n/Math.max(w,h))*14);
    const input = document.createElement('canvas');
    const width = input.width = size(w), height = input.height = size(h);
    const ctx = input.getContext('2d');
    ctx.drawImage(image, 0, 0, width, height);
    const pixels = ctx.getImageData(0, 0, width, height).data;
    signal.throwIfAborted();
    const worker = new Worker(workerURL);
    let timer, abort;
    try {
      const values = await new Promise((resolve, reject) => {
        abort = () => reject(signal.reason);
        signal.addEventListener('abort', abort, {once:true});
        timer = setTimeout(() => reject(Error('深度估计超时')), 60000);
        worker.onerror = () => reject(Error('无法加载打光组件'));
        worker.onmessage = ({data}) => data.error ? reject(Error(data.error)) : resolve(data.values);
        worker.postMessage({pixels, width, height}, [pixels.buffer]);
      });
      return surface(values, input, w/h);
    } finally {
      clearTimeout(timer);
      signal.removeEventListener('abort', abort);
      worker.terminate();
    }
  }

  function blur(src, w, h, radius) {
    const tmp = new Float32Array(src.length), dst = new Float32Array(src.length);
    function pass(input, output, rows, cols, stride, step) {
      for (let i=0; i<rows; i++) {
        const offset = i * stride;
        const at = j => input[offset + Math.min(cols-1, Math.max(0,j))*step];
        let sum = 0;
        for (let j=-radius; j<=radius; j++) sum += at(j);
        for (let j=0; j<cols; j++) {
          output[offset + j*step] = sum / (2*radius + 1);
          sum += at(j+radius+1) - at(j-radius);
        }
      }
    }
    pass(src,tmp,h,w,w,1);
    pass(tmp,dst,w,h,1,w);
    return dst;
  }

  function surface(depth, input, ratio) {
    const {width:w, height:h} = input;
    const n = depth.length, sorted = depth.slice().sort();
    const near = sorted[Math.floor(n*.995)], far = sorted[Math.floor(n*.01)];
    if (!(near - far > 1e-5)) throw Error('无法识别景深');
    for (let i=0; i<n; i++) depth[i] = clamp((depth[i]-far)/(near-far));
    const short = Math.min(w,h), r = Math.max(1, Math.round(short/110));
    const fine = blur(depth,w,h,r), broad = blur(fine,w,h,3*r);
    const nx = new Float32Array(n), ny = new Float32Array(n), nz = new Float32Array(n);
    const edge = new Float32Array(n);
    // Image y increases downwards; the light rig's +y points upwards and +z towards the viewer.
    for (let y=0, i=0; y<h; y++) for (let x=0; x<w; x++,i++) {
      const left = Math.max(0,x-r)+y*w, right = Math.min(w-1,x+r)+y*w;
      const top = x+Math.max(0,y-r)*w, bottom = x+Math.min(h-1,y+r)*w;
      const slope = (a,b) => (fine[a]-fine[b]+broad[a]-broad[b]) * short*.16/r;
      const dx = slope(left,right), dy = slope(bottom,top);
      const length = Math.hypot(dx,dy,1);
      nx[i] = dx/length; ny[i] = dy/length; nz[i] = 1/length;
      // Light only the near side of depth breaks, never a halo in the background.
      edge[i] = clamp((depth[i]-broad[i]-.008)*5) * (1-nz[i]);
    }
    const ctx = input.getContext('2d'), frame = ctx.createImageData(w,h);
    return {input, ctx, frame, ratio, nx, ny, nz, depth, edge};
  }

  function render(surface, canvas, light, color, brightness, rim) {
    const {input, ctx, frame, ratio, nx, ny, nz, depth, edge} = surface;
    const [x,y,z] = light, [red,green,blue] = color.map(c => c/255);
    const [rx,ry] = rim?.direction || [0,0];
    const [rr,rg,rb] = rim ? rim.color.map(c => c / 255 * rim.brightness / 100) : [0,0,0];
    // Fade from a full outline directly behind the subject to a directional edge at grazing angles.
    const wrap = Math.max(0, 1 - Math.hypot(rx,ry) * 1.5);
    const data = frame.data, exposure = brightness*.0105;
    const channel = v => 255*Math.sqrt(clamp(v));
    for (let i=0; i<depth.length; i++) {
      const distance = clamp((depth[i]-.08)/.92);
      const facing = nx[i]*x + ny[i]*y + nz[i]*z;
      const side = nx[i]*rx + ny[i]*ry;
      const back = clamp(distance*5) * edge[i] * Math.max(0, -z*.55 + nx[i]*x + ny[i]*y);
      const diffuse = Math.max(0,(facing+.08)/1.08);
      const key = exposure * (Math.sqrt(distance)*diffuse + (z<0 ? back : 0));
      const kick = rim ? clamp(distance*5) * edge[i] * clamp(side*1.55 + .78*wrap) : 0;
      const ambient = .009 + .026*distance;
      data[4*i]   = channel(ambient + key*red   + kick*rr);
      data[4*i+1] = channel(ambient + key*green + kick*rg);
      data[4*i+2] = channel(ambient + key*blue  + kick*rb);
      data[4*i+3] = 255;
    }
    ctx.putImageData(frame,0,0);
    const w = Math.max(1,Math.round(420*Math.min(1,ratio)));
    const h = Math.max(1,Math.round(420*Math.min(1,1/ratio)));
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    canvas.getContext('2d').drawImage(input,0,0,w,h);
  }
  window.CanvasFlowRelightGuide = {estimate, render};
})();
