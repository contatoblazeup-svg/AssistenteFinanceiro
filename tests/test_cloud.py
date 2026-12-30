import io,json,os,unittest
from pathlib import Path
from unittest.mock import patch
import cloud
from copy import deepcopy

C={'SUPABASE_URL':'https://test.supabase.co','SUPABASE_ANON_KEY':'anon','SUPABASE_SERVICE_ROLE_KEY':'service','OWNER_USER_ID':'12345678-1234-1234-1234-123456789abc','APP_ORIGIN':'https://example.vercel.app'}
DEMO=json.loads((cloud.ROOT/'data/demo.json').read_text())
class CloudTests(unittest.TestCase):
    def setUp(self):
        self.env=patch.dict(os.environ,C,clear=True);self.env.start();self.addCleanup(self.env.stop)
        self.row={'owner_id':C['OWNER_USER_ID'],'revision':0,'payload':deepcopy(DEMO)}
        self.conflict=False
        self.remote=patch.object(cloud,'upstream',side_effect=self.upstream);self.remote.start();self.addCleanup(self.remote.stop)
    def upstream(self,c,method,path,**kw):
        if path.startswith('/auth/v1/token'):
            return {'user':{'id':C['OWNER_USER_ID'] if kw['body']['email']=='owner@test.com' else 'other'},'access_token':'valid.token','refresh_token':'valid.refresh','expires_in':3600}
        if path=='/auth/v1/user':
            if kw.get('token')!='valid.token':raise cloud.Problem(401,'Invalid')
            return {'id':C['OWNER_USER_ID']}
        if path=='/auth/v1/logout?scope=local':
            self.assertEqual(kw.get('token'),'valid.token'); return None
        self.assertTrue(kw.get('service'))
        if method=='GET':return [deepcopy(self.row)]
        if method=='PATCH':
            if self.conflict:return []
            self.row.update(deepcopy(kw['body']))
            return [deepcopy(self.row)]
        raise AssertionError(path)
    def req(self,path='/',method='GET',body=None,auth=True,origin=None,host='example.vercel.app'):
        raw=json.dumps(body if body is not None else {}).encode()
        e={'REQUEST_METHOD':method,'PATH_INFO':path,'HTTP_HOST':host,'HTTP_ORIGIN':origin or C['APP_ORIGIN'],'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw)}
        if auth:e['HTTP_COOKIE']=cloud.COOKIE+'=valid.token'
        result=[]
        def capture(status,headers):
            h=dict(headers)
            cookies=[v for k,v in headers if k=='Set-Cookie']
            if cookies:
                h['Set-Cookie']=cookies[0]
                h['Set-Cookies']=cookies
            result.extend((int(status.split()[0]),h))
        b=b''.join(cloud.application(e,capture))
        return result[0],result[1],b
    def test_no_auth(self):
        self.assertEqual(self.req('/api/data',auth=False)[0],401)
        status,h,b=self.req(auth=False)
        self.assertEqual(status,200);self.assertIn(b'Entrar',b);self.assertNotIn(b'id="dados"',b)
    def test_login(self):
        status,h,b=self.req('/api/login','POST',{'email':'owner@test.com','password':'test'},auth=False)
        self.assertEqual(status,200);self.assertIn('Secure; HttpOnly; SameSite=Lax',h['Set-Cookie'])
    def test_wrong_owner(self):
        self.assertEqual(self.req('/api/login','POST',{'email':'other@test.com','password':'test'},auth=False)[0],401)
    def test_host(self):
        self.assertEqual(self.req(host='evil.example')[0],403)
    def test_csrf(self):
        self.assertEqual(self.req('/api/settings','POST',{'meta':400},origin='https://evil.example')[0],403)
    def test_data(self):
        s,h,b=self.req('/api/data');self.assertEqual(s,200);self.assertEqual(json.loads(b),DEMO);self.assertIn('no-store',h['Cache-Control'])
    def test_panel(self):
        s,h,b=self.req();self.assertEqual(s,200);self.assertIn(b'cloud-sync',b);self.assertIn(b'id="dados"',b);self.assertIn("nonce-",h['Content-Security-Policy'])
    def test_meta(self):
        self.assertEqual(self.req('/api/settings','POST',{'meta':1234})[0],200)
        self.assertEqual(self.row['revision'],1);self.assertEqual(self.row['payload']['meta'],1234)
    def test_conflict(self):
        self.conflict=True
        self.assertEqual(self.req('/api/settings','POST',{'meta':100})[0],409);self.assertEqual(self.row['revision'],0)
    def test_import(self):
        self.assertEqual(self.req('/api/import','POST',DEMO)[0],200)
        self.assertEqual(self.req('/api/import','POST',{'txs':'bad'})[0],400)
    def test_no_pluggy(self):
        self.assertEqual(self.req('/api/sync','POST',{})[0],503);self.assertEqual(self.row['revision'],0)
    def test_missing_config(self):
        with patch.dict(os.environ,{'OWNER_USER_ID':''}):self.assertEqual(self.req()[0],503)
    def test_logout(self):
        s,h,b=self.req('/api/logout','POST',{});self.assertEqual(s,200);self.assertIn('Max-Age=0',h['Set-Cookie'])
    def test_export(self):
        s,h,b=self.req('/api/export');self.assertEqual(s,200);self.assertIn('attachment',h['Content-Disposition'])
    def test_source_not_public(self):
        self.assertEqual(self.req('/cloud.py')[0],404)
if __name__=='__main__':unittest.main()
