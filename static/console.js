const menu=document.querySelector('.menu');
if(menu)menu.onclick=()=>menu.setAttribute('aria-expanded',document.body.classList.toggle('expanded'));
const printButton=document.querySelector('#print');
if(printButton)printButton.onclick=()=>window.print();
const account=document.querySelector('.account');
if(account)document.addEventListener('click',e=>{if(!account.contains(e.target))account.open=false});
for(const a of document.querySelectorAll('.subnav a'))if(a.pathname===location.pathname&&!a.hash)a.classList.add('active');
for(const a of document.querySelectorAll('.rail nav a')){
 if(a.pathname==='/desk/billing/'&&location.pathname==='/desk/tariffs/')a.setAttribute('aria-current','page');
 if(a.pathname==='/desk/networks/'&&/^\/desk\/(point|schedule|guard|devices|notifications|integrations|verification)\//.test(location.pathname))a.setAttribute('aria-current','page');
 if(a.pathname==='/desk/'?location.pathname===a.pathname:location.pathname.startsWith(a.pathname))a.setAttribute('aria-current','page');
}
const filters=document.querySelector('form.filters');
if(filters?.elements.network)filters.elements.network.onchange=()=>{
 filters.elements.site.value='';
 filters.requestSubmit();
};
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
