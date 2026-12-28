import unittest,tempfile,os
from pathlib import Path
from copy import deepcopy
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
