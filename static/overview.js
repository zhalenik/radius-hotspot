const data=JSON.parse(document.getElementById('chart').textContent);
const period=document.querySelector('#period'),group=period.elements.group;
function bytes(n){
 let i=0;
 while(n>=1024&&i<4){i++;n/=1024}
 return n.toLocaleString('ru-RU',{maximumFractionDigits:2})+' '+['Б','КБ','МБ','ГБ','ТБ'][i];
}
for(const b of document.querySelectorAll('[data-bytes]'))b.textContent=bytes(+b.dataset.bytes);
period.elements.site.onchange=group.onchange=()=>period.requestSubmit(period.querySelector('.current')||period.querySelector('[value=custom]'));
for(const b of period.querySelectorAll('.pills button'))b.onclick=()=>group.value=['today','yesterday'].includes(b.value)?'hour':b.value==='year'?'month':'day';
function tag(parent,type,cls,content){
 const el=document.createElement(type);el.className=cls;parent.append(el);
 if(content!==undefined)el.textContent=content;
 return el;
}
document.querySelectorAll('.chart').forEach((el,k)=>{
 const traffic=k===2, max=Math.max(1,...data.map(r=>traffic?r[3]+r[4]:r[k+1]));
 const area=tag(el,'div','bars'),tip=tag(el,'output','tip');
 const dense=data.length>8;
 area.style.width='max(100%,'+(data.length*(dense?17:40))+'px)';
 data.forEach((r,i)=>{
  const col=tag(area,'button','col'),box=tag(col,'div','stacked');
  const label=r[0];
  const text=label+' · '+(traffic?'↓ '+bytes(r[3])+'  ↑ '+bytes(r[4]):r[k+1]);
  col.setAttribute('aria-label',text);
  col.onfocus=col.onmouseenter=col.onclick=()=>tip.textContent=text;
  for(const n of traffic?[4,3]:[k+1]){
   const h=r[n]/max*100;
   tag(box,'div','bar b'+n).style.height=h?'max(2px,'+h+'%)':'0';
  }
  const visible=!dense||i%4===0;
  let short=label;
  if(group.value==='hour')short=label.slice(6,8)+'ч';
  if(group.value==='month')short=label.slice(0,2)+'.'+label.slice(-2);
  if(group.value==='day')short=label.replace(' ','\n');
  tag(col,'div','tick',visible?short:'');
 });
 const best=data.reduce((a,b)=>(traffic?b[3]+b[4]>a[3]+a[4]:b[k+1]>a[k+1])?b:a);
 tip.textContent=data.some(r=>r[k+1]||(traffic&&r[4]))?'Пик · '+area.children[data.indexOf(best)].getAttribute('aria-label'):'Нет данных за период';
});
async function refreshCounters(){
 if(document.hidden)return;
 try{
  const result=await fetch('/desk/live/?site='+encodeURIComponent(period.elements.site.value));
  if(!result.ok)return;
  const stats=await result.json();
  document.querySelector('#active-clients').textContent=stats.clients;
  document.querySelector('#active-sites').textContent=stats.online;
  for(const s of stats.points){
   const el=document.querySelector('.point[data-point="'+CSS.escape(s.key)+'"]');
   if(!el)continue;
   const net=el.querySelector('.net'),badge=el.querySelector('.badge');
   net.classList.toggle('up',s.online);
   net.lastChild.textContent=s.connected?(s.internet?'Интернет есть':'Нет интернета'):(s.seen?'Нет связи':'Связь не проверена');
   badge.classList.toggle('muted',!s.open);
   badge.textContent=s.open?'Вход открыт':!s.allowed?'Вход закрыт':s.connected&&!s.ready?'Wi-Fi выключен':'Вход недоступен';
   const wifi=el.querySelector('.wifi');
   if(wifi){
    wifi.textContent=s.name;
    if(wifi.nextSibling)wifi.nextSibling.textContent=' · Проверка '+s.seen;
   }
   const commands=el.querySelector('.commands');
   if(commands){
    commands.hidden=!(s.connected&&s.ready);
    const speed=commands.querySelector('button');
    if(!speed.dataset.busy)speed.disabled=!s.internet;
   }
  }
 }catch{}
}
setInterval(refreshCounters,60000);
document.addEventListener('visibilitychange',refreshCounters);
const claim=document.querySelector('#claim');
function reveal(){
 const key=location.hash.slice(1);
 if(key==='claim'||/^[\w-]{25,40}$/.test(key)){
  claim.open=true;
  if(key!=='claim'){claim.querySelector('[name=code]').value=key;history.replaceState(null,'',location.pathname+'#claim')}
  claim.scrollIntoView();
 }
}
window.addEventListener('hashchange',reveal);reveal();
for(const form of document.querySelectorAll('.command'))form.onsubmit=async e=>{
 e.preventDefault();
 const card=form.closest('.point'),output=card.querySelector('output'),button=form.querySelector('button');
 button.dataset.busy='1';button.disabled=true;output.textContent='Выполняем команду…';
 try{
  const req=await fetch(form.action,{method:'POST',body:new FormData(form)});
  const job=await req.json();
  if(!job.id){output.textContent=job.error;return}
  for(let i=0;i<35;i++){
   await new Promise(resolve=>setTimeout(resolve,1500));
   const status=await (await fetch(form.action+'status/?id='+job.id)).json();
   if(!status.done)continue;
   output.textContent=status.result;
   if(status.ok){
    if(status.speed)card.querySelector('.speed').textContent=status.speed+' Мбит/с';
    if(status.wifi)card.querySelector('.wifi').textContent=status.wifi;
   }
   return;
  }
  output.textContent='Обновите страницу для проверки результата.';
 }catch{output.textContent='Нет связи с сервером.'}
 finally{delete button.dataset.busy;button.disabled=false}
};
