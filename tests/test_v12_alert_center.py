import unittest, tempfile
from pathlib import Path
from datetime import datetime, timezone, timedelta
from unittest.mock import patch
import alert_center as ac
import storage

NOW=datetime(2026,12,29,15,tzinfo=timezone.utc)
def payload():
    return {'txs':[],'contas':[],'exemplo':True,'alertCenter':ac.default()}
def quote(value,*,updated=NOW):
    return {'quotes':{'rows':[{'id':'bitcoin','usd':value,'updatedAt':updated.timestamp()}]},'aave':[]}
class TestAlerts(unittest.TestCase):
    def test_crossing_rearm_read_restart_and_stale(self):
        p=payload()
        p['alertCenter']=ac.edit(p['alertCenter'],{'action':'add','coin':'bitcoin','kind':'price_below','threshold':50000})
        p['alertCenter'],n=ac.evaluate(p,quote(48000),now=NOW);self.assertEqual(n,1)
        eid=p['alertCenter']['events'][0]['id']
        p['alertCenter']=ac.edit(p['alertCenter'],{'action':'read','id':eid,'read':True})
        p['alertCenter'],n=ac.evaluate(p,quote(47000),now=NOW);self.assertEqual(n,0)
        p['alertCenter'],n=ac.evaluate(p,quote(51000,updated=NOW-timedelta(hours=1)),now=NOW);self.assertEqual(n,0);self.assertTrue(p['alertCenter']['events'][0]['active'])
        p['alertCenter'],n=ac.evaluate(p,quote(51000),now=NOW);self.assertFalse(p['alertCenter']['events'][0]['active'])
        p['alertCenter'],n=ac.evaluate(p,quote(49000),now=NOW);self.assertEqual(n,1);self.assertFalse(p['alertCenter']['events'][0]['read'])
        with tempfile.TemporaryDirectory() as d:
            db=Path(d)/'db';storage.import_payload(p,db)
            self.assertEqual(storage.export_payload(db)['alertCenter'],p['alertCenter'])
    def test_invalid_rule(self):
        for value in [True,-1,float('inf')]:
            with self.assertRaises(ValueError):ac.edit(ac.default(),{'action':'add','coin':'bitcoin','kind':'price_above','threshold':value})
    def test_aave_partial_recovery_no_false_clear(self):
        p=payload();addr='0x'+'1'*40
        p['crypto']={'holdings':[],'wallets':[{'address':addr,'label':'Test','networks':['eth'],'aave':True,'healthThreshold':1.5}]}
        def snap(hf,state):return {'aave':[{'address':addr,'state':state,'markets':[{'healthFactor':hf,'market':'Test'}]}]}
        p['alertCenter'],n=ac.evaluate(p,snap(1.3,'partial'),now=NOW);self.assertEqual(n,1)
        p['alertCenter'],n=ac.evaluate(p,snap(2.1,'partial'),now=NOW);self.assertTrue(p['alertCenter']['events'][0]['active'])
        p['alertCenter'],n=ac.evaluate(p,snap(.9,'ok'),now=NOW);self.assertEqual(n,1);self.assertEqual(p['alertCenter']['events'][0]['severity'],'critical')
        p['alertCenter'],n=ac.evaluate(p,snap(2.1,'ok'),now=NOW);self.assertFalse(p['alertCenter']['events'][0]['active'])
    def test_financial_card_only_and_paid(self):
        p=payload();p.pop('exemplo')
        p['contas']=[{'banco':'card','nome':'Test','cartao':True},{'banco':'bank','nome':'Test','cartao':False}]
        p['bills']=[{'id':'1','banco':'card','dueDate':'2026-12-30','state':'ok','currency':'BRL','open':100,'updatedAt':NOW.isoformat()},{'id':'2','banco':'bank','dueDate':'2026-12-30','state':'ok','currency':'BRL','open':100,'updatedAt':NOW.isoformat()}]
        p['alertCenter'],n=ac.evaluate(p,{},now=NOW);self.assertEqual(n,1)
        p['bills'][0]['open']=0
        p['alertCenter'],n=ac.evaluate(p,{},now=NOW);self.assertEqual(n,0);self.assertFalse(p['alertCenter']['events'][0]['active'])
    def test_rule_toggle_and_delete(self):
        p=payload();p['alertCenter']=ac.edit(p['alertCenter'],{'action':'add','coin':'bitcoin','kind':'price_above','threshold':1})
        p['alertCenter'],_=ac.evaluate(p,quote(2),now=NOW)
        rid=p['alertCenter']['rules'][0]['id']
        s=ac.edit(p['alertCenter'],{'action':'toggle','id':rid,'enabled':False});self.assertFalse(s['events'][0]['active'])
        s=ac.edit(s,{'action':'delete','id':rid});self.assertEqual(s['rules'],[]);self.assertEqual(len(s['events']),1)

class TestAlertRoutes(unittest.TestCase):
    from test_cloud import CloudTests
    from test_v7_cloud import V7CloudTests
    setUp=CloudTests.setUp
    upstream=CloudTests.upstream
    req=V7CloudTests.req
    def test_private_and_cron(self):
        import cloud,os
        self.assertEqual(self.req('/api/alert-center',auth=False)[0],401)
        self.assertEqual(self.req('/api/alert-center/check','POST',{},origin='https://evil.example')[0],403)
        self.assertEqual(self.req('/api/cron/alerts',auth=False)[0],401)
        with patch.dict(os.environ,{'CRON_SECRET':'test-secret-not-real-123'}),patch.object(cloud,'refresh_alerts',return_value={'ok':True,'alertCenter':{'private':'sensitive'},'delivery':'none'}):
            result=self.req('/api/cron/alerts',auth=False,authorization='Bearer test-secret-not-real-123')
            self.assertEqual(result,(200,{'ok':True,'skipped':False,'delivery':'none'}))
    def test_throttle_and_persist(self):
        import cloud
        self.assertEqual(self.req('/api/alert-center/settings','POST',{'action':'add','coin':'bitcoin','kind':'price_above','threshold':1})[0],200)
        with patch.object(ac,'market_snapshot',return_value={'quotes':{'rows':[{'id':'bitcoin','usd':2,'updatedAt':datetime.now(timezone.utc).timestamp()}]}}) as market:
            self.assertEqual(self.req('/api/alert-center/check','POST',{})[1]['newCount'],1)
            self.assertTrue(self.req('/api/alert-center/check','POST',{})[1]['skipped'])
            market.assert_called_once()
        self.assertEqual(self.req('/api/settings','POST',{'meta':100})[0],200)
        self.assertEqual(len(self.row['payload']['alertCenter']['events']),1)
