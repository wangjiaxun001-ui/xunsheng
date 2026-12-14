'use strict';
let engine;
function report(message){postMessage({type:'progress',message})}
function fail(){postMessage({type:'failed',message:'这个设备暂时没能合成。请关闭其他占内存的页面，换用较短的中文文稿再试。'})}
async function init(mode){
  self.voiceMode=mode==='own'?'own':'standard';
  const res=await fetch(self.voiceMode+'.json');
  if(!res.ok)throw Error('manifest');
  const desc=await res.json();
  const all=[...desc.wasm,...desc.slices],length=all.reduce((acc,x)=>acc+x[1],0);
  let received=0;
  const dest=new Uint8Array(desc.pack.remote_package_size);
  let zipped;
  const tasks=all.map(([path,size,sha],i)=>async()=>{
    for(let retry=0;retry<3;retry++){
      try{
        const r=await fetch(path,{cache:retry?'reload':'default',signal:AbortSignal.timeout(110000)});
        if(!r.ok)throw Error('offline');
        const bytes=await r.arrayBuffer();
        if(bytes.byteLength!==size)throw Error('size');
        const h=await crypto.subtle.digest('SHA-256',bytes);
        if(Array.from(new Uint8Array(h),v=>v.toString(16).padStart(2,'0')).join('')!==sha)throw Error('check');
        if(i===0)zipped=bytes;
        else dest.set(new Uint8Array(bytes),desc.slices.slice(0,i-1).reduce((a,b)=>a+b[1],0));
        received+=size;report('正在加载音色　'+Math.round(received/length*100)+'%');return
      }catch(e){if(retry===2)throw e;}
    }
  });
  await Promise.all(Array.from({length:4},async()=>{while(tasks.length)await tasks.shift()()}));
  report('正在准备配音引擎…');
  const code=await new Response(new Blob([zipped]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer();
  self.Module={xsPack:desc.pack,wasmBinary:new Uint8Array(code),getPreloadedPackage:()=>dest.buffer,
    printErr:()=>{},onAbort:fail,onRuntimeInitialized(){
      try{engine=createOfflineTts(self.Module);postMessage({type:'ready'})}catch{fail()}
    }};
  importScripts('tts.js','runtime.js');
}
self.onmessage=({data})=>{
  if(data.type==='init'){
    init(data.mode).catch(()=>postMessage({type:'failed',message:'音色加载中断，请检查网络后重试。建议使用新版 Chrome、Edge 或 Safari。'}));return;
  }
  try{
    const result=data.mode==='own'?engine.generateWithConfig(data.text,{speed:data.speed,referenceAudio:data.ref,referenceSampleRate:data.rate,referenceText:data.source,numSteps:4,extra:{min_char_in_sentence:10}}):engine.generate({text:data.text,sid:data.sid,speed:data.speed});
    if(!result.samples?.length||!result.sampleRate)throw Error('blank');
    postMessage({type:'sound',samples:result.samples,rate:result.sampleRate},[result.samples.buffer]);
  }catch{fail()}
};
