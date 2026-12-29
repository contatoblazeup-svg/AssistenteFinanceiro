import unittest,tempfile,os
from pathlib import Path
from copy import deepcopy
from datetime import datetime, timezone, timedelta
from pluggy_client import PluggyClient, PluggyError
from unittest.mock import patch
import wealth,storage,cloud
import test_cloud

class Fake:
    def __init__(self): self.fail=set()
    def item(self,i):return {'id':i,'connector':{'name':'Banco teste'},'status':'UPDATED'}
    def accounts(self,i):
        if 'accounts' in self.fail:raise RuntimeError()
        return [{'id':'bank','type':'BANK','name':'Corrente','balance':250.55,'currencyCode':'BRL'}, {'id':'card','type':'CREDIT','balance':900,'currencyCode':'BRL'}]
    def investments(self,i):
        if 'investments' in self.fail:raise RuntimeError()
        return [{'id':'inv','name':'CDB','balance':1000,'currencyCode':'BRL','type':'FIXED_INCOME','amountProfit':42,'amountOriginal':958,'fixedAnnualRate':12.3,'dueDate':'2027-12-31T00:00:00Z'},{'id':'usd','balance':15,'currencyCode':'USD','type':'ETF'}]

class WealthTests(unittest.TestCase):
    def test_collection(self):
        result=wealth.refresh(Fake(),{'i'})['items'][0]
        self.assertEqual(len(result['accounts']['rows']),1)
        self.assertEqual(result['accounts']['rows'][0]['balance'],250.55)
        self.assertEqual(result['investments']['rows'][0]['dueDate'],'2027-12-31')
        self.assertEqual(result['investments']['rows'][1]['currency'],'USD')
    def test_failure_preserves_one_product(self):
        f=Fake();old=wealth.refresh(f,{'i'});f.fail={'investments'};new=wealth.refresh(f,{'i'},old)['items'][0]
        self.assertEqual(new['investments']['state'],'stale');self.assertEqual(new['investments']['rows'],old['items'][0]['investments']['rows']);self.assertEqual(new['accounts']['state'],'ok')
    def test_missing_never_zero(self):
        f=Fake();f.accounts=lambda i:[{'id':'one','type':'BANK','currencyCode':'BRL'}]
        r=wealth.refresh(f,{'i'})['items'][0]['accounts'];self.assertIsNone(r['rows'][0]['balance']);self.assertEqual(r['state'],'partial')
    def test_unselected_not_retained(self):
        old=wealth.refresh(Fake(),{'old'});new=wealth.refresh(Fake(),{'new'},old);self.assertEqual([i['itemId'] for i in new['items']],['new'])
    def test_storage_roundtrip(self):
        data=wealth.refresh(Fake(),{'i'});payload={'txs':[],'contas':[],'wealth':data}
        with tempfile.TemporaryDirectory() as td:
            db=Path(td)/'test.db';storage.import_payload(payload,db);self.assertEqual(storage.export_payload(db)['wealth'],data);storage.set_budget(500,db);self.assertEqual(storage.export_payload(db)['wealth'],data)
    def test_balance_capital_estimate_and_profit_precedence(self):
        inv=wealth.investment({'id':'a','balance':125,'currencyCode':'BRL','amountOriginal':100})
        self.assertEqual(wealth.position_performance(inv),(25,'estimated'))
        inv['profit']=0
        self.assertEqual(wealth.position_performance(inv),(0,'reported'))
        inv['profit']=None;inv['status']='TOTAL_WITHDRAWAL'
        self.assertEqual(wealth.position_performance(inv),(None,None))
        inv['status']='ACTIVE';inv['original']=None
        self.assertEqual(wealth.position_performance(inv),(None,None))
    def test_interest_distributions_separate_from_redemptions(self):
        f=Fake()
        f.investment_transactions=lambda id,st,en:[{'id':'int','type':'INTEREST','date':en,'amount':30,'netAmount':20,'movementType':'DEBIT'},{'id':'sell','type':'SELL','date':en,'amount':400,'netAmount':400},{'id':'am','type':'AMORTIZATION','date':en,'amount':100}]
        now=datetime(2026,12,29,tzinfo=timezone.utc)
        d=wealth.refresh(f,{'i'},now=now)
        r=d['items'][0]['investments']['rows'][0]
        self.assertEqual(r['distributions']['gross'],30);self.assertEqual(r['distributions']['net'],20)
        self.assertEqual(r['distributions']['count'],1);self.assertEqual(r['profit'],42)
        self.assertEqual(r['performance'],42);self.assertEqual(r['performanceSource'],'reported')
        def fail(*args): raise ValueError()
        f.investment_transactions=fail
        stale=wealth.refresh(f,{'i'},d,now=now+timedelta(days=1))['items'][0]['investments']['rows'][0]
        self.assertEqual(stale['distributions']['state'],'stale')
        self.assertEqual(stale['distributions']['lastSuccessAt'],r['distributions']['lastSuccessAt'])
        self.assertEqual(stale['distributions']['gross'],30);self.assertEqual(stale['balance'],1000)
    def test_missing_interest_net_not_invented(self):
        f=Fake()
        f.investment_transactions=lambda id,st,en:[{'id':'one','type':'INTEREST','date':en,'amount':12},{'id':'two','type':'INTEREST','date':en,'amount':5, 'netAmount':4}]
        d=wealth.refresh(f,{'i'})['items'][0]['investments']['rows'][0]['distributions']
        self.assertEqual(d['gross'],17);self.assertIsNone(d['net'])
    def test_distribution_queries_bounded_and_rotate(self):
        f=Fake();f.investments=lambda i:[{'id':f'asset-{n}','balance':100,'currencyCode':'BRL'} for n in range(7)]
        ids=[]
        f.investment_transactions=lambda id,st,en:ids.append(id) or []
        now=datetime(2026,12,29,tzinfo=timezone.utc)
        d=wealth.refresh(f,{'i'},now=now)
        self.assertEqual(len(ids),3)
        self.assertIsNone(d['items'][0]['investments']['rows'][0]['distributions']['gross'])
        wealth.refresh(f,{'i'},d,now=now+timedelta(days=1))
        self.assertEqual(len(ids),6);self.assertEqual(len(set(ids)),6)
    def test_interest_endpoint_cursor_bound_and_parameters(self):
        c=PluggyClient('a','b')
        calls=[]
        def request(method,path,**kwargs):
            calls.append((method,path,kwargs))
            return {'results':[{'id':str(len(calls))}],'next':'?after='+str(len(calls))}
        c._request=request
        with self.assertRaises(PluggyError):
            c.investment_transactions('asset','2025-01-01','2025-12-31')
        self.assertEqual(len(calls),2)
        self.assertIn('/v2/investments/asset/transactions?',calls[0][1])
        self.assertIn('dateFrom=2025-01-01',calls[0][1]);self.assertIn('dateTo=2025-12-31',calls[0][1])
        self.assertEqual(calls[0][2]['retry_limit'],0)
    def test_duplicates_rejected(self):
        data=wealth.refresh(Fake(),{'i'});data['items'][0]['accounts']['rows']*=2
        with self.assertRaises(ValueError):wealth.validate_wealth(data)

class WealthCloudTests(test_cloud.CloudTests):
    def test_wealth_sync(self):
        with patch.dict(os.environ,{'PLUGGY_ITEM_IDS':'i','PLUGGY_CLIENT_ID':'fake','PLUGGY_CLIENT_SECRET':'fake'}),patch.object(cloud,'PluggyClient',return_value=Fake()):
            self.assertEqual(self.req('/api/wealth','POST',{})[0],200)
        self.assertIn('wealth',self.row['payload']);self.assertEqual(self.req('/api/settings','POST',{'meta':12})[0],200);self.assertIn('wealth',self.row['payload'])
    def test_wealth_no_auth(self):self.assertEqual(self.req('/api/wealth','POST',{},auth=False)[0],401)
    def test_wealth_csrf(self):self.assertEqual(self.req('/api/wealth','POST',{},origin='https://evil.example')[0],403)
    def test_wealth_panel(self):self.assertIn(b'wealth-sync',self.req()[2])
