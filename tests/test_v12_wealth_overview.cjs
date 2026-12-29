// Run: node tests/test_v12_wealth_overview.cjs
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'../web/wealth.js'),'utf8');
const start=source.indexOf('  function monthSummary('),end=source.indexOf('  function overview(',start);
assert(start>=0&&end>start);
const context=vm.createContext({});
vm.runInContext('const finite=x=>typeof x==="number"&&Number.isFinite(x), cents=x=>Math.round(x*100);const totalBy=(rs,k)=>rs.reduce((s,r)=>s+cents(r[k]),0)/100;'+source.slice(start,end),context);
const monthSummary=context.monthSummary,today='2026-12-29';
const data={
  contas:[{banco:'a',cartao:true},{banco:'b',cartao:false}],
  bills:[{id:'x',month:'2026-12',banco:'a',currency:'BRL',open:100.10,state:'ok',updatedAt:today+'T15:00:00Z'},{id:'y',month:'2026-12',banco:'a',currency:'BRL',open:20.20,state:'ok',updatedAt:today+'T15:00:00Z'},{month:'2026-12',banco:'b',currency:'BRL',open:999},{month:'2027-01',banco:'a',currency:'BRL',open:999},{month:'2026-12',banco:'a',currency:'USD',open:999}],
  entries:[{id:'pix',date:'2026-12-01',currency:'BRL',status:'POSTED',kind:'income',amount:1000},{date:today,currency:'BRL',status:'POSTED',kind:'external',amount:12.10},{date:today,currency:'BRL',status:'POSTED',kind:'internal',amount:2000},{date:today,currency:'BRL',status:'POSTED',kind:'refund',amount:10},{date:today,currency:'BRL',status:'POSTED',kind:'unknown',amount:999},{date:'2026-12-30',currency:'BRL',status:'POSTED',kind:'income',amount:999}],
  txs:[{date:'2026-11-29',fatura:'2026-12',origem:'cartao',status:'POSTED',amount:100},{date:today,origem:'conta',status:'POSTED',amount:50.10},{date:today,fatura:'2026-12',origem:'cartao',status:'POSTED',amount:-10},{date:today,fatura:'2026-12',origem:'cartao',status:'PENDING',amount:99},{date:today,fatura:'2027-01',origem:'cartao',status:'POSTED',amount:999},{date:'2026-12-30',origem:'conta',status:'POSTED',amount:999}],
  entriesCoverage:{state:'ok',from:'2026-12-01',to:today},syncStatus:{state:'success'}
};
const result=monthSummary(data,today);
assert.equal(result.outstanding,120.3);assert.equal(result.incoming,1012.1);assert.equal(result.outgoing,140.1);assert.equal(result.flow,872);assert.equal(result.currentBills,true);assert.equal(result.covered,true);
const adjusted=monthSummary({...data,entryOverrides:{pix:'internal'},syncStatus:{state:'partial'}},today);
assert.equal(adjusted.incoming,12.1);assert.equal(adjusted.currentBills,false);assert.equal(adjusted.covered,false);
const missing=monthSummary({},today);
assert.equal(missing.outstanding,null);assert.equal(missing.incoming,null);assert.equal(missing.outgoing,null);assert.equal(missing.flow,null);
const partial=monthSummary({...data,bills:[data.bills[0],{...data.bills[1],open:null,state:'partial'}]},today);
assert.equal(partial.outstanding,100.1);assert.equal(partial.currentBills,false);
console.log('Wealth overview: observed entries, invoices, refunds, pending and partial coverage OK.');
