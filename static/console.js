const menu=document.querySelector('.menu');
if(menu)menu.onclick=()=>menu.setAttribute('aria-expanded',document.body.classList.toggle('expanded'));
for(const a of document.querySelectorAll('.rail nav a')){
 if(a.pathname==='/desk/'?location.pathname===a.pathname:location.pathname.startsWith(a.pathname))a.setAttribute('aria-current','page');
}
const picker=document.querySelector('[data-switch]');
if(picker)picker.onchange=()=>location.assign(picker.value);
const days=document.querySelector('#days');
if(days){
 const always=document.querySelector('[name=always]');
 (always.onchange=()=>days.hidden=always.checked)();
}
const provider=document.querySelector('[name=provider]');
if(provider)(provider.onchange=()=>document.querySelector('#provider').hidden=!provider.value)();
const guard=document.querySelector('[name=guard]');
if(guard)(guard.onchange=()=>document.querySelector('[name=email]').required=guard.value==='email')();
