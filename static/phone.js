for(const field of document.querySelectorAll('input[type="tel"][name="phone"]')){
 function format(event){
   if(event?.isComposing)return;
   const raw=field.value, split=field.selectionStart??raw.length;
   let digits=raw.replace(/[^0-9]/g,''), prefix=0;
   if(!digits&&!raw.includes('+')){field.value='';field.setCustomValidity('');return}
   if(/^[78]/.test(digits)){digits=digits.slice(1);prefix++}
   if(digits.length===11&&/^[78]9/.test(digits)){digits=digits.slice(1);prefix++}
   const formatted='+7'+digits;
   let offset=Math.max(2,2+raw.slice(0,split).replace(/[^0-9]/g,'').length-prefix);
   if(raw!==formatted){field.value=formatted;field.setSelectionRange(offset,offset)}
   field.setCustomValidity(/^\+7[0-9]{10}$/.test(field.value)?'':'Введите номер в формате +79XXXXXXXXX');
 }
 field.addEventListener('keydown',e=>{
   if(e.key==='Backspace'&&field.value==='+7'&&field.selectionStart===2){
     e.preventDefault();field.value='';field.setCustomValidity('')
   }
 });
 field.addEventListener('beforeinput',e=>{
   if(field.value==='+7'&&field.selectionStart===2&&e.inputType==='insertText'&&/^[78]$/.test(e.data)){
     e.preventDefault();
   }
 });
 field.addEventListener('input',format);
 field.addEventListener('change',format);
 field.addEventListener('compositionend',format);
 format();
}
