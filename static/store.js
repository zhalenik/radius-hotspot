(()=>{
'use strict';
const $=s=>document.querySelector(s), all=s=>[...document.querySelectorAll(s)];
const rub=n=>n.toLocaleString('ru-RU')+' ₽';
const show=id=>{
 const d=document.getElementById(id);
 if(!d)return;
 for(const other of all('.shop dialog[open]'))if(other!==d)other.close();
 if(!d.open)d.showModal();
 d.scrollTop=0;
};
for(const b of all('[data-open]'))b.onclick=()=>show(b.dataset.open);
for(const b of all('[data-close]'))b.onclick=()=>b.closest('dialog').close();
for(const d of all('.shop dialog'))d.addEventListener('click',e=>{
 const r=d.getBoundingClientRect();
 if(e.target===d&&(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom))d.close();
});
const back=$('[data-back]');
if(back&&history.length>1&&document.referrer.startsWith(location.origin+'/desk/'))back.onclick=e=>{e.preventDefault();history.back()};
const params=new URLSearchParams(location.search);
async function request(op,data,signal){
 const res=await fetch('/desk/store/'+op+'/',{method:'POST',signal,body:new URLSearchParams(data),
   headers:{'X-CSRFToken':$('[name=csrfmiddlewaretoken]').value}});
 if(res.redirected||!res.headers.get('Content-Type')?.includes('application/json'))throw Error('Обновите страницу и повторите попытку.');
 const json=await res.json();
 if(!res.ok)throw Object.assign(Error(json.error||'Запрос не выполнен.'),{cart:json.cart});
 return json;
}
function make(tag,cls,text){
 const node=document.createElement(tag);node.className=cls;
 if(text!=null)node.textContent=text;
 return node;
}
if($('#cart-data')){
 const initial=JSON.parse($('#cart-data').textContent);
 const basket=$('#basket'),list=$('#cart-list'),error=$('#cart-alert');
 const actions=$('.cart-actions'),removeSelected=$('[data-cart=remove_selected]');
 let hideAlert;
 function clearAlert(){
  clearTimeout(hideAlert);
  error.textContent='';
 }
 function notify(message){
  clearAlert();
  error.textContent=message;
  hideAlert=setTimeout(clearAlert,4000);
 }
 basket.addEventListener('close',clearAlert);
 const add=all('[data-add]');
 let busy=false;
 function control(title,text,action,key,value){
  const b=make('button','sh-link',text);b.type='button';
  b.setAttribute('aria-label',title);b.onclick=()=>update(action,key,value);
  return b;
 }
 function render(cart){
  $('#cart-count').textContent=cart.count;
  $('#cart-next').hidden=!cart.valid;
  actions.hidden=$('.cart-summary').hidden=!cart.rows.length;
  removeSelected.disabled=!cart.rows.some(r=>r.selected);
  $('#cart-total').textContent=rub(cart.total);
  list.replaceChildren();
  if(!cart.rows.length)list.append(make('p','','В корзине пока нет устройств.'));
  for(const a of add){
   const item=cart.rows.find(r=>r.id===Number(a.dataset.add));
   const included=item&&item.qty>=item.stock;
   a.textContent=included?'В корзине':'В корзину';
   a.onclick=()=>included?show('basket'):update('add',a.dataset.add);
  }
  for(const r of cart.rows){
   const row=make('div','cart-item'),tick=make('input',''),photo=make('img','');
   row.dataset.item=r.id;
   tick.type='checkbox';tick.checked=r.selected;tick.setAttribute('aria-label','Выбрать '+r.title);
   tick.onchange=()=>update('select',r.id,tick.checked?1:0);
   if(r.model)photo.src='/desk/store/photo/'+r.id+'/';
   photo.alt='';
   const info=make('div','cart-info');
   info.append(make('b','',r.title),make('span','sh-model',rub(r.price)+' за шт.'));
   if(!r.valid)info.append(make('span','sh-error',r.stock?'Осталось '+r.stock+' шт.':'Нет в наличии'));
   const step=make('div','sh-step');
   const lower=Math.min(r.stock,r.qty-1);
   step.append(control('Уменьшить','−',lower?'quantity':'remove',r.id,lower),
       make('b','',r.qty),control('Увеличить','+','quantity',r.id,r.qty+1));
   const remove=control('Удалить '+r.title,'Удалить','remove',r.id);
   remove.classList.add('delete');
   row.append(tick,photo,info,step,make('strong','',rub(r.total)),remove);
   list.append(row);
  }
 }
 async function update(action,id='',value=''){
  if(busy)return;
  const focused=document.activeElement,wasOpen=basket.open;
  const label=list.contains(focused)?focused.getAttribute('aria-label'):null;
  const scroll=list.scrollTop;
  busy=true;
  clearAlert();
  $('#cart-form').inert=true;
  let message='';
  try{render(await request('cart',{action,id,value,cart:initial.basket}))}
  catch(e){if(e.cart)render(e.cart);message=e.message}
  finally{
   busy=false;
   $('#cart-form').inert=false;
   if(!wasOpen)show('basket');
   if(basket.open){
    list.scrollTop=wasOpen?scroll:0;
    if(label){
     const row=list.querySelector('[data-item="'+id+'"]');
     const button=row&&[...row.querySelectorAll('[aria-label]')].find(el=>el.getAttribute('aria-label')===label);
     (button||basket.querySelector('[data-close]')).focus({preventScroll:true});
    }else if(wasOpen&&actions.contains(focused)){
     (actions.hidden||focused.disabled?basket.querySelector('[data-close]'):focused).focus({preventScroll:true});
    }
    if(message)notify(message);
   }
  }
 }
 removeSelected.onclick=()=>update('remove_selected');
 $('[data-cart=clear]').onclick=()=>update('clear');
 render(initial);
 if(params.has('cart'))show('basket');
 else if(/^[0-9]{1,12}$/.test(params.get('product')))show('item-'+params.get('product'));
}
const form=$('#checkout');
if(form){
 const f=form.elements,status=$('#quote-status'),retry=$('#retry'),pay=$('#pay');
 let timer,active,cityKey='';
 const service=()=>form.querySelector('[name=carrier]:checked');
 function reset(){
  clearTimeout(timer);active?.abort();f.token.value='';pay.disabled=true;retry.hidden=true;
  $('#total').textContent=rub(Number($('#total').dataset.goods));$('#cost').textContent='—';
  $('#payment').close();status.textContent='';status.className='';
 }
 function schedule(delay=0){
  reset();
  const carrier=service();
  if(!carrier)return;
  const pickupOnly=carrier.dataset.pickup==='1', consent=carrier.dataset.phone==='1';
  $('#courier').hidden=pickupOnly;
  if(pickupOnly)f.kind.value='pickup';
  const pickup=f.kind.value==='pickup';
  $('#demo').hidden=carrier.dataset.demo!=='1';
  $('#offices').hidden=!pickup;f.office.required=pickup;
  $('#street').hidden=pickup;f.street.required=!pickup;
  $('#phone-consent').hidden=!consent;f.allow_phone.required=consent;
  const city=f.city.value.trim(), key=JSON.stringify([carrier.value,city]);
  if(cityKey!==key){
   cityKey='';
   f.office.replaceChildren(new Option(city?'Выберите пункт выдачи':'Сначала укажите город',''));
   $('#address').textContent='';
  }
  if(city.length<2)return;
  const ctl=active=new AbortController();
  timer=setTimeout(async()=>{
   try{
    if(pickup&&cityKey!==key){
     status.textContent='Ищем пункты выдачи…';
     const result=await request('offices',{city,carrier:carrier.value},ctl.signal);
     if(ctl.signal.aborted)return;
     status.textContent='';
     if(!result.offices.length)throw Error('В этом городе нет пунктов выдачи. Выберите другую службу или курьера.');
     cityKey=key;
     for(const o of result.offices)f.office.add(new Option(o.address,o.code));
    }
    const destination=pickup?f.office.value:f.street.value.trim();
    const label=pickup&&destination?f.office.selectedOptions[0].textContent:'';
    $('#address').textContent=label.length>Math.floor((f.office.clientWidth-48)/9)?label:'';
    if(!destination||(!pickup&&destination.length<3))return;
    if(consent&&(!f.allow_phone.checked||!f.phone.value)){status.textContent='Укажите номер получателя и разрешите его передачу.';return}
    status.textContent='Рассчитываем доставку…';
    const result=await request('quote',{city,snapshot:form.dataset.snapshot,carrier:carrier.value,kind:f.kind.value,destination,
       phone:consent?f.phone.value:'',allow_phone:consent&&f.allow_phone.checked?'1':'0'},ctl.signal);
    if(ctl.signal.aborted)return;
    if(result.goods!==Number($('#total').dataset.goods))throw Error('Стоимость изменилась. Обновите страницу.');
    const range=result.days_min===result.days_max?result.days_min:result.days_min+'–'+result.days_max;
    status.textContent=rub(result.price)+' · '+range+' д. после отправки';
    $('#total').textContent=$('#pay-total').textContent=rub(result.total);$('#cost').textContent=rub(result.price);
    f.token.value=result.token;pay.disabled=false;
   }catch(e){if(ctl.signal.aborted)return;status.textContent=e.message;status.className='sh-error';retry.hidden=false}
  },delay);
 }
 for(const name of ['office','carrier','kind','allow_phone'])for(const field of all('[name='+name+']'))field.onchange=()=>schedule();
 for(const input of [f.city,f.street])input.oninput=()=>schedule(560);
 f.phone.oninput=()=>{if(service()?.dataset.phone==='1')schedule(450)};
 retry.onclick=()=>schedule();schedule();
 form.onsubmit=e=>{
  if(!f.token.value||e.submitter?.value!=='simulate'||!$('#payment').open){
   e.preventDefault();if(f.token.value)show('payment');return;
  }
  if(form.dataset.sending)e.preventDefault();
  form.dataset.sending='1';
 };
}
const orders=$('[data-list]');
if(orders){
 const content=$('#order-content');let version=0;
 async function detail(id){
  if(!/^[0-9]{1,14}$/.test(id))return;
  const current=++version;
  content.textContent='Загружаем заказ…';show('order');
  try{
   const res=await fetch(orders.dataset.list+id+'/');
   if(!res.ok||res.redirected)throw Error();
   const html=await res.text();if(current===version)content.innerHTML=html;
  }catch{if(current===version)content.textContent='Заказ недоступен. Обновите страницу.'}
 }
 for(const b of all('[data-order]'))b.onclick=()=>detail(b.dataset.order);
 if(params.has('open')){
  detail(params.get('open'));params.delete('open');
  history.replaceState(null,'',location.pathname+(params.size?'?'+params:''));
 }
}
})();
