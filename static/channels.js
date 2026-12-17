const form=document.querySelector('#channels'), f=form.elements, message=f.template;
function refresh(){
  if(f.connection){
    const link=f.connection.selectedOptions[0].dataset;
    f.delivery.options[1].disabled=link.delivery!=='1';
    f.auto_confirm.disabled=link.lookup!=='1';
    f.only_clients.disabled=f.auto_confirm.disabled;
    if(f.auto_confirm.disabled){f.auto_confirm.checked=false;f.only_clients.checked=false}
    if(f.delivery.value==='service'&&f.delivery.options[1].disabled){f.delivery.value='sms';f.messages_enabled.checked=false}
  }
  const value=message.value, preview=value.replaceAll('{code}','084261').replaceAll('{branch_name}',form.dataset.point);
  document.querySelector('#cost').textContent=f.delivery.value==='sms'?'· SMS тарифицируется':'· через сервис рассылки';
  document.querySelector('#length').textContent=preview.length+' / 1024';
  document.querySelector('#example').textContent=preview;
  message.setCustomValidity(!value.includes('{code}')?'Добавьте код':/[{}]/.test(preview)?'Неизвестный тег':preview.length>1024?'Сократите сообщение':'');
}
for (const b of form.querySelectorAll('[data-tag]')) b.onclick=()=>{
  message.setRangeText(b.dataset.tag,message.selectionStart,message.selectionEnd,'end');
  message.focus();refresh();
};
form.addEventListener('input',refresh);refresh();
