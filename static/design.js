const form=document.querySelector('#design'),frame=form.querySelector('iframe'),f=form.elements;
let file,blob;
function paint(){
 const d=frame.contentDocument;
 document.querySelector('#days').hidden=f.always.checked;
 if(!d?.querySelector('#promo'))return;
 for(const n of ['brand','kicker','promo','heading','copy','button','footer','detail'])d.getElementById(n).textContent=f.namedItem(n).value;
 for(const n of ['paper','ink','accent'])d.body.style.setProperty('--'+n,f[n].value);
 d.body.style.setProperty('--radius',f.radius.value+'px');
 d.querySelector('main').className=f.layout.value+' '+f.font.value;
 const banner=d.querySelector('.banner');
 banner.hidden=f.hide_banner.checked;
 d.querySelector('details').hidden=banner.hidden||!f.detail.value;
 if(!banner.dataset.ready){banner.dataset.ready='1';banner.dataset.initial=banner.style.backgroundImage}
 if(file!==f.photo.files[0]){
   if(blob)URL.revokeObjectURL(blob);
   file=f.photo.files[0];blob=file?URL.createObjectURL(file):null;
 }
 const bg=blob?'linear-gradient(90deg,#000a,transparent),url('+blob+')':(f.namedItem('remove')?.checked?'':banner.dataset.initial);
 banner.style.backgroundImage=bg;
 banner.style.backgroundPosition=f.align.value+' center';
 banner.classList.toggle('photo',!!bg);
}
for(const btn of form.querySelectorAll('[data-colors]'))btn.onclick=()=>{[f.paper.value,f.ink.value,f.accent.value]=btn.dataset.colors.split(' ');paint()};
document.querySelector('#toggle').onclick=e=>{e.target.textContent=form.classList.toggle('show')?'← Редактировать':'Предпросмотр ↗';paint()};
form.addEventListener('input',paint);frame.addEventListener('load',paint);paint();
