import io, json, os, unittest
from copy import deepcopy
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch
import cloud, storage
from test_cloud import CloudTests, C

class V7CloudTests(unittest.TestCase):
    setUp=CloudTests.setUp
    upstream=CloudTests.upstream
    def req(self,path='/',method='GET',body=None,auth=True,authorization='',origin=None):
        raw=json.dumps(body if body is not None else {}).encode()
        e={'REQUEST_METHOD':method,'PATH_INFO':path,'QUERY_STRING':'','HTTP_HOST':'example.vercel.app','HTTP_ORIGIN':origin or C['APP_ORIGIN'],'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw),'HTTP_AUTHORIZATION':authorization}
        if auth:e['HTTP_COOKIE']=cloud.COOKIE+'=valid.token'
        result=[]
        b=b''.join(cloud.application(e,lambda status,headers:result.extend((int(status.split()[0]),dict(headers)))))
        return result[0],json.loads(b) if path.startswith('/api/') else b
    def test_mark_read_and_undo(self):
        k='2026-12:0123456789abcdef'
        self.assertEqual(self.req('/api/alerts/read','POST',{'id':k,'read':True},auth=False)[0],401)
        self.assertEqual(self.req('/api/alerts/read','POST',{'id':k,'read':True},origin='https://evil.example')[0],403)
        self.assertEqual(self.req('/api/alerts/read','POST',{'id':k,'read':'true'})[0],400)
        self.assertEqual(self.req('/api/alerts/read','POST',{'id':k,'read':True})[1]['readAlerts'],[k])
        self.assertEqual(self.req('/api/settings','POST',{'meta':100})[0],200)
        self.assertEqual(self.row['payload']['readAlerts'],[k])
        self.assertEqual(self.req('/api/alerts/read','POST',{'id':k,'read':False})[1]['readAlerts'],[])
    def test_individual_override(self):
        tx=self.row['payload']['txs'][0];tid=str(tx['id']);merchant=tx['desc']
        prev=deepcopy(self.row['payload']['txs'])
        self.assertEqual(self.req('/api/category-override','POST',{'id':'nonexistent','category':'terceiros'})[0],404)
        self.assertEqual(self.req('/api/category-override','POST',{'id':tid,'category':'terceiros'})[0],200)
        self.assertEqual(self.row['payload']['txs'],prev)
        self.assertEqual(self.row['payload']['categoryOverrides'],{tid:'terceiros'})
        self.assertEqual(self.req('/api/categories','POST',{'description':merchant,'category':'mercado'})[0],200)
        self.assertEqual(self.row['payload']['categoryOverrides'],{tid:'terceiros'})
    def test_entry_review_override_preserved(self):
        self.row['payload']['entries']=[{'id':'e-test','banco':'test','date':'2026-12-05','desc':'PIX recebido','amount':100,'kind':'unknown','method':'pix','currency':'BRL','status':'POSTED','sourceItemId':'item','sourceAccountId':'account'}]
        self.assertEqual(self.req('/api/entry-override','POST',{'id':'e-test','kind':'internal'},auth=False)[0],401)
        self.assertEqual(self.req('/api/entry-override','POST',{'id':'e-test','kind':'internal'})[1]['entryOverrides'],{'e-test':'internal'})
        self.assertEqual(self.row['payload']['entries'][0]['kind'],'unknown')
        self.assertEqual(self.req('/api/settings','POST',{'meta':100})[0],200)
        self.assertEqual(self.row['payload']['entryOverrides'],{'e-test':'internal'})
        self.assertEqual(self.req('/api/entry-override','POST',{'id':'e-test','kind':None})[1]['entryOverrides'],{})
    def test_cron_requires_secret_and_does_not_disclose_data(self):
        for v in ('','Bearer bad'):
            self.assertEqual(self.req('/api/cron/sync',auth=False,authorization=v)[0],401)
        with patch.dict(os.environ,{'CRON_SECRET':'test-only-not-real-secret'}),patch.object(cloud,'bank_refresh',return_value={'ok':True,'skipped':False,'syncStatus':{'secret':'private'}}) as sync:
            self.assertEqual(self.req('/api/cron/sync',auth=False,authorization='Bearer incorrect')[0],401)
            self.assertEqual(self.req('/api/cron/sync',auth=False,authorization='Bearer test-only-not-real-secret'),(200,{'ok':True,'skipped':False}))
            sync.assert_called_once()
    def test_auto_refresh_throttle(self):
        self.row['payload']['autoSyncAt']=datetime.now(timezone.utc).isoformat()
        with patch.object(cloud,'PluggyClient') as plug:
            self.assertEqual(self.req('/api/auto-sync','POST',{},auth=False)[0],401)
            self.assertTrue(self.req('/api/auto-sync','POST',{})[1]['skipped'])
            plug.assert_not_called()
    def test_auto_refresh_detects_new_provider_snapshot(self):
        self.row['payload']['autoSyncAt']=(datetime.now(timezone.utc)-timedelta(minutes=30)).isoformat()
        with patch.dict(os.environ,{'PLUGGY_CLIENT_ID':'test','PLUGGY_CLIENT_SECRET':'test','PLUGGY_ITEM_IDS':'id'}),patch.object(cloud,'PluggyClient') as client,patch.object(cloud,'sync_once') as sync,patch.object(cloud.wealth,'refresh',return_value={'updatedAt':'2026-12-29T10:00:00Z','items':[]}):
            client.return_value.item.return_value={'id':'id','lastUpdatedAt':(datetime.now(timezone.utc)-timedelta(hours=2)).isoformat()}
            self.assertTrue(self.req('/api/auto-sync','POST',{})[1]['skipped'])
            sync.assert_not_called()
            self.assertTrue(self.req('/api/auto-sync','POST',{})[1]['skipped'])
            client.return_value.item.assert_called_once()
            self.row['payload']['providerCheckedAt']=(datetime.now(timezone.utc)-timedelta(minutes=3)).isoformat()
            client.return_value.item.return_value={'id':'id','lastUpdatedAt':datetime.now(timezone.utc).isoformat()}
            self.assertEqual(self.req('/api/auto-sync','POST',{})[0],200)
            sync.assert_called_once()
    def test_auto_sync_preserves_annotations_and_wealth(self):
        tid=str(self.row['payload']['txs'][0]['id'])
        self.row['payload']['categoryOverrides']={tid:'terceiros'}
        self.row['payload']['readAlerts']=['2026-12:0123456789abcdef']
        with patch.dict(os.environ,{'PLUGGY_CLIENT_ID':'test','PLUGGY_CLIENT_SECRET':'test','PLUGGY_ITEM_IDS':'id'}),patch.object(cloud,'PluggyClient'),patch.object(cloud,'sync_once'),patch.object(cloud.wealth,'refresh',return_value={'updatedAt':'2026-12-29T10:00:00Z','items':[]}):
            status,result=self.req('/api/auto-sync','POST',{})
            self.assertEqual(status,200,result)
        self.assertEqual(self.row['payload']['categoryOverrides'],{tid:'terceiros'})
        self.assertEqual(self.row['payload']['readAlerts'],['2026-12:0123456789abcdef'])
        self.assertIn('wealth',self.row['payload'])
        self.assertIn('autoSyncAt',self.row['payload'])
