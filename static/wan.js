const wan=document.querySelector('#wan');
function syncWan(){
 const manual=wan.elements.method.value==='static';
 wan.querySelector('[data-manual]').hidden=!manual;
 wan.querySelector('[data-auto]').hidden=manual;
 for(const f of ['address','gateway','dns'])wan.elements[f].required=manual;
 const apply=wan.querySelector('[value=wan]');
 if(apply)apply.disabled=manual||!wan.elements.accept.checked;
}
wan.addEventListener('change',syncWan);
syncWan();
