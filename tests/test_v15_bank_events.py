import hashlib,hmac,io,json,os,time,unittest
from datetime import datetime, timezone
from unittest.mock import patch
import cloud
from test_cloud import CloudTests
from test_v7_cloud import V7CloudTests

SECRET='whsec_'+'a'*64
ENV={'PLUGGY_WEBHOOK_SECRET':SECRET,'PLUGGY_CLIENT_ID':'client','PLUGGY_CLIENT_SECRET':'test','PLUGGY_ITEM_IDS':'item-id'}
class TestBankEvents(unittest.TestCase):
    setUp=CloudTests.setUp
    upstream=CloudTests.upstream
    req=V7CloudTests.req
    def hook(self,*,body=None,stamp=None,signature=None):
        if body is None: body={'event':'item/updated','clientId':'client','itemId':'item-id','eventId':'event-abc'}
        raw=json.dumps(body).encode()
        stamp=str(int(time.time()) if stamp is None else stamp)
        digest=hmac.new(SECRET.encode(),stamp.encode()+b'.'+raw,hashlib.sha256).hexdigest()
        e={'REQUEST_METHOD':'POST','PATH_INFO':'/api/webhooks/pluggy','HTTP_HOST':'example.vercel.app','CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw),'HTTP_X_PLUGGY_SIGNATURE':signature if signature is not None else f't={stamp},v1={digest}'}
        result=[]
        b=b''.join(cloud.application(e,lambda status,headers:result.append(int(status.split()[0]))))
        return result[0],json.loads(b)
    def test_signed_only_and_configured(self):
        self.assertEqual(self.hook()[0],503)
        with patch.dict(os.environ,ENV),patch.object(cloud,'bank_refresh') as refresh:
            self.assertEqual(self.hook(signature='invalid')[0],401)
            self.assertEqual(self.hook(stamp=int(time.time())-301)[0],401)
            self.assertEqual(self.hook(body={'clientId':'other'})[0],403)
            self.assertEqual(self.hook(body={'event':'item/updated','clientId':'client','itemId':'unauthorized','eventId':'evt'})[1],{'ok':True,'ignored':True})
            refresh.assert_not_called()
    def test_event_bypasses_throttle_and_dedup_survives(self):
        self.row['payload']['autoSyncAt']=datetime.now(timezone.utc).isoformat()
        with patch.dict(os.environ,ENV),patch.object(cloud,'PluggyClient'),patch.object(cloud,'sync_once') as sync,patch.object(cloud.wealth,'refresh',return_value={'updatedAt':'2026-12-29T10:00:00Z','items':[]}):
            self.assertEqual(self.hook(),(200,{'ok':True,'skipped':False}))
            self.assertEqual(self.hook(),(200,{'ok':True,'skipped':True}))
            sync.assert_called_once()
            self.assertEqual(self.row['payload']['bankWebhookEvents'],['event-abc'])
            self.assertNotIn('bankWebhookEvents',self.req('/api/data')[1])
    def test_failed_event_not_deduped(self):
        with patch.dict(os.environ,ENV),patch.object(cloud,'PluggyClient'),patch.object(cloud,'sync_once',side_effect=cloud.PluggyError('unavailable')),patch.object(cloud.wealth,'refresh',return_value={'updatedAt':'2026-12-29T10:00:00Z','items':[]}):
            self.assertEqual(self.hook()[0],502)
            self.assertNotIn('bankWebhookEvents',self.row['payload'])
    def test_monitor_checks_both(self):
        self.assertEqual(self.req('/api/cron/monitor',auth=False)[0],401)
        with patch.dict(os.environ,{'CRON_SECRET':'test-only-not-real-secret'}),patch.object(cloud,'refresh_alerts',side_effect=cloud.Problem(502,'offline')) as alerts,patch.object(cloud,'bank_refresh') as bank:
            self.assertEqual(self.req('/api/cron/monitor',auth=False,authorization='Bearer test-only-not-real-secret'),(503,{'ok':False,'failed':['alerts']}))
            alerts.assert_called_once();bank.assert_called_once()
