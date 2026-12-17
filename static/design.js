const form=document.querySelector('#design'),frame=form.querySelector('iframe'),f=form.elements;
let file,blob,html,current='entry';
const base=frame.src;
for(const btn of document.querySelectorAll('[data-page]'))btn.onclick=()=>{
 current=btn.dataset.page;
 for(const el of document.querySelectorAll('[data-page]'))el.setAttribute('aria-pressed',el===btn);
 for(const el of form.querySelectorAll('[data-fields]'))el.hidden=el.dataset.fields!==current;
 frame.src=base+'?page='+current;
};
f.landing_html.onchange=async()=>{
 const upload=f.landing_html.files[0];
 html=upload&&upload.size<=524288?await upload.text():null;
 paint();
};
form.addEventListener('invalid',e=>{const el=e.target.closest('[data-fields]');if(el)document.querySelector('[data-page="'+el.dataset.fields+'"]').click()},true);
function paint(){
 const d=frame.contentDocument;
 const mode=f.landing_mode.value;
 for(const el of form.querySelectorAll('[data-option]'))el.hidden=!el.dataset.option.split(' ').includes(mode);
 f.landing_url.required=mode==='url';
 if(!d?.querySelector('main'))return;
 for(const el of d.querySelectorAll('[data-mode]'))el.hidden=el.dataset.mode!==mode;
 for(const el of d.querySelectorAll('[id]')){
   const field=f.namedItem(el.id);
   if(field&&field.type!=='file'&&field.value)el.textContent=field.value;
 }
 d.querySelectorAll('a').forEach(el=>el.onclick=e=>e.preventDefault());
 if(d.getElementById('destination')){
   d.getElementById('destination').textContent=f.landing_url.value;
   d.getElementById('ad_button').hidden=!f.landing_url.value;
   const box=d.querySelector('iframe');
   if(html&&box.srcdoc!==html)box.srcdoc=html;
   if(!html&&box.hasAttribute('srcdoc'))box.removeAttribute('srcdoc');
 }
 for(const n of ['paper','ink','accent'])d.body.style.setProperty('--'+n,f[n].value);
 d.body.style.setProperty('--radius',f.radius.value+'px');
 d.querySelector('main').className=f.layout.value+' '+f.font.value;
 const banner=d.querySelector('.banner');
 if(!banner)return;
 banner.hidden=current!=='success'&&f.hide_banner.checked;
 if(d.querySelector('details'))d.querySelector('details').hidden=banner.hidden||!f.detail.value;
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
