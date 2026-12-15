const timer=document.querySelector('#timer'),form=timer.closest('form');
let stopped=false;
form.addEventListener('submit',()=>{stopped=true});
async function check(){
  if(stopped)return;
  try{
    const body=new FormData(form);body.append('poll','1');
    const res=await fetch('/join/',{method:'POST',body,signal:AbortSignal.timeout(6000)});
    if(!res.ok)return;
    const state=await res.json();
    if(stopped)return;
    if(!state.waiting){form.requestSubmit();return}
    timer.textContent=state.left?'Осталось '+state.left+' с':'Время истекло. Выберите способ заново.';
    if(!state.left)return;
  }catch{}
  setTimeout(check,2500);
}
setTimeout(check,2000);
