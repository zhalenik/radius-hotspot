(()=>{
const form=document.querySelector('#wifi-qr'),section=form.closest('section'),preview=section.querySelector('canvas'),out=form.querySelector('output');
const mode=form.elements.caption,custom=form.elements.custom,show=form.querySelector('[data-show]');
const ctx=preview.getContext('2d');
mode.value=form.dataset.mode;
let image=null;
function redraw(){
 const own=mode.value==='custom';
 custom.closest('label').hidden=!own;
 custom.required=own;
 custom.setCustomValidity(own&&!custom.value.trim()?'Введите подпись':'');
 if(!image)return;
 const blank=mode.value==='none';
 preview.height=blank?1440:1660;
 ctx.fillStyle='white';ctx.fillRect(0,0,preview.width,preview.height);
 const text=own?custom.value.trim():mode.value==='ssid'?form.dataset.ssid:'WIFI';
 ctx.fillStyle='#10362f';ctx.textAlign='center';ctx.textBaseline='middle';
 let lines=[];
 for(let size=144;size>=24;size-=2){
  ctx.font='bold '+size+'px Arial, sans-serif';
  let line='';lines=[];
  for(const char of text){
   if(ctx.measureText(line+char).width>1260){lines.push(line);line=''}
   line+=char;
  }
  lines.push(line);
  if(lines.length===1||(size<=80&&lines.length<=2))break;
 }
 if(!blank)lines.forEach((line,i)=>ctx.fillText(line,720,154+(i-(lines.length-1)/2)*96,1260));
 const modules=image.naturalWidth/18;
 const width=modules*Math.floor(1380/modules);
 ctx.imageSmoothingEnabled=false;
 ctx.drawImage(image,(1440-width)/2,(blank?30:264)+(1380-width)/2,width,width);
}
function display(visible){
 preview.hidden=!visible;
 section.querySelector('[data-placeholder]').hidden=visible;
 show.textContent=visible?'Скрыть QR-код':'Показать QR-код';
}
async function request(save){
 const body=new FormData(form);
 if(save)body.set('save','1');
 const res=await fetch(form.action,{method:'POST',body,cache:'no-store',redirect:'error'});
 if(!res.ok)throw Error();
 return res;
}
async function draw(download){
 const submit=form.querySelector('button[type=submit]');
 submit.disabled=show.disabled=true;out.textContent='';
 try{
  if(!image){
   const url=URL.createObjectURL(await (await request(false)).blob());
   const img=new Image();
   try{img.src=url;await img.decode();image=img}finally{URL.revokeObjectURL(url)}
  }
  redraw();display(true);
  if(download){
   if(!(await request(true)).ok)throw Error();
   const a=document.createElement('a');
   a.download='WiFi-'+form.dataset.ssid.replace(/[^\p{L}\p{N}._-]/gu,'_')+'.png';
   a.href=preview.toDataURL('image/png');a.click();
   out.textContent='Оформление сохранено.';
  }
 }catch{out.textContent='Не удалось создать QR-код. Обновите страницу и повторите.'}
 finally{submit.disabled=show.disabled=false}
}
mode.onchange=custom.oninput=redraw;
show.onclick=()=>preview.hidden?draw(false):display(false);
form.onsubmit=e=>{e.preventDefault();draw(true)};
redraw();
})();
