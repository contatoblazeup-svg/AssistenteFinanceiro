(()=>{
  const E=(tag,cls,text)=>{let el=document.createElement(tag);if(cls)el.className=cls;if(text!==undefined)el.textContent=text;return el};
  const $=id=>document.getElementById(id), D=()=>window.__DADOS||{};
  const amt=v=>Number.isFinite(v)?new Intl.NumberFormat('pt-BR',{style:'currency',currency:'BRL'}).format(v):'Não informado';
  const sum=(rows,field='amount')=>rows.reduce((s,r)=>s+Math.round(r[field]*100),0)/100;
  const monthNow=()=>new Intl.DateTimeFormat('sv-SE',{year:'numeric',month:'2-digit',timeZone:'America/Sao_Paulo'}).format(new Date());
  const current=()=>window.__AF_VIEW||{month:monthNow(),bank:'todos'};
  const names=()=>Object.fromEntries((D().contas||[]).map(c=>[c.banco,c.nome||c.banco]));
  const bankName=b=>names()[b]||b;
  const kinds={income:'Receita identificada',external:'Transferência externa',internal:'Transferência própria',investment:'Investimentos',refund:'Estornos',unknown:'Origem a revisar'};
  const methods={pix:'Pix recebidos',deposit:'Depósitos recebidos',transfer:'Transferências recebidas',other:'Outros créditos'};
  const verified=r=>['income','external','refund'].includes(r.kind); // resgates/transferências próprias não aumentam renda
  function method(r){
    if(Object.hasOwn(methods,r.method))return r.method;
    const n=String(r.desc||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
    if(/\bpix\b/.test(n))return 'pix';if(/\bdeposito\b|\bdeposit\b/.test(n))return 'deposit';if(/\bted\b|\bdoc\b|\btransferencia\b|\btransfer\b/.test(n))return 'transfer';return 'other';
  }
  const date=s=>typeof s==='string'?s.slice(0,10).split('-').reverse().join('/'):'—';
  const entries=(m,b='todos')=>(D().entries||[]).filter(x=>x.date?.startsWith(m)&&x.currency==='BRL'&&x.status==='POSTED'&&Number.isFinite(x.amount)&&(b==='todos'||x.banco===b)).map(x=>{
    const overrides=D().entryOverrides||{};
    const v=Object.hasOwn(overrides,x.id)?overrides[x.id]:null;
    return Object.hasOwn(kinds,v)?{...x,originalKind:x.kind,kind:v,manual:true}:x;
  });
  function coverageComplete(m){const c=D().entriesCoverage;return !!c?.from&&!!c?.to&&c.state==='ok'&&m>=c.from.slice(0,7)&&m<c.to.slice(0,7)&&!(m===c.from.slice(0,7)&&!c.from.endsWith('-01'))&&D().syncStatus?.state!=='failed'}
  function coverage(m){
    const c=D().entriesCoverage;
    if(!c||!c.from||!c.to||m<c.from.slice(0,7)||m>c.to.slice(0,7))return 'Fora do histórico confirmado ou ainda sem sincronização.';
    const partial=!coverageComplete(m);
    return partial?'Histórico parcial ou mês em andamento. Veja abaixo os créditos conhecidos e os que precisam de revisão.':'Histórico consultado; transferências próprias e créditos de origem incerta não entram no total recebido.';
  }
  function cash(){
    let data=D().wealth,seen=new Set(),rows=[],incomplete=!data?.items?.length,dup=false;
    for(const item of data?.items||[]){if(item.accounts?.state!=='ok')incomplete=true;for(const r of item.accounts?.rows||[]){if(seen.has(r.id)){dup=true;continue}seen.add(r.id);if(r.currency==='BRL'&&Number.isFinite(r.balance))rows.push(r);if(!r.currency||!Number.isFinite(r.balance))incomplete=true}}
    const total=rows.length?sum(rows,'balance'):null;
    $('af-cash-value').textContent=amt(total);
    $('af-cash-status').textContent=total===null?'Atualize os saldos no Pluggy.':(incomplete||dup?'Saldo conhecido · parcial ou anterior':'Saldos bancários conhecidos')+(data?.updatedAt?' · tentativa '+date(data.updatedAt):'');
  }
  function billSummary(){
    const host=$('cards'); if(!host)return;
    host.querySelector('.af-bill-block')?.remove();
    const m=current().month,b=current().bank;const cards=new Set((D().contas||[]).filter(c=>c.cartao===true).map(c=>c.banco));const rows=(D().bills||[]).filter(r=>r.month===m&&r.currency==='BRL'&&cards.has(r.banco)&&(b==='todos'||r.banco===b));
    const wrap=E('div','af-bill-block');const grid=E('div','af-bill-summary');
    for(const [key,title] of [['paid','Cartão · valor já pago'],['open','Cartão · saldo em aberto']]){
      const known=rows.filter(r=>Number.isFinite(r[key]));const v=known.length?sum(known,key):null;
      const box=E('div');box.append(E('span','af-kicker',title),E('strong','af-sensitive',amt(v)));if(known.length&&known.length!==rows.length)box.append(E('span','af-note','Subtotal conhecido'));grid.append(box);
    }
    wrap.append(grid);
    const msg=!rows.length?'Sem fatura oficial disponível neste mês. Sincronize os bancos.':(rows.some(r=>r.state!=='ok'||r.paid==null||r.open==null)||['partial','failed'].includes(D().syncStatus?.state))?'Valores oficiais conhecidos · cobertura incompleta ou anterior.':'Valores oficiais de faturas de cartão de crédito retornados pelo banco.';
    wrap.append(E('p','af-note',msg+(D().syncStatus?.state==='failed'?' Última sincronização falhou.':D().syncStatus?.state==='partial'?' Última sincronização parcial.':'')));
    if(rows.length){const details=E('details','af-bill-breakdown');details.append(E('summary','','Detalhar por fatura'));for(const r of rows){const l=E('div');l.append(E('span','',bankName(r.banco)+' · vence '+date(r.dueDate)+' · consulta '+date(r.updatedAt)),E('span','af-sensitive','Total '+amt(r.total)),E('span','af-sensitive','Pago '+amt(r.paid)),E('span','af-sensitive','Aberto '+amt(r.open)));details.append(l)}wrap.append(details)}
    host.querySelector('.crd-h')?.before(wrap);
  }
  const month=$('af-entry-month'), bank=$('af-entry-bank'), kind=$('af-entry-kind'), methodFilter=$('af-entry-method');
  month.value=current().month;
  const expanded=new Set(), limits=new Map();
  function updateBanks(){
    const previous=bank.value; bank.replaceChildren();const all=E('option','','Todas');all.value='todos';bank.append(all);
    for(const [key,name] of Object.entries(names())){const option=E('option','',name);option.value=key;bank.append(option)}
    bank.value=[...bank.options].some(x=>x.value===previous)?previous:'todos';
  }
  async function applyEntryKind(r,next,button,status,controls){
    if(typeof cloudPost!=='function'){status.textContent='Esta ação requer o painel online.';return}
    button.disabled=true;for(const c of controls)c.disabled=true;status.textContent='Salvando…';
    try{
      const response=await cloudPost('/api/entry-override',{id:r.id,kind:next});
      if(response.entryOverrides&&typeof response.entryOverrides==='object')D().entryOverrides=response.entryOverrides;
      else {const updated={...(D().entryOverrides||{})};if(next===null)delete updated[r.id];else Object.defineProperty(updated,r.id,{value:next,enumerable:true,writable:true,configurable:true});D().entryOverrides=updated}
      $('af-entry-feedback').textContent=next===null?'Classificação automática restaurada.':'Classificação manual salva: '+kinds[next]+'.';
      window.dispatchEvent(new Event('af-data'));
    }catch(err){status.textContent=err.message||'Não foi possível salvar.';button.disabled=false;for(const c of controls)c.disabled=false}
  }
  function entryClassCell(r){
    const td=E('td','af-entry-class-cell'), title=E('div','',kinds[r.kind]||'Origem a revisar');
    td.append(title);
    if(r.manual)td.append(E('span','af-note','Classificação manual'));
    if(typeof cloudPost!=='function')return td;
    const openButton=E('button','af-entry-edit',r.manual?'Alterar classificação':'Classificar');openButton.type='button';openButton.setAttribute('aria-expanded','false');td.append(openButton);
    const editor=E('div','af-entry-editor');editor.hidden=true;
    const select=E('select');select.setAttribute('aria-label','Classificação da entrada');
    const opt=E('option','','Automática · '+(kinds[r.originalKind||r.kind]||'Origem a revisar'));opt.value='__auto';select.append(opt);
    for(const [id,label] of Object.entries(kinds)){const o=E('option','',label);o.value=id;select.append(o)}
    select.value=r.manual?r.kind:'__auto';
    const actions=E('div','af-entry-editor-actions'), save=E('button','btn-s','Salvar'), cancel=E('button','btn-s','Cancelar'), status=E('span','af-note');
    status.setAttribute('role','status');save.type=cancel.type='button';save.disabled=true;actions.append(save,cancel);editor.append(select,actions,status);td.append(editor);
    openButton.onclick=()=>{editor.hidden=false;openButton.hidden=true;openButton.setAttribute('aria-expanded','true');select.focus()};
    cancel.onclick=()=>{editor.hidden=true;openButton.hidden=false;openButton.setAttribute('aria-expanded','false');openButton.focus();select.value=r.manual?r.kind:'__auto';save.disabled=true;status.textContent=''};
    select.onchange=()=>{save.disabled=select.value===(r.manual?r.kind:'__auto')};
    save.onclick=()=>applyEntryKind(r,select.value==='__auto'?null:select.value,save,status,[select,cancel]);
    return td;
  }
  function renderEntries(){
    const m=month.value||monthNow(), rows=entries(m,bank.value), c=coverage(m), confirmed=rows.filter(verified), uncertain=rows.filter(r=>r.kind==='unknown');
    const summary=$('af-entry-summary');summary.replaceChildren();
    const hasRows=rows.length>0, covered=coverageComplete(m), value=subset=>amt(subset.length||covered||hasRows?sum(subset):null);
    function metric(title, subset,note, primary=false){
      const el=E('div','card'+(primary?' af-highlight':''));el.append(E('span','af-kicker',title),E('strong','af-money',value(subset)),E('span','af-note'+(note.includes('R$')?' af-sensitive':''),note));summary.append(el);
    }
    metric('Total recebido identificado',confirmed,'Exclui transferências próprias, resgates e valores a revisar.',true);
    const reviewNote=rail=>{const pending=uncertain.filter(r=>method(r)===rail);return pending.length?amt(sum(pending))+' a revisar; fora do total.':'Somente origem identificada.'};
    metric('Pix recebidos',confirmed.filter(r=>method(r)==='pix'),reviewNote('pix'));
    metric('Depósitos recebidos',confirmed.filter(r=>method(r)==='deposit'),reviewNote('deposit'));
    metric('Créditos a revisar',uncertain,'Mostrados abaixo, não incluídos no total recebido.');
    $('af-entry-coverage').textContent=c+(hasRows&&!covered?' Os subtotais são apenas do que foi identificado.':'')+(!hasRows?' Se a conta tem créditos, aguarde a próxima sincronização do banco.':'');
    const host=$('af-entry-groups');host.replaceChildren();
    const filtered=rows.filter(r=>(kind.value==='todos'||r.kind===kind.value)&&(methodFilter.value==='todos'||method(r)===methodFilter.value))
                       .sort((a,b)=>b.date.localeCompare(a.date)||a.id.localeCompare(b.id));
    const sections=[
      ['confirmed','Entradas identificadas',r=>verified(r),'Incluídas no total recebido; estornos não são renda.'],
      ['review','A revisar',r=>r.kind==='unknown','Créditos sem identificação suficiente da titularidade. Não incluídos no total.'],
      ['own','Transferências entre minhas contas',r=>r.kind==='internal','Excluídas do total recebido.'],
      ['invest','Investimentos e resgates',r=>r.kind==='investment','Movimentações de patrimônio próprio, excluídas do total recebido.']
    ];
    let shown=0;
    for(const [key,title,match,note] of sections){
      const subset=filtered.filter(match);if(!subset.length)continue;shown+=subset.length;
      const section=E('section','af-entry-section');const header=E('div','af-entry-section-title');header.append(E('h3','',title),E('strong','af-sensitive',value(subset)));section.append(header,E('p','af-note',note));
      for(const [rail,label] of Object.entries(methods)){
        const items=subset.filter(r=>method(r)===rail);if(!items.length)continue;
        const id=m+'|'+bank.value+'|'+key+'|'+rail;
        const details=E('details','af-entry-group'), head=E('summary','af-entry-group-head');
        head.append(E('span','af-group-chevron','›'),E('span','af-entry-group-name',label),E('span','af-note',items.length+' créditos'),E('strong','af-sensitive',amt(sum(items))));details.append(head);
        details.open=expanded.has(id);
        function fill(){
          details.querySelector('.af-entry-group-content')?.remove();
          if(!details.open)return;
          const content=E('div','af-entry-group-content'), wrap=E('div','af-table-wrap'), table=E('table','af-table'), thead=E('thead'), tr=E('tr');
          for(const v of ['Data','Descrição','Instituição','Classificação','Valor'])tr.append(E('th','',v));thead.append(tr);table.append(thead);
          const tbody=E('tbody'), max=limits.get(id)||30;
          for(const r of items.slice(0,max)){const line=E('tr');for(const v of [date(r.date),r.desc,bankName(r.banco)])line.append(E('td','',v));line.append(entryClassCell(r),E('td','af-sensitive',amt(r.amount)));tbody.append(line)}
          table.append(tbody);wrap.append(table);content.append(wrap);
          if(items.length>max){const more=E('button','btn-s','Mostrar mais ('+max+' de '+items.length+')');more.type='button';more.onclick=()=>{limits.set(id,max+30);fill()};content.append(more)}
          details.append(content);
        }
        details.addEventListener('toggle',()=>{if(details.open)expanded.add(id);else expanded.delete(id);fill()});fill();section.append(details);
      }
      host.append(section);
    }
    if(!shown)host.append(E('p','af-note af-empty','Nenhum crédito retornado para este filtro.'));
    $('af-entry-count').textContent=shown+' '+(shown===1?'crédito':'créditos')+' neste filtro';
  }
  updateBanks();
  for(const el of [month,bank,kind,methodFilter])el.addEventListener('change',renderEntries);
  $('af-refresh-cash').addEventListener('click',async e=>{let b=e.currentTarget;b.disabled=true;$('af-cash-status').textContent='Atualizando bancos autorizados…';try{await cloudPost('/api/wealth',{});location.reload()}catch(err){$('af-cash-status').textContent=err.message;b.disabled=false}});
  window.addEventListener('af-view',()=>{cash();billSummary()});
  window.addEventListener('af-data',()=>{updateBanks();cash();billSummary();renderEntries()});
  document.querySelector('.nav')?.addEventListener('keydown',e=>{if((e.key==='Enter'||e.key===' ')&&e.target.matches('a[data-nav]')){e.preventDefault();e.target.click()}});
  document.addEventListener('click',e=>{if(e.target.closest('[data-nav="entradas"]')){month.value=current().month;bank.value=current().bank;renderEntries()}});
  cash();billSummary();renderEntries();
})();
