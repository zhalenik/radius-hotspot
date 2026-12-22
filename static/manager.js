(() => {
 'use strict';
 const scope='/desk/fulfillment/';
 const panel=document.querySelector('[data-manager-app]');
 const standalone=window.matchMedia('(display-mode: standalone)').matches||navigator.standalone;
 const ios=/iPad|iPhone|iPod/.test(navigator.userAgent)||
   (navigator.platform==='MacIntel'&&navigator.maxTouchPoints>1);
 const registration='serviceWorker' in navigator&&window.isSecureContext
   ? navigator.serviceWorker.register(scope+'sw.js',{scope,updateViaCache:'none'}).catch(()=>null)
   : Promise.resolve(null);
 if(!panel)return;

 const install=panel.querySelector('[data-install-app]');
 const option=panel.querySelector('[data-install-option]');
 const help=panel.querySelector('#app-install-help');
 let promptEvent;
 option.hidden=!!standalone;
 help.querySelector('[data-ios-help]').hidden=!ios;
 help.querySelector('[data-browser-help]').hidden=ios;
 function showHelp(visible){
   help.hidden=!visible;
   install.setAttribute('aria-expanded',String(visible));
 }
 window.addEventListener('beforeinstallprompt',event=>{
   event.preventDefault();
   promptEvent=event;
   showHelp(false);
 });
 window.addEventListener('appinstalled',()=>{option.hidden=true;promptEvent=null});
 install.addEventListener('click',async()=>{
   if(!promptEvent){showHelp(help.hidden);return}
   const event=promptEvent;
   promptEvent=null;
   try{await event.prompt()}catch{showHelp(true)}
 });

 const toggle=panel.querySelector('[data-toggle-push]');
 const state=panel.querySelector('[data-push-state]');
 const key=panel.dataset.publicKey;
 const keys=new Set(JSON.parse(panel.querySelector('#manager-device-keys').textContent)||[]);
 let manager,active=null;
 const denied='Уведомления запрещены. Разрешите их в настройках устройства или браузера.';
 function render(message){
   state.textContent=message;
   toggle.textContent=active?'Отключить':'Включить';
   toggle.disabled=!manager||(!active&&(!key||Notification.permission==='denied'));
 }
 function applicationKey(){
   const base64=key.replace(/-/g,'+').replace(/_/g,'/');
   const padded=base64+'='.repeat((4-base64.length%4)%4);
   return Uint8Array.from(atob(padded),c=>c.charCodeAt(0));
 }
 async function registeredHere(subscription){
   if(!subscription||!keys.size)return false;
   const hash=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(subscription.endpoint));
   return keys.has(Array.from(new Uint8Array(hash),b=>b.toString(16).padStart(2,'0')).join(''));
 }
 async function initialize(){
   if(ios&&!standalone){
     render('Установите приложение и откройте его с экрана «Домой».');
     return;
   }
   if(!('PushManager' in window&&'Notification' in window)){
     render('Этот браузер не поддерживает Push-уведомления.');
     return;
   }
   const sw=await registration;
   if(!sw||!sw.pushManager){
     render('Не удалось подключить уведомления. Обновите страницу.');
     return;
   }
   const ready=await navigator.serviceWorker.ready;
   const subscription=await ready.pushManager.getSubscription();
   if(panel.dataset.pushEnabled==='1'&&await registeredHere(subscription))active=subscription;
   manager=ready.pushManager;
   if(Notification.permission==='denied')render(denied);
   else if(!key)render('Сервис уведомлений пока не настроен.');
   else if(active)render('Включены на этом устройстве.');
   else render('Получайте уведомления о заказах и обращениях на этом устройстве.');
 }
 async function update(data){
   const csrf=document.querySelector('input[name=csrfmiddlewaretoken]')?.value;
   if(!csrf)throw Error('Missing CSRF token');
   const res=await fetch(scope+'push/',{
     method:'POST',credentials:'same-origin',redirect:'error',
     headers:{'Content-Type':'application/json','X-CSRFToken':csrf},
     body:JSON.stringify(data)
   });
   if(!res.ok||!(await res.json()).ok)throw Error('Subscription rejected');
 }
 toggle.addEventListener('click',async()=>{
   toggle.disabled=true;
   let created;
   try{
     if(active){
       await update({action:'unsubscribe',endpoint:active.endpoint});
       await active.unsubscribe().catch(()=>false);
       active=null;
       render('Отключены на этом устройстве.');
       return;
     }
     if(Notification.permission!=='granted'&&await Notification.requestPermission()!=='granted'){
       render(Notification.permission==='denied'?denied:'Чтобы получать уведомления, дайте разрешение в браузере.');
       return;
     }
     const previous=await manager.getSubscription();
     const subscription=previous||await manager.subscribe({userVisibleOnly:true,applicationServerKey:applicationKey()});
     if(!previous)created=subscription;
     await update({action:'subscribe',subscription:subscription.toJSON()});
     active=subscription;
     render('Включены на этом устройстве.');
   }catch{
     if(created)await created.unsubscribe().catch(()=>false);
     render(Notification.permission==='denied'?denied:'Не удалось сохранить подписку. Проверьте подключение и повторите попытку.');
   }
 });
 initialize().catch(()=>render('Не удалось проверить подписку. Обновите страницу.'));
})();
