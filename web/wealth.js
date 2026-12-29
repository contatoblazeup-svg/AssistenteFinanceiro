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
  function metric(grid,name,v,c,extra){const card=E('section','card wealth-metric '+(extra||''));card.append(E('span','wealth-sub',name),E('strong','wealth-value',v===null?'Não informado':fmt(v,c)));grid.append(card)}
  function distribution(title,rows,key,c){const box=panel(title),values=grouped(rows,key),positive=values.reduce((s,g)=>s+Math.max(0,g.v),0);if(!values.length)box.append(E('p','wealth-note','Nenhuma posição com valor informado.'));for(const g of values){const row=E('div','wealth-line');row.append(E('span','',g.name+(positive>0&&g.v>=0?' · '+(g.v/positive*100).toLocaleString('pt-BR',{maximumFractionDigits:1})+'%':'')),value(g.v,c));if(positive>0&&g.v>=0){const tr=E('div','wealth-track'),fill=E('i','wealth-fill');fill.style.width=(g.v/positive*100)+'%';tr.append(fill);row.append(tr)}box.append(row)}return box}
  function render(data){
    root.replaceChildren();message.textContent='';if(!data?.items?.length){const empty=panel('Seu patrimônio ainda não foi consultado');empty.classList.add('wealth-empty');empty.append(E('p','wealth-note','Clique em Atualizar patrimônio para consultar somente os bancos e investimentos autorizados no Pluggy Passport.'));root.append(empty);return}
    const items=data.items;const allRows={accounts:[],investments:[]};let duplicate=false,unspecified=false;const seen={accounts:new Set(),investments:new Set()};
    for(const item of items)for(const kind of ['accounts','investments'])for(const r of item[kind].rows){if(seen[kind].has(r.id)){duplicate=true;continue}seen[kind].add(r.id);if(!r.currency||!finite(r.balance)){unspecified=true;continue}allRows[kind].push({...r,bank:item.name,coverage:item[kind].state})}
    const incomplete=duplicate||unspecified||items.some(i=>['accounts','investments'].some(k=>i[k].state!=='ok'));
    message.textContent='Última tentativa: '+new Date(data.updatedAt).toLocaleString('pt-BR')+(incomplete?' · Consulte a cobertura abaixo.':' · Consulta concluída.');
    if(incomplete)root.append(E('p','wealth-note wealth-warning','Os totais são parciais ou incluem dados anteriores. Valores não informados e IDs duplicados não são somados.'));
    const currencies=[...new Set([...allRows.accounts,...allRows.investments].map(r=>r.currency))].sort((a,b)=>a==='BRL'?-1:b==='BRL'?1:a.localeCompare(b));
    if(!currencies.length){const empty=panel('Sem valores retornados');empty.append(E('p','wealth-note','Confira a cobertura de cada instituição. Não há valores suficientes para calcular o patrimônio.'));root.append(empty)}
    for(const c of currencies){const a=allRows.accounts.filter(r=>r.currency===c),i=allRows.investments.filter(r=>r.currency===c);const completeA=items.every(x=>x.accounts.state==='ok'),completeI=items.every(x=>x.investments.state==='ok');const hasA=a.length>0||completeA,hasI=i.length>0||completeI;const grid=E('div','wealth-grid');root.append(E('h2','wealth-currency',c+(incomplete?' · valores conhecidos':'')));metric(grid,'Saldo bancário disponível',hasA?sum(a):null,c);metric(grid,'Investimentos · valor líquido',hasI?sum(i):null,c);metric(grid,'Patrimônio financeiro'+(incomplete?' parcial':''),hasA||hasI?sum(a)+sum(i):null,c,'wealth-total');root.append(grid);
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
    const coverage=panel('Cobertura das conexões');for(const item of items){const line=E('div','wealth-line'),name=E('span','',item.name),details=E('span','wealth-state','Saldo: '+state[item.accounts.state]+' · Investimentos: '+state[item.investments.state]+(item.accounts.lastSuccessAt?' · saldo consultado '+day(item.accounts.lastSuccessAt):'')+(item.investments.lastSuccessAt?' · carteira consultada '+day(item.investments.lastSuccessAt):''));line.append(name,details);coverage.append(line)}root.append(coverage,E('p','wealth-note wealth-foot','Patrimônio = saldo bancário disponível + valor líquido dos investimentos conhecidos, por moeda, sem conversão cambial. Não inclui cartões, dívidas ou bens não conectados. Alguns bancos podem apresentar sobreposição entre saldo e aplicações automáticas; confirme a composição na instituição.'));
  }
  render(window.__DADOS?.wealth);window.addEventListener('af-data',()=>{if(window.__DADOS?.wealth)render(window.__DADOS.wealth)});btn.addEventListener('click',async()=>{btn.disabled=true;message.textContent='Consultando conexões autorizadas…';try{const result=await cloudPost('/api/wealth',{});window.__DADOS.wealth=result.wealth;render(result.wealth)}catch(e){message.textContent=e.message}finally{btn.disabled=false}});
  const hide=document.getElementById('wealth-hide');const updateHide=()=>{hide.textContent=document.body.classList.contains('ocultar')?'Mostrar valores':'Ocultar valores'};updateHide();hide.addEventListener('click',()=>{document.body.classList.toggle('ocultar');try{localStorage.setItem('ctrl-ocultar',document.body.classList.contains('ocultar')?'1':'0')}catch{}updateHide()});
})();
