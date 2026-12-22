(()=>{
 const form=document.querySelector('#device-settings'),fields=form.elements;
 const wan=form.querySelector('#wan'),save=form.querySelector('#changes'),title=fields.label;
 if(wan&&location.hash==='#wan')wan.open=true;
 function refresh(){
  let changed=title.value.trim()!==title.defaultValue;
  if(wan){
   const manual=fields.method.value==='static';
   wan.querySelector('[data-manual]').hidden=!manual;
   wan.querySelector('[data-auto]').hidden=manual;
   for(const name of ['address','gateway','dns'])fields[name].required=manual;
   if(fields.accept){
    const dns=!manual&&fields.dns.value.replaceAll(' ','')!==fields.dns.defaultValue;
    wan.querySelector('[data-accept]').hidden=!dns;
    fields.accept.required=dns;
    if(!dns)fields.accept.checked=false;
    changed=changed||dns;
   }
  }
  save.hidden=!changed;
  save.querySelector('button').disabled=!changed;
 }
 form.addEventListener('keydown',e=>{if(e.key==='Enter'&&e.target.tagName==='INPUT'){
  e.preventDefault();if(!save.hidden)form.requestSubmit(save.querySelector('button'));
 }});
 form.addEventListener('input',refresh);
 form.addEventListener('change',refresh);
 form.addEventListener('invalid',e=>{if(wan?.contains(e.target))wan.open=true},true);
 refresh();
 if(document.querySelector('[data-progress]'))setInterval(()=>{
  if(!document.hidden&&save.hidden&&!form.contains(document.activeElement)&&!wan?.open)location.reload();
 },10000);
})();
