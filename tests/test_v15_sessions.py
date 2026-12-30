"""Regressões da sessão persistente. Nenhuma conexão com a produção."""
import json
import os
import unittest
from unittest.mock import patch

import io
from types import SimpleNamespace
from http.cookies import SimpleCookie
from urllib.parse import urlsplit

class Headers:
    def __init__(self, pairs): self.pairs=pairs
    def getlist(self, name): return [v for k,v in self.pairs if k.lower()==name.lower()]
    def __getitem__(self, name): return self.getlist(name)[0]

class Response:
    def __init__(self, status, headers, body):
        self.status_code=int(status.split()[0])
        self.headers=Headers(headers);self.body=body
    @property
    def json(self): return json.loads(self.body)
    def get_data(self, as_text=False): return self.body.decode() if as_text else self.body

class Client:
    """Test client WSGI com cookies isolados por dispositivo.
    Simula jar e expiração; não simula as proteções do Chrome.
    """
    def __init__(self, app, response):
        self.app=app;self.response=response;self.cookies={}
    def get_cookie(self, name, domain): return self.cookies.get((domain,name))
    def delete_cookie(self, name, domain): self.cookies.pop((domain,name),None)
    def set_cookie(self, name, value, domain):
        self.cookies[(domain,name)]=SimpleNamespace(value=value)
    def request(self, method, path, base_url, headers, data=None, js=None):
        host=urlsplit(base_url).netloc
        raw=json.dumps(js).encode() if js is not None else b''
        if data is not None: raw=b'email=x'
        e={'REQUEST_METHOD':method,'PATH_INFO':path,'HTTP_HOST':host,
           'CONTENT_LENGTH':str(len(raw)), 'CONTENT_TYPE':'application/json' if js is not None else 'application/x-www-form-urlencoded',
           'wsgi.input':io.BytesIO(raw),'HTTP_COOKIE':'; '.join(f'{n}={v.value}' for (d,n),v in self.cookies.items() if d==host)}
        e.update({'HTTP_'+k.upper().replace('-','_'):v for k,v in (headers or {}).items()})
        response=[]
        body=b''.join(self.app(e,lambda st,h:response.extend((st,h))))
        r=self.response(*response,body)
        for header in r.headers.getlist('Set-Cookie'):
            jar=SimpleCookie();jar.load(header)
            for name,m in jar.items():
                age=int(m['max-age']) if m['max-age'] else None
                if age==0: self.delete_cookie(name,host)
                else:
                    self.cookies[(host,name)]=SimpleNamespace(
                        value=m.value, max_age=age, secure=bool(m['secure']),
                        http_only=bool(m['httponly']), same_site=m['samesite'],
                        path=m['path'], origin_only=not bool(m['domain']))
        return r
    def get(self,path,base_url,headers=None): return self.request('GET',path,base_url,headers)
    def post(self,path,base_url,headers=None,json=None,data=None):
        return self.request('POST',path,base_url,headers,data=data,js=json)
import cloud
from test_cloud import C, DEMO

ORIGIN = C['APP_ORIGIN']
HOST = 'example.vercel.app'
SAME = {'Origin': ORIGIN, 'Sec-Fetch-Site': 'same-origin',
        'Sec-Fetch-Mode': 'cors', 'Sec-Fetch-Dest': 'empty'}
NAV = {'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'navigate',
       'Sec-Fetch-Dest': 'document'}


class FakeAuth:
    """Modela pares, expiração, rotação e revogação local do provedor."""
    def __init__(self):
        self.sessions = {}
        self.calls = []
        self.fail_refresh = None
        self.refresh_owner = C['OWNER_USER_ID']
        self.fail_access = None
        self.bad_login = False
        self.fail_logout = False

    def pair(self, n, generation, owner=None):
        return {'access_token': f'access.{n}.{generation}',
                'refresh_token': f'refresh.{n}.{generation}',
                'expires_in': 3600,
                'user': {'id': owner or C['OWNER_USER_ID']}}

    def __call__(self, c, method, path, **kwargs):
        self.calls.append((method, path))
        if path == '/auth/v1/token?grant_type=password':
            n = len(self.sessions)+1
            self.sessions[n] = {'generation': 0, 'revoked': False, 'expired': set()}
            owner=C['OWNER_USER_ID'] if kwargs['body']['email']=='owner@test.com' else 'another-user'
            result=self.pair(n, 0, owner)
            if self.bad_login: result.pop('refresh_token')
            return result
        if path == '/auth/v1/user':
            if self.fail_access: raise cloud.Problem(self.fail_access, 'Temporary')
            try:
                kind, n, generation = kwargs['token'].split('.')
                s=self.sessions[int(n)]
                if kind=='access' and int(generation) not in s['expired']:
                    return {'id': C['OWNER_USER_ID']}
            except (KeyError,ValueError): pass
            raise cloud.Problem(401,'Expired')
        if path == '/auth/v1/token?grant_type=refresh_token':
            if self.fail_refresh: raise cloud.Problem(self.fail_refresh,'Temporary')
            try:
                kind, n, generation = kwargs['body']['refresh_token'].split('.')
                n,generation=int(n),int(generation)
                s=self.sessions[n]
                if kind=='refresh' and not s['revoked']:
                    if generation==s['generation']:
                        s['generation']+=1
                    elif generation != s['generation']-1:
                        raise cloud.Problem(401,'Revoked')
                    return self.pair(n,s['generation'],self.refresh_owner)
            except (KeyError, ValueError): pass
            raise cloud.Problem(401,'Invalid refresh')
        if path == '/auth/v1/logout?scope=local':
            if self.fail_logout: raise cloud.Problem(503,'Temporary')
            n=int(kwargs['token'].split('.')[1])
            self.sessions[n]['revoked']=True
            return None
        if path.startswith('/rest/v1/finance_state') and method=='GET' and kwargs.get('service'):
            return [{'owner_id':C['OWNER_USER_ID'],'revision':0,'payload':DEMO}]
        raise AssertionError((method,path))


class SessionTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,C,clear=True);env.start();self.addCleanup(env.stop)
        self.auth=FakeAuth()
        mock=patch.object(cloud,'upstream',side_effect=self.auth)
        mock.start();self.addCleanup(mock.stop)
        self.device=Client(cloud.application,Response)

    def get(self,path='/',client=None,headers=None):
        return (client or self.device).get(path,base_url=ORIGIN,headers=headers or {})

    def post(self,path,body=None,client=None,headers=None):
        return (client or self.device).post(path,base_url=ORIGIN,json=body or {},headers=SAME if headers is None else headers)

    def login(self,client=None,headers=None):
        return self.post('/api/login',{'email':'owner@test.com','password':'fixture'},client,headers)

    def cookie(self,name,client=None):
        return (client or self.device).get_cookie(name,domain=HOST)

    def expire_access_cookie(self,client=None):
        (client or self.device).delete_cookie(cloud.COOKIE,domain=HOST)

    def test_login_persists_access_and_refresh_in_protected_cookies(self):
        r=self.login()
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json,{'ok':True})
        access=self.cookie(cloud.COOKIE)
        refresh=self.cookie(cloud.REFRESH_COOKIE)
        self.assertEqual(access.max_age,3600)
        self.assertEqual(refresh.max_age,400*24*60*60)
        for c in (access,refresh):
            self.assertTrue(c.secure and c.http_only and c.origin_only)
            self.assertEqual(c.same_site,'Lax')
            self.assertEqual(c.path,'/')
            self.assertNotIn(c.value,r.get_data(as_text=True))
        self.assertIn('no-store',r.headers['Cache-Control'])
        self.assertEqual(r.headers['Referrer-Policy'],'same-origin')

    def test_reopen_after_access_cookie_expires_rotates_refresh(self):
        self.assertEqual(self.login().status_code,200)
        old=self.cookie(cloud.REFRESH_COOKIE).value
        self.expire_access_cookie()
        r=self.get('/',headers=NAV)
        self.assertEqual(r.status_code,200)
        self.assertIn('id="dados"',r.get_data(as_text=True))
        self.assertNotEqual(self.cookie(cloud.REFRESH_COOKIE).value,old)
        self.assertEqual(self.cookie(cloud.COOKIE).value,'access.1.1')
        self.assertEqual(self.cookie(cloud.REFRESH_COOKIE).max_age,cloud.REFRESH_COOKIE_AGE)
        self.assertNotIn('refresh.1.1',r.get_data(as_text=True))
        self.assertEqual(self.get('/api/data').status_code,200)
        self.assertEqual(self.auth.calls.count(('POST','/auth/v1/token?grant_type=refresh_token')),1)

    def test_expired_access_token_still_in_browser(self):
        self.login()
        self.auth.sessions[1]['expired'].add(0)
        r=self.get('/api/data')
        self.assertEqual(r.status_code,200)
        self.assertEqual(self.cookie(cloud.COOKIE).value,'access.1.1')

    def test_mutating_request_after_expiry_rotates_even_on_operation_error(self):
        self.login();self.expire_access_cookie()
        with patch.object(cloud,'mutate',side_effect=cloud.Problem(400,'Fixture')):
            r=self.post('/api/settings',{'meta':400})
        self.assertEqual(r.status_code,400)
        self.assertEqual(self.cookie(cloud.COOKIE).value,'access.1.1')
        self.assertEqual(self.get('/api/data').status_code,200)

    def test_transient_refresh_failure_retains_credentials(self):
        self.login();self.expire_access_cookie()
        old=self.cookie(cloud.REFRESH_COOKIE).value
        for status in (503,429):
            self.auth.fail_refresh=status
            r=self.get('/')
            self.assertEqual(r.status_code,status)
            self.assertEqual(r.headers.getlist('Set-Cookie'),[])
            self.assertEqual(self.cookie(cloud.REFRESH_COOKIE).value,old)
        self.auth.fail_refresh=None
        self.assertIn('id="dados"',self.get('/').get_data(as_text=True))

    def test_transient_access_validation_failure_does_not_rotate(self):
        self.login()
        self.auth.fail_access=503
        r=self.get('/api/data')
        self.assertEqual(r.status_code,503)
        self.assertEqual(r.headers.getlist('Set-Cookie'),[])
        self.assertNotIn(('POST','/auth/v1/token?grant_type=refresh_token'),self.auth.calls)

    def test_invalid_revoked_refresh_requires_login_no_data(self):
        self.login();self.expire_access_cookie()
        self.auth.sessions[1]['revoked']=True
        self.assertEqual(self.get('/api/data').status_code,401)
        r=self.get('/')
        self.assertEqual(r.status_code,200)
        self.assertNotIn('id="dados"',r.get_data(as_text=True))

    def test_refresh_for_wrong_owner_rejected(self):
        self.login();self.expire_access_cookie()
        self.auth.refresh_owner='another-user'
        r=self.get('/api/data')
        self.assertEqual(r.status_code,401)
        self.assertEqual(r.headers.getlist('Set-Cookie'),[])
        self.assertNotIn('txs',r.json)

    def test_incomplete_token_response_does_not_claim_login_success(self):
        self.auth.bad_login=True
        r=self.login()
        self.assertEqual(r.status_code,503)
        self.assertEqual(r.headers.getlist('Set-Cookie'),[])

    def test_simultaneous_requests_can_recover_parent_refresh(self):
        self.login()
        old=self.cookie(cloud.REFRESH_COOKIE).value
        self.expire_access_cookie()
        self.assertEqual(self.get('/api/data').status_code,200)
        # Simula outro request já enviado com o token anterior, antes de a
        # primeira resposta chegar. O Supabase documenta a recuperação do pai.
        other=Client(cloud.application,Response)
        other.set_cookie(cloud.REFRESH_COOKIE,old,domain=HOST)
        self.assertEqual(self.get('/api/data',client=other).status_code,200)
        self.assertEqual(self.cookie(cloud.REFRESH_COOKIE).value,self.cookie(cloud.REFRESH_COOKIE,other).value)

    def test_external_navigation_without_login_displays_login(self):
        for path in ('/','/index.html'):
            r=self.get(path,headers=NAV)
            self.assertEqual(r.status_code,200)
            self.assertIn('Entrar',r.get_data(as_text=True))
            self.assertNotIn('id="dados"',r.get_data(as_text=True))

    def test_external_iframe_or_api_not_allowed(self):
        self.login()
        for path,headers in (
            ('/api/data',NAV),('/api/export',NAV),
            ('/',{**NAV,'Sec-Fetch-Dest':'iframe'}),
            ('/',{**NAV,'Sec-Fetch-Mode':'cors'}),
            ('/api/data',{'Sec-Fetch-Site':'same-site'})):
            self.assertEqual(self.get(path,headers=headers).status_code,403)

    def test_cross_origin_posts_are_rejected_before_upstream(self):
        self.login()
        for path in ('/api/login','/api/settings','/api/logout'):
            for headers in (
                {**SAME,'Origin':'https://evil.example'},
                {**SAME,'Origin':'null','Sec-Fetch-Site':'cross-site'},
                {**SAME,'Sec-Fetch-Site':'same-site'},
                {'Origin':'null'},
                {'Origin':'https://evil.example','X-AF-Request':'1'},
                {'Origin':'null','Sec-Fetch-Site':'cross-site','X-AF-Request':'1'},
                {},
                {**SAME,'Origin':'null','Sec-Fetch-Mode':'navigate','Sec-Fetch-Dest':'document'}):
                before=len(self.auth.calls)
                r=self.post(path,{'email':'owner@test.com','password':'fixture'},headers=headers)
                self.assertEqual(r.status_code,403,(path,headers))
                self.assertEqual(len(self.auth.calls),before)

    def test_same_origin_webview_origin_null_or_missing(self):
        for origin in ('null',None):
            headers=SAME.copy()
            if origin is None: headers.pop('Origin')
            else: headers['Origin']=origin
            self.assertEqual(self.login(headers=headers).status_code,200)
            self.assertEqual(self.post('/api/logout',headers=headers).status_code,200)

    def test_older_webview_missing_origin_and_metadata_uses_app_header(self):
        for origin in ('null',None):
            headers={'X-AF-Request':'1'}
            if origin is not None: headers['Origin']=origin
            self.assertEqual(self.login(headers=headers).status_code,200)
            self.assertEqual(self.post('/api/logout',headers=headers).status_code,200)

    def test_cross_origin_preflight_for_app_header_is_not_allowed(self):
        r=self.device.request('OPTIONS','/api/login',ORIGIN,
            {'Origin':'https://evil.example','Access-Control-Request-Method':'POST',
             'Access-Control-Request-Headers':'x-af-request,content-type'})
        self.assertEqual(r.status_code,405)
        self.assertEqual(r.headers.getlist('Access-Control-Allow-Origin'),[])
        self.assertEqual(r.headers.getlist('Access-Control-Allow-Headers'),[])

    def test_same_origin_missing_metadata_with_exact_origin_still_works(self):
        self.assertEqual(self.login(headers={'Origin':ORIGIN}).status_code,200)

    def test_null_origin_with_non_json_is_rejected(self):
        r=self.device.post('/api/login',base_url=ORIGIN,
                           headers={**SAME,'Origin':'null'},data={'email':'x'})
        self.assertEqual(r.status_code,403)

    def test_explicit_logout_only_invalidates_this_device(self):
        other=Client(cloud.application,Response)
        self.login();self.login(client=other)
        old=self.cookie(cloud.REFRESH_COOKIE).value
        # A saída também deve revogar a sessão se o JWT já expirou.
        self.expire_access_cookie()
        r=self.post('/api/logout')
        self.assertEqual(r.status_code,200)
        self.assertTrue(r.json['serverRevoked'])
        for name in (cloud.COOKIE,cloud.REFRESH_COOKIE):
            self.assertIsNone(self.cookie(name))
        self.assertEqual(self.cookie(cloud.LOGOUT_COOKIE).value,'1')
        self.assertTrue(self.auth.sessions[1]['revoked'])
        self.assertFalse(self.auth.sessions[2]['revoked'])
        self.assertEqual(self.get('/api/data').status_code,401)
        self.expire_access_cookie(other)
        self.assertEqual(self.get('/api/data',client=other).status_code,200)
        self.assertNotEqual(self.cookie(cloud.REFRESH_COOKIE,other).value,old)

    def test_late_refresh_response_cannot_undo_logout(self):
        self.login()
        self.post('/api/logout')
        self.device.set_cookie(cloud.COOKIE,'access.1.0',domain=HOST)
        self.device.set_cookie(cloud.REFRESH_COOKIE,'refresh.1.0',domain=HOST)
        self.assertEqual(self.get('/api/data').status_code,401)
        self.assertEqual(self.login().status_code,200)
        self.assertIsNone(self.cookie(cloud.LOGOUT_COOKIE))
        self.assertEqual(self.get('/api/data').status_code,200)

    def test_logout_when_provider_unavailable_still_clears_local(self):
        self.login()
        self.auth.fail_logout=True
        r=self.post('/api/logout')
        self.assertEqual(r.status_code,200)
        self.assertFalse(r.json['serverRevoked'])
        self.assertIsNone(self.cookie(cloud.COOKIE))
        self.assertIsNone(self.cookie(cloud.REFRESH_COOKIE))
        self.assertEqual(self.get('/api/data').status_code,401)

    def test_legacy_session_still_works_until_access_expiration(self):
        self.login()
        self.device.delete_cookie(cloud.REFRESH_COOKIE,domain=HOST)
        self.assertEqual(self.get('/api/data').status_code,200)
        self.expire_access_cookie()
        self.assertEqual(self.get('/api/data').status_code,401)
        self.assertEqual(self.login().status_code,200)
        self.assertIsNotNone(self.cookie(cloud.REFRESH_COOKIE))


if __name__=='__main__':
    unittest.main()
