"""Synthetic fixtures only; no live provider, credentials or personal data."""
import json
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs
import crypto_watch as cw
import cloud
import test_cloud

CONFIG=(cw.PRO,{'x-cg-pro-api-key':'fake-test-key'},'pro')
S={'holdings':[{'id':'example-coin','quantity':2,'costUsd':150}], 'wallets':[]}


class AnalyticsTests(unittest.TestCase):
    def test_optional_cost_and_limits(self):
        self.assertEqual(cw.validate_settings(S),S)
        h={'id':'bitcoin','quantity':1,'costUsd':0}
        self.assertEqual(cw.validate_settings({'holdings':[h],'wallets':[]})['holdings'][0]['costUsd'],0)
        self.assertEqual(cw.validate_settings({'holdings':[{**h,'costUsd':None}],'wallets':[]})['holdings'],[{'id':'bitcoin','quantity':1}])
        for invalid in [-1, True, float('inf'), 'NaN']:
            with self.assertRaises(ValueError):cw.validate_settings({'holdings':[{**h,'costUsd':invalid}],'wallets':[]})
        positions=[{'id':f'coin-{i}','quantity':1} for i in range(120)]
        self.assertEqual(len(cw.validate_settings({'holdings':positions,'wallets':[]})['holdings']),120)
        with self.assertRaises(ValueError):cw.validate_settings({'holdings':positions+[{'id':'abc','quantity':1}],'wallets':[]})

    def test_history_validation_and_no_provider_call(self):
        req=lambda *a: self.fail('provider called for invalid request')
        for ids,days in [([],1),(['bitcoin','bitcoin'],1),(['not-held'],1),(['bitcoin'],2),(['bitcoin'],True),(['bitcoin'],30.0),(['bitcoin/market_chart'],1),(['bitcoin',{}],1),(list(cw.WATCHLIST)[:6],1)]:
            with self.assertRaises(ValueError):cw.history(S,ids,days,request=req,config=CONFIG)
        with patch.dict('os.environ',{'COINGECKO_API_KEY':''}):
            no_config=cw.history(S,['bitcoin'],1,request=req)
        self.assertEqual(no_config['state'],'unconfigured')

    def test_history_provider_sampling_and_partial(self):
        current=int(time.time()*1000)-60_000
        points=[[current-i*3600_000,300+i] for i in range(500)]
        invalid=[[True,1],[current+86400_000,1],[1,1],[current,True],[current,float('inf')],[current,'NaN']]
        calls=[]
        def req(url,headers):
            calls.append(url)
            self.assertTrue(url.startswith(cw.PRO+'/coins/'))
            self.assertEqual(headers,CONFIG[1])
            self.assertEqual(parse_qs(urlsplit(url).query),{'vs_currency':['usd'],'days':['30']})
            if '/bitcoin/' in url:return {'prices':points+invalid}
            raise cw.Unavailable('rate limited')
        result=cw.history(S,['bitcoin','example-coin'],30,request=req,config=CONFIG)
        self.assertEqual(len(calls),2)
        self.assertEqual(result['state'],'partial')
        first,last=result['rows']
        self.assertEqual(first['state'],'ok')
        self.assertEqual(len(first['points']),cw.MAX_HISTORY_POINTS)
        self.assertEqual(first['points'][0],points[-1]);self.assertEqual(first['points'][-1],points[0])
        self.assertEqual(last['points'],[])
        self.assertNotIn('fake-test-key',json.dumps(result))

    def test_large_quotes_bounded_split_and_partial(self):
        ids=[f'asset-{i:03d}-'+('a'*65) for i in range(120)]
        urls=[]
        def req(url,headers):
            urls.append(url)
            self.assertLessEqual(len(url),6000)
            if len(urls)>1:raise cw.Unavailable('unavailable')
            return {cid:{'usd':1} for cid in parse_qs(urlsplit(url).query)['ids'][0].split(',') }
        res=cw._quotes(ids,CONFIG,req)
        self.assertGreater(len(urls),1)
        self.assertEqual(res['state'],'partial')
        self.assertEqual(len(res['rows']),120)
        self.assertEqual(len({r['id'] for r in res['rows']}),120)


class AnalyticsCloudTests(unittest.TestCase):
    setUp=test_cloud.CloudTests.setUp
    upstream=test_cloud.CloudTests.upstream
    req=test_cloud.CloudTests.req

    def test_history_authenticated_and_origin_scoped(self):
        body={'ids':['bitcoin'],'days':30}
        with patch.object(cloud.crypto_watch,'history',return_value={'days':30,'state':'ok','rows':[]}) as hist:
            self.assertEqual(self.req('/api/crypto/history','POST',body,auth=False)[0],401)
            self.assertEqual(self.req('/api/crypto/history','POST',body,origin='https://bad.example')[0],403)
            self.assertEqual(self.req('/api/crypto/history','POST',{**body,'quantity':1})[0],400)
            status,headers,raw=self.req('/api/crypto/history','POST',body)
            self.assertEqual(status,200)
            self.assertIn('no-store',headers['Cache-Control'])
            self.assertTrue(json.loads(raw)['ok'])
            hist.assert_called_once_with(cloud.crypto_watch.DEFAULT,['bitcoin'],30)
            self.assertEqual(self.row['revision'],0)

    def test_holdings_cost_persisted_privately(self):
        status,_,raw=self.req('/api/crypto/settings','POST',S)
        self.assertEqual(status,200)
        self.assertEqual(json.loads(raw)['crypto'],S)
        self.assertEqual(self.row['payload']['crypto'],S)
        status,_,raw=self.req('/api/export')
        self.assertEqual(status,200)
        self.assertEqual(json.loads(raw)['crypto'],S)

    def test_route_rejects_unheld_asset_or_invalid_range(self):
        self.assertEqual(self.req('/api/crypto/history','POST',{'ids':['private-not-held'],'days':1})[0],400)
        self.assertEqual(self.req('/api/crypto/history','POST',{'ids':['bitcoin'],'days':10000})[0],400)
