// Depth Anything V2 Small (ONNX). Keep inference off the canvas thread.
importScripts('./ort.wasm.min.js');
ort.env.wasm.numThreads = 1;
ort.env.wasm.wasmPaths = new URL('./', self.location.href).href;
let model;
self.onmessage = async ({data: {pixels, width, height}}) => {
  try {
    model ||= await ort.InferenceSession.create(new URL('depth-v2-small.bin', self.location.href).href,
      {executionProviders:['wasm'], graphOptimizationLevel:'all'});
    const n = width * height, input = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) {
      input[i] = (pixels[4*i] / 255 - .485) / .229;
      input[n+i] = (pixels[4*i+1] / 255 - .456) / .224;
      input[2*n+i] = (pixels[4*i+2] / 255 - .406) / .225;
    }
    const result = await model.run({[model.inputNames[0]]:new ort.Tensor('float32', input, [1,3,height,width])});
    const depth = result[model.outputNames[0]];
    if (depth.data.length !== n) throw Error('Unexpected depth resolution');
    const values = new Float32Array(depth.data);
    self.postMessage({values,width,height}, [values.buffer]);
  } catch (error) {
    self.postMessage({error:String(error.message || error)});
  }
};
