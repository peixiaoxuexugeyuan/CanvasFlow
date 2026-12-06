import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdir, mkdtemp, writeFile, readFile, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {advancedFilm,readGenerationReceipt} from '../tools/openfilm/agent-advanced.mjs';

test('CLI generation notices and final JSON become a structured receipt',()=>{
  assert.deepEqual(readGenerationReceipt('ready\n{\n  "src":"assets/image/x.png"\n}'),
    {src:'assets/image/x.png',notices:'ready'});
});

test('OpenFilm compares two image models with identical prompt and reference bytes in separate real files',async()=>{
  const box=await mkdtemp(join(tmpdir(),'cf-film-refs-'));
  const settings=join(box,'settings');
  const project={id:'fixture',path:join(box,'project')};
  const vars={OPENFILM_HOME:settings,OPENFILM_SHARED_HOME:settings,CANVASFLOW_HOST:'fixture'};
  const previous=Object.fromEntries(Object.keys(vars).map(k=>[k,process.env[k]]));
  const previousHost=globalThis.canvasflowHost;
  Object.assign(process.env,vars);
  try{
    const provider=join(settings,'providers','canvasflow');
    await mkdir(provider,{recursive:true});
    const providerUrl=new URL('../tools/openfilm/canvasflow-provider.mjs',import.meta.url);
    await writeFile(join(provider,'provider.mjs'),`export {default} from ${JSON.stringify(providerUrl.href)};`);
    await mkdir(join(project.path,'references'),{recursive:true});
    const png='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+Xk40AAAAASUVORK5CYII=';
    await writeFile(join(project.path,'references','ref.png'),Buffer.from(png,'base64'));
    const received=[];
    globalThis.canvasflowHost=async (method,args)=>{
      if(method==='models')return {models:{image:[{id:'one',name:'One'},{id:'two',name:'Two'}]}};
      assert.equal(method,'generate');
      received.push(args);
      return {base64:png,mime:'image/png'};
    };
    const ref='references/ref.png',prompt='保持背景，画一只猫';
    for(const model of ['one','two']){
      const result=await advancedFilm({},project,{action:'generate',verb:'image',model,options:{out:model,ref:[ref],prompt}});
      assert.equal(result.model,model);
      assert.equal(result.src,`assets/image/${model}.png`);
      assert.equal((await readFile(join(project.path,result.src))).toString('base64'),png);
    }
    assert.deepEqual(received.map(r=>[r.model,r.args.prompt,r.files.map(f=>[f.path,f.base64])]),[
      ['one',prompt,[[ref,png]]],['two',prompt,[[ref,png]]],
    ]);
    await assert.rejects(advancedFilm({},project,{action:'generate',verb:'image',model:'one',srcs:[ref],options:{out:'bad',prompt}}),/options.ref/);
    assert.equal(received.length,2);
  }finally{
    for(const [key,value] of Object.entries(previous)){if(value===undefined)delete process.env[key];else process.env[key]=value;}
    if(previousHost===undefined)delete globalThis.canvasflowHost;else globalThis.canvasflowHost=previousHost;
    await rm(box,{recursive:true,force:true});
  }
});
