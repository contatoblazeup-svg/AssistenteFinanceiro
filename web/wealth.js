(()=>{
  const root=document.getElementById('wealth-content'), message=document.getElementById('wealth-status'), btn=document.getElementById('wealth-sync');
  const E=(tag,cls,text)=>{const el=document.createElement(tag);if(cls)el.className=cls;if(text!==undefined)el.textContent=text;return el};
  const finite=x=>typeof x==='number'&&Number.isFinite(x), cents=x=>Math.round(x*100), sum=rs=>rs.reduce((s,r)=>s+cents(r.balance),0)/100;
  const fmt=(v,c)=>{if(!finite(v))return 'Não informado';try{return new Intl.NumberFormat('pt-BR',{style:'currency',currency:c}).format(v)}catch{return String(v)}};
  const pct=v=>finite(v)?new Intl.NumberFormat('pt-BR',{maximumFractionDigits:2}).format(v)+'%':'Não informado';
  const day=s=>s?String(s).slice(0,10).split('-').reverse().join('/'):'Não informado';
  const state={ok:'Atualizado',partial:'Dados incompletos',stale:'Últimos dados disponíveis',unavailable:'Não disponível'};
  const type={FIXED_INCOME:'Renda fixa · Títulos',EQUITY:'Renda variável',ETF:'ETFs',MUTUAL_FUND:'Fundos',COE:'COE',SECURITY:'Previdência & títulos',OTHER:'Outros'};
  const subtype={STOCK:'Ações',REAL_ESTATE_FUND:'Fundos imobiliários',BDR:'BDRs',TREASURY:'Tesouro Direto',DERIVATIVES:'Derivativos',OPTION:'Opções',ETF:'ETFs'};
  const opened=new Set();
  const variation=r=>finite(r.performance)?r.performance:finite(r.profit)?r.profit:finite(r.original)&&r.original>0&&finite(r.balance)&&r.balance>=0&&!['TOTAL_WITHDRAWAL','TOTAL_WITHDRAW','TOTAL_WITHDRAWN','TOTAL_COM_SAQUE'].includes(r.status)?Math.round((r.balance-r.original)*100)/100:null;
  const variationSource=r=>r.performanceSource||(finite(r.profit)?'reported':finite(variation(r))?'estimated':null);
  const totalBy=(rs,k)=>rs.reduce((s,r)=>s+cents(r[k]),0)/100;
  const colored=(n,v)=>{if(finite(v)&&v!==0)n.classList.add(v>0?'wealth-positive':'wealth-negative');return n};
  const value=(v,c)=>E('b','wealth-value',fmt(v,c));
  function panel(title){const box=E('section','card wealth-panel');box.append(E('h2','',title));return box}
  function grouped(rows,key){const map=new Map();for(const r of rows){const k=key(r);const a=map.get(k)||[];a.push(r);map.set(k,a)}return [...map].map(([name,rs])=>({name,v:sum(rs)})).sort((a,b)=>b.v-a.v)}
  function distribution(title,rows,key,c){const box=panel(title),values=grouped(rows,key),positive=values.reduce((s,g)=>s+Math.max(0,g.v),0);if(!values.length)box.append(E('p','wealth-note','Nenhuma posição com valor informado.'));for(const g of values){const row=E('div','wealth-line');row.append(E('span','',g.name+(positive>0&&g.v>=0?' · '+(g.v/positive*100).toLocaleString('pt-BR',{maximumFractionDigits:1})+'%':'')),value(g.v,c));if(positive>0&&g.v>=0){const tr=E('div','wealth-track'),fill=E('i','wealth-fill');fill.style.width=(g.v/positive*100)+'%';tr.append(fill);row.append(tr)}box.append(row)}return box}
  // These summaries use only the currently observed records, not inferred card
  // balances or external transfers. Dates use the same timezone as insights.py.
  function monthSummary(data,today){
    const month=today.slice(0,7),cards=new Set((data.contas||[]).filter(a=>a.cartao===true).map(a=>a.banco));
    const invoices=(data.bills||[]).filter(b=>b.month===month&&b.currency==='BRL'&&cards.has(b.banco));
    const known=invoices.filter(b=>finite(b.open));
    const outstanding=known.length?totalBy(known,'open'):null;
    const coveredBanks=new Set(known.map(b=>b.banco));
    const currentBills=known.length>0&&known.length===invoices.length&&cards.size===coveredBanks.size
      &&invoices.every(b=>b.state==='ok'&&b.updatedAt?.slice(0,10)>=today)
      &&data.syncStatus?.state==='success';
    const entries=(data.entries||[]).filter(e=>e.currency==='BRL'&&e.status==='POSTED'&&e.date?.slice(0,7)===month&&e.date<=today&&finite(e.amount)&&e.amount>0);
    const external=entries.filter(e=>['income','external'].includes(data.entryOverrides?.[e.id]||e.kind));
    const expenses=(data.txs||[]).filter(t=>finite(t.amount)&&(t.status||'POSTED')==='POSTED'&&t.date<=today&&(t.origem==='cartao'?t.fatura===month:t.origem==='conta'&&t.date?.slice(0,7)===month));
    const cov=data.entriesCoverage||{},covered=!data.exemplo&&Array.isArray(data.entries)&&cov.state==='ok'&&cov.from<=month+'-01'&&cov.to>=today&&data.syncStatus?.state==='success';
    const incoming=entries.length||covered?totalBy(external,'amount'):null;
    const outgoing=expenses.length?totalBy(expenses,'amount'):null;
    return {month,outstanding,currentBills,invoiceCount:invoices.length,knownCount:known.length,incoming,outgoing,covered,flow:finite(incoming)&&finite(outgoing)?(cents(incoming)-cents(outgoing))/100:null};
  }
  function overview(a,i,c,hasA,hasI,incomplete,data){
    const host=E('div','wealth-overview'),grid=E('div','wealth-overview-metrics');
    const cash=hasA?sum(a):null,invest=hasI?sum(i):null,assets=hasA||hasI?(cents(sum(a))+cents(sum(i)))/100:null;
    const actual=c==='BRL'?monthSummary(data,new Intl.DateTimeFormat('sv-SE',{timeZone:'America/Sao_Paulo',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date())):null;
    const monthName=actual?new Intl.DateTimeFormat('pt-BR',{month:'long',year:'numeric',timeZone:'UTC'}).format(new Date(actual.month+'-01T00:00:00Z')):'';
    function card(title,n,desc,cls='',sign=false){
      const el=E('section','card wealth-metric wealth-summary-card '+cls);el.append(E('span','wealth-kicker',title),colored(E('strong','wealth-value',fmt(n,c)),sign?n:0),E('p','wealth-note',desc));grid.append(el);return el
    }
    card('Ativos financeiros conhecidos',assets,incomplete||!hasA||!hasI?'Subtotal · cobertura incompleta':'Saldo de contas + investimentos líquidos','wealth-total');
    card('Caixa disponível',cash,'Saldos bancários conhecidos','wealth-cash');
    if(actual){
      card('Faturas em aberto · '+monthName,actual.outstanding,actual.outstanding===null?'Sem valor oficial conciliado':(actual.currentBills?'Faturas oficiais conhecidas':'Subtotal conhecido · dados parciais ou anteriores'),'wealth-credit');
      const f=card('Resultado observado · '+monthName,actual.flow,'Entradas externas menos despesas líquidas registradas','wealth-flow',true);
      const stats=E('div','wealth-flow-stats');
      stats.append(E('span','wealth-note wealth-value','Entradas: '+fmt(actual.incoming,c)),E('span','wealth-note wealth-value','Despesas: '+fmt(actual.outgoing,c)));
      f.append(stats);f.append(E('small','wealth-state',(actual.covered?'Histórico consultado; ':'Cobertura parcial; ')+'não é fluxo de caixa bancário.'));
    }else card('Investimentos · valor líquido',invest,'Posições conhecidas nesta moeda');
    const chart=panel('Composição dos ativos');chart.classList.add('wealth-allocation-panel');
    const layout=E('div','wealth-allocation-layout'),donut=E('div','wealth-donut'),hub=E('div','wealth-donut-hub');
    const proportions=finite(cash)&&finite(invest)&&cash>=0&&invest>=0&&assets>0;
    if(proportions){
      const portion=cash/assets*100;
      donut.style.background='conic-gradient(var(--wealth-cash-color) 0% '+portion+'%, var(--wealth-invest-color) '+portion+'% 100%)';
    }else donut.classList.add('wealth-donut-empty');
    hub.append(E('small','wealth-state','Total conhecido'),E('b','wealth-value',fmt(assets,c)));donut.append(hub);
    const legend=E('div','wealth-allocation-legend');
    for(const [title,amount,cls] of [['Saldo em contas',cash,'wealth-cash-dot'],['Investimentos líquidos',invest,'wealth-invest-dot']]){
      const line=E('div','wealth-allocation-line'),name=E('div','wealth-allocation-name');name.append(E('i','wealth-dot '+cls),E('span','',title));
      if(proportions)name.append(E('span','wealth-state wealth-value',pct(amount/assets*100)));
      line.append(name,value(amount,c));legend.append(line);
    }
    layout.append(donut,legend);chart.append(layout);
    if(!proportions)chart.append(E('p','wealth-note','Distribuição percentual indisponível com componentes negativos, nulos ou não informados.'));
    if(incomplete)chart.append(E('p','wealth-note','A composição representa apenas os valores conhecidos.'));
    if(actual){
      const estimate=finite(assets)&&finite(actual.outstanding)?(cents(assets)-cents(actual.outstanding))/100:null;
      const net=E('div','wealth-net');net.append(E('div','wealth-net-head','Patrimônio após faturas conhecidas'),colored(E('strong','wealth-value',fmt(estimate,c)),estimate),E('p','wealth-note','Estimativa dos ativos conhecidos menos faturas conciliadas em aberto de '+monthName+'. Não inclui outras dívidas, faturas de outros meses ou posições cripto externas.'));
      if(estimate===null)net.append(E('p','wealth-note','Sem dados suficientes para calcular este subtotal.'));
      chart.append(net);
    }
    host.append(grid,chart);return host;
  }
  // Cenário nominal constante: sem aportes, custos, impostos ou inflação.
  function projectValue(initial,annual,years){return initial*Math.pow(1+annual/100,years)}
  const projectionSettings=new Map();
  function projection(rows,c){
    const box=panel('Projeção de patrimônio');box.classList.add('wealth-project');
    const eligible=rows.filter(r=>finite(r.balance)&&r.balance>0);
    if(!eligible.length){box.append(E('p','wealth-note','Não há investimentos com saldo positivo informado nesta moeda para simular.'));return box}
    const settings=projectionSettings.get(c)||{years:10,rate:8,id:'all'};projectionSettings.set(c,settings);
    box.append(E('p','wealth-note','Simule o crescimento das posições com saldo positivo informado, nesta moeda, com juros compostos.'));
    const controls=E('div','wealth-project-controls'),position=E('label','wealth-project-label','Posição'),select=E('select','wealth-project-input');
    const all=E('option','','Todas as posições positivas');all.value='all';select.append(all);
    eligible.forEach(r=>{const opt=E('option','',r.name+' · '+r.bank);opt.value='asset:'+r.id;select.append(opt)});
    select.value=settings.id;if(!select.value){select.value='all';settings.id='all'}position.append(select);
    const rateLabel=E('label','wealth-project-label','Retorno anual hipotético (%)'),rate=E('input','wealth-project-input');rate.type='number';rate.min='-99';rate.max='100';rate.step='0.1';rate.value=settings.rate;rateLabel.append(rate);
    controls.append(position,rateLabel);box.append(controls);
    const duration=E('label','wealth-project-duration'),durationHead=E('span','wealth-project-duration-head'),yearsLabel=E('strong','',''),slider=E('input','wealth-project-slider');durationHead.append(E('span','','Horizonte da projeção'),yearsLabel);slider.type='range';slider.min='0';slider.max='30';slider.step='1';slider.value=settings.years;duration.append(durationHead,slider);const ticks=E('div','wealth-project-ticks');for(const y of [0,5,10,15,20,25,30])ticks.append(E('span','',y+'a'));box.append(duration,ticks);
    const result=E('div','wealth-project-result'),chart=E('div','wealth-project-chart'),assumptions=E('p','wealth-note','Taxa inicial ilustrativa de 8% ao ano, editável. Não usa rentabilidade passada como previsão. Valores nominais, sem aportes, retiradas, impostos, taxas ou inflação. Não é garantia de retorno.');box.append(result,chart,assumptions);
    function update(){
      settings.years=Number(slider.value);settings.id=select.value;yearsLabel.textContent=settings.years+(settings.years===1?' ano':' anos');
      if(rate.value===''||!Number.isFinite(Number(rate.value))||Number(rate.value)<-99||Number(rate.value)>100){result.replaceChildren(E('p','wealth-note','Informe um retorno anual entre -99% e 100%.'));chart.replaceChildren();return}
      settings.rate=Number(rate.value);const selected=settings.id==='all'?eligible:eligible.filter(r=>'asset:'+r.id===settings.id),initial=sum(selected),future=projectValue(initial,settings.rate,settings.years),gain=future-initial;
      result.replaceChildren();for(const [label,n,cls] of [['Valor atual',initial,''],['Valor projetado',future,'wealth-project-future'],['Ganho / perda estimado',gain,gain>=0?'wealth-positive':'wealth-negative']]){const metric=E('div','wealth-project-metric');metric.append(E('span','wealth-state',label),colored(E('strong','wealth-value '+cls,fmt(n,c)),label==='Ganho / perda estimado'?n:0));result.append(metric)}
      chart.replaceChildren();const milestones=[...new Set([0,...Array.from({length:5},(_,i)=>Math.round(settings.years*(i+1)/5))])],points=milestones.map(y=>({y,v:projectValue(initial,settings.rate,y)})),max=Math.max(...points.map(p=>p.v),1);
      for(const p of points){const column=E('div','wealth-project-column'),track=E('div','wealth-project-bar-track'),bar=E('div','wealth-project-bar');bar.style.height=(p.v/max*100)+'%';track.append(bar);column.append(E('span','wealth-value wealth-project-chart-value',fmt(p.v,c)),track,E('span','wealth-state',p.y===0?'Hoje':p.y+'a'));chart.append(column)}
    }
    select.addEventListener('change',update);rate.addEventListener('input',update);slider.addEventListener('input',update);update();return box;
  }
  function render(data){
    root.replaceChildren();message.textContent='';if(!data?.items?.length){const empty=panel('Seu patrimônio ainda não foi consultado');empty.classList.add('wealth-empty');empty.append(E('p','wealth-note','Clique em Atualizar patrimônio para consultar somente os bancos e investimentos autorizados no Pluggy Passport.'));root.append(empty);return}
    const items=data.items;const allRows={accounts:[],investments:[]};let duplicate=false,unspecified=false;const seen={accounts:new Set(),investments:new Set()};
    for(const item of items)for(const kind of ['accounts','investments'])for(const r of item[kind].rows){if(seen[kind].has(r.id)){duplicate=true;continue}seen[kind].add(r.id);if(!r.currency||!finite(r.balance)){unspecified=true;continue}allRows[kind].push({...r,bank:item.name,coverage:item[kind].state})}
    const incomplete=duplicate||unspecified||items.some(i=>['accounts','investments'].some(k=>i[k].state!=='ok'));
    message.textContent='Última tentativa: '+new Date(data.updatedAt).toLocaleString('pt-BR')+(incomplete?' · Consulte a cobertura abaixo.':' · Consulta concluída.');
    if(incomplete)root.append(E('p','wealth-note wealth-warning','Os totais são parciais ou incluem dados anteriores. Valores não informados e IDs duplicados não são somados.'));
    const currencies=[...new Set([...allRows.accounts,...allRows.investments].map(r=>r.currency))].sort((a,b)=>a==='BRL'?-1:b==='BRL'?1:a.localeCompare(b));
    if(!currencies.length){const empty=panel('Sem valores retornados');empty.append(E('p','wealth-note','Confira a cobertura de cada instituição. Não há valores suficientes para calcular o patrimônio.'));root.append(empty)}
    for(const c of currencies){const a=allRows.accounts.filter(r=>r.currency===c),i=allRows.investments.filter(r=>r.currency===c);const completeFor=kind=>items.every(x=>x[kind].state==='ok'&&x[kind].rows.every(r=>r.currency&&(r.currency!==c||finite(r.balance))));const completeA=completeFor('accounts'),completeI=completeFor('investments');const hasA=a.length>0||completeA,hasI=i.length>0||completeI;root.append(E('h2','wealth-currency',c+(incomplete?' · valores conhecidos':'')));root.append(overview(a,i,c,hasA,hasI,incomplete,window.__DADOS||{}));root.append(projection(i,c));
      const cols=E('div','wealth-duo');cols.append(distribution('Saldo disponível por banco',a,r=>r.bank,c),distribution('Investimentos por instituição',i,r=>r.bank,c),distribution('Investimentos por tipo de ativo',i,r=>type[r.type]||r.type,c));
      const income=panel('Desempenho das posições');
      const original=i.filter(r=>finite(r.original));
      if(original.length){income.append(E('p','wealth-sub','Capital originalmente aplicado · '+original.length+' de '+i.length+' posições'),value(totalBy(original,'original'),c))}
      const official=i.filter(r=>variationSource(r)==='reported'),estimated=i.filter(r=>variationSource(r)==='estimated');
      if(official.length){const p=totalBy(official,'profit');income.append(E('p','wealth-sub','Lucro/prejuízo informado · '+official.length+' de '+i.length+' posições'),colored(value(p,c),p))}
      if(estimated.length){const p=estimated.reduce((s,r)=>s+cents(variation(r)),0)/100;income.append(E('p','wealth-sub','Variação estimada · '+estimated.length+' de '+i.length+' posições'),colored(value(p,c),p),E('p','wealth-note','Saldo líquido menos capital original conhecido. Não considera retiradas nem dividendos.'))}
      if(!official.length&&!estimated.length)income.append(E('p','wealth-note','Open Finance não informa rentabilidade histórica. Sem saldo e capital original juntos, não podemos calcular uma variação. Taxa contratada não é rendimento obtido.'));
      const distributions=i.filter(r=>r.distributions?.state==='ok');
      const net=distributions.filter(r=>finite(r.distributions.net)),gross=distributions.filter(r=>finite(r.distributions.gross));
      if(net.length)income.append(E('p','wealth-sub','Distribuições líquidas observadas · '+net.length+' de '+i.length+' posições'),value(net.reduce((s,r)=>s+cents(r.distributions.net),0)/100,c));
      if(gross.length)income.append(E('p','wealth-sub','Distribuições brutas observadas · '+gross.length+' de '+i.length+' posições'),value(gross.reduce((s,r)=>s+cents(r.distributions.gross),0)/100,c));
      if(i.length)income.append(E('p','wealth-note','Dividendos, cupons e juros consultados gradualmente, nos últimos 365 dias de cada consulta. Cobertura: '+distributions.length+'/'+i.length+' posições; bruto e líquido não devem ser somados.'));
      cols.append(income);root.append(cols);
    }
    const inv=panel('Carteira de investimentos'),groups=new Map();
    for(const item of items)for(const r of item.investments.rows){const key=r.type==='EQUITY'&&subtype[r.subtype]?subtype[r.subtype]:(type[r.type]||r.type||'Outros');const list=groups.get(key)||[];list.push({...r,bank:item.name,coverage:item.investments.state});groups.set(key,list)}
    for(const [group,positions] of [...groups].sort((a,b)=>a[0].localeCompare(b[0],'pt-BR'))){
      const details=E('details','wealth-collapse'),summary=E('summary','wealth-summary'),name=E('div','wealth-summary-text');
      details.open=opened.has(group);
      details.addEventListener('toggle',()=>{if(details.open)opened.add(group);else opened.delete(group)});
      name.append(E('b','',group),E('small','wealth-state',positions.length+' '+(positions.length===1?'posição':'posições')));
      const totals=E('span','wealth-value wealth-group-total'),currencies=[...new Set(positions.map(r=>r.currency).filter(Boolean))];
      totals.textContent=currencies.map(c=>{const rows=positions.filter(r=>r.currency===c&&finite(r.balance));return rows.length?fmt(sum(rows),c):'—'}).join(' · ')||'Não informado';
      summary.append(name,totals,E('span','wealth-chevron','⌄'));details.append(summary);
      const table=E('table','wealth-table'),wrap=E('div','wealth-scroll'),thead=E('thead'),header=E('tr');
      for(const t of ['Ativo / instituição','Saldo líquido','Capital aplicado','Variação / lucro','Rentabilidade','Distribuições','Vencimento'])header.append(E('th','',t));
      thead.append(header);table.append(thead);const tbody=E('tbody');
      for(const r of positions){
        const tr=E('tr'),title=E('td');title.append(E('b','',r.name),E('small','',r.bank+(r.coverage==='stale'?' · dados anteriores':'')));
        if(r.subtype)title.append(E('small','',subtype[r.subtype]||r.subtype));
        if(r.referenceDate)title.append(E('small','','Ref. '+day(r.referenceDate)));
        tr.append(title,E('td','wealth-value',r.currency?fmt(r.balance,r.currency):'Moeda não informada'),E('td','wealth-value',r.currency?fmt(r.original,r.currency):'Não informado'));
        const perf=E('td'),v=variation(r),source=variationSource(r);
        perf.append(colored(E('b','wealth-value',r.currency?fmt(v,r.currency):'Não informado'),v));
        if(source){perf.append(E('small','',source==='reported'?'Informado pela instituição':'Variação estimada'));if(finite(r.original)&&r.original>0&&finite(v))perf.append(colored(E('small','wealth-value',pct(v/r.original*100)+' sobre o capital'),v))}
        tr.append(perf);const rate=E('td');for(const [k,label] of [['lastMonthRate','Mês'],['lastTwelveMonthsRate','12 meses'],['annualRate','Ano'],['fixedAnnualRate','Taxa anual contratada'],['rate',r.rateType?'Taxa · '+r.rateType:'Taxa contratada']])if(finite(r[k]))rate.append(E('small','',label+': '+pct(r[k])));
        if(!rate.children.length)rate.textContent='Não informado';tr.append(rate);
        const d=E('td'),ds=r.distributions;
        if(ds&&ds.lastSuccessAt){
          if(finite(ds.net)&&r.currency)d.append(E('b','wealth-value',fmt(ds.net,r.currency)),E('small','','Líquido informado'));
          if(finite(ds.gross)&&r.currency)d.append(E('small','wealth-value','Bruto: '+fmt(ds.gross,r.currency)));
          if(!finite(ds.net)&&!finite(ds.gross))d.append(E('small','',ds.count===0?'Nenhuma distribuição encontrada':'Valor não informado'));
          d.append(E('small','',day(ds.from)+' a '+day(ds.to)+(ds.state!=='ok'?' · dados anteriores/parciais':'')));
        }else d.textContent='Consulta pendente/indisponível';
        tr.append(d,E('td','',day(r.dueDate)));tbody.append(tr);
      }
      table.append(tbody);wrap.append(table);details.append(wrap);inv.append(details);
    }
    if(!groups.size)inv.append(E('p','wealth-note','Nenhum investimento retornado. Confira a cobertura abaixo.'));root.append(inv);
    const coverage=panel('Cobertura das conexões');for(const item of items){const line=E('div','wealth-line'),name=E('span','',item.name),details=E('span','wealth-state','Saldo: '+state[item.accounts.state]+' · Investimentos: '+state[item.investments.state]+(item.accounts.lastSuccessAt?' · saldo consultado '+day(item.accounts.lastSuccessAt):'')+(item.investments.lastSuccessAt?' · carteira consultada '+day(item.investments.lastSuccessAt):''));line.append(name,details);coverage.append(line)}root.append(coverage,E('p','wealth-note wealth-foot','Ativos financeiros = saldo bancário disponível + valor líquido dos investimentos conhecidos, por moeda, sem conversão cambial. A estimativa após faturas deduz somente valores conciliados do mês atual, sem outras dívidas ou bens não conectados. O resultado observado usa lançamentos por mês de fatura ou data da conta, sem transferências internas, investimentos, entradas de origem incerta ou estornos como renda. Alguns bancos podem apresentar sobreposição entre saldo e aplicações automáticas; confirme a composição na instituição.'));
  }
  render(window.__DADOS?.wealth);window.addEventListener('af-data',()=>{if(window.__DADOS?.wealth)render(window.__DADOS.wealth)});btn.addEventListener('click',async()=>{btn.disabled=true;message.textContent='Consultando conexões autorizadas…';try{const result=await cloudPost('/api/wealth',{});window.__DADOS.wealth=result.wealth;render(result.wealth)}catch(e){message.textContent=e.message}finally{btn.disabled=false}});
  const hide=document.getElementById('wealth-hide');const updateHide=()=>{hide.textContent=document.body.classList.contains('ocultar')?'Mostrar valores':'Ocultar valores'};updateHide();hide.addEventListener('click',()=>{document.body.classList.toggle('ocultar');try{localStorage.setItem('ctrl-ocultar',document.body.classList.contains('ocultar')?'1':'0')}catch{}updateHide()});
})();
