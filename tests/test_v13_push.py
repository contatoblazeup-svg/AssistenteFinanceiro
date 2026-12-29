import unittest, json, os, tempfile
from pathlib import Path
from unittest.mock import patch
from datetime import datetime,timezone
from cryptography.hazmat.primitives.asymmetric import ec,utils
from cryptography.hazmat.primitives import hashes
import push_center as p, cloud, storage

def sub():
    return {'endpoint':'https://fcm.googleapis.com/fcm/send/test-token-1234567890','keys':{'p256dh':p.b64(p.point(ec.generate_private_key(ec.SECP256R1()))),'auth':p.b64(bytes(range(16)))}}

class PushProtocol(unittest.TestCase):
    def test_rfc8291(self):
        # Published RFC 8291 Appendix A test vector (not real credentials).
        s={'keys':{'p256dh':'BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4','auth':'BTBZMqHH6r4Tts7J_aSIgg'}}
        result=p.encrypt(s,b'When I grow up, I want to be a watermelon',sender=p.private('yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw'),salt=p.decode('DGv6ra1nlYgDCS1FRnbzlw',16))
        self.assertEqual(p.b64(result[:86]),'DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8')
        self.assertEqual(p.b64(result[86:]),'8pfeW0KbunFT06SuDKoJH9Ql87S1QUrdirN6GcG7sFz1y1sqLgVi1VhjVkHsUoEsbI_0LpXMuGvnzQ')
    def test_vapid_signature(self):
        s=p.new_state(); token=p.vapid(s['key'],'https://example.vercel.app')
        jwt,pub=token.removeprefix('vapid t=').split(', k=')
        h,b,sig=jwt.split('.'); raw=p.decode(sig,64); der=utils.encode_dss_signature(int.from_bytes(raw[:32],'big'),int.from_bytes(raw[32:],'big'))
        pubkey=ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(),p.decode(pub,65))
        pubkey.verify(der,(h+'.'+b).encode(),ec.ECDSA(hashes.SHA256()))
        import base64
        claims=json.loads(base64.urlsafe_b64decode(b+'='*(-len(b)%4)))
        self.assertEqual(claims['aud'],'https://fcm.googleapis.com')
        self.assertEqual(claims['sub'],'https://example.vercel.app')
    def test_validation_and_limits(self):
        for endpoint in ['https://localhost/wp/abcdefghijk','https://fcm.googleapis.com.evil/wp/abcdefghijk','http://fcm.googleapis.com/wp/abcdefghijkl','https://fcm.googleapis.com/wp/abcdefghijk?redirect=foo','https://fcm.googleapis.com@localhost/wp/abcdefghijk']:
            d=sub();d['endpoint']=endpoint
            with self.assertRaises(ValueError):p.subscription(d)
        state=p.new_state();s=sub();r=p.register(state,s,['market']);self.assertEqual(len(r['devices']),1)
        r=p.register(r,s,['aave']);self.assertEqual(r['devices'][0]['groups'],['aave'])
        self.assertNotIn('key',p.config(r));self.assertNotIn('subscription',p.config(r)['devices'][0])
        with self.assertRaises(ValueError):p.register(r,s,[])
    def test_delivery_validates_category(self):
        state=p.register(p.new_state(),sub(),['aave'])
        with patch.object(p,'send',return_value='accepted') as send:
            self.assertEqual(cloud.deliver_push({},state,[{'kind':'market'}]),{'accepted':0,'failed':0,'expired':0});send.assert_not_called()
            self.assertEqual(cloud.deliver_push({'APP_ORIGIN':'https://example.vercel.app'},state,[{'kind':'aave'},{'kind':'market'}])['accepted'],1)
            self.assertEqual(send.call_args.args[-1],1)
    def test_send_status(self):
        from urllib.error import HTTPError
        state=p.register(p.new_state(),sub(),['finance']);d=state['devices'][0]
        with patch.object(p,'build_opener') as opener:
            opener.return_value.open.side_effect=HTTPError(d['subscription']['endpoint'],410,'Gone',None,None)
            self.assertEqual(p.send(state,d,'https://example.vercel.app',1),'expired')
        with patch.object(p,'build_opener') as opener:
            opener.return_value.open.return_value.__enter__.return_value.status=201
            self.assertEqual(p.send(state,d,'https://example.vercel.app',1,test=True),'accepted')
            req=opener.return_value.open.call_args.args[0]
            self.assertEqual(req.get_header('Content-encoding'),'aes128gcm')
            self.assertEqual(req.get_method(),'POST')

class PushRoutes(unittest.TestCase):
    from test_cloud import CloudTests
    from test_v7_cloud import V7CloudTests
    setUp=CloudTests.setUp
    upstream=CloudTests.upstream
    req=V7CloudTests.req
    def test_private_registration_roundtrip_and_import(self):
        from test_cloud import DEMO
        self.assertEqual(self.req('/api/push/config',auth=False)[0],401)
        self.assertEqual(self.req('/api/push/init','POST',{},origin='https://evil.example')[0],403)
        self.assertEqual(self.req('/api/push/init','POST',{})[0],200)
        key=self.row['payload']['pushPrivate']['key']
        s=sub()
        status,data=self.req('/api/push/register','POST',{'subscription':s,'groups':['aave']})
        self.assertEqual(status,200);did=data['devices'][0]['id']
        for url in ['/api/data','/api/export','/api/push/config','/']:
            status,response=self.req(url);self.assertEqual(status,200)
            string=response.decode() if isinstance(response,bytes) else json.dumps(response)
            self.assertNotIn(key,string);self.assertNotIn(s['endpoint'],string);self.assertNotIn(s['keys']['auth'],string)
        self.assertEqual(self.req('/api/settings','POST',{'meta':1234})[0],200)
        self.assertEqual(self.row['payload']['pushPrivate']['key'],key)
        self.assertEqual(self.req('/api/import','POST',DEMO)[0],200)
        self.assertEqual(self.row['payload']['pushPrivate']['devices'][0]['id'],did)
        with patch.object(p,'send',return_value='accepted'):
            self.assertEqual(self.req('/api/push/test','POST',{'id':did})[1]['delivery'],'accepted')
            self.assertEqual(self.req('/api/push/test','POST',{'id':did})[0],429)
        self.assertEqual(self.req('/api/push/remove','POST',{'id':did})[0],200)
        self.assertEqual(self.row['payload']['pushPrivate']['devices'],[])
    def test_expired_device_removed(self):
        self.req('/api/push/init','POST',{})
        status,data=self.req('/api/push/register','POST',{'subscription':sub(),'groups':['market']})
        did=data['devices'][0]['id']
        with patch.object(p,'send',return_value='expired'):
            self.assertEqual(self.req('/api/push/test','POST',{'id':did})[1]['delivery'],'expired')
        self.assertEqual(self.row['payload']['pushPrivate']['devices'],[])
