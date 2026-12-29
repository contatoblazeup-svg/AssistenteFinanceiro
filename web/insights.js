(()=>{
  const analysis=document.getElementById('insight-content'), reports=document.getElementById('report-content');
  if(!analysis||!reports)return;
  const monthInput=document.getElementById('report-month'), reportStatus=document.getElementById('report-status'), analysisStatus=document.getElementById('insight-status');
  const reportBtn=document.getElementById('report-refresh'), analysisBtn=document.getElementById('insight-refresh'), printBtn=document.getElementById('report-print');
  const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n};
  const f=x=>typeof x==='number'&&Number.isFinite(x);
  const money=(v,c='BRL')=>{if(!f(v))return '—';try{return new Intl.NumberFormat('pt-BR',{style:'currency',currency:c}).format(v)}catch{return String(v)+' '+c}};
  const pct=v=>f(v)?v.toLocaleString('pt-BR',{maximumFractionDigits:2})+'%':'—';
  const day=d=>typeof d==='string'?d.slice(0,10).split('-').reverse().join('/'):'—';
  const monthLabel=d=>typeof d==='string'?d.slice(5,7)+'/'+d.slice(2,4):'—';
  const panel=title=>{const n=el('section','card insight-panel');if(title)n.append(el('h2','',title));return n};
  const note=t=>el('p','insight-note',t);
  const warn=t=>el('p','insight-warning',t);
  const clip=x=>f(x)?Math.max(0,Math.min(x,100)):0;
  const types={FIXED_INCOME:'Renda fixa',EQUITY:'Renda variável',ETF:'ETF',MUTUAL_FUND:'Fundos',COE:'COE',SECURITY:'Títulos',OTHER:'Outros'};
  let selected='month',explicitMonth=false,fetchedAnalysis=false,fetchedReports=false,seqA=0,seqR=0;
  printBtn.disabled=true;
  const metric=(title,value,caption,cls='')=>{const n=el('article','card insight-metric');n.append(el('span','insight-label',title),el('strong','insight-value '+cls,value));if(caption)n.append(el('small','insight-small',caption));return n};
  const dashboardGrid=(...cards)=>{const n=el('div','insight-grid');n.append(...cards);return n};
  const track=(p,cls='')=>{const t=el('div','insight-track '+cls),i=el('i');i.style.width=clip(p)+'%';t.append(i);return t};
  const line=(name,val,share,detail)=>{const n=el('div','insight-line'),a=el('div','insight-name',name);if(detail)a.append(el('p','insight-small',detail));n.append(a,el('strong','insight-value',val));if(f(share))n.append(track(share));return n};
  function comparison(d,key){
    const x=d.changes?.[key];if(!x)return 'Sem comparação consistente';
    const v=(x.amount>0?'+':'')+money(x.amount);
    return (f(x.percent)?(x.percent>0?'+':'')+pct(x.percent)+' · ':'')+v+' vs. período anterior';
  }
  function periodName(d){return ({month:'Mensal',quarter:'Trimestral',semester:'Semestral',year:'Anual'})[d.period]||'Relatório'}
  function method(d){const n=panel('Como esta análise é calculada'),ul=el('ul','insight-method');for(const t of d.methodology||[])ul.append(el('li','',t));n.append(ul);return n}
  function coverage(d){
    const cur=d.current;
    if(d.demo)return warn('Modo demonstração: estes valores são fictícios. Sincronize suas instituições antes de interpretar o diagnóstico.');
    if(d.syncState!=='success')return warn('Sincronização não concluída ou não disponível. Há risco de registros ausentes ou desatualizados.');
    if(!cur.incomeCovered)return warn('A janela de entradas deste período não está integralmente observada. Exibimos somente valores conhecidos, sem inferir renda ausente.');
    return note('A fonte é o histórico observado das instituições conectadas. Revise a cobertura, pois a ausência de um lançamento não significa que ele não exista.'+(cur.entryManualCount?' '+cur.entryManualCount+' entrada(s) foram classificadas por você.':''));
  }
  function healthBox(d){
    const h=d.health,n=panel();n.classList.add('insight-hero');
    const summary=el('div','insight-scorebox'),ring=el('div','insight-ring insight-sensitive');ring.style.setProperty('--progress',clip(h.score)+'%');
    ring.setAttribute('aria-label',f(h.score)?'Indicador de saúde financeira '+h.score+' de 100':'Indicador de saúde financeira indisponível');
    const inner=el('div');inner.append(el('strong','',f(h.score)?String(h.score):'—'),el('small','','de 100'));ring.append(inner);
    summary.append(el('h2','','Saúde financeira'),ring,el('span','insight-tag',h.status==='available'?'Indicadores disponíveis':h.status==='provisional'?'Score provisório':'Histórico insuficiente'),note(h.coveredWeight+'% do peso dos indicadores disponível'),note('Base: '+day(h.from)+' a '+day(h.to)),note('Indicador experimental em reais, não pontuação oficial de crédito.'));
    if(h.status==='provisional'&&h.range){summary.append(el('p','insight-warning','Faixa pelos critérios observados: '+h.range.min.toLocaleString('pt-BR')+'–'+h.range.max.toLocaleString('pt-BR')+' pontos. O número acima é um indicador normalizado, não um score completo.'))}
    if(h.status==='insufficient')summary.append(note('Para calcular, precisamos de renda e despesas confirmadas ou saldo disponível com despesas de ao menos um mês encerrado.'))
    const cols=el('div','insight-components');
    for(const c of h.components){const box=el('div','insight-component'),r=el('div');r.append(el('span','',c.label),el('strong','insight-value',f(c.points)?c.points.toLocaleString('pt-BR')+' / '+c.weight+' pontos':'Sem dados'));box.append(r,track(f(c.points)?c.points/c.weight*100:0,'insight-sensitive'),el('small','insight-small',c.hint));cols.append(box)}
    n.append(summary,cols);return n;
  }
  function wealthBox(d,root){
    const w=d.wealth||{},keys=Object.keys(w.currencies||{});
    if(!keys.length){const n=panel('Patrimônio e rentabilidade');n.append(note('Atualize o patrimônio na aba correspondente. Sem posições conhecidas, não calculamos taxas ou concentração.'));root.append(n,note('Não sou consultor financeiro. A análise é informativa e educacional e não recomenda compra ou venda de ativos específicos.'));return}
    for(const cur of keys){
      const a=w.currencies[cur],n=panel('Rentabilidade e desempenho · '+cur),rates=el('div','insight-duo');
      const v=a.positionPerformance||{},dd=a.distributions||{};
      n.append(dashboardGrid(metric('Variação sobre o capital',pct(v.rate),f(v.rate)?v.positions+'/'+v.totalPositions+' posições · '+v.estimatedPositions+' estimada(s), sem anualização':'Capital original ou saldo ausente',f(v.rate)&&v.rate<0?'insight-negative':''),metric('Lucro líquido informado',money(v.reportedProfit,cur),'Valores reportados pela instituição',f(v.reportedProfit)&&v.reportedProfit<0?'insight-negative':''),metric('Variação estimada',money(v.estimatedVariation,cur),'Saldo líquido menos capital originalmente investido',f(v.estimatedVariation)&&v.estimatedVariation<0?'insight-negative':''),metric('Distribuições líquidas',money(dd.net,cur),(dd.netPositions||0)+'/'+(dd.totalPositions||0)+' posições com valor líquido informado')));
      n.append(note('Estimativas de variação não representam rentabilidade histórica: não incluem retiradas ou fluxos intermediários. Distribuições são separadas, não some bruto, líquido e variação. '+(dd.observedPositions||0)+'/'+(dd.totalPositions||0)+' posições com consulta de rendimentos recente nos últimos 365 dias.'));
      if(f(dd.gross))n.append(line('Distribuições brutas conhecidas',money(dd.gross,cur),null,(dd.grossPositions||0)+' posições com valor bruto informado'));
      const ks=[['lastMonthRate','Último mês'],['lastTwelveMonthsRate','Últimos 12 meses'],['annualRate','Ano informado']];
      for(const [k,label] of ks){const r=a.rates[k];rates.append(metric(label,pct(r.rate),f(r.coverage)?'Cobertura de saldo: '+pct(r.coverage)+' · '+r.positions+'/'+r.totalPositions+' posições':'Taxa não informada pelas instituições',f(r.rate)&&r.rate<0?'insight-negative':''))}
      const p=a.sincePurchase;rates.append(metric('Lucro oficial sobre capital aplicado',pct(p.rate),f(p.rate)?p.positions+'/'+p.totalPositions+' posições com capital e lucro informado · não anualizado':'Capital ou lucro não informado',f(p.rate)&&p.rate<0?'insight-negative':''));
      n.append(rates,note('Taxas de desempenho informadas (média ponderada pelo saldo) não fazem parte dos dados compartilhados pelo Open Finance. Quando ausentes, não são substituídas por taxas contratadas, como % do CDI. A variação acima usa saldo e capital original quando disponíveis.'));
      if(!a.investmentsFresh)n.append(warn('A carteira tem conexões parciais, antigas ou valores não informados. A concentração e a rentabilidade podem representar apenas parte do patrimônio.'));
      root.append(n);
      const duo=el('div','insight-duo'),byType=panel('Distribuição por tipo · '+cur),byBank=panel('Distribuição por instituição · '+cur);
      for(const t of a.types)byType.append(line(types[t.type]||t.type,money(t.amount,cur),t.share,pct(t.share)+' das posições conhecidas'));
      for(const t of a.institutions)byBank.append(line(t.name,money(t.amount,cur),t.share,pct(t.share)+' das posições conhecidas'));
      if(!a.types.length)byType.append(note('Nenhuma posição positiva conhecida.'));
      if(!a.institutions.length)byBank.append(note('Nenhuma posição positiva conhecida.'));
      duo.append(byType,byBank);root.append(duo);
    }
    root.append(note('Não sou consultor financeiro. A análise é informativa e educacional, não recomenda compra ou venda de ativos específicos nem substitui avaliação do seu perfil e dos riscos.'));
  }
  function feedbackBox(d,title='Hábitos e oportunidades',filter=()=>true){
    const n=panel(title),items=el('div','insight-feedback');
    const matched=(d.feedback||[]).filter(filter);
    for(const v of matched){
      const row=el('article','insight-feedback-item'),icon=el('span','insight-feedback-icon',v.kind==='saving'?'$':v.kind==='investment'?'↗':'◎'),copy=el('div');
      icon.setAttribute('aria-hidden','true');
      copy.append(el('h3','',v.title));
      if(f(v.amount))copy.append(el('strong','insight-value',money(v.amount)));
      copy.append(el('p','insight-sensitive',v.text));row.append(icon,copy);items.append(row);
    }
    if(!matched.length)items.append(note('Ainda não há informações suficientes para destacar uma oportunidade.'));
    n.append(items);return n;
  }
  function spending(d){
    const a=panel('Categorias de despesa'),b=panel('Hábitos de compra'),cur=d.current;
    for(const c of cur.categories.slice(0,8))a.append(line(c.label,money(c.amount),c.share,c.count+' lançamentos · '+pct(c.share)+' dos gastos brutos'));
    if(!cur.categories.length)a.append(note('Nenhum gasto bruto observado no período.'));
    b.append(line('Ticket médio dos lançamentos',money(cur.averageTicket)),line('Lançamentos de despesa',String(cur.positiveCount)),line('Parcelas registradas',String(cur.installmentCount)));
    for(const t of cur.merchants.slice(0,4))b.append(line(t.name,money(t.amount),null,t.count+' lançamentos em '+t.months+' '+(t.months===1?'mês':'meses')));
    if(!cur.merchants.length)b.append(note('Nenhum estabelecimento a destacar.'));
    const duo=el('div','insight-duo');duo.append(a,b);return duo;
  }
  function flowCards(d){
    const cur=d.current;
    return dashboardGrid(
      metric('Despesas líquidas registradas',money(cur.expense),comparison(d,'expense')),
      metric('Entradas externas confirmadas',money(cur.received),cur.incomeCovered?comparison(d,'received'):'Histórico parcial ou indisponível'),
      metric('Renda confirmada',money(cur.income),cur.incomeCovered?comparison(d,'income'):'Não confundir com transferências'),
      metric('Margem analítica',money(cur.margin),f(cur.savingsRate)?'Proporção da renda: '+pct(cur.savingsRate):'Cobertura insuficiente ou renda zero',f(cur.margin)?cur.margin<0?'insight-negative':'insight-positive':'')
    );
  }
  function entryBreakdown(d){
    const n=panel('O que entrou nas contas'),k=d.current.entryKinds,names={income:'Renda confirmada',external:'Recebimentos externos não classificados como renda',internal:'Transferências entre próprias contas',investment:'Resgates / movimentações de investimento',refund:'Estornos ou reembolsos',unknown:'Origem ainda não identificada'};
    if(!k){n.append(note('Nenhuma entrada disponível para o período.'));return n}
    for(const name of Object.keys(names))n.append(line(names[name],money(k[name]),null,['internal','investment','unknown'].includes(name)?'Não somado ao total de entradas externas':''));
    if(d.current.entryManualCount)n.append(note(d.current.entryManualCount+' '+(d.current.entryManualCount===1?'entrada classificada':'entradas classificadas')+' por você.'));
    n.append(note('Transferências entre contas próprias, movimentações de investimentos e créditos sem titularidade confirmada não entram no total externo. A margem usa somente renda confirmada, menos despesas registradas; não é o saldo bancário.'));
    return n;
  }
  function timeline(d){
    const n=panel('Evolução mensal'),legend=el('div','insight-legend');legend.append(el('span','','Despesas líquidas'),el('span','income','Renda confirmada'));n.append(legend);
    const rows=d.timeline||[];const max=Math.max(1,...rows.flatMap(r=>[r.expense,r.income].filter(f).map(v=>Math.abs(v))));
    const graph=el('div','insight-timeline');
    for(const r of rows){
      const row=el('div','insight-timeline-row'),bars=el('div','insight-timeline-bars'),numbers=el('div','insight-timeline-numbers insight-value');
      for(const [key,cls] of [['expense',''],['income','is-income']]){const t=el('div','insight-timeline-track'),z=el('i','insight-timeline-fill '+cls+' insight-sensitive');z.style.width=(f(r[key])?clip(Math.abs(r[key])/max*100):0)+'%';t.append(z);bars.append(t)}
      numbers.append(el('span','',money(r.expense)),el('span','',money(r.income)+(r.incomeCovered?'':f(r.income)?'*':'')));row.append(el('span','',monthLabel(r.month)),bars,numbers);graph.append(row);
    }
    n.append(graph,note('* renda observada sem cobertura integral. Traços representam valores indisponíveis. As barras têm magnitude absoluta; o sinal aparece no valor.'));
    return n;
  }
  function compareTable(d){
    const n=panel('Comparação com período anterior'),scroll=el('div','insight-scroll'),table=el('table','insight-data-table'),thead=el('thead'),r=el('tr');
    for(const h of ['Indicador','Período selecionado','Período de referência'])r.append(el('th','',h));thead.append(r);table.append(thead);
    const tb=el('tbody');
    for(const [k,label] of [['expense','Despesas líquidas'],['received','Entradas externas confirmadas'],['income','Renda confirmada'],['margin','Margem analítica']]){
      const row=el('tr');row.append(el('td','',label),el('td','insight-value',money(d.current[k])),el('td','insight-value',money(d.previous[k])));tb.append(row);
    }
    table.append(tb);scroll.append(table);n.append(scroll,note('Referência: '+day(d.previous.from)+' a '+day(d.previous.to)+'. '+(d.complete?'Período de mesma duração em meses.':'Comparação limitada ao mesmo número aproximado de dias do período em curso.')));
    return n;
  }
  function waiting(root){root.replaceChildren();const n=panel('Consultando análise');n.append(note('Calculando os indicadores com os dados disponíveis…'));root.append(n)}
  async function request(url){
    const r=await fetch(url,{credentials:'same-origin',cache:'no-store'});
    if(r.status===401){location.replace('/');throw Error('Sessão expirada.')}
    if(!r.ok){let j=await r.json().catch(()=>({}));throw Error(j.error||'Não foi possível consultar a análise.')}
    return r.json()
  }
  function renderAnalysis(d){
    analysis.replaceChildren();
    analysis.append(coverage(d),healthBox(d),flowCards(d));
    if(f(d.health.cashMonths)||f(d.health.overdue)){
      const extra=el('div','insight-duo');
      if(f(d.health.cashMonths))extra.append(metric('Reserva em caixa estimada',d.health.cashMonths.toLocaleString('pt-BR')+' meses','Despesas médias dos meses encerrados observados ('+(d.health.observedExpenseMonths||0)+'/3)'));
      if(f(d.health.overdue))extra.append(metric('Faturas vencidas conhecidas',money(d.health.overdue),'Faturas recentes com pagamento informado',d.health.overdue>0?'insight-negative':''));
      analysis.append(extra)
    }
    analysis.append(feedbackBox(d,'Oportunidades de economia e hábitos',v=>v.kind!=='investment'));
    wealthBox(d,analysis);analysis.append(feedbackBox(d,'Sugestões educacionais de diversificação',v=>v.kind==='investment'),note('Período dos gastos analisados: '+day(d.current.from)+' a '+day(d.current.to)+'. Consulte a aba Relatórios para alterar o período.'),method(d));
  }
  const reportOpen=new Set();
  function reportSection(panelNode){
    const title=panelNode.querySelector('h2'),key=title.textContent,details=el('details','card report-collapse'),summary=el('summary','report-summary');
    summary.append(el('span','',key),el('span','report-chevron','⌄'));title.remove();panelNode.classList.remove('card');details.dataset.reportSection=key;details.open=reportOpen.has(key);details.append(summary,panelNode);
    details.addEventListener('toggle',()=>{if(!details.isConnected||printingReport)return;if(details.open)reportOpen.add(key);else reportOpen.delete(key)});return details;
  }
  let printingReport=false,printStates=[];
  function preparePrint(){if(printingReport)return;printingReport=true;printStates=[...reports.querySelectorAll('details[data-report-section]')].map(n=>[n,n.open]);for(const [n] of printStates)n.open=true}
  function restorePrint(){if(!printingReport)return;for(const [n,wasOpen] of printStates)n.open=wasOpen;printingReport=false;printStates=[]}
  window.addEventListener('beforeprint',preparePrint);window.addEventListener('afterprint',restorePrint);
  function renderReport(d){
    reports.replaceChildren();
    const h=el('section','card insight-panel insight-report-title'),head=el('div');
    head.append(el('h2','',periodName(d)+' · '+day(d.current.from)+' a '+day(d.current.to)),note('Consulta em '+day(d.asOf)));h.append(head,el('span','insight-tag',d.complete?'Período encerrado':'Período em andamento'));
    reports.append(h,coverage(d),flowCards(d));
    const sections=[];
    if(d.current.pendingCount){const n=panel('Lançamentos pendentes');n.append(line('Despesas positivas ainda pendentes',money(d.current.pending),null,d.current.pendingCount+' lançamentos · excluídos das despesas líquidas'));sections.push(n)}
    sections.push(timeline(d),compareTable(d),...spending(d).children,entryBreakdown(d),feedbackBox(d,'Feedback do período',v=>v.kind!=='investment'),method(d));
    const tools=el('div','report-tools insight-no-print');tools.append(el('span','','Detalhes do relatório'));for(const [label,open] of [['Expandir todos',true],['Recolher todos',false]]){const button=el('button','insight-secondary',label);button.type='button';button.addEventListener('click',()=>reports.querySelectorAll('details[data-report-section]').forEach(n=>{n.open=open;if(open)reportOpen.add(n.dataset.reportSection);else reportOpen.delete(n.dataset.reportSection)}));tools.append(button)}
    reports.append(tools,...sections.map(reportSection));
    monthInput.value=d.selectedMonth;
    monthInput.max=d.asOf.slice(0,7);
    printBtn.disabled=false;
  }
  async function refreshAnalysis(){
    const seq=++seqA;analysisBtn.disabled=true;analysisStatus.textContent='Calculando…';waiting(analysis);
    try{const d=await request('/api/insights');if(seq!==seqA)return;renderAnalysis(d);fetchedAnalysis=true;analysisStatus.textContent=''}catch(err){if(seq!==seqA)return;analysis.replaceChildren();analysisStatus.textContent=err.message;fetchedAnalysis=false}finally{if(seq===seqA)analysisBtn.disabled=false}
  }
  async function refreshReport(){
    const seq=++seqR;reportBtn.disabled=true;printBtn.disabled=true;reportStatus.textContent='Consultando…';waiting(reports);
    try{
      const q=new URLSearchParams({period:selected});
      if(explicitMonth&&monthInput.value)q.set('month',monthInput.value);
      const d=await request('/api/insights?'+q);
      if(seq!==seqR)return;renderReport(d);fetchedReports=true;reportStatus.textContent='';
    }catch(err){if(seq!==seqR)return;reports.replaceChildren();reportStatus.textContent=err.message;fetchedReports=false}finally{if(seq===seqR)reportBtn.disabled=false}
  }
  function show(){
    const p=document.body.dataset.pg;
    if(p==='analise'&&!fetchedAnalysis&&!analysisBtn.disabled)refreshAnalysis();
    if(p==='relatorios'&&!fetchedReports&&!reportBtn.disabled)refreshReport();
  }
  analysisBtn.addEventListener('click',refreshAnalysis);reportBtn.addEventListener('click',refreshReport);
  document.querySelectorAll('[data-insight-period]').forEach(b=>b.addEventListener('click',()=>{selected=b.dataset.insightPeriod;document.querySelectorAll('[data-insight-period]').forEach(x=>{x.classList.toggle('on',x===b);x.setAttribute('aria-pressed',String(x===b))});refreshReport()}));
  monthInput.addEventListener('change',()=>{explicitMonth=!!monthInput.value;refreshReport()});printBtn.addEventListener('click',()=>{preparePrint();try{window.print()}finally{restorePrint()}});
  window.addEventListener('af-data',()=>{fetchedAnalysis=false;fetchedReports=false;show()});
  new MutationObserver(show).observe(document.body,{attributes:true,attributeFilter:['data-pg']});
  show();
})();
