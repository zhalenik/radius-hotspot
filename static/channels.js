(()=>{
const form=document.querySelector('#channels'),f=form.elements,message=f.template;
function refresh(){
 const enabled=f.messages_enabled.checked;
 const service=f.delivery;
 if(service)service.disabled=!enabled;
 f.messages_enabled.setCustomValidity(!enabled&&!f.calls_enabled.checked?'Выберите способ подтверждения':'');
 const warn=form.querySelector('#lookup-warning');
 if(warn)warn.hidden=!f.auto_confirm.checked;
 const value=message.value, preview=value.replaceAll('{code}','084261').replaceAll('{branch_name}',form.dataset.point);
 form.querySelector('#cost').textContent=enabled?(service?.checked?'Рассылка':'SMS'):'';
 form.querySelector('#length').textContent=preview.length+' / 1024';
 form.querySelector('#example').textContent=preview;
 message.setCustomValidity(!value.includes('{code}')?'Добавьте код':/[{}]/.test(preview)?'Неизвестный тег':preview.length>1024?'Сократите сообщение':'');
}
for (const b of form.querySelectorAll('[data-tag]')) b.onclick=()=>{
 message.setRangeText(b.dataset.tag,message.selectionStart,message.selectionEnd,'end');
 message.focus();refresh();
};
form.addEventListener('input',refresh);refresh();
})();
