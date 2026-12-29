(()=>{
  'use strict';
  const $=id=>document.getElementById(id);
  if(!$('cw-refresh'))return;
  const list=[
    ['bitcoin','BTC','Bitcoin'],['ethereum','ETH','Ethereum'],['solana','SOL','Solana'],
    ['binancecoin','BNB','BNB'],['pendle','PENDLE','Pendle'],['internet-computer','ICP','Internet Computer'],
    ['chainlink','LINK','Chainlink'],['aave','AAVE','Aave'],['lido-dao','LDO','Lido DAO']
  ];
  const assets=new Map(list.map(([id,symbol,name])=>[id,{symbol,name}]));
  const networks={eth:'Ethereum',arbitrum:'Arbitrum',base:'Base',optimism:'Optimism',polygon_pos:'Polygon',bsc:'BNB Chain',avax:'Avalanche',solana:'Solana'};
  const stateText={ok:'Atualizado',partial:'Cobertura parcial',unavailable:'Indisponível',unconfigured:'Configuração pendente',disabled:'Desativado'};
  const E=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e};
  const finite=x=>typeof x==='number'&&Number.isFinite(x);
  const fmt=(x,c='USD')=>finite(x)?new Intl.NumberFormat('pt-BR',{style:'currency',currency:c,maximumFractionDigits:x>0&&x<.01?6:2}).format(x):'—';
  const qty=x=>finite(x)?x.toLocaleString('pt-BR',{maximumSignificantDigits:12}):'—';
  const pct=x=>finite(x)?(x>0?'+':'')+x.toLocaleString('pt-BR',{maximumFractionDigits:2})+'%':'—';
  const stamp=x=>{if(!x)return '';const d=new Date(x);return Number.isFinite(d.getTime())?d.toLocaleString('pt-BR'):''};
  const value=(x,c)=>E('span','cw-money cw-value',fmt(x,c));
  const empty=(box,text)=>box.append(E('p','cw-empty',text));
  const settings0=window.__DADOS?.crypto;
  let settings={holdings:Array.isArray(settings0?.holdings)?settings0.holdings:[],wallets:Array.isArray(settings0?.wallets)?settings0.wallets:[],autoWatch:settings0?.autoWatch===true},snapshot=null,busy=false;
  let lastQuote=0,lastWatch=0,lastRequest=0,walletStamp='',quotaDay='',quotaCount=0;
  const alertsSeen=new Set(),QUOTE_MS=120000,WALLET_MS=300000,MIN_MANUAL_MS=30000,DAILY_AUTO_LIMIT=240;
  const visible=()=>document.body.dataset.pg==='crypto'&&!document.hidden;
  const colors=['#a395ff','#59d6ad','#63a0fd','#f3ba75','#c58be6','#59bfcf','#e8949e','#9bb3fa','#b3cf7f'];
  const status=(msg,mode='')=>{$('cw-status').textContent=msg;$('cw-live-dot').className='cw-dot '+mode};
  function asset(id,price){return {symbol:price?.symbol||assets.get(id)?.symbol||id,name:price?.name||assets.get(id)?.name||id}}
  function rowTitle(title,desc){const e=E('div','cw-asset');e.append(E('b','',title));if(desc)e.append(E('small','',desc));return e}
  function readQty(v){let s=String(v).trim();if(!/^\d+(?:[.,]\d+)?$/.test(s))throw Error('Use uma quantidade positiva, sem separadores de milhares.');const n=Number(s.replace(',','.'));if(!finite(n)||n<=0||n>1e18)throw Error('Quantidade inválida.');return n}
  function checkId(v){const s=String(v).trim().toLowerCase();if(!/^[a-z0-9][a-z0-9-]{0,79}$/.test(s))throw Error('Informe um Coin ID válido.');return s}
  function button(label,handler){const b=E('button','cw-remove',label);b.type='button';b.addEventListener('click',handler);return b}
  function table(headers,rows){const wrap=E('div','cw-scroll'),t=E('table','cw-table'),head=E('thead'),tr=E('tr'),body=E('tbody');for(const h of headers){const th=E('th','',h);th.scope='col';tr.append(th)}head.append(tr);t.append(head);for(const cells of rows){const r=E('tr');for(const cell of cells){const td=E('td');if(cell instanceof Node)td.append(cell);else td.textContent=String(cell??'—');r.append(td)}body.append(r)}t.append(body);wrap.append(t);return wrap}
  function privateValue(text){return E('span','cw-value',text)}
  function prices(){return new Map((snapshot?.quotes?.rows||[]).map(p=>[p.id,p]))}
  function portfolio(){const map=prices();return settings.holdings.map(h=>{const p=map.get(h.id),meta=asset(h.id,p);return {...h,...meta,usd:finite(p?.usd)?h.quantity*p.usd:null}})}
  function knownSum(rows,key){const known=rows.filter(r=>finite(r?.[key]));return {n:known.length,total:known.length?known.reduce((s,r)=>s+r[key],0):null}}
  function metric(root,title,num,c,note){const box=E('section','card cw-metric');box.append(E('span','cw-note',title),E('strong','cw-value',fmt(num,c)),E('p','cw-note',note));root.append(box)}
  function renderSummary(){const root=$('cw-summary');root.replaceChildren();const h=portfolio(),pv=knownSum(h,'usd');
    const walletRows=(snapshot?.watchers||[]).map(x=>x.wallet);const wv=knownSum(walletRows,'totalUsd');
    const defiRows=(snapshot?.watchers||[]).flatMap(x=>x.aave?.markets||[]);const dv=knownSum(defiRows,'netWorthUsd');
    metric(root,'Carteira manual',pv.total,'USD',h.length?pv.n+' de '+h.length+' posições com preço em USD':'Sem posições manuais');
    metric(root,'Saldos on-chain',wv.total,'USD',settings.wallets.length?wv.n+' de '+settings.wallets.length+' carteiras com valor; veja cobertura':'Nenhuma carteira cadastrada');
    metric(root,'Aave V3 · patrimônio líquido',dv.total,'USD',dv.n?dv.n+' mercados com valor informado; não somado à carteira':'Nenhum mercado com valor informado');
  }
  function renderPrices(){const root=$('cw-prices');root.replaceChildren();const map=prices(),ids=[...new Set([...list.map(x=>x[0]),...settings.holdings.map(h=>h.id)])];
    for(const id of ids){const p=map.get(id),a=asset(id,p),box=E('article','cw-quote'),top=E('div','cw-quote-head'),name=E('div','cw-quote-name');name.append(E('b','',a.symbol),E('small','',a.name));const mark=E('span','cw-mark',a.symbol.slice(0,6).toUpperCase());mark.dataset.coin=id;top.append(mark,name);
      const foot=E('div','cw-quote-foot');foot.append(E('span','cw-change '+(finite(p?.change24h)?p.change24h>0?'cw-pos':p.change24h<0?'cw-neg':'':''),pct(p?.change24h)));
      box.append(top,E('span','cw-quote-price',fmt(p?.usd)),foot);
      if(finite(p?.updatedAt)){const updated=stamp(p.updatedAt*1000);if(updated){box.title='Preço recebido: '+updated;box.append(E('small','cw-note','Dados: '+updated))}}root.append(box)}
  }
  function renderHoldings(){const root=$('cw-holdings'),alloc=$('cw-allocation');root.replaceChildren();alloc.replaceChildren();const rows=portfolio();
    if(!rows.length){empty(root,'Sua carteira está vazia. Adicione as posições que deseja acompanhar.');empty(alloc,'A alocação aparece após salvar posições e atualizar as cotações.');return}
    const known=knownSum(rows,'usd');
    for(const r of rows){const row=E('div','cw-row'),title=rowTitle(r.symbol,qty(r.quantity)+' unidades');title.lastChild.classList.add('cw-value');row.append(title,value(r.usd,'USD'),button('Remover',()=>save({...settings,holdings:settings.holdings.filter(h=>h.id!==r.id)})));root.append(row)}
    if(!finite(known.total)||known.total<=0){empty(alloc,'Não há preços em USD suficientes para calcular a distribuição.');return}
    const ring=E('div','cw-ring cw-value'),inner=E('div','cw-ring-inner'),segments=[];let start=0;
    inner.append(E('strong','',String(known.n)),E('small','','ativos'));ring.append(inner);
    alloc.append(ring);
    rows.filter(x=>finite(x.usd)).sort((a,b)=>b.usd-a.usd).forEach((r,i)=>{const part=Math.max(0,Math.min(100,r.usd/known.total*100)),row=E('div','cw-row'),track=E('div','cw-track'),fill=E('i','cw-fill'),color=colors[i%colors.length];fill.style.width=part+'%';fill.style.background=color;segments.push(color+' '+start+'% '+(start+part)+'%');start+=part;track.append(fill);row.append(rowTitle(r.symbol,fmt(r.usd)),privateValue(part.toLocaleString('pt-BR',{maximumFractionDigits:1})+'%'),E('span'),track);row.firstChild.lastChild.classList.add('cw-value');alloc.append(row)});
    if(segments.length)ring.style.background='conic-gradient('+segments.join(',')+')';
    if(known.n<rows.length)alloc.append(E('p','cw-note','Alocação parcial: '+known.n+' de '+rows.length+' posições têm preço em USD.'));
  }
  function renderWallets(){const root=$('cw-wallets'),opened=new Set([...root.querySelectorAll('details[open]')].map(e=>e.dataset.wallet));root.replaceChildren();$('cw-auto-watch').checked=settings.autoWatch===true;if(!settings.wallets.length){empty(root,'Adicione até três endereços públicos de carteiras EVM ou Solana para começar.');return}
    const results=new Map((snapshot?.watchers||[]).map(x=>[x.wallet.address,x.wallet]));
    for(const w of settings.wallets){const a=results.get(w.address),box=E('details','cw-wallet-box'),head=E('summary'),summary=E('span','cw-wallet-summary'),meta=E('div','cw-asset'),body=E('div','cw-wallet-body'),stat=E('div','cw-asset');
      box.dataset.wallet=w.address;box.open=opened.has(w.address);
      const label=E('code','cw-value',w.address.slice(0,9)+'…'+w.address.slice(-6));meta.append(E('b','',w.label),label);stat.append(E('strong','cw-value',fmt(a?.totalUsd)),E('small','',a?stateText[a.state]||'Indisponível':'Aguardando consulta'));summary.append(meta,stat);head.append(summary);box.append(head);
      const details=E('div','cw-wallet-head');details.append(E('span','cw-note',(a?.provider||'Alchemy / CoinGecko')+(a?.checkedAt?' · '+stamp(a.checkedAt):'')),button('Remover',()=>save({...settings,wallets:settings.wallets.filter(x=>x.address!==w.address)})));body.append(details);
      const chains=E('div','cw-chains');for(const n of w.networks){const detail=a?.networks?.find(x=>x.network===n);const item=E('span','cw-chain',(networks[n]||n)+(finite(detail?.valueUsd)?' · '+fmt(detail.valueUsd):'')+(detail?.state==='partial'?' (parcial)':''));if(finite(detail?.valueUsd))item.classList.add('cw-value');if(detail?.updatedAt)item.title='Atualização: '+stamp(detail.updatedAt);chains.append(item)}body.append(chains);
      if(a?.note)body.append(E('p','cw-note',a.note));if(a?.rows?.length)body.append(table(['Ativo','Rede','Saldo','Valor (USD)'],a.rows.map(r=>[rowTitle(r.symbol,r.name),networks[r.network]||r.network,privateValue(qty(r.balance)),privateValue(fmt(r.valueUsd))])));
      else if(a?.state==='ok')body.append(E('p','cw-note','Nenhuma posição retornada para as redes consultadas.'));
      box.append(body);root.append(box)}
  }
  function renderDefi(){const root=$('cw-defi');root.replaceChildren();const watchers=settings.wallets.filter(w=>w.aave);
    if(!watchers.length){empty(root,'Ative a consulta Aave V3 em uma carteira EVM para acompanhar posições.');return}
    for(const w of watchers){const a=(snapshot?.watchers||[]).find(x=>x.aave.address===w.address)?.aave,box=E('div','cw-wallet-box cw-defi-box'),head=E('div','cw-wallet-head');head.append(E('h3','',w.label),E('span','cw-note',a?stateText[a.state]||'Indisponível':'Aguardando consulta'));box.append(head);
      if(a?.note)box.append(E('p','cw-note',a.note+(a.checkedAt?' · '+stamp(a.checkedAt):'')));
      const relevant=(a?.markets||[]).filter(m=>finite(m.healthFactor)||finite(m.netWorthUsd)&&m.netWorthUsd!==0);
      if(relevant.length){const metrics=E('div','cw-health');for(const m of relevant){const hf=m.healthFactor,b=E('div','cw-health-card');b.append(E('b','',m.market),E('p','cw-note',m.chain+' · fator de saúde'),E('strong','cw-value '+(finite(hf)&&hf<1?'cw-neg':''),finite(hf)?qty(hf):'—'),E('p','cw-note cw-value','Patrimônio líquido: '+fmt(m.netWorthUsd,'USD')));if(finite(hf)&&hf<1)b.append(E('p','cw-note cw-neg','Abaixo de 1 · posição elegível a liquidação'));metrics.append(b)}box.append(metrics)}
      if(a?.positions?.length){box.append(table(['Ativo','Operação','Mercado','Saldo','Valor (USD)','APY'],a.positions.map(p=>[rowTitle(p.symbol,p.name),p.kind==='borrow'?'Dívida':p.collateral?'Oferta · garantia':'Oferta',p.market,privateValue(qty(p.amount)),privateValue(fmt(p.valueUsd,'USD')),finite(p.apy)?p.apy.toLocaleString('pt-BR',{maximumFractionDigits:2})+'%':'—'])))}
      else if(a?.state==='ok')box.append(E('p','cw-note','Nenhuma posição ativa retornada nos mercados consultados.'));
      root.append(box)}
  }
  function selectTab(tab){
    document.querySelectorAll('[data-cw-tab]').forEach(b=>{const on=b.dataset.cwTab===tab;b.classList.toggle('on',on);b.setAttribute('aria-pressed',String(on))});
    document.querySelectorAll('[data-cw-view]').forEach(p=>p.hidden=p.dataset.cwView!==tab);
  }
  document.querySelectorAll('[data-cw-tab]').forEach(b=>b.addEventListener('click',()=>selectTab(b.dataset.cwTab)));
  function renderRules(){
    const root=$('cw-health-rules');root.replaceChildren();
    const wallets=settings.wallets.filter(w=>w.aave);
    if(!wallets.length){empty(root,'Adicione uma carteira EVM e ative Aave V3 para configurar o fator de saúde.');return}
    for(const w of wallets){const f=E('form','cw-rule'),label=E('label','','Alertar abaixo de'),input=E('input'),title=E('strong','cw-rule-title',w.label),saveBtn=E('button','cw-button','Salvar limite');
      input.type='number';input.min='1';input.max='100';input.step='.01';input.placeholder='1,5';input.value=finite(w.healthThreshold)?String(w.healthThreshold):'';input.setAttribute('aria-label','Limite de saúde: '+w.label);
      saveBtn.type='submit';label.append(input);f.append(title,label,saveBtn);f.append(button('Desativar',()=>save({...settings,wallets:settings.wallets.map(x=>x.address===w.address?{...x,healthThreshold:null}:x)})));
      f.addEventListener('submit',async e=>{e.preventDefault();const n=input.valueAsNumber;if(!finite(n)||n<1||n>100){status('Informe um limite de 1 a 100.','warn');return}await save({...settings,wallets:settings.wallets.map(x=>x.address===w.address?{...x,healthThreshold:n}:x)})});
      root.append(f);
    }
  }
  const alertKey=a=>[a.address,a.chainId,a.marketAddress||a.market,a.threshold].join('|');
  function renderAlerts(notify=false){
    const root=$('cw-alerts'),banner=$('cw-alert-banner'),count=$('cw-alert-count');root.replaceChildren();banner.replaceChildren();
    const alerts=snapshot?.healthAlerts||[];count.hidden=!alerts.length;count.textContent=String(alerts.length);banner.hidden=!alerts.length;
    if(alerts.length){banner.append(E('b','',alerts.length+' alerta'+(alerts.length===1?'':'s')+' de saúde detectado'+(alerts.length===1?'':'s')+'. '),button('Ver alertas',()=>selectTab('alerts')))}
    const configured=settings.wallets.filter(w=>w.aave&&finite(w.healthThreshold));
    if(!configured.length){empty(root,'Nenhum limite configurado.');return}
    if(!walletStamp){empty(root,'Aguardando uma consulta das carteiras.');return}
    const results=(snapshot?.watchers||[]).map(w=>w.aave),active=new Set(alerts.map(alertKey));
    for(const w of configured){const a=results.find(r=>r.address===w.address);if(a?.state!=='ok'){root.append(E('p','cw-note',w.label+': cobertura '+(a?stateText[a.state]:'não consultada')+'. O painel não pode confirmar a saúde dessa carteira.'))}
      for(const m of a?.markets||[]){const k=alertKey({address:w.address,chainId:m.chainId,marketAddress:m.marketAddress,market:m.market,threshold:w.healthThreshold});if(finite(m.healthFactor)&&m.healthFactor>=w.healthThreshold&&!active.has(k))alertsSeen.delete(k)}
    }
    for(const a of alerts){const box=E('article','cw-alert-item '+(a.severity==='critical'?'cw-alert-critical':''));box.append(E('b','',a.wallet+' · '+a.market),E('p','cw-value','Fator '+qty(a.healthFactor)+' · limite '+qty(a.threshold)+(a.severity==='critical'?' · risco de liquidação':' · abaixo do limite definido')));root.append(box);
      const key=alertKey(a);if(notify&&!alertsSeen.has(key)){alertsSeen.add(key);if('Notification' in window&&Notification.permission==='granted'){try{new Notification('Alerta de saúde Aave',{body:'Um limite foi atingido. Consulte o Assistente Financeiro.'})}catch{}}}
    }
    if(!alerts.length){const usable=configured.some(w=>results.find(r=>r.address===w.address)?.markets?.some(m=>finite(m.healthFactor)));root.append(E('p','cw-note',(usable?'Nenhum limite atingido nos fatores recebidos.':'Nenhum fator de saúde numérico disponível (pode não existir dívida ativa).')+' Última consulta: '+stamp(walletStamp)+'. Isso não garante ausência de risco.'))}
  }
  function updateNotify(){const b=$('cw-notify');if(!('Notification' in window)){b.disabled=true;b.textContent='Indisponível';return}b.textContent=Notification.permission==='granted'?'Permitido':Notification.permission==='denied'?'Bloqueado':'Permitir';b.disabled=Notification.permission!=='default'||busy}
  $('cw-notify').addEventListener('click',async()=>{if('Notification' in window)try{await Notification.requestPermission()}catch{}updateNotify()});
  function render(){renderSummary();renderPrices();renderHoldings();renderWallets();renderDefi();renderRules();renderAlerts();updateNotify()}
  function setBusy(flag){busy=flag;document.querySelectorAll('.cwatch button').forEach(b=>{if(b.id!=='cw-hide'&&!b.classList.contains('cw-tab'))b.disabled=flag});$('cw-auto-watch').disabled=flag;updateNotify()}
  async function save(next){if(busy)return false;setBusy(true);status('Salvando preferências…');try{const r=await cloudPost('/api/crypto/settings',next);settings=r.crypto;window.__DADOS.crypto=settings;snapshot=null;lastQuote=0;lastWatch=0;walletStamp='';render();status('Configuração salva. Cotações serão atualizadas automaticamente.');return true}catch(e){status(e.message||'Não foi possível salvar.','warn');$('cw-auto-watch').checked=settings.autoWatch===true;return false}finally{setBusy(false);setTimeout(tick,0)}}
  $('cw-auto-watch').addEventListener('change',async e=>{const checked=e.target.checked;if(checked&&!confirm('Autorizar consultas automáticas dos endereços públicos cadastrados na Alchemy ou CoinGecko e Aave enquanto a aba Cripto estiver visível?')){e.target.checked=false;return}await save({...settings,autoWatch:checked})});
  function autoQuota(){
    const today=new Date().toISOString().slice(0,10);
    if(quotaDay!==today){quotaDay=today;quotaCount=0}
    try{const v=JSON.parse(localStorage.getItem('cw-auto-quota-v7')||'null');if(v?.day===today&&Number.isInteger(v.n))quotaCount=Math.max(quotaCount,v.n)}catch{}
    if(quotaCount>=DAILY_AUTO_LIMIT)return false;
    quotaCount++;try{localStorage.setItem('cw-auto-quota-v7',JSON.stringify({day:today,n:quotaCount}))}catch{}return true;
  }
  async function refresh(full=false,manual=false){
    if(busy)return;
    const now=Date.now();if(manual&&now-lastRequest<MIN_MANUAL_MS){status('Aguarde alguns segundos para atualizar novamente.','warn');return}
    if(full&&settings.wallets.length&&!settings.autoWatch&&(!manual||!confirm('Consultar as carteiras? Os endereços públicos serão enviados aos provedores indicados.')))return;
    if(!manual&&!autoQuota()){lastQuote=lastWatch=now;status('Limite diário de atualização automática neste navegador atingido. Você pode atualizar manualmente.','warn');return}
    lastRequest=lastQuote=now;if(full)lastWatch=now;
    setBusy(true);status(full?'Consultando cotações e carteiras…':'Consultando cotações…');
    try{
      const r=await cloudPost('/api/crypto',full?{}:{quotesOnly:true}),data=r.snapshot;
      if(!data||!data.quotes)throw Error('Resposta de cotação inválida.');
      if(full){snapshot=data;walletStamp=(data.watchers||[]).map(x=>x.aave?.checkedAt||x.wallet?.checkedAt).filter(Boolean).sort()[0]||data.updatedAt;renderSummary();renderPrices();renderHoldings();renderWallets();renderDefi();renderAlerts(true)}
      else{snapshot={...snapshot,...data,watchers:snapshot?.watchers||[],healthAlerts:snapshot?.healthAlerts||[]};renderSummary();renderPrices();renderHoldings()}
      const q=data.quotes,qs=stateText[q.state]||'Indisponível';
      status('Cotações: '+stamp(q.checkedAt||data.updatedAt)+' · '+qs+(walletStamp?' · Carteiras: '+stamp(walletStamp):'')+' · '+q.note,q.state==='ok'?'ok':'warn');
    }catch(e){status((e.message||'Falha de consulta.')+(snapshot?' Exibindo a consulta anterior.':''),'warn')}
    finally{setBusy(false)}
  }
  $('cw-refresh').addEventListener('click',()=>refresh(settings.wallets.length>0,true));
  function tick(){if(!visible()||busy)return;const now=Date.now();if(settings.autoWatch&&settings.wallets.length&&now-lastWatch>=WALLET_MS){refresh(true);return}if(now-lastQuote>=QUOTE_MS)refresh(false)}
  new MutationObserver(tick).observe(document.body,{attributes:true,attributeFilter:['data-pg']});
  document.addEventListener('visibilitychange',tick);setInterval(tick,15000);
  for(const [id,symbol] of list){const o=E('option');o.value=id;o.label=symbol;$('cw-coin-list').append(o)}
  $('cw-holding-form').addEventListener('submit',async e=>{e.preventDefault();try{const id=checkId($('cw-coin').value),quantity=readQty($('cw-qty').value),holdings=settings.holdings.filter(h=>h.id!==id).concat({id,quantity});if(await save({...settings,holdings}))e.target.reset()}catch(err){status(err.message)}});
  $('cw-csv-save').addEventListener('click',async()=>{try{const map=new Map(settings.holdings.map(h=>[h.id,h]));const lines=$('cw-csv').value.trim().split(/\r?\n/).filter(Boolean);if(!lines.length)throw Error('Informe ao menos uma posição.');for(const [i,line] of lines.entries()){const cols=line.split(';');if(i===0&&cols[0].trim().toLowerCase()==='id'&&cols.length===2&&/^(quantidade|quantity)$/i.test(cols[1].trim()))continue;if(cols.length!==2)throw Error('Linha '+(i+1)+': use id;quantidade.');const id=checkId(cols[0]),quantity=readQty(cols[1]);map.set(id,{id,quantity})}if(await save({...settings,holdings:[...map.values()]}))$('cw-csv').value=''}catch(err){status(err.message)}});
  for(const [id,name] of Object.entries(networks)){const l=E('label','cw-checkbox'),b=E('input');b.type='checkbox';b.value=id;b.checked=id==='eth';l.append(b,E('span','',name));$('cw-networks').append(l);b.addEventListener('change',()=>{const all=[...$('cw-networks').querySelectorAll('input')];if(id==='solana'&&b.checked){for(const x of all)if(x!==b)x.checked=false}else if(id!=='solana'&&b.checked){all.find(x=>x.value==='solana').checked=false}const sol=all.find(x=>x.value==='solana').checked;$('cw-aave').disabled=sol;if(sol)$('cw-aave').checked=false})}
  $('cw-wallet-form').addEventListener('submit',async e=>{e.preventDefault();try{const label=$('cw-wallet-label').value.trim(),address=$('cw-wallet-address').value.trim(),nets=[...$('cw-networks').querySelectorAll('input:checked')].map(b=>b.value);
    if(!nets.length)throw Error('Selecione ao menos uma rede.');if(nets.includes('solana')?!/^[1-9A-HJ-NP-Za-km-z]{32,44}$/.test(address):!/^0x[0-9a-fA-F]{40}$/.test(address))throw Error('Use apenas um endereço público válido, nunca uma chave privada.');
    if(settings.wallets.length>=3)throw Error('Limite de 3 carteiras.');if(settings.wallets.some(x=>nets.includes('solana')?x.address===address:x.address.toLowerCase()===address.toLowerCase()))throw Error('Endereço já cadastrado.');
    if(await save({...settings,wallets:settings.wallets.concat({label,address,networks:nets,aave:$('cw-aave').checked&&!nets.includes('solana')})})){e.target.reset();$('cw-aave').disabled=false}
  }catch(err){status(err.message)}});
  const hide=$('cw-hide'),updateHide=()=>hide.textContent=document.body.classList.contains('ocultar')?'Mostrar valores':'Ocultar valores';updateHide();hide.addEventListener('click',()=>{document.body.classList.toggle('ocultar');try{localStorage.setItem('ctrl-ocultar',document.body.classList.contains('ocultar')?'1':'0')}catch{}updateHide()});
  render();tick();
})();
