for(const form of document.querySelectorAll('.command'))form.onsubmit=async e=>{
 e.preventDefault();
 const card=form.closest('.point'),output=card.querySelector('output'),button=form.querySelector('button');
 button.dataset.busy='1';button.disabled=true;output.textContent='Выполняем команду…';
 try{
  const req=await fetch(form.action,{method:'POST',body:new FormData(form)});
  const job=await req.json();
  if(!job.id){output.textContent=job.error;return}
  for(let i=0;i<35;i++){
   await new Promise(resolve=>setTimeout(resolve,1500));
   const status=await (await fetch(form.action+'status/?id='+job.id)).json();
   if(!status.done)continue;
   output.textContent=status.result;
   if(status.ok){
    if(status.speed)card.querySelector('.speed').textContent=status.speed+' Мбит/с';
    if(status.wifi)card.querySelector('.wifi').textContent=status.wifi;
   }
   return;
  }
  output.textContent='Обновите страницу для проверки результата.';
 }catch{output.textContent='Нет связи с сервером.'}
 finally{delete button.dataset.busy;button.disabled=false}
};
