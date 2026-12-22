const scanner=document.querySelector('#scan'),feed=scanner?.querySelector('video'),hint=document.querySelector('#scanstatus'),bind=document.querySelector('#binding');
let stream,token=0,busy=false;
const canvas=document.createElement('canvas'),context=canvas.getContext('2d',{willReadFrequently:true});
function stop(){
 token++;
 stream?.getTracks().forEach(t=>t.stop());
 if(feed)feed.srcObject=null;
}
function decode(img,w,h){
 if(!w||!h||busy||!scanner.open)return;
 const scale=Math.min(1,960/Math.max(w,h));
 canvas.width=w*scale;canvas.height=h*scale;
 context.drawImage(img,0,0,canvas.width,canvas.height);
 const picture=context.getImageData(0,0,canvas.width,canvas.height);
 const result=jsQR(picture.data,picture.width,picture.height);
 if(!result)return false;
 const raw=result.data;
 let key=raw;
 if(raw.startsWith(location.origin+'/desk/networks/#')||raw.startsWith(location.origin+'/desk/#'))key=raw.split('#')[1];
 if(!/^[A-Za-z0-9_-]{20,64}$/.test(key)){hint.textContent='Используйте QR-код с наклейки Эфира.';return false}
 busy=true;stop();hint.textContent='Код распознан. Привязываем…';
 bind.elements.code.value=key;bind.requestSubmit();return true;
}
async function scan(){
 stop();busy=false;
 const run=token;
 hint.textContent='Разрешите доступ к камере';
 try{
  const camera=await navigator.mediaDevices.getUserMedia({video:{facingMode:{ideal:'environment'}},audio:false});
  if(!scanner.open||token!==run){camera.getTracks().forEach(t=>t.stop());return}
  stream=camera;feed.srcObject=stream;await feed.play();hint.textContent='Ищем QR-код…';
  function tick(){
   if(token!==run||!scanner.open)return;
   if(!decode(feed,feed.videoWidth,feed.videoHeight))setTimeout(tick,220);
  }tick();
 }catch{hint.textContent='Камера недоступна. Выберите фото или введите код.'}
}
const apLink=document.querySelector('#ap-link');
function syncLink(){
 if(!apLink)return;
 const wifi=apLink.value==='wifi';
 document.querySelector('#cable-hint').hidden=wifi;
 document.querySelector('#wifi-hint').hidden=!wifi;
 for(const el of document.querySelectorAll('dialog input[name=link]'))el.value=apLink.value;
 for(const el of document.querySelectorAll('[data-link-summary]'))el.textContent='Точка доступа · '+(wifi?'Wi-Fi':'Кабель');
}
const extend=document.querySelector('#extend');
apLink?.addEventListener('change',syncLink);
window.addEventListener('pageshow',syncLink);
syncLink();
for(const btn of document.querySelectorAll('[data-open]'))btn.onclick=()=>{
 syncLink();const dialog=document.getElementById(btn.dataset.open);dialog.showModal();
 if(dialog===scanner&&!bind.elements.code.value)scan();
};
for(const btn of document.querySelectorAll('dialog .close'))btn.onclick=()=>btn.closest('dialog').close();
scanner?.addEventListener('close',stop);
window.addEventListener('pagehide',stop);
const picture=document.querySelector('#picture');
if(picture)picture.onchange=async()=>{
 if(!picture.files[0])return;
 const img=new Image();img.src=URL.createObjectURL(picture.files[0]);
 try{await img.decode();if(!decode(img,img.width,img.height))hint.textContent='Код не найден. Попробуйте другое фото.'}
 catch{hint.textContent='Не удалось прочитать файл.'}
 finally{URL.revokeObjectURL(img.src)}
};
if(document.querySelector('[data-pending]')){
 setTimeout(()=>{if(!document.querySelector('dialog[open],form :focus'))location.reload()},6500);
}
const choice=document.querySelector('[name=mode]');
if(choice)(choice.onchange=()=>{
 const field=document.querySelector('#wifi-pass');
 const host=document.querySelector('#wifi-host');
 host.hidden=choice.value!=='private';
 field.hidden=host.hidden;field.querySelector('input').required=!field.hidden;
})();
const newNetwork=document.querySelector('#newnet[data-create="hotspot"]');
if(newNetwork){
 choice.value='hotspot';
 choice.onchange();
 const url=new URL(location.href);
 url.searchParams.delete('create');
 history.replaceState(history.state,'',url);
 newNetwork.showModal();
}
function openSetup(){
 if(extend&&location.hash==='#extend'){
  if(!extend.open)extend.showModal();
  history.replaceState(null,'',location.pathname+location.search);
 }
 if(/^#[\w-]{20,64}$/.test(location.hash)){
  sessionStorage.setItem('efir-key',location.hash.slice(1));
  history.replaceState(null,'',location.pathname+location.search);
 }
 const saved=sessionStorage.getItem('efir-key');
 if(!saved||!bind)return;
 stop();
 bind.elements.code.value=saved;
 hint.textContent='Проверьте сеть и подтвердите привязку.';
 if(extend){
  if(!extend.open)extend.showModal();
  document.querySelector('[data-open=scan]').textContent='Привязать по коду';
 }else if(!scanner.open)scanner.showModal();
 sessionStorage.removeItem('efir-key');
}
window.addEventListener('hashchange',openSetup);
openSetup();
