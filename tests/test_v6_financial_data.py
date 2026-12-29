"""Entradas e faturas oficiais — dados fictícios, sem rede ou credenciais."""
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from copy import deepcopy
from pluggy_client import PluggyError
from sync_engine import build_payload
from sync_pluggy import merge_preserving_previous, sync_once
import storage

NOW = datetime(2026, 12, 29, 15, tzinfo=timezone.utc)
ITEMS = [{'id':'i1','connector':{'name':'Banco A'}}, {'id':'i2','connector':{'name':'Banco B'}}]
ACCOUNTS = {'i1':[{'id':'a1','type':'BANK','currencyCode':'BRL'},
                  {'id':'c1','type':'CREDIT','currencyCode':'BRL','creditData':{'balanceDueDate':'2027-01-10'}}],
            'i2':[{'id':'a2','type':'BANK','currencyCode':'BRL'}]}

def tx(i, desc, value, direction='CREDIT', **extra):
    return {'id':i, 'description':desc, 'type':direction, 'date':'2026-12-18',
            'amount':value, 'status':'POSTED', 'currencyCode':'BRL', **extra}

def bill(i, total, **extra):
    return {'id':i,'dueDate':'2026-12-20','totalAmount':total,'totalAmountCurrencyCode':'BRL', **extra}

def payment(i, amount, **extra):
    return {'id':i,'paymentDate':'2026-12-18','amount':amount,'currencyCode':'BRL', **extra}

def documents(doc1, doc2):
    return {'paymentData':{'payer':{'documentNumber':{'value':doc1}},
                           'receiver':{'documentNumber':{'value':doc2}}}}

def fixture(txs=None, bills=None):
    data={'a1':[],'a2':[],'c1':[]}
    data.update(txs or {})
    return build_payload(ITEMS, ACCOUNTS, {'c1':bills or []}, data, now=NOW)

class DataTests(unittest.TestCase):
    def test_entries_are_separate_from_expenses_and_classified(self):
        a1=[tx('salary','Salário',3500.15),tx('internal','Pix',101,**documents('11123456789','11123456789')),
            tx('investment','Resgate investimento',200),tx('refund','Estorno compra',50),
            tx('external','Pix recebido',90,**documents('11123456789','11123456780')),
            tx('unknown','Pix recebido',120),tx('loan','Crédito consignado salário',1000),
            tx('pending','Salário',12,status='PENDING'),tx('spend','Mercado',-100,'DEBIT')]
        p=fixture({'a1':a1,'a2':[tx('other','Compra',-20,'DEBIT')],'c1':[tx('cardpay','PAGAMENTO',-100)]})
        self.assertEqual({e['id']:e['kind'] for e in p['entries']},
            {'salary':'income','internal':'internal','investment':'investment','refund':'refund',
             'external':'external','unknown':'unknown','loan':'unknown'})
        self.assertEqual({t['id'] for t in p['txs']},{'spend','other'})
        self.assertEqual(next(e['amount'] for e in p['entries'] if e['id']=='salary'),3500.15)
        self.assertTrue(all(e['status']=='POSTED' and e['currency']=='BRL' for e in p['entries']))
        self.assertNotIn('11123456789',str(p['entries']))

    def test_transfer_match_is_not_inferred_as_income(self):
        a1=tx('out','Pix',-85,'DEBIT',paymentData={'endToEndId':'same','paymentMethod':'PIX'})
        a2=tx('in','Pix',85,paymentData={'endToEndId':'same','paymentMethod':'PIX'})
        p=fixture({'a1':[a1],'a2':[a2]})
        self.assertEqual(p['entries'][0]['kind'],'internal')
        del a2['paymentData']['endToEndId']; del a1['paymentData']['endToEndId']
        p=fixture({'a1':[a1],'a2':[a2]})
        self.assertEqual(p['entries'][0]['kind'],'unknown') # só valor/data

    def test_negative_or_future_credit_not_counted(self):
        p=fixture({'a1':[tx('bad','Salário',-10),tx('future','Salário',10,date='2027-01-01')]})
        self.assertEqual(p['entries'],[])
        self.assertEqual(p['entriesCoverage']['state'],'partial')
        self.assertIsNone(p['entriesCoverage']['from'])

    def test_bills_are_official_and_no_inferences(self):
        p=fixture(bills=[bill('paid',100,payments=[payment('p1',100)]),
                         bill('partial',100,payments=[payment('p2',23.15)]),
                         bill('zero',100,payments=[]),
                         bill('unknown',130),
                         bill('invalid',100,payments=[payment('p3',4,currencyCode='USD')]),
                         bill('dup',100,payments=[payment('p4',25),payment('p4',25)]),
                         bill('bad-dup',100,payments=[payment('p5',20),payment('p5',21)]),
                         bill('future',100,payments=[payment('p6',3,paymentDate='2027-01-02')]),
                         bill('credit',-15,payments=[]),
                         bill('foreign',100,totalAmountCurrencyCode='USD',payments=[])])
        got={b['id']:(b['total'],b['paid'],b['open'],b['state']) for b in p['bills']}
        self.assertEqual(got,{'paid':(100,100,0,'ok'),'partial':(100,23.15,76.85,'ok'),
                'zero':(100,0,100,'ok'),'unknown':(130,None,None,'partial'),
                'invalid':(100,None,None,'partial'),'dup':(100,25,75,'ok'),
                'bad-dup':(100,None,None,'partial'),'future':(100,None,None,'partial'),
                'credit':(-15,0,0,'ok')})

    def test_merge_preserves_historical_on_timeout_and_missing_payment(self):
        old=fixture({'a1':[tx('salary','Salário',3000)],'a2':[tx('old','Pix',120)]},
                    [bill('b',100,payments=[payment('p',20)])])
        new=fixture({'a1':[tx('salary','Salário',3500)]},[bill('b',100)])
        new['entries']=[e for e in new['entries'] if e['sourceItemId']=='i1']
        result=merge_preserving_previous(new,old,{'i1'},[('i2','B','timeout')])
        self.assertEqual({e['id']:e['amount'] for e in result['entries']},{'salary':3500,'old':120})
        self.assertEqual(result['bills'][0]['state'],'stale')
        self.assertEqual(result['bills'][0]['paid'],20)
        self.assertEqual(result['entriesCoverage']['state'],'partial')

    def test_explicit_cancellation_removes_only_complete_connection(self):
        old=fixture({'a1':[tx('salary','Salário',3500)],'a2':[tx('other','Pix',80)]})
        new=fixture({'a1':[tx('salary','Salário',3500,status='CANCELLED')],
                     'a2':[tx('other','Pix',80,status='CANCELLED')]})
        result=merge_preserving_previous(new,old,{'i1','i2'},[],{'i2'})
        self.assertEqual([e['id'] for e in result['entries']],['other'])

    def test_roundtrip_and_legacy_compatibility(self):
        p=fixture({'a1':[tx('salary','Salário',3500)],'a2':[tx('other','Pix',80)]},
                  [bill('b',100,payments=[payment('p',20)])])
        with tempfile.TemporaryDirectory() as td:
            db=Path(td)/'test.sqlite'
            storage.import_payload({'txs':[],'contas':[]},db)
            self.assertNotIn('entries',storage.export_payload(db))
            storage.import_payload(p,db)
            storage.set_budget(1000,db)
            got=storage.export_payload(db)
            for key in ('entries','entriesCoverage','bills'):
                self.assertEqual(got[key],p[key])
            invalid=deepcopy(p); invalid['bills'][0]['open']=0
            with self.assertRaises(ValueError): storage.validate_payload(invalid)
            invalid=deepcopy(p); invalid['entries'][0]['status']='PENDING'
            with self.assertRaises(ValueError): storage.validate_payload(invalid)

    def test_actual_sync_pipeline_and_total_failure(self):
        class Fake:
            fail=False
            def item(self,iid):
                if self.fail: raise PluggyError('Offline')
                return next(i for i in ITEMS if i['id']==iid)
            def accounts(self,iid): return ACCOUNTS[iid]
            def bills(self,aid): return [bill('b',100,payments=[payment('p',20)])]
            def transactions(self,aid,from_date):
                return {'a1':[tx('salary','Salário',3500)],'a2':[tx('other','Pix',80)],'c1':[]}[aid]
        c=Fake()
        with tempfile.TemporaryDirectory() as td:
            db=Path(td)/'test.sqlite'
            p,_=sync_once(c,db,wanted={'i1','i2'},now=NOW)
            self.assertEqual(len(p['entries']),2)
            self.assertEqual(p['bills'][0]['open'],80)
            self.assertIsNotNone(p['entriesCoverage']['requestedFrom'])
            self.assertEqual(p['entriesCoverage']['state'],'ok')
            self.assertEqual(storage.export_payload(db)['bills'],p['bills'])
            c.fail=True
            with self.assertRaises(PluggyError): sync_once(c,db,wanted={'i1','i2'},now=NOW)
            got=storage.export_payload(db)
            self.assertEqual(got['syncStatus']['state'],'failed')
            self.assertEqual(got['entries'],p['entries'])
            self.assertEqual(got['bills'],p['bills'])

if __name__=='__main__': unittest.main()
