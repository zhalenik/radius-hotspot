for(const form of document.querySelectorAll('.command'))form.onsubmit=async e=>{
 e.preventDefault();
 const card=form.closest('.point'),output=card.querySelector('output'),button=form.querySelector('button');
 const url=form.getAttribute('action');
 async function request(target,options={}){
  const res=await fetch(target,{cache:'no-store',...options});
  if(res.redirected||res.status===403)throw Error('Сеанс истёк. Обновите страницу и войдите снова.');
  if(!res.headers.get('content-type')?.includes('application/json'))throw Error('Ошибка сервера · '+res.status);
  const data=await res.json();
  if(!res.ok)throw Error(data.error||'Ошибка запроса · '+res.status);
  return data;
 }
 button.dataset.busy='1';button.disabled=true;output.textContent='Измеряем скорость…';
 try{
  const job=await request(url,{method:'POST',body:new FormData(form)});
  for(let i=0;i<60;i++){
   await new Promise(resolve=>setTimeout(resolve,1500));
   const status=await request(url+'status/?id='+encodeURIComponent(job.id));
   if(!status.done)continue;
   output.textContent=status.result;
   if(status.ok&&status.speed!=null){
    card.querySelector('.speed').textContent=Number(status.speed).toLocaleString('ru-RU')+' Мбит/с';
    output.textContent='Измерено '+status.measured;
   }
   return;
  }
  output.textContent='Измерение ещё выполняется. Обновите страницу через минуту.';
 }catch(error){output.textContent=error instanceof TypeError?'Нет связи с сервером. Повторите попытку.':error.message}
 finally{delete button.dataset.busy;button.disabled=false}
};
