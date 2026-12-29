(()=>{
  const E=(tag,cls,text)=>{let el=document.createElement(tag);if(cls)el.className=cls;if(text!==undefined)el.textContent=text;return el};
  const $=id=>document.getElementById(id), D=()=>window.__DADOS||{};
  const amt=v=>Number.isFinite(v)?new Intl.NumberFormat('pt-BR',{style:'currency',currency:'BRL'}).format(v):'Não informado';
  const sum=(rows,field='amount')=>rows.reduce((s,r)=>s+Math.round(r[field]*100),0)/100;
  const monthNow=()=>new Intl.DateTimeFormat('sv-SE',{year:'numeric',month:'2-digit',timeZone:'America/Sao_Paulo'}).format(new Date());
  const current=()=>window.__AF_VIEW||{month:monthNow(),bank:'todos'};
  const names=()=>Object.fromEntries((D().contas||[]).map(c=>[c.banco,c.nome||c.banco]));
  const bankName=b=>names()[b]||b;
  const kinds={income:'Receita identificada',external:'Transferência externa',internal:'Transferência própria',investment:'Investimentos',refund:'Estornos',unknown:'Não classificado'};
  const date=s=>typeof s==='string'?s.slice(0,10).split('-').reverse().join('/'):'—';
  const entries=(m,b='todos')=>(D().entries||[]).filter(x=>x.date?.startsWith(m)&&x.currency==='BRL'&&x.status==='POSTED'&&Number.isFinite(x.amount)&&(b==='todos'||x.banco===b));
  function coverageComplete(m){const c=D().entriesCoverage;return !!c?.from&&!!c?.to&&c.state==='ok'&&m>=c.from.slice(0,7)&&m<c.to.slice(0,7)&&!(m===c.from.slice(0,7)&&!c.from.endsWith('-01'))&&(!D().syncStatus||D().syncStatus.state==='success')}
  function coverage(m){
    const c=D().entriesCoverage;
    if(!c||!c.from||!c.to||m<c.from.slice(0,7)||m>c.to.slice(0,7))return 'Fora do histórico confirmado ou ainda sem sincronização.';
    const partial=!coverageComplete(m);
    return partial?'Cobertura parcial ou mês em andamento: valores conhecidos, não um fechamento.':'Histórico consultado; créditos sem identificação não são tratados como receita.';
  }
  function cash(){
    let data=D().wealth,seen=new Set(),rows=[],incomplete=!data?.items?.length,dup=false;
    for(const item of data?.items||[]){if(item.accounts?.state!=='ok')incomplete=true;for(const r of item.accounts?.rows||[]){if(seen.has(r.id)){dup=true;continue}seen.add(r.id);if(r.currency==='BRL'&&Number.isFinite(r.balance))rows.push(r);if(!r.currency||!Number.isFinite(r.balance))incomplete=true}}
    const total=rows.length?sum(rows,'balance'):null, m=current().month, es=entries(m);
    const available=coverageComplete(m);
    $('af-cash-value').textContent=amt(total);
    $('af-cash-status').textContent=total===null?'Atualize os saldos no Pluggy.':(incomplete||dup?'Saldo conhecido · parcial ou anterior':'Saldos bancários conhecidos')+(data?.updatedAt?' · tentativa '+date(data.updatedAt):'');
    $('af-income-label').textContent='Entradas brutas · '+m.split('-').reverse().join('/');
    $('af-income-value').textContent=amt(es.length||available?sum(es):null);
    $('af-income-note').textContent='Inclui créditos que não são renda. '+(coverage(m).startsWith('Histórico')?'':'Cobertura limitada.');
  }
  function billSummary(){
    const host=$('cards'); if(!host)return;
    host.querySelector('.af-bill-block')?.remove();
    const m=current().month,b=current().bank;const rows=(D().bills||[]).filter(r=>r.month===m&&r.currency==='BRL'&&(b==='todos'||r.banco===b));
    const wrap=E('div','af-bill-block');const grid=E('div','af-bill-summary');
    for(const [key,title] of [['paid','Fatura já paga'],['open','Em aberto']]){
      const known=rows.filter(r=>Number.isFinite(r[key]));const v=known.length?sum(known,key):null;
      const box=E('div');box.append(E('span','af-kicker',title),E('strong','af-sensitive',amt(v)));if(known.length&&known.length!==rows.length)box.append(E('span','af-note','Subtotal conhecido'));grid.append(box);
    }
    wrap.append(grid);
    const msg=!rows.length?'Sem fatura oficial disponível neste mês. Sincronize os bancos.':(rows.some(r=>r.state!=='ok'||r.paid==null||r.open==null)||['partial','failed'].includes(D().syncStatus?.state))?'Valores oficiais conhecidos · cobertura incompleta ou anterior.':'Valores oficiais das faturas retornadas pelo banco.';
    wrap.append(E('p','af-note',msg+(D().syncStatus?.state==='failed'?' Última sincronização falhou.':D().syncStatus?.state==='partial'?' Última sincronização parcial.':'')));
    if(rows.length){const details=E('details','af-bill-breakdown');details.append(E('summary','','Detalhar por fatura'));for(const r of rows){const l=E('div');l.append(E('span','',bankName(r.banco)+' · vence '+date(r.dueDate)+' · consulta '+date(r.updatedAt)),E('span','af-sensitive','Total '+amt(r.total)),E('span','af-sensitive','Pago '+amt(r.paid)),E('span','af-sensitive','Aberto '+amt(r.open)));details.append(l)}wrap.append(details)}
    host.querySelector('.crd-h')?.before(wrap);
  }
  let pg=0;const limit=30, month=$('af-entry-month'), bank=$('af-entry-bank'), kind=$('af-entry-kind');
  month.value=current().month;
  for(const [key,name] of Object.entries(names())){const option=E('option','',name);option.value=key;bank.append(option)}
  function renderEntries(){
    const m=month.value||monthNow(), rows=entries(m,bank.value), c=coverage(m);
    const covered=coverageComplete(m);
    const summary=$('af-entry-summary');summary.replaceChildren();
    for(const [title,subset,note] of [['Créditos brutos',rows,'Todos os créditos bancários confirmados'],['Receita identificada',rows.filter(r=>r.kind==='income'),'Somente receitas identificadas'],['Transferências externas',rows.filter(r=>r.kind==='external'),'Não necessariamente renda']]){
      const el=E('div','card');el.append(E('span','af-kicker',title),E('strong','af-money',amt(subset.length||covered?sum(subset):null)),E('span','af-note',note));summary.append(el);
    }
    $('af-entry-coverage').textContent=c;
    const filtered=rows.filter(r=>kind.value==='todos'||r.kind===kind.value).sort((a,b)=>b.date.localeCompare(a.date)||a.id.localeCompare(b.id));
    const last=Math.max(0,Math.ceil(filtered.length/limit)-1);pg=Math.min(pg,last);
    const tbody=$('af-entry-rows');tbody.replaceChildren();
    for(const r of filtered.slice(pg*limit,(pg+1)*limit)){const tr=E('tr');for(const v of [date(r.date),r.desc,bankName(r.banco),kinds[r.kind]||'Não classificado',amt(r.amount)])tr.append(E('td','',v));tbody.append(tr)}
    if(!filtered.length){const tr=E('tr'),td=E('td','af-note','Nenhum crédito retornado para este filtro.');td.colSpan=5;tr.append(td);tbody.append(tr)}
    $('af-entry-page').textContent=(filtered.length?pg*limit+1:0)+'–'+Math.min((pg+1)*limit,filtered.length)+' de '+filtered.length;
    $('af-entry-prev').disabled=pg===0;$('af-entry-next').disabled=pg===last;
  }
  for(const el of [month,bank,kind])el.addEventListener('change',()=>{pg=0;renderEntries()});
  $('af-entry-prev').onclick=()=>{pg--;renderEntries()};$('af-entry-next').onclick=()=>{pg++;renderEntries()};
  $('af-refresh-cash').addEventListener('click',async e=>{let b=e.currentTarget;b.disabled=true;$('af-cash-status').textContent='Atualizando bancos autorizados…';try{await cloudPost('/api/wealth',{});location.reload()}catch(err){$('af-cash-status').textContent=err.message;b.disabled=false}});
  window.addEventListener('af-view',()=>{cash();billSummary()});
  document.querySelector('.nav')?.addEventListener('keydown',e=>{if((e.key==='Enter'||e.key===' ')&&e.target.matches('a[data-nav]')){e.preventDefault();e.target.click()}});
  document.addEventListener('click',e=>{if(e.target.closest('[data-nav="entradas"]')){month.value=current().month;bank.value=current().bank;pg=0;renderEntries()}});
  cash();billSummary();renderEntries();
})();
