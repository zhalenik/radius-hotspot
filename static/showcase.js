(()=>{
'use strict';
const one=s=>document.querySelector(s),all=s=>[...document.querySelectorAll(s)];
const toggle=one('.nav-toggle'),bar=one('.bar');
function menu(on){
 toggle.setAttribute('aria-expanded',String(on));
 bar.classList.toggle('show-nav',on);
}
toggle.onclick=()=>menu(toggle.getAttribute('aria-expanded')!=='true');
document.addEventListener('click',e=>{if(!toggle.contains(e.target))menu(false)});
document.addEventListener('keydown',e=>{if(e.key==='Escape')menu(false)});
const law=one('#law');
function showLaw(){law.open=true}
one('.law-anchor').addEventListener('click',showLaw);
if(location.hash==='#law')showLaw();
for(const button of all('[data-view]')){
 button.onclick=()=>{
  for(const item of all('[data-view]'))item.setAttribute('aria-pressed',String(item===button));
  for(const shot of all('.screenshot'))shot.hidden=shot.dataset.image!==button.dataset.view;
 };
}
const viewer=one('#screen-modal'),access=one('#access-modal');
for(const button of all('[data-image]')){
 button.onclick=()=>{
  const screenshot=button.querySelector('img').cloneNode();
  screenshot.loading='eager';
  viewer.querySelector('div').replaceChildren(screenshot);
  viewer.classList.toggle('tall-image',button.classList.contains('phone'));
  viewer.setAttribute('aria-label',screenshot.alt);
  viewer.showModal();
  viewer.querySelector('div').scrollTo(0,0);
 };
}
for(const button of all('[data-purchase]')){
 button.onclick=()=>{
  one('#selected-product').textContent=button.closest('article').querySelector('h3').textContent;
  for(const a of access.querySelectorAll('a'))a.search='?product='+button.dataset.purchase;
  access.showModal();
 };
}
for(const b of all('[data-close]'))b.onclick=()=>b.closest('dialog').close();
for(const dialog of [access,viewer]){
 dialog.addEventListener('click',e=>{
  if(e.target!==dialog)return;
  const r=dialog.getBoundingClientRect();
  if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)dialog.close();
 });
}
})();
