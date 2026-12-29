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
    const aaveResults=(snapshot?.watchers||[]).map(x=>x.aave).filter(a=>a&&a.state!=='disabled');
    const active=settings.wallets.filter(w=>w.aave);
    const factors=aaveResults.flatMap(a=>(a.markets||[]).filter(m=>finite(m.healthFactor)).map(m=>({...m,wallet:active.find(w=>w.address===a.address)}))).sort((a,b)=>a.healthFactor-b.healthFactor);
    const worst=factors[0],hf=worst?.healthFactor,covered=active.length>0&&active.every(w=>aaveResults.some(a=>a.address===w.address&&a.state==='ok'));
    const card=E('section','card cw-metric cw-aave-summary'),health=E('div','cw-hf'),head=E('div','cw-hf-head');
    head.append(E('span','cw-note','Health Factor · Aave V3'));
    if(finite(hf)){
      const tier=hf<1?['critical','Liquidação possível']:hf<1.5?['high','Risco elevado']:hf<2?['watch','Atenção']:['low','Risco menor'];
      const valueRow=E('div','cw-hf-value');valueRow.append(E('strong','cw-value cw-hf-'+tier[0],hf.toLocaleString('pt-BR',{minimumFractionDigits:2,maximumFractionDigits:3})),E('span','cw-hf-pill cw-hf-'+tier[0],tier[1]));health.append(head,valueRow);
      const bar=E('div','cw-hf-bar cw-value'),marker=E('i','cw-hf-marker');marker.style.left=(Math.min(2.5,Math.max(.75,hf))-.75)/1.75*100+'%';bar.append(marker);bar.setAttribute('role','img');bar.setAttribute('aria-label','Fator '+qty(hf)+'; '+tier[1]);health.append(bar);
      const ticks=E('div','cw-hf-ticks');for(const [n,t] of [[1,'1,0'],[1.5,'1,5'],[2,'2,0'],[2.5,'2,5+']]){const tick=E('span','',t);tick.style.left=(n-.75)/1.75*100+'%';ticks.append(tick)}health.append(ticks);
      const breached=factors.some(m=>finite(m.wallet?.healthThreshold)&&m.healthFactor<m.wallet.healthThreshold);
      health.append(E('small','cw-note',worst.chain+' · '+worst.market+' · menor fator informado'+(!covered?' · cobertura parcial':'')+(breached?' · alerta configurado atingido':'')));
    }else{health.append(head,E('strong','cw-value','—'),E('small','cw-note',active.length?'Sem fator numérico disponível; pode não haver dívida ativa ou consulta completa.':'Nenhuma carteira Aave configurada.'))}
    card.append(health,E('span','cw-note','Aave V3 · patrimônio líquido'),E('strong','cw-value',fmt(dv.total,'USD')),E('p','cw-note',dv.n?dv.n+' mercados com valor informado; não somado à carteira':'Nenhum mercado com valor informado'));root.append(card);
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
    root.classList.toggle('ca-holding-list',rows.length>12);for(const r of rows){const row=E('div','cw-row'),title=rowTitle(r.symbol,qty(r.quantity)+' unidades');title.lastChild.classList.add('cw-value');if(finite(r.costUsd)){title.append(E('small','cw-value','Preço médio: '+fmt(r.costUsd/r.quantity)+' · Custo: '+fmt(r.costUsd)));if(finite(r.usd)){const pnl=r.usd-r.costUsd;title.append(E('small','cw-value '+(pnl<0?'cw-neg':'cw-pos'),'P/L: '+fmt(pnl)+(r.costUsd>0?' ('+pct(pnl/r.costUsd*100)+')':'')))}}const actions=E('div','ca-holding-actions');actions.append(button('Editar',()=>{const f=$('cw-holding-form');f.closest('details').open=true;$('cw-coin').value=r.id;$('cw-qty').value=String(r.quantity);$('cw-cost').value=finite(r.costUsd)?String(r.costUsd):'';f.scrollIntoView({block:'nearest'});$('cw-cost').focus()}),button('Remover',()=>save({...settings,holdings:settings.holdings.filter(h=>h.id!==r.id)})));row.append(title,value(r.usd,'USD'),actions);root.append(row)}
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
  function renderDefi(){const root=$('cw-defi'),opened=new Set([...root.querySelectorAll('details[open]')].map(e=>e.dataset.wallet));root.replaceChildren();const watchers=settings.wallets.filter(w=>w.aave);
    if(!watchers.length){empty(root,'Ative a consulta Aave V3 em uma carteira EVM para acompanhar posições.');return}
    for(const w of watchers){const a=(snapshot?.watchers||[]).find(x=>x.aave.address===w.address)?.aave,box=E('details','cw-wallet-box cw-defi-box'),head=E('summary'),summary=E('span','cw-wallet-summary'),body=E('div','cw-wallet-body');box.dataset.wallet=w.address;box.open=opened.has(w.address);summary.append(E('b','',w.label),E('span','cw-note',a?stateText[a.state]||'Indisponível':'Aguardando consulta'));head.append(summary);box.append(head,body);
      if(a?.note)body.append(E('p','cw-note',a.note+(a.checkedAt?' · '+stamp(a.checkedAt):'')));
      const relevant=(a?.markets||[]).filter(m=>finite(m.healthFactor)||finite(m.netWorthUsd)&&m.netWorthUsd!==0);
      if(relevant.length){const metrics=E('div','cw-health');for(const m of relevant){const hf=m.healthFactor,b=E('div','cw-health-card');b.append(E('b','',m.market),E('p','cw-note',m.chain+' · fator de saúde'),E('strong','cw-value '+(finite(hf)&&hf<1?'cw-neg':''),finite(hf)?qty(hf):'—'),E('p','cw-note cw-value','Patrimônio líquido: '+fmt(m.netWorthUsd,'USD')));if(finite(hf)&&hf<1)b.append(E('p','cw-note cw-neg','Abaixo de 1 · posição elegível a liquidação'));metrics.append(b)}body.append(metrics)}
      if(a?.positions?.length){body.append(table(['Ativo','Operação','Mercado','Saldo','Valor (USD)','APY'],a.positions.map(p=>[rowTitle(p.symbol,p.name),p.kind==='borrow'?'Dívida':p.collateral?'Oferta · garantia':'Oferta',p.market,privateValue(qty(p.amount)),privateValue(fmt(p.valueUsd,'USD')),finite(p.apy)?p.apy.toLocaleString('pt-BR',{maximumFractionDigits:2})+'%':'—'])))}
      else if(a?.state==='ok')body.append(E('p','cw-note','Nenhuma posição ativa retornada nos mercados consultados.'));
      root.append(box)}
  }
  function selectTab(tab){
    document.querySelectorAll('[data-cw-tab]').forEach(b=>{const on=b.dataset.cwTab===tab;b.classList.toggle('on',on);b.setAttribute('aria-pressed',String(on))});
    document.querySelectorAll('[data-cw-view]').forEach(p=>p.hidden=p.dataset.cwView!==tab);if(tab==='analytics'){renderAnalytics();drawAnalyticsHistory();requestAnimationFrame(redrawVisibleHistory);}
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
    if(alerts.length){banner.append(E('b','',alerts.length+' alerta'+(alerts.length===1?'':'s')+' de saúde detectado'+(alerts.length===1?'':'s')+'. '),button('Ver alertas',()=>{selectTab('alerts');const panel=document.querySelector('[data-cw-fold="alerts"]');panel.open=true;panel.querySelector('summary').focus()}))}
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
  function render(){renderSummary();renderPrices();renderHoldings();renderWallets();renderDefi();renderRules();renderAlerts();updateNotify();renderAnalytics()}
  function setBusy(flag){busy=flag;document.querySelectorAll('.cwatch button').forEach(b=>{if(b.id!=='cw-hide'&&!b.classList.contains('cw-tab')&&!b.hasAttribute('data-cw-fold-action'))b.disabled=flag});$('cw-auto-watch').disabled=flag;updateNotify()}
  async function save(next){if(busy)return false;setBusy(true);status('Salvando preferências…');try{const r=await cloudPost('/api/crypto/settings',next);settings=r.crypto;window.__DADOS.crypto=settings;analyticsHistory=null;analyticsSelected=null;analyticsSequence++;analyticsLoading=false;analyticsAutoAttempt=false;snapshot=null;drawAnalyticsHistory();lastQuote=0;lastWatch=0;walletStamp='';render();status('Configuração salva. Cotações serão atualizadas automaticamente.');return true}catch(e){status(e.message||'Não foi possível salvar.','warn');$('cw-auto-watch').checked=settings.autoWatch===true;return false}finally{setBusy(false);setTimeout(tick,0)}}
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
      renderAnalytics();const q=data.quotes,qs=stateText[q.state]||'Indisponível';
      status('Cotações: '+stamp(q.checkedAt||data.updatedAt)+' · '+qs+(walletStamp?' · Carteiras: '+stamp(walletStamp):'')+' · '+q.note,q.state==='ok'?'ok':'warn');
    }catch(e){status((e.message||'Falha de consulta.')+(snapshot?' Exibindo a consulta anterior.':''),'warn')}
    finally{setBusy(false)}
  }
  $('cw-refresh').addEventListener('click',()=>refresh(settings.wallets.length>0,true));
  function tick(){if(!visible()||busy)return;const now=Date.now();if(settings.autoWatch&&settings.wallets.length&&now-lastWatch>=WALLET_MS){refresh(true);return}if(now-lastQuote>=QUOTE_MS)refresh(false)}
  new MutationObserver(tick).observe(document.body,{attributes:true,attributeFilter:['data-pg']});
  document.addEventListener('visibilitychange',tick);setInterval(tick,15000);
  for(const [id,symbol] of list){const o=E('option');o.value=id;o.label=symbol;$('cw-coin-list').append(o)}
  const costInput=v=>{const raw=String(v).trim();if(!raw)return undefined;if(!/^\d+(?:[.,]\d+)?$/.test(raw))throw Error('Custo inválido: use números sem separador de milhares.');const n=Number(raw.replace(',','.'));if(!finite(n)||n<0||n>1e18)throw Error('Custo inválido.');return n};
  $('cw-holding-form').addEventListener('submit',async e=>{e.preventDefault();try{const id=checkId($('cw-coin').value),quantity=readQty($('cw-qty').value),costUsd=costInput($('cw-cost').value),holdings=settings.holdings.filter(h=>h.id!==id).concat({id,quantity,...(costUsd===undefined?{}:{costUsd})});if(await save({...settings,holdings}))e.target.reset()}catch(err){status(err.message)}});
  $('cw-csv-save').addEventListener('click',async()=>{try{const map=new Map(settings.holdings.map(h=>[h.id,h]));const lines=$('cw-csv').value.trim().split(/\r?\n/).filter(Boolean);if(!lines.length)throw Error('Informe ao menos uma posição.');for(const [i,line] of lines.entries()){const cols=line.split(';');if(i===0&&cols[0].trim().toLowerCase()==='id'&&[2,3].includes(cols.length)&&/^(quantidade|quantity)$/i.test(cols[1].trim()))continue;if(![2,3].includes(cols.length))throw Error('Linha '+(i+1)+': use id;quantidade; custoUSD opcional.');const id=checkId(cols[0]),quantity=readQty(cols[1]),costUsd=cols.length===3?costInput(cols[2]):undefined;map.set(id,{id,quantity,...(costUsd===undefined?{}:{costUsd})})}if(await save({...settings,holdings:[...map.values()]}))$('cw-csv').value=''}catch(err){status(err.message)}});
  for(const [id,name] of Object.entries(networks)){const l=E('label','cw-checkbox'),b=E('input');b.type='checkbox';b.value=id;b.checked=id==='eth';l.append(b,E('span','',name));$('cw-networks').append(l);b.addEventListener('change',()=>{const all=[...$('cw-networks').querySelectorAll('input')];if(id==='solana'&&b.checked){for(const x of all)if(x!==b)x.checked=false}else if(id!=='solana'&&b.checked){all.find(x=>x.value==='solana').checked=false}const sol=all.find(x=>x.value==='solana').checked;$('cw-aave').disabled=sol;if(sol)$('cw-aave').checked=false})}
  $('cw-wallet-form').addEventListener('submit',async e=>{e.preventDefault();try{const label=$('cw-wallet-label').value.trim(),address=$('cw-wallet-address').value.trim(),nets=[...$('cw-networks').querySelectorAll('input:checked')].map(b=>b.value);
    if(!nets.length)throw Error('Selecione ao menos uma rede.');if(nets.includes('solana')?!/^[1-9A-HJ-NP-Za-km-z]{32,44}$/.test(address):!/^0x[0-9a-fA-F]{40}$/.test(address))throw Error('Use apenas um endereço público válido, nunca uma chave privada.');
    if(settings.wallets.length>=3)throw Error('Limite de 3 carteiras.');if(settings.wallets.some(x=>nets.includes('solana')?x.address===address:x.address.toLowerCase()===address.toLowerCase()))throw Error('Endereço já cadastrado.');
    if(await save({...settings,wallets:settings.wallets.concat({label,address,networks:nets,aave:$('cw-aave').checked&&!nets.includes('solana')})})){e.target.reset();$('cw-aave').disabled=false}
  }catch(err){status(err.message)}});
  const hide=$('cw-hide'),updateHide=()=>hide.textContent=document.body.classList.contains('ocultar')?'Mostrar valores':'Ocultar valores';updateHide();hide.addEventListener('click',()=>{document.body.classList.toggle('ocultar');try{localStorage.setItem('ctrl-ocultar',document.body.classList.contains('ocultar')?'1':'0')}catch{}updateHide()});
  // Analytics: no fabricated observations; historical scenarios use fixed current units.
  let analyticsDays=30,analyticsSelected=null,analyticsHistory=null,analyticsSequence=0,analyticsLoading=false,analyticsAutoAttempt=false,analyticsPnlMode='usd';
  const caPalette=['#a69bff','#42d5b3','#f4bf72','#77a9ff','#f19bb8','#b7d47d','#56c5d9','#db9df4','#667592'];
  const caVisible=()=>!document.querySelector('[data-cw-view="analytics"]').hidden;
  const category=id=>({bitcoin:'Bitcoin',ethereum:'Redes de camada 1',solana:'Redes de camada 1',binancecoin:'Redes de camada 1','internet-computer':'Redes de camada 1',cardano:'Redes de camada 1',avalanche:'Redes de camada 1','avalanche-2':'Redes de camada 1',algorand:'Redes de camada 1',celestia:'Infraestrutura',chainlink:'Infraestrutura',arweave:'Infraestrutura',arbitrum:'Camada 2',optimism:'Camada 2','polygon-ecosystem-token':'Camada 2',pendle:'DeFi',aave:'DeFi','lido-dao':'DeFi',uniswap:'DeFi',gmx:'DeFi',sushi:'DeFi','curve-dao-token':'DeFi',tether:'Stablecoins','usd-coin':'Stablecoins',dai:'Stablecoins',pepe:'Memecoins',bonk:'Memecoins',dogecoin:'Memecoins'}[id]||'Outros / não classificados');
  function caCandidates(){const all=portfolio().sort((a,b)=>(b.usd??-1)-(a.usd??-1));return all.length?all:list.map(([id,symbol,name])=>({id,symbol,name}))}
  function caSelection(){const candidates=caCandidates();if(analyticsSelected===null)analyticsSelected=candidates.slice(0,5).map(v=>v.id);return candidates}
  function caMetric(label,val,note,style=''){const n=E('article','card ca-metric');n.append(E('span','cw-note',label),E('strong','cw-value '+style,val),E('small','cw-value',note));return n}
  function renderAnalytics(){
    const rows=portfolio(),known=rows.filter(r=>finite(r.usd)),total=known.reduce((a,b)=>a+b.usd,0),covered=known.filter(r=>finite(r.costUsd)),cost=covered.reduce((a,b)=>a+b.costUsd,0),costValue=covered.reduce((a,b)=>a+b.usd,0),pnl=covered.length?costValue-cost:null,map=prices();
    const changes=known.filter(r=>finite(map.get(r.id)?.change24h)&&map.get(r.id).change24h>-100).map(r=>{const p=map.get(r.id).change24h;return {id:r.id,usd:r.usd,delta:r.usd-r.usd/(1+p/100)}}),change=changes.reduce((a,b)=>a+b.delta,0),old=changes.reduce((a,b)=>a+b.usd-b.delta,0),best=changes.slice().sort((a,b)=>b.delta-a.delta)[0];
    $('ca-metrics').replaceChildren(caMetric('Saldo atual',known.length?fmt(total):'—',known.length+'/'+rows.length+' posições com preço'),caMetric('Variação estimada 24h',changes.length?fmt(change):'—',changes.length?`${pct(old>0?change/old*100:null)} · ${changes.length}/${rows.length} posições · unidades atuais`:'Sem cotações comparáveis',change<0?'cw-neg':'cw-pos'),caMetric('Lucro / prejuízo não realizado',fmt(pnl),covered.length?`${covered.length}/${rows.length} posições com custo e preço · ${pct(cost>0?pnl/cost*100:null)} sobre custo`:'Informe o custo das posições em Minha carteira',pnl<0?'cw-neg':'cw-pos'),caMetric('Maior impacto 24h',best?asset(best.id,map.get(best.id)).symbol:'—',best?fmt(best.delta)+' · estimado':'Sem dados'));
    const sorted=known.filter(r=>r.usd>0).sort((a,b)=>b.usd-a.usd);const assets=sorted.map(r=>({name:r.symbol,usd:r.usd}));caAllocation($('ca-allocation'),assets,total,true,known.length,rows.length);const categories=new Map();for(const r of sorted)categories.set(category(r.id),(categories.get(category(r.id))||0)+r.usd);caAllocation($('ca-category'),[...categories].map(([name,usd])=>({name,usd})).sort((a,b)=>b.usd-a.usd),total,false,known.length,rows.length);
    if(!caVisible())return;
    if(settings.holdings.length&&!snapshot){$('ca-status').textContent='Aguardando cotações para selecionar as maiores posições.';$('ca-coverage').textContent='';return}
    const controls=$('ca-coins'),candidates=caSelection();$('ca-top').textContent=rows.length?'Selecionar maiores posições':'Selecionar principais ativos';
    const selected=rows.filter(r=>analyticsSelected.includes(r.id)),selectedKnown=selected.filter(r=>finite(r.usd)),selectedValue=selectedKnown.reduce((sum,r)=>sum+r.usd,0);
    $('ca-coverage').textContent=rows.length?(analyticsSelected.length+' ativos selecionados · '+selectedKnown.length+' posições com cotação · '+(total>0?(selectedValue/total*100).toLocaleString('pt-BR',{maximumFractionDigits:1})+'% do valor conhecido da carteira':'cobertura em valor indisponível')+'. Os gráficos não são o histórico integral da carteira.'):analyticsSelected.length+' ativos de mercado selecionados. Cadastre suas posições para simular a evolução da carteira.';

    // Leave the active checkbox alone during an unrelated quote update.
    if(controls.dataset.signature!==candidates.map(x=>x.id).join(',')+'|'+analyticsSelected.join(',')){
      controls.dataset.signature=candidates.map(x=>x.id).join(',')+'|'+analyticsSelected.join(',');controls.replaceChildren();
      const chosen=E('select','ca-select');chosen.setAttribute('aria-label','Adicionar ativo à comparação');const ph=E('option','','Adicionar ativo…');ph.value='';chosen.append(ph);for(const a of candidates){if(analyticsSelected.includes(a.id))continue;const option=E('option','',a.symbol+' · '+a.name);option.value=a.id;chosen.append(option)}
      for(const id of analyticsSelected){const a=candidates.find(x=>x.id===id);if(!a)continue;const label=E('label','ca-coin'),ck=E('input');ck.type='checkbox';ck.checked=true;label.append(ck,E('span','',a.symbol));ck.addEventListener('change',()=>{analyticsSelected=analyticsSelected.filter(x=>x!==id);invalidateHistory();renderAnalytics()});controls.append(label)}
      chosen.disabled=analyticsSelected.length>=5;chosen.addEventListener('change',()=>{if(chosen.value&&analyticsSelected.length<5){analyticsSelected.push(chosen.value);invalidateHistory();renderAnalytics()}});controls.append(chosen)
    }
    if(analyticsHistory&&!document.activeElement?.matches('.ca-chart canvas'))drawAnalyticsHistory();
    if(!analyticsHistory&&!analyticsLoading&&!analyticsAutoAttempt&&analyticsSelected.length&&document.querySelector('[data-cw-view="analytics"] details[data-cw-history][open]')){analyticsAutoAttempt=true;loadHistory()}
  }
  function caAllocation(root,rows,total,ring,known,count){
    const wasOpen=root.querySelector('.ca-extra')?.open===true;root.replaceChildren();
    if(!rows.length||total<=0){empty(root,'Aguardando posições com cotação em USD.');return}
    const main=rows.slice(0,8);if(rows.length>8)main.push({name:'Demais ativos',usd:rows.slice(8).reduce((a,b)=>a+b.usd,0)});
    let offset=0;const segments=main.map((r,i)=>{const start=offset;offset+=r.usd/total*100;return {r,c:caPalette[i%caPalette.length],start,part:r.usd/total*100,end:offset}});
    const layout=ring?E('div','ca-donut-layout'):root;if(ring)root.append(layout);
    if(ring){
      const n=E('div','ca-ring cw-value'),inner=E('div','ca-ring-inner');inner.append(E('b','',fmt(total)),E('small','cw-note','Valor conhecido'));n.append(inner);
      n.style.background='conic-gradient('+segments.map(s=>`${s.c} ${s.start}% ${s.end}%`).join(',')+')';layout.append(n)
    }else{
      const n=E('div','ca-stacked cw-value');for(const s of segments){const i=E('i');i.style.background=s.c;i.style.width=s.part+'%';n.append(i)}layout.append(n)
    }
    function allocationRow(r,c,part){
      const row=E('div','ca-list-row'),dot=E('i','ca-key'),values=E('span','ca-alloc-number cw-value');dot.style.background=c;
      values.append(E('b','',part.toLocaleString('pt-BR',{maximumFractionDigits:2})+'%'),E('small','',fmt(r.usd)));
      row.append(dot,E('span','',r.name),values);return row
    }
    const legend=E('div','ca-list');for(const s of segments)legend.append(allocationRow(s.r,s.c,s.part));layout.append(legend);
    if(rows.length>8){const detail=E('details','ca-extra'),l=E('div','ca-list');detail.open=wasOpen;detail.append(E('summary','','Ver demais ativos ('+(rows.length-8)+')'));for(const r of rows.slice(8))l.append(allocationRow(r,caPalette[8],r.usd/total*100));detail.append(l);root.append(detail)}
    root.append(E('p','cw-note',known+'/'+count+' posições com preço; percentuais sobre valores conhecidos.'))
  }
  function invalidateHistory(){analyticsSequence++;analyticsHistory=null;analyticsLoading=false;$('ca-refresh').disabled=false;$('ca-status').textContent='Seleção alterada: consulte o histórico.';drawAnalyticsHistory()}
  async function loadHistory(){if(analyticsLoading||!analyticsSelected?.length)return;const seq=++analyticsSequence;analyticsLoading=true;$('ca-refresh').disabled=true;$('ca-status').textContent='Consultando histórico do CoinGecko…';try{const r=await cloudPost('/api/crypto/history',{ids:analyticsSelected.slice(),days:analyticsDays});if(seq!==analyticsSequence)return;analyticsHistory=r.history;$('ca-status').textContent=(analyticsHistory.note||'Histórico consultado.')+(analyticsHistory.updatedAt?' · '+stamp(analyticsHistory.updatedAt):'');drawAnalyticsHistory()}catch(e){if(seq===analyticsSequence){analyticsHistory=null;$('ca-status').textContent=e.message||'Histórico indisponível.';drawAnalyticsHistory()}}finally{if(seq===analyticsSequence){analyticsLoading=false;$('ca-refresh').disabled=busy}}}
  $('ca-refresh').addEventListener('click',loadHistory);
  document.querySelectorAll('[data-ca-days]').forEach(b=>b.addEventListener('click',()=>{analyticsDays=Number(b.dataset.caDays);document.querySelectorAll('[data-ca-days]').forEach(x=>{x.classList.toggle('on',x===b);x.setAttribute('aria-pressed',String(x===b))});invalidateHistory();if(analyticsSelected?.length)loadHistory()}));
  $('ca-top').addEventListener('click',()=>{analyticsSelected=caCandidates().slice(0,5).map(v=>v.id);invalidateHistory();renderAnalytics()});
  document.querySelectorAll('[data-ca-pnl]').forEach(b=>b.addEventListener('click',()=>{analyticsPnlMode=b.dataset.caPnl;document.querySelectorAll('[data-ca-pnl]').forEach(x=>{x.classList.toggle('on',x===b);x.setAttribute('aria-pressed',String(x===b))});drawAnalyticsHistory()}));
  const historyCharts=new Map();
  const fmtDate=t=>new Date(t).toLocaleString('pt-BR',analyticsDays===1?{day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit'}:{day:'2-digit',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit'});
  const compactMoney=x=>new Intl.NumberFormat('pt-BR',{style:'currency',currency:'USD',notation:Math.abs(x)>=1000?'compact':'standard',maximumFractionDigits:Math.abs(x)>=1000?1:2}).format(x);
  const compactPct=x=>x.toLocaleString('pt-BR',{notation:Math.abs(x)>=1000?'compact':'standard',maximumFractionDigits:1})+'%';
  function nearestPoint(points,t){
    if(!points.length||t<points[0][0]||t>points.at(-1)[0])return null;
    let lo=0,hi=points.length-1;while(lo<hi){const mid=(lo+hi)>>1;if(points[mid][0]<t)lo=mid+1;else hi=mid}
    return lo>0&&t-points[lo-1][0]<=points[lo][0]-t?points[lo-1]:points[lo]
  }
  function plot(root,series,format,note,axisFormat=compactMoney){
    root.replaceChildren();historyCharts.delete(root);if(!series.length||!series.some(s=>s.points.length>1)){empty(root,note||'Histórico suficiente não disponível.');return}
    const canvas=E('canvas','cw-value');canvas.tabIndex=0;canvas.setAttribute('role','img');
    canvas.setAttribute('aria-label','Gráfico histórico: '+series.map(s=>s.name).join(', ')+'. Use as setas esquerda e direita, Home ou End para consultar os pontos.');
    if(series.length===1){const s=series[0],end=s.points.at(-1)[1],start=s.points[0][1],summary=E('div','ca-chart-summary cw-value',format(end));summary.append(E('small','',s.name+' · último ponto em '+fmtDate(s.points.at(-1)[0])+' · variação no período: '+(format===pct?pct(end-start).replace('%',' p.p.'):format(end-start))));root.append(summary)}
    root.append(canvas);
    const readout=E('div','ca-chart-readout cw-value');readout.setAttribute('role','status');readout.setAttribute('aria-live','polite');root.append(readout);
    const legend=E('div','ca-legend');for(const s of series){const item=E('span','cw-value'),dot=E('i');dot.style.background=s.color;item.append(dot,E('span','',s.name));legend.append(item)}root.append(legend);
    if(note)root.append(E('p','cw-note',note));
    const timestamps=[...new Set(series.flatMap(s=>s.points.map(p=>p[0])))].sort((a,b)=>a-b);
    const chart={canvas,series,format,axisFormat,readout,timestamps,selected:timestamps.length-1,active:false,geometry:null};
    historyCharts.set(root,chart);
    function show(index,active=true,keyboard=false){chart.selected=Math.max(0,Math.min(timestamps.length-1,index));chart.active=active;readout.setAttribute('aria-live',keyboard?'polite':'off');updateReadout(chart);drawPlot(chart)}
    function pointer(e){const g=chart.geometry;if(!g)return;const rect=canvas.getBoundingClientRect(),x=e.clientX-rect.left,t=g.first+(Math.max(g.left,Math.min(g.right,x))-g.left)/(g.right-g.left)*(g.last-g.first);let lo=0,hi=timestamps.length-1;while(lo<hi){const mid=(lo+hi)>>1;if(timestamps[mid]<t)lo=mid+1;else hi=mid}if(lo>0&&Math.abs(t-timestamps[lo-1])<=Math.abs(timestamps[lo]-t))lo--;if(!chart.active||lo!==chart.selected)show(lo)}
    canvas.addEventListener('pointermove',pointer);canvas.addEventListener('pointerdown',pointer);
    canvas.addEventListener('pointerleave',()=>{if(document.activeElement!==canvas)show(timestamps.length-1,false)});
    canvas.addEventListener('focus',()=>show(chart.selected,true,true));
    canvas.addEventListener('blur',()=>show(timestamps.length-1,false));
    canvas.addEventListener('keydown',e=>{const directions={ArrowLeft:chart.selected-1,ArrowRight:chart.selected+1,Home:0,End:timestamps.length-1};if(Object.hasOwn(directions,e.key)){e.preventDefault();show(directions[e.key],true,true)}});
    updateReadout(chart);drawPlot(chart)
  }
  function updateReadout(chart){
    const t=chart.timestamps[chart.selected],date=E('time','',fmtDate(t)),values=E('div','ca-reading-list');
    date.dateTime=new Date(t).toISOString();
    for(const s of chart.series){const p=nearestPoint(s.points,t);if(!p)continue;const item=E('span'),dot=E('i','ca-key');dot.style.background=s.color;item.append(dot,E('span','',s.name),E('strong','',chart.format(p[1])));if(p[0]!==t)item.append(E('small','cw-note','('+fmtDate(p[0])+')'));values.append(item)}
    chart.readout.replaceChildren(date,values)
  }
  function drawPlot(chart){
    const {canvas,series,axisFormat}=chart,rect=canvas.getBoundingClientRect();if(rect.width<50||rect.height<50)return;
    const d=Math.min(2,window.devicePixelRatio||1),w=rect.width,h=rect.height;canvas.width=Math.round(w*d);canvas.height=Math.round(h*d);const ctx=canvas.getContext('2d');if(!ctx)return;ctx.scale(d,d);
    const points=series.flatMap(s=>s.points),xs=points.map(p=>p[0]),ys=points.map(p=>p[1]);const first=Math.min(...xs),last=Math.max(...xs);let lo=Math.min(...ys),hi=Math.max(...ys);
    const pad=(hi-lo)*.12||Math.max(Math.abs(hi)*.03,.1);lo-=pad;hi+=pad;
    ctx.font='10px system-ui';const left=Math.min(w*.3,Math.max(52,...[lo,hi].map(v=>ctx.measureText(axisFormat(v)).width+11))),right=w-8,top=12,bottom=h-27;
    const X=t=>left+(t-first)/Math.max(1,last-first)*(right-left),Y=v=>bottom-(v-lo)/(hi-lo)*(bottom-top);chart.geometry={left,right,first,last};
    ctx.textBaseline='middle';ctx.fillStyle='#aeb9d0';ctx.strokeStyle='#2b3652';ctx.lineWidth=1;
    for(let i=0;i<=4;i++){const v=lo+(hi-lo)*i/4,y=Y(v);ctx.beginPath();ctx.moveTo(left,y);ctx.lineTo(right,y);ctx.stroke();ctx.textAlign='right';ctx.fillText(axisFormat(v),left-6,y,left-7)}
    ctx.textBaseline='top';for(let i=0;i<4;i++){const t=first+(last-first)*i/3,x=X(t);ctx.textAlign=i===0?'left':i===3?'right':'center';ctx.fillText(new Date(t).toLocaleString('pt-BR',analyticsDays===1?{hour:'2-digit',minute:'2-digit'}:{day:'2-digit',month:'2-digit'}),x,bottom+8)}
    if(lo<0&&hi>0){ctx.beginPath();ctx.strokeStyle='#596984';ctx.setLineDash([3,3]);ctx.moveTo(left,Y(0));ctx.lineTo(right,Y(0));ctx.stroke();ctx.setLineDash([])}
    for(const s of series){if(s.points.length<2)continue;ctx.beginPath();s.points.forEach(([t,v],i)=>i?ctx.lineTo(X(t),Y(v)):ctx.moveTo(X(t),Y(v)));
      if(series.length===1){ctx.lineTo(X(s.points.at(-1)[0]),bottom);ctx.lineTo(X(s.points[0][0]),bottom);ctx.closePath();const g=ctx.createLinearGradient(0,top,0,bottom);g.addColorStop(0,s.color+'44');g.addColorStop(1,s.color+'00');ctx.fillStyle=g;ctx.fill();ctx.beginPath();s.points.forEach(([t,v],i)=>i?ctx.lineTo(X(t),Y(v)):ctx.moveTo(X(t),Y(v)))}
      ctx.strokeStyle=s.color;ctx.lineWidth=2;ctx.lineJoin='round';ctx.stroke()
    }
    if(chart.active){const t=chart.timestamps[chart.selected],x=X(t);ctx.beginPath();ctx.strokeStyle='#aeb9d0';ctx.lineWidth=1;ctx.setLineDash([4,3]);ctx.moveTo(x,top);ctx.lineTo(x,bottom);ctx.stroke();ctx.setLineDash([]);
      for(const s of series){const p=nearestPoint(s.points,t);if(!p)continue;ctx.beginPath();ctx.fillStyle=s.color;ctx.strokeStyle='#141a2c';ctx.arc(X(p[0]),Y(p[1]),4,0,Math.PI*2);ctx.fill();ctx.stroke()}
    }
  }
  function scenario(rows,positions,profit=false){const eligible=positions.filter(h=>rows.some(r=>r.id===h.id&&r.points.length>1)&&(!profit||finite(h.costUsd)));if(!eligible.length)return {points:[],count:0,ids:[],cost:null};const step=analyticsDays===1?300000:analyticsDays<=90?3600000:86400000,maps=eligible.map(h=>{const m=new Map();for(const [t,p] of rows.find(r=>r.id===h.id).points)m.set(Math.floor(t/step)*step,p*h.quantity-(profit?h.costUsd:0));return m});const points=[...maps[0]].filter(([t])=>maps.every(m=>m.has(t))).map(([t])=>[t,maps.reduce((a,m)=>a+m.get(t),0)]).sort((a,b)=>a[0]-b[0]);return {points,count:eligible.length,ids:eligible.map(h=>h.id),cost:profit?eligible.reduce((sum,h)=>sum+h.costUsd,0):null}}
  function drawAnalyticsHistory(){
    if(!caVisible())return;const r=analyticsHistory?.rows||[],positions=settings.holdings.filter(h=>analyticsSelected?.includes(h.id)),history=r.filter(x=>Array.isArray(x.points)&&x.points.length>1);
    const compare=history.filter(x=>x.points[0][1]>0).map((x,i)=>({name:asset(x.id,prices().get(x.id)).symbol,color:caPalette[i%caPalette.length],points:x.points.map(([t,p])=>[t,(p/x.points[0][1]-1)*100])}));
    const ev=scenario(history,positions),pl=scenario(history,positions,true),known=portfolio().filter(p=>finite(p.usd)),total=known.reduce((sum,p)=>sum+p.usd,0);
    const coverage=ids=>total>0?' · '+(known.filter(p=>ids.includes(p.id)).reduce((sum,p)=>sum+p.usd,0)/total*100).toLocaleString('pt-BR',{maximumFractionDigits:1})+'% do valor atual conhecido':'';
    plot($('ca-evolution'),ev.points.length>1?[{name:'Valor simulado',color:ev.points.at(-1)[1]>=ev.points[0][1]?'#71ddba':'#ff9da7',points:ev.points}]:[],fmt,ev.points.length>1?ev.count+'/'+positions.length+' posições selecionadas com histórico alinhado por intervalo'+coverage(ev.ids)+'. Quantidades de hoje, sem transações.':'Sem histórico alinhado das posições selecionadas. Cadastre as quantidades e consulte.');
    const percent=analyticsPnlMode==='pct',pnlPoints=percent?(pl.cost>0?pl.points.map(([t,v])=>[t,v/pl.cost*100]):[]):pl.points;
    plot($('ca-profit'),pnlPoints.length>1?[{name:'P/L simulado',color:pnlPoints.at(-1)[1]<0?'#ff9da7':'#71ddba',points:pnlPoints}]:[],percent?pct:fmt,pnlPoints.length>1?pl.count+'/'+positions.length+' posições selecionadas com custo e histórico'+coverage(pl.ids)+'. '+(percent?'Percentual sobre custo conhecido. ':'')+'Não é P/L realizado.':percent&&pl.points.length>1?'Custo total positivo é necessário para calcular o percentual.':'Informe o custo total em USD em Minha carteira para calcular o resultado das posições.',percent?compactPct:compactMoney);
    plot($('ca-comparison'),compare,pct,compare.length?'Comparação de preço em USD, '+compare.length+'/'+(analyticsSelected?.length||0)+' ativos com histórico.':'Consulte o histórico para comparar os ativos.',compactPct)
  }
  function redrawVisibleHistory(){if(caVisible())for(const chart of historyCharts.values())drawPlot(chart)}
  document.querySelectorAll('details[data-cw-fold]').forEach(panel=>panel.addEventListener('toggle',()=>{
    if(panel.open&&panel.hasAttribute('data-cw-history')&&caVisible()){renderAnalytics();requestAnimationFrame(redrawVisibleHistory)}
  }));
  document.querySelectorAll('[data-cw-fold-action]').forEach(button=>button.addEventListener('click',()=>{
    const view=document.querySelector('[data-cw-view]:not([hidden])');if(!view)return;
    const expand=button.dataset.cwFoldAction==='expand';view.querySelectorAll('details[data-cw-fold]').forEach(panel=>panel.open=expand);
    if(expand&&caVisible()){renderAnalytics();requestAnimationFrame(redrawVisibleHistory)}
  }));
  // A chart initially created under a collapsed <details> has a zero-size box.
  // Redraw with the actual canvas dimensions after the native toggle or tab switch.
  window.addEventListener('resize',redrawVisibleHistory);
  render();tick();
})();
