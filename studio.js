'use strict';
const $=id=>document.getElementById(id), el=(tag,t,cl)=>{const n=document.createElement(tag);if(t)n.textContent=t;if(cl)n.className=cl;return n};
const voices=[[84,'暮色','女声 · 自然'],[23,'巷口','男声 · 轻快'],[139,'白露','女声 · 清亮'],[163,'夜航','男声 · 低缓'],[103,'夏至','女声 · 轻柔'],[7,'早班车','女声 · 明快'],[53,'茶间','女声 · 平和'],[0,'南风','女声 · 舒缓']];
const examples=[$('script').value,'一件衬衫好不好看，别只看它挂在衣架上的样子。穿上它，抬抬手，再坐下来试试。','城市醒来之前，面包房先亮了灯。第一炉面包出炉的时候，街对面刚好开来第一班车。'];
const audio=$('audio'),wave=$('wave'),script=$('script'),speed=$('speed'),gap=$('gap'),voice=$('voice'),state=$('state');
let mode='standard',rec=null,stream=null,voiceRef=null,srcURL='',running=false,worker=null,loaded='',waiting=null,takes=[],project=null,visual=null,curURL='',shown='demo',seq=0,trial,selection=0,recording=false,timer,boot=false,deadline;
const status=(msg,bad=false)=>{state.textContent=msg;state.classList.toggle('warn',bad)};
const voiceName=()=>voice.selectedOptions[0].text.split('　')[0];
const pause=()=>{audio.pause();trial?.pause();$('reference').pause()};
const clock=t=>Number.isFinite(t)?String(Math.floor(t/60)).padStart(2,'0')+':'+String(Math.floor(t%60)).padStart(2,'0'):'00:00';
const tip=()=>status(mode==='standard'?'首次生成需下载约 36 MB。先听样音，无需等待。':'首次复刻需加载约 190 MB，建议在电脑上先试一句。');
voices.forEach(([id,name,style])=>voice.add(new Option(name+'　'+style,id)));
function draw(){
 const width=Math.round(wave.getBoundingClientRect().width),height=wave.clientHeight,ratio=Math.min(2,devicePixelRatio||1);if(!width)return;
 wave.width=width*ratio;wave.height=height*ratio;
 const ctx=wave.getContext('2d');ctx.scale(ratio,ratio);
 const progress=audio.duration?audio.currentTime/audio.duration:0,n=Math.floor(width/4);
 const buf=visual;
 for(let i=0;i<n;i++){
   let level=0;
   if(buf){const step=buf.length/n;for(let j=Math.floor(step*i);j<Math.floor(step*(i+1));j+=Math.max(1,Math.floor(step/150)))level=Math.max(level,Math.abs(buf[j]))}
   const h=Math.max(2,Math.round(Math.sqrt(level)*height*.96));ctx.fillStyle=i/n<=progress?'#ffc895':'#9daF98';ctx.fillRect(i*4,Math.round((height-h)/2),2.25,h)
 }
 wave.setAttribute('aria-valuenow',Math.round(progress*100));$('time').textContent=clock(audio.currentTime)+' / '+clock(audio.duration)
}
new ResizeObserver(draw).observe(wave);audio.ontimeupdate=audio.onloadedmetadata=audio.onseeked=draw;
wave.onclick=e=>{if(audio.duration)audio.currentTime=audio.duration*Math.min(1,Math.max(0,e.offsetX/wave.clientWidth))};
wave.onkeydown=e=>{if(audio.duration&&['ArrowLeft','ArrowRight'].includes(e.key)){e.preventDefault();audio.currentTime=Math.max(0,Math.min(audio.duration,audio.currentTime+(e.key==='ArrowLeft'?-1:1)))}};
function playlabel(){
 $('playText').textContent=audio.paused?(shown==='demo'?'试听样音':shown==='whole'?'播放配音':'播放本句'):'暂停';
 $('playIcon').setAttribute('d',audio.paused?'M4 2L18 10L4 18Z':'M4 2H8V18H4ZM12 2H16V18H12Z')
}
audio.onplay=audio.onpause=audio.onended=playlabel;
function hear(){trial?.pause();$('reference').pause();audio.play().catch(()=>{if(audio.error)status('音频暂时无法播放，请重新选择音色。',true)})}
$('play').onclick=()=>audio.paused?hear():audio.pause();
$('replay').onclick=()=>{audio.currentTime=0;hear()};
function track(src,kind,name,note,content,filename){
 pause();seq++;if(curURL)URL.revokeObjectURL(curURL);
 shown=kind;curURL=typeof src==='string'?'':URL.createObjectURL(src);audio.src=curURL||src;
 $('download').href=audio.src;$('download').download=filename+'.wav';$('now').textContent=name;$('playerNote').textContent=note;visual=content;playlabel();draw()
}
async function demo(){
 track('demo/voice'+voice.value+'.wav','demo','试听样音 · '+voiceName(),'“'+examples[0]+'”',null,'寻声-样音-'+voiceName());
 const at=seq;
 try{let r=await fetch(audio.src);const b=await r.arrayBuffer();if(at===seq){visual=Float32Array.from(new Int16Array(b,44),x=>x/32768);draw()}}catch{}
}
function assemble(list,space){
 const rate=list[0].rate,silence=Math.round(space*rate),size=list.reduce((n,t)=>n+t.samples.length,0)+Math.max(0,list.length-1)*silence,mix=new Float32Array(size);
 let pos=0;
 for(let item of list){
  const v=item.samples;let peak=0;for(let j=0;j<v.length;j++)peak=Math.max(peak,Math.abs(v[j]));
  const scale=.9/(peak||1),fade=Math.floor(rate*.005);
  for(let j=0;j<v.length;j++)mix[pos+j]=v[j]*scale*Math.min(1,j/fade,(v.length-1-j)/fade);
  pos+=v.length+silence
 }
 const arr=new ArrayBuffer(44+2*size),v=new DataView(arr),txt=(idx,w)=>{for(let j=0;j<w.length;j++)v.setUint8(idx+j,w.charCodeAt(j))};
 txt(0,'RIFF');v.setUint32(4,36+2*size,true);txt(8,'WAVEfmt ');v.setUint32(16,16,true);v.setUint16(20,1,true);v.setUint16(22,1,true);v.setUint32(24,rate,true);v.setUint32(28,rate*2,true);v.setUint16(32,2,true);v.setUint16(34,16,true);txt(36,'data');v.setUint32(40,2*size,true);
 for(let j=0;j<size;j++)v.setInt16(44+j*2,Math.round(mix[j]*32766),true);
 return [new Blob([arr],{type:'audio/wav'}),mix]
}
function showResult(index=-1,play=false){
 if(!takes.length)return;
 const all=index<0,subset=all?takes:[takes[index]],result=assemble(subset,Number(gap.value)),name=all?'整段配音':'第 '+(index+1)+' 句';
 track(result[0],all?'whole':'line',name+' · '+project.name,all?'已生成 '+takes.length+' 句。试听满意后，点「下载 WAV」保存整段。':takes[index].text,result[1],'寻声-AI合成-'+name+'-'+Date.now());
 $('download').textContent=all?'下载 WAV ↓':'下载本句 ↓';
 if(play)hear()
}
function parts(){
 const root=$('lines');root.replaceChildren();$('parts').hidden=!takes.length;
 takes.forEach((item,i)=>{const row=el('div','','row'),p=el('p',item.text),listen=el('button','试听','link'),redo=el('button','重读','link');listen.onclick=()=>showResult(i,true);redo.onclick=()=>start(i);row.append(p,listen,redo);root.append(row)})
}
$('whole').onclick=()=>showResult(-1,true);
function count(){
 const s=script.value.replace(/\s/g,'');$('count').textContent=s.length+' 字　约 '+Math.round(s.length/4.5/Number(speed.value))+' 秒';
 $('speedVal').value=Number(speed.value).toFixed(2)+' 倍';$('gapVal').value=Number(gap.value).toFixed(2)+' 秒'
}
script.oninput=count;speed.oninput=gap.oninput=count;
gap.onchange=()=>{if(takes.length){showResult();status('已更新整段配音的句间停顿。')}};
voice.onchange=()=>{demo();$('download').textContent='下载 WAV ↓';tip()};
$('example').onclick=()=>{selection=(selection+1)%examples.length;script.value=examples[selection];count();script.focus()};
$('clear').onclick=()=>{script.value='';count();script.focus()};
$('import').onclick=()=>$('textFile').click();
$('textFile').onchange=async e=>{const f=e.target.files[0];if(!f)return;e.target.value='';if(f.size>10000)return status('请先把文稿分成 600 字以内的小段。',true);let text=await f.text();if(text.length>600)return status('文稿超过 600 字，请分段导入。',true);script.value=text;count();tip()};
function sentences(s){return s.trim().split(/(?<=[。！？!?；;])\s*|\n+/u).map(x=>x.trim()).filter(x=>/[\p{L}\d]/u.test(x))}
$('lint').onclick=()=>{
 const s=script.value.trim(),notes=[];
 if(!s)notes.push('先输入要配音的中文文稿。');
 if(/[0-9]/.test(s))notes.push('数字按单字念。年份可写成“二〇二六年”，数量可写成“一百二十个”。');
 if(/[A-Za-z]/.test(s))notes.push('中文音色对英文和缩写支持有限，建议改成中文读法。');
 if(/行|长|重|乐|得|还/.test(s))notes.push('有多音字，请在试听时留意读音。');
 sentences(s).forEach((v,i)=>{if(v.length>48)notes.push('第 '+(i+1)+' 句有 '+v.length+' 字。建议拆成两句，听起来更自然。')});
 if(!notes.length)notes.push('没发现明显的长句、数字或英文缩写。合成后再听一遍语气和停顿。');
 $('comments').replaceChildren(...notes.map(v=>el('p',v)));$('check').showModal()
};
$('help').onclick=()=>$('info').showModal();
document.querySelectorAll('[data-close]').forEach(b=>b.onclick=()=>b.closest('dialog').close());
function challenge(){
 pause();const ids=voices.map(v=>v[0]);$('ab').replaceChildren();
 for(let i=0;i<2;i++){const sid=ids.splice(Math.floor(Math.random()*ids.length),1)[0],row=el('div','','row'),play=el('button','▶　试听 '+(i?'B':'A'),'outline'),choose=el('button','选择这版','link');
 choose.disabled=true;
 play.onclick=()=>{pause();trial=new Audio('demo/voice'+sid+'.wav');trial.play().then(()=>choose.disabled=false).catch(()=>play.textContent='重试试听')};
 choose.onclick=()=>{voice.value=sid;$('blind').close();voice.onchange();status('你选中了「'+voiceName()+'」。可以换上自己的文稿。')};
 row.append(play,choose);$('ab').append(row)}
}
$('blindBtn').onclick=()=>{challenge();$('blind').showModal()};$('another').onclick=challenge;$('blind').onclose=()=>trial?.pause();

function recordingState(t,bad=false){$('rstate').textContent=t;$('rstate').classList.toggle('warn',bad)}
function clearRef(){voiceRef=null;$('reference').pause();$('reference').hidden=true;$('reference').removeAttribute('src');if(srcURL)URL.revokeObjectURL(srcURL);srcURL=''}
function releaseMic(){clearInterval(timer);stream?.getTracks().forEach(t=>t.stop());stream=null;recording=false;$('record').textContent='开始录音';$('go').disabled=false;$('audioImport').disabled=!$('consent').checked;$('preset').disabled=false;$('consent').disabled=false}
async function decode(file){
 if(!file||!$('consent').checked)return;
 if(file.size>15*1024*1024)return recordingState('请选小于 15 MB 的短录音。',true);
 clearRef();let ctx;
 try{
  ctx=new AudioContext({sampleRate:24000});let raw=await ctx.decodeAudioData(await file.arrayBuffer());
  if(raw.duration<3.8||raw.duration>15.8)return recordingState('请使用 4 至 15 秒的录音。',true);
  const pcm=raw.getChannelData(0).slice();let rms=0;for(let v of pcm)rms+=v*v;
  if(Math.sqrt(rms/pcm.length)<.002)return recordingState('音量太小，请靠近麦克风重新录制。',true);
  if(!$('consent').checked)return;
  voiceRef={pcm,rate:raw.sampleRate};srcURL=URL.createObjectURL(file);$('reference').src=srcURL;$('reference').hidden=false;recordingState('已载入 '+raw.duration.toFixed(1)+' 秒');
 }catch(e){recordingState('无法读取这段录音，请试试 WAV、MP3 或重新录音。',true)}
 finally{if(ctx)ctx.close().catch(()=>{})}
}
$('reference').onplay=()=>audio.pause();
$('consent').onchange=()=>{const ok=$('consent').checked;$('record').disabled=$('audioImport').disabled=!ok;if(!ok){clearRef();recordingState('');$('source').value=''}};
$('audioImport').onclick=()=>$('audioFile').click();
$('audioFile').onchange=e=>{const f=e.target.files[0];e.target.value='';decode(f)};
$('record').onclick=async()=>{
 if(recording){if(rec?.state==='recording')rec.stop();return}
 pause();recordingState('请允许使用麦克风。');
 try{
  $('record').disabled=$('consent').disabled=$('preset').disabled=$('audioImport').disabled=$('go').disabled=true;
  stream=await navigator.mediaDevices.getUserMedia({audio:true});
  const pieces=[];rec=new MediaRecorder(stream);rec.ondataavailable=e=>pieces.push(e.data);
  rec.onstop=()=>{const b=new Blob(pieces,{type:rec.mimeType});releaseMic();decode(b)};
  rec.onerror=()=>{releaseMic();recordingState('录音中断，请重试。',true)};
  rec.start();recording=true;$('record').textContent='停止录音';let sec=0;recordingState('正在录音…');
  timer=setInterval(()=>{sec++;recordingState(sec+' / 15 秒');if(sec===15&&rec.state==='recording')rec.stop()},1000)
 }catch(e){releaseMic();recordingState('麦克风未开启，可以导入一段录音。',true)}
 finally{$('record').disabled=false}
};
window.addEventListener('pagehide',()=>{stream?.getTracks().forEach(t=>t.stop());trial?.pause()});
function setMode(k){
 if(recording||running||mode===k)return;
 pause();mode=k;
 for(let key of ['preset','custom'])$(key).setAttribute('aria-pressed',String((k==='standard')===(key==='preset')));
 $('personal').hidden=k==='standard';$('stock').hidden=k!=='standard';tip()
}
$('custom').onclick=()=>setMode('own');$('preset').onclick=()=>setMode('standard');
function kill(){worker?.terminate();worker=null;loaded='';if(waiting){waiting.reject(Error('cancel'));waiting=null}}
function speak(req){
 return new Promise((resolve,reject)=>{
  waiting={resolve,reject};
  const guard=setTimeout(()=>{if(waiting?.resolve===resolve){waiting=null;kill();reject(Error('等待时间过长，请检查网络或缩短句子。'))}},240000);
  worker.onmessage=({data})=>{
   if(data.type==='progress'){status(data.message);return}
   clearTimeout(guard);waiting=null;
   if(data.type==='failed')reject(Error(data.message));else resolve(data)
  };
  worker.onerror=()=>{clearTimeout(guard);waiting=null;reject(Error('配音引擎没有启动。请用新版 Chrome、Edge 或 Safari 在浏览器打开。'))};
  worker.postMessage(req)
 })
}
function busy(flag){
 running=flag;for(const i of ['settings','parts'])$(i).inert=flag;
 $('preset').disabled=$('custom').disabled=flag;
 $('go').classList.toggle('cancel',flag);$('go').textContent=flag?'取消生成':'生成配音'
}
function trim(a,rate){
 let start=0,end=a.length;while(start<end&&Math.abs(a[start])<.006)start++;while(end>start&&Math.abs(a[end-1])<.006)end--;
 if(end-start<rate*.06)throw Error('有一句没有读出声音，请改用中文，去掉生僻符号。');
 return a.slice(Math.max(0,start-Math.round(.03*rate)),end+Math.round(.06*rate))
}
function pronounce(text){
 return text.replace(/[0-9]/g,n=>'零一二三四五六七八九'[Number(n)]).replaceAll('〇','零').replace(/\bAI\b/gi,'诶爱').replace(/\bIP\b/gi,'爱批')
}
async function start(index=-1){
 if(running||recording)return;
 const own=mode==='own',input=script.value.trim(),src=$('source').value.trim();
 if(own&&(!$('consent').checked||!voiceRef||!src)){status('请先确认音色授权、录制或导入声音，并写下录音里的原话。',true);return}
 if(!input||!/\p{Script=Han}/u.test(input)){status('请输入要配音的中文文稿。',true);script.focus();return}
 const lines=sentences(input);
 if(lines.some(l=>l.length>(own?64:100)))return status('单句太长，请用句号或换行拆开，每句不超过 '+(own?64:100)+' 字。',true);
 if(own&&input.length>160)return status('复刻模式建议分段制作，每次最多 160 字。',true);
 if(lines.length>32)return status('请分段制作，每次最多 32 句。',true);
 const name=own?'我的声音':voiceName(),signature=[mode,voice.value,speed.value,src,input].join('|');
 if(index>=0&&(signature!==project?.signature||own&&project.ref!==voiceRef))return status('文稿或音色设置已改动，请点「生成配音」更新整段。',true);
 const stage=index<0?[]:[...takes];
 pause();busy(true);
 try{
  if(!worker||loaded!==mode){
   kill();status('正在连接音色库，请稍候…');
   worker=new Worker('./engine/voice.js');await speak({type:'init',mode});loaded=mode;
  }
  for(let i=0;i<lines.length;i++){
   if(index>=0&&index!==i)continue;
   status('正在生成第 '+(i+1)+' / '+lines.length+' 句'+(own?'，复刻声音需要更长时间，请保持页面打开。':'…'));
   const o=await speak({type:'render',mode,sid:Number(voice.value),speed:Number(speed.value),text:pronounce(lines[i]),ref:own?voiceRef.pcm:null,rate:own?voiceRef.rate:0,source:own?src:''});
   stage[i]={samples:trim(o.samples,o.rate),rate:o.rate,text:lines[i]}
  }
  project={name,signature,ref:own?voiceRef:null};takes=stage;showResult();parts();
  status(index<0?'配音已生成，点「播放配音」试听或下载 WAV。':'已替换这一句，整段配音已更新。');
  if(innerWidth<=720)$('player').parentElement.scrollIntoView({block:'start'});
 }catch(err){kill();status(err.message==='cancel'?'已取消，文稿和上一次生成结果还在。':err.message,true)}
 finally{busy(false)}
}
$('go').onclick=()=>{if(running)kill();else start()};
$('reference').onended=()=>audio.pause();
count();demo();
