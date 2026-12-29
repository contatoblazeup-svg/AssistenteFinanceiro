/* PWA privado: nunca armazenar HTML, transações ou respostas de API para uso offline. */
self.addEventListener('install',event=>event.waitUntil(self.skipWaiting()));
self.addEventListener('activate',event=>event.waitUntil(self.clients.claim()));
self.addEventListener('fetch',event=>{
  const url=new URL(event.request.url);
  if(url.origin!==self.location.origin||event.request.method!=='GET')return;
  event.respondWith(fetch(event.request,{cache:'no-store'}));
});

/* Notifications use only generic payloads; no private financial content in lock screen. */
self.addEventListener('push',event=>{
  let data={};try{data=event.data?.json()||{}}catch{}
  const test=data.test===true, n=Number.isInteger(data.count)?Math.max(1,Math.min(250,data.count)):1;
  event.waitUntil(self.registration.showNotification('Assistente Financeiro',{
    body:test?'Notificação de teste recebida.':(n===1?'Você tem um novo alerta.':n+' novos alertas.'),
    icon:'/icons/icon-192.png',badge:'/icons/icon-192.png',tag:test?'af-push-test':'af-push-alert',data:{route:'alertas'}
  }));
});
self.addEventListener('notificationclick',event=>{
  event.notification.close();
  const url=new URL('/#p=alertas',self.location.origin).href;
  event.waitUntil((async()=>{
    const windows=await self.clients.matchAll({type:'window',includeUncontrolled:true});
    const target=windows.find(c=>new URL(c.url).origin===self.location.origin);
    if(target){await target.navigate(url);await target.focus();target.postMessage({type:'af-open-alerts'});}
    else await self.clients.openWindow(url);
  })());
});
