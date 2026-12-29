(()=>{
  const $=id=>document.getElementById(id), status=$('af-push-status');
  const enabled=$('af-push-enable'), test=$('af-push-test'), disable=$('af-push-disable');
  if(!enabled)return;
  const choices=[...document.querySelectorAll('[name="push-group"]')];
  const supports=!!(window.isSecureContext&&navigator.serviceWorker&&window.PushManager&&window.Notification);
  let local=null,deviceID=null,config={devices:[],publicKey:null},busy=false;
  const msg=t=>status.textContent=t;
  const raw=s=>Uint8Array.from(atob(s.replace(/-/g,'+').replace(/_/g,'/')+'='.repeat((4-s.length%4)%4)),c=>c.charCodeAt(0));
  async function hash(endpoint){let digest=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(endpoint));return [...new Uint8Array(digest)].map(n=>n.toString(16).padStart(2,'0')).join('').slice(0,32)}
  async function reg(){
    // Bound wait: browsers can refuse registration or run without a service worker.
    const r=await navigator.serviceWorker.register('/sw.js');
    await r.update().catch(()=>{});
    return Promise.race([navigator.serviceWorker.ready,new Promise((_,reject)=>setTimeout(()=>reject(Error('Service worker ainda não disponível. Reabra o app.')),12000))]);
  }
  async function scan(){
    local=await (await reg()).pushManager.getSubscription();
    deviceID=local?await hash(local.endpoint):null;
  }
  function render(){
    const active=config.devices.find(d=>d.id===deviceID);
    window.afPushActive=!!active&&!!local&&Notification.permission==='granted';
    $('af-push-badge').textContent=!supports?'Indisponível':window.afPushActive?'Ativo neste dispositivo':'Desativado';
    enabled.textContent=window.afPushActive?'Salvar preferências':'Ativar neste dispositivo';
    enabled.disabled=busy||!supports;test.disabled=busy||!window.afPushActive;disable.disabled=busy||!local;
    const list=$('af-push-devices');list.replaceChildren();
    config.devices.forEach(d=>{
      const row=document.createElement('div');row.className='ac-row';
      const label=document.createElement('span');label.textContent=(d.id===deviceID?'Este dispositivo':'Outro dispositivo')+' · '+new Date(d.createdAt).toLocaleDateString('pt-BR');
      const b=document.createElement('button');b.type='button';b.className='ac-secondary';b.textContent='Revogar';b.disabled=busy;
      b.onclick=()=>run(async()=>{if(!confirm('Revogar as notificações deste dispositivo?'))return;config=await cloudPost('/api/push/remove',{id:d.id});if(d.id===deviceID&&local){await local.unsubscribe();local=null;deviceID=null}msg('Dispositivo revogado.')});
      row.append(label,b);list.append(row);
    });
  }
  async function run(fn){if(busy)return;busy=true;render();try{await fn()}catch(e){msg(e.message||'Não foi possível completar a operação.')}finally{busy=false;render()}}
  async function fetchConfig(){const r=await fetch('/api/push/config',{cache:'no-store'});if(!r.ok)throw Error('Entre novamente para configurar notificações.');config=await r.json()}
  async function load(){await fetchConfig();if(supports)await scan();const old=config.devices.find(x=>x.id===deviceID);if(old)choices.forEach(c=>c.checked=old.groups.includes(c.value));render()}
  enabled.onclick=async()=>{
    // Notification prompt must be triggered by the explicit user click.
    if(busy||!supports)return;
    let permission=Notification.permission;
    if(permission==='default'){try{permission=await Notification.requestPermission()}catch{msg('Não foi possível pedir autorização.');return}}
    if(permission!=='granted'){msg('Permissão não concedida. Verifique as permissões do Chrome.');return}
    await run(async()=>{
      const g=choices.filter(c=>c.checked).map(c=>c.value);if(!g.length)throw Error('Selecione pelo menos uma categoria.');
      if(!config.publicKey)config=await cloudPost('/api/push/init',{});
      const registration=await reg();local=await registration.pushManager.getSubscription();
      // Existing registration may belong to an obsolete VAPID key after an admin restore.
      if(local&&local.options.applicationServerKey){const a=new Uint8Array(local.options.applicationServerKey),b=raw(config.publicKey);if(a.length!==b.length||a.some((v,i)=>v!==b[i])){await local.unsubscribe();local=null}}
      if(!local)local=await registration.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:raw(config.publicKey)});
      const json=local.toJSON();deviceID=await hash(json.endpoint);
      config=await cloudPost('/api/push/register',{subscription:{endpoint:json.endpoint,keys:json.keys},groups:g});
      msg('Notificações ativadas neste dispositivo. Envie um teste para confirmar.');
    });
  };
  test.onclick=()=>run(async()=>{const r=await cloudPost('/api/push/test',{id:deviceID});msg(r.delivery==='accepted'?'Teste aceito pelo serviço push. Confira a notificação no celular.':r.delivery==='expired'?'Assinatura expirada. Ative novamente as notificações.':'Falha na entrega. Tente mais tarde.');if(r.delivery==='expired'){await local?.unsubscribe();local=null;deviceID=null;await fetchConfig()}});
  async function removeLocal(){if(!local)return;if(deviceID)config=await cloudPost('/api/push/remove',{id:deviceID});await local.unsubscribe();local=null;deviceID=null;window.afPushActive=false}
  disable.onclick=()=>run(async()=>{await removeLocal();msg('Notificações desativadas.')});
  window.afPushLogout=async()=>{try{await removeLocal()}catch{}};
  // Notification click can navigate a live client to a hash without a full reload.
  const openAlerts=()=>{if(location.hash==='#p=alertas'&&typeof setPage==='function')setPage('alertas')};
  window.addEventListener('hashchange',openAlerts);openAlerts();
  navigator.serviceWorker?.addEventListener('message',e=>{if(e.data?.type==='af-open-alerts'&&typeof setPage==='function')setPage('alertas')});
  if(supports){load().catch(e=>{msg(e.message);render()})}else{msg('Web Push indisponível neste navegador. Use Chrome no Android.');render()}
})();
