(()=>{
const $=id=>document.getElementById(id), E=(tag,cls,text)=>{let e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e};
const names={'bitcoin':'BTC','ethereum':'ETH','solana':'SOL','binancecoin':'BNB','pendle':'PENDLE','internet-computer':'ICP','chainlink':'LINK','aave':'AAVE','lido-dao':'LDO'};
const kinds={price_above:'Preço ≥',price_below:'Preço ≤',change_above:'Variação 24h ≥',change_below:'Variação 24h ≤'};
for(const [id,name] of Object.entries(names)){let o=E('option','',name);o.value=id;$('ac-coin').append(o)}
let state=window.__DADOS?.alertCenter||{events:[],rules:[],financial:true,lastCheck:null,lastState:'never'},busy=false,telegram=false,seen=new Set(state.events.map(e=>e.id)),checked=false;
function status(s){$('ac-status').textContent=s}
function row(title,detail,sub,cls){let r=E('div','ac-row '+(cls||'')),t=E('div','ac-row-text');t.append(E('strong','',title),E('small','ac-sensitive',detail),E('small','',sub));r.append(t);return r}
function button(t,fn){let b=E('button','ac-secondary',t);b.type='button';b.disabled=busy;b.addEventListener('click',()=>Promise.resolve(fn()).catch(()=>{}));return b}
function render(){
 const unread=state.events.filter(e=>!e.read).length;
 $('ac-unread').textContent=unread;$('ac-count').textContent=unread+' não lidos';$('ac-active').textContent=state.rules.filter(r=>r.enabled).length;
 $('ac-last').textContent=state.lastCheck?new Date(state.lastCheck).toLocaleString('pt-BR'):'Ainda não consultado';
 $('ac-coverage').textContent=({never:'Pendente',ok:'Consulta concluída',partial:'Cobertura parcial',unavailable:'Dados indisponíveis'})[state.lastState]||'';
 $('ac-financial').checked=state.financial;$('ac-financial').disabled=busy;$('ac-all').disabled=busy||!unread;$('ac-check').disabled=busy;
 $('ac-telegram').textContent=telegram?'Telegram configurado · aviso genérico':'Telegram não configurado';
 $('ac-aave').textContent=(window.__DADOS?.crypto?.wallets||[]).filter(w=>w.aave&&w.healthThreshold!=null).length+' carteira(s) com limite definido';
 const ev=$('ac-events');ev.replaceChildren();const events=state.events.filter(e=>!$('ac-only').checked||!e.read);
 for(const e of events){let r=row(e.title,e.detail,new Date(e.at).toLocaleString('pt-BR')+' · '+(e.active?'Último disparo sem recuperação observada':'Recuperado ou desativado')+(e.read?' · Lido':''),e.severity==='critical'?'ac-critical':!e.read?'ac-highlight':'');r.append(button(e.read?'Não lido':'Marcar lido',()=>edit({action:'read',id:e.id,read:!e.read})));ev.append(r)}
 if(!events.length)ev.append(E('p','ac-empty','Nenhum alerta nesta lista.'));
 const rules=$('ac-rules');rules.replaceChildren();for(const r of state.rules){const unit=r.kind.startsWith('price')?' USD':'%';let item=row(names[r.coin]||r.coin,kinds[r.kind]+' '+r.threshold+unit,r.enabled?'Ativa':'Pausada');item.append(button(r.enabled?'Pausar':'Ativar',()=>edit({action:'toggle',id:r.id,enabled:!r.enabled})),button('Excluir',()=>{if(confirm('Excluir esta regra? O histórico será mantido.'))edit({action:'delete',id:r.id})}));rules.append(item)}
 if(!state.rules.length)rules.append(E('p','ac-empty','Nenhuma regra de mercado criada.'));
 $('ac-notify').disabled=!('Notification' in window)||Notification.permission==='granted';
 $('ac-notify').textContent=!('Notification' in window)?'Navegador sem notificações':Notification.permission==='granted'?'Notificações autorizadas':'Ativar notificações do navegador';
}
function accept(result,notify){if(!result.alertCenter)return;state=result.alertCenter;telegram=!!result.telegramConfigured;if(window.__DADOS)window.__DADOS.alertCenter=state;
 const fresh=state.events.filter(e=>!seen.has(e.id)&&!e.read);for(const e of state.events)seen.add(e.id);
 if(notify&&fresh.length&&!window.afPushActive&&'Notification' in window&&Notification.permission==='granted'){try{new Notification('Assistente Financeiro',{body:fresh.length+' novo(s) alerta(s). Abra a central para conferir.',tag:'af-intelligent-alerts'})}catch{}}
 render()}
async function edit(body){if(busy)return;busy=true;render();try{accept(await cloudPost('/api/alert-center/settings',body),false);status('Configuração salva.');if(body.action==='add')$('ac-form').reset()}catch(e){status(e.message);throw e}finally{busy=false;render()}}
async function check(manual=false){if(busy||(!manual&&(document.hidden||document.activeElement?.matches('input,textarea,select'))))return;busy=true;render();try{const response=await fetch('/api/alert-center/check',{method:'POST',headers:{'Content-Type':'application/json','X-AF-Request':'1'},body:'{}'});if(response.status===401){status('Sessão expirada · entre novamente para monitorar.');return}if(!response.ok){const error=await response.json().catch(()=>({}));throw Error(error.error||'Verificação indisponível.')}const r=await response.json();accept(r,true);checked=true;status(r.delivery==='failed'?'Alertas salvos; falha na entrega Telegram.':r.skipped?'Consulta recente; sem nova chamada ao provedor.':'Verificação concluída.')}catch(e){status(e.message)}finally{busy=false;render()}}
$('ac-check').onclick=()=>check(true);$('ac-only').onchange=render;$('ac-all').onclick=()=>edit({action:'read',id:'all',read:true}).catch(()=>{});
$('ac-financial').onchange=e=>edit({action:'financial',enabled:e.target.checked}).catch(()=>{});
$('ac-kind').onchange=()=>{$('ac-unit').textContent=$('ac-kind').value.startsWith('price')?'(USD)':'(%)'};
$('ac-form').onsubmit=async e=>{e.preventDefault();try{await edit({action:'add',coin:$('ac-coin').value,kind:$('ac-kind').value,threshold:Number($('ac-threshold').value)});$('ac-kind').onchange()}catch{}};
$('ac-notify').onclick=async()=>{try{await Notification.requestPermission()}catch{}render()};
window.addEventListener('af-data',()=>{if(window.__DADOS?.alertCenter&&!busy){state=window.__DADOS.alertCenter;render()}});
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&!checked)check()});
setTimeout(()=>check(),8000);setInterval(()=>check(),300000);render();
})();
