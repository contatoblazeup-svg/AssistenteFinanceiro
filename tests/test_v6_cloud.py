import io,json,os,unittest
from unittest.mock import patch
from copy import deepcopy
import cloud, crypto_watch
import test_cloud as tc

class V6CloudTests(unittest.TestCase):
    setUp=tc.CloudTests.setUp
    upstream=tc.CloudTests.upstream
    def req(self,path='/',method='GET',body=None,auth=True,origin=None,host='example.vercel.app'):
        path,_,query=path.partition('?')
        raw=json.dumps(body if body is not None else {}).encode()
        e={'REQUEST_METHOD':method,'PATH_INFO':path,'QUERY_STRING':query,'HTTP_HOST':host,'HTTP_ORIGIN':origin or 'https://example.vercel.app','CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw)}
        if auth:e['HTTP_COOKIE']=cloud.COOKIE+'=valid.token'
        result=[]
        b=b''.join(cloud.application(e,lambda status,headers:result.extend((int(status.split()[0]),dict(headers)))))
        return result[0],result[1],b

    def test_v6_private_routes(self):
        for path, method in [('/api/insights','GET'),('/api/crypto','POST'),('/api/crypto/settings','POST')]:
            self.assertEqual(self.req(path,method,auth=False)[0],401)
            if method=='POST': self.assertEqual(self.req(path,method,origin='https://evil.example')[0],403)

    def test_v6_panel_all_tabs(self):
        status,h,b=self.req()
        self.assertEqual(status,200)
        for name in ('entradas','patrimonio','analise','relatorios','crypto'):
            self.assertIn(('data-nav="'+name+'"').encode(),b)
            self.assertIn(('data-page="'+name+'"').encode(),b)

    def test_v6_reports_query(self):
        s,h,b=self.req('/api/insights?period=quarter&month=2026-09')
        self.assertEqual(s,200,b)
        self.assertEqual(self.req('/api/insights?period=bad')[0],400)
        self.assertEqual(self.req('/api/insights?month=2026-09&month=2026-10')[0],400)

    def test_v6_crypto_settings_persist(self):
        settings={'holdings':[{'id':'bitcoin','quantity':.01}],'wallets':[]}
        s,h,b=self.req('/api/crypto/settings','POST',settings)
        self.assertEqual(s,200,b)
        self.assertEqual(self.row['payload']['crypto'],settings)
        self.assertEqual(self.req('/api/settings','POST',{'meta':123})[0],200)
        self.assertEqual(self.row['payload']['crypto'],settings)
        self.assertEqual(self.req('/api/crypto/settings','POST',{'privateKey':'not-a-key'})[0],400)

    def test_v6_crypto_fetch_empty(self):
        with patch.object(crypto_watch,'refresh',return_value={'quotes':{'rows':[]}}) as f:
            s,h,b=self.req('/api/crypto','POST',{})
            self.assertEqual(s,200,b)
            f.assert_called_once_with(crypto_watch.DEFAULT)
            self.assertEqual(self.row['revision'],0)
