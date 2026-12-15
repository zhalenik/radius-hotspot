// Keep the subscriber digits editable. Do not silently drop extra digits on paste.
for(const field of document.querySelectorAll('input[type="tel"][name="phone"]')){
 function format(event){
   if(event?.isComposing)return
   const raw=field.value, split=field.selectionStart??raw.length
   const digitCount=raw.slice(0,split).replace(/[^0-9]/g,'').length
   const digits=raw.replace(/[^0-9]/g,'')
   const local=digits.startsWith('9')
   if(!digits){field.value='';field.setCustomValidity('');return}
   const recognized=local||/^[78]/.test(digits)
   if(recognized){
     const formatted='+7'+(local?digits:digits.slice(1))
     const offset=split===0?0:digitCount+(local?2:1)
     if(raw!==formatted){field.value=formatted;field.setSelectionRange(offset,offset)}
   }
   field.setCustomValidity(/^\+7[0-9]{10}$/.test(field.value)?'':'Введите номер в формате +79XXXXXXXXX')
 }
 field.addEventListener('keydown',e=>{
   if(e.key==='Backspace'&&field.value==='+7'&&field.selectionStart===2){
     e.preventDefault();field.value='';field.setCustomValidity('')
   }
 })
 field.addEventListener('input',format)
 field.addEventListener('change',format)
 format()
}
