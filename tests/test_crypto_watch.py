import unittest
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs
import crypto_watch as cw

ADDRESS='0x'+'12'*20
SOL='11111111111111111111111111111111'
SETTINGS={'holdings':[{'id':'bitcoin','quantity':0.25},{'id':'new-asset','quantity':10}], 'wallets':[
    {'address':ADDRESS,'label':'Principal','networks':['eth','base'],'aave':True}
]}
CONFIG=(cw.PRO,{'x-cg-pro-api-key':'not-a-secret-test'},'pro')


class CryptoTests(unittest.TestCase):
    def test_validate_and_normalize(self):
        self.assertEqual(cw.validate_settings(SETTINGS),SETTINGS)
        self.assertEqual(cw.validate_settings({'holdings':[],'wallets':[]}),cw.DEFAULT)
        self.assertEqual(cw.validate_settings({'holdings':[],'wallets':[{'address':SOL,'label':'Solana','networks':['solana'],'aave':False}]})['wallets'][0]['address'],SOL)

    def test_reject_hidden_fields_and_secrets(self):
        cases=[
            {'holdings':[],'wallets':[],'apiKey':'abc'},
            {'holdings':[{'id':'bitcoin&vs_currency=foo','quantity':1}],'wallets':[]},
            {'holdings':[{'id':'x','quantity':float('inf')}],'wallets':[]},
            {'holdings':[{'id':'x','quantity':True}],'wallets':[]},
            {'holdings':[{'id':'x','quantity':-1}],'wallets':[]},
            {'holdings':[{'id':'x','quantity':1},{'id':'x','quantity':2}],'wallets':[]},
            {'holdings':[],'wallets':[{'address':'0x'+'ab'*32,'label':'X','networks':['eth'],'aave':True}]},
            {'holdings':[],'wallets':[{'address':'a seed phrase','label':'X','networks':['eth'],'aave':True}]},
            {'holdings':[],'wallets':[{'address':SOL,'label':'X','networks':['solana','eth'],'aave':False}]},
            {'holdings':[],'wallets':[{'address':SOL,'label':'X','networks':['solana'],'aave':True}]},
            {'holdings':[],'wallets':[{'address':ADDRESS,'label':'X','networks':['eth'],'aave':'true'}]},
            {'holdings':[],'wallets':[{'address':ADDRESS,'label':'X','networks':['http://invalid'],'aave':True}]},
        ]
        for case in cases:
            with self.subTest(case=case),self.assertRaises(ValueError):
                cw.validate_settings(case)

    def test_no_key_no_prices_or_wallet_requests(self):
        settings={'holdings':[],'wallets':[{'address':ADDRESS,'label':'X','networks':['eth'],'aave':False}]}
        def do_not_call(*args,**kwargs): self.fail('No external request expected')
        with patch.dict('os.environ',{'COINGECKO_API_KEY':''}):
            res=cw.refresh(settings,request=do_not_call)
        self.assertEqual(res['quotes']['state'],'unconfigured')
        self.assertEqual(res['watchers'][0]['wallet']['state'],'unconfigured')
        self.assertEqual(res['watchers'][0]['aave']['state'],'disabled')
        self.assertTrue(all(r['brl'] is None for r in res['quotes']['rows']))

    def test_refresh_read_only_providers(self):
        calls=[]
        def req(url,headers=None,body=None):
            calls.append((url,headers,body))
            if 'simple/price?' in url:
                ids=parse_qs(urlsplit(url).query)['ids'][0]
                self.assertIn('lido-dao',ids)
                self.assertIn('bitcoin',ids)
                self.assertIn('new-asset',ids)
                return {'bitcoin':{'brl':500000,'usd':100000,'brl_24h_change':2,'last_updated_at':1760000000},'aave':{'brl':'NaN'}}
            if '/wallets/' in url:
                self.assertIn(ADDRESS,url)
                self.assertEqual(parse_qs(urlsplit(url).query)['networks'],['eth,base'])
                return {'data':{'attributes':{'wallet_address':ADDRESS,'total_value_usd':'500','total_holdings':1,'networks':[{'network':'eth','value_usd':'400'},{'network':'base','value_usd':'100'}],'balances':[{'network':'eth','address':'0x'+'45'*20,'name':'Ether','symbol':'ETH','balance':'0.1','value_usd':'500'}]}}}
            self.assertEqual(url,cw.AAVE)
            self.assertEqual(headers,{})
            q=body['query']
            self.assertIn(ADDRESS,q)
            self.assertNotIn('mutation',q)
            if 'markets(request' in q:
                return {'data':{'markets':[{'name':'Aave Ethereum','address':'0x'+'33'*20,'chain':{'chainId':1,'name':'Ethereum'},'userState':{'netWorth':'1000','healthFactor':'1.5'}},{'name':'Aave Base','address':'0x'+'44'*20,'chain':{'chainId':8453,'name':'Base'},'userState':None}]}}
            self.assertIn('userSupplies',q)
            self.assertIn('userBorrows',q)
            p={'market':{'name':'Aave Ethereum','chain':{'chainId':1}}, 'currency':{'symbol':'USDC','name':'USD Coin'},'apy':{'formatted':'5'}}
            return {'data':{'userSupplies':[{**p,'balance':{'amount':{'value':'1250'},'usd':'1250'},'isCollateral':True}],
                            'userBorrows':[{**p,'debt':{'amount':{'value':'250'},'usd':'250'}}]}}
        res=cw.refresh(SETTINGS,request=req,config=CONFIG)
        self.assertEqual(len(calls),4)
        price=next(r for r in res['quotes']['rows'] if r['id']=='bitcoin')
        self.assertEqual(price['brl'],500000)
        self.assertEqual(res['quotes']['state'],'partial')
        self.assertIsNone(next(r for r in res['quotes']['rows'] if r['id']=='aave')['brl'])
        self.assertEqual(res['watchers'][0]['wallet']['totalUsd'],500)
        self.assertEqual(res['watchers'][0]['wallet']['state'],'ok')
        a=res['watchers'][0]['aave']
        self.assertEqual(a['markets'][0]['healthFactor'],1.5)
        self.assertEqual(a['positions'][1]['kind'],'borrow')
        self.assertEqual(a['positions'][1]['valueUsd'],250)
        self.assertEqual(a['state'],'ok')

    def test_wallet_truncation_as_partial(self):
        def req(*args):
            return {'data':{'attributes':{'wallet_address':ADDRESS,'total_value_usd':'500','total_holdings':101,'networks':[{'network':'eth','value_usd':'500'},{'network':'base','value_usd':'0'}],'balances':[]}}}
        res=cw._wallet(SETTINGS['wallets'][0],CONFIG,req)
        self.assertEqual(res['state'],'partial')
        self.assertEqual(res['totalUsd'],500)

    def test_aave_second_query_failure_preserves_market_as_partial(self):
        def req(url,headers,body):
            if 'markets(request' in body['query']:
                return {'data':{'markets':[{'address':'0x'+'ab'*20,'name':'M','chain':{'chainId':1,'name':'Ethereum'},'userState':{'netWorth':'100','healthFactor':None}}]}}
            return {'errors':[{'message':'private'}]}
        a=cw._aave(SETTINGS['wallets'][0],req)
        self.assertEqual(a['state'],'partial')
        self.assertIsNone(a['markets'][0]['healthFactor'])
        self.assertNotIn('private',a['note'])

    def test_demo_wallet_not_queried(self):
        def req(*args): self.fail('Wallet endpoint not supported under Demo')
        self.assertEqual(cw._wallet(SETTINGS['wallets'][0],(cw.DEMO,{},'demo'),req)['state'],'unconfigured')

    def test_wrong_wallet_response_refused(self):
        def req(*args): return {'data':{'attributes':{'wallet_address':'0x'+'ab'*20,'balances':[],'networks':[],'total_value_usd':'0'}}}
        self.assertEqual(cw._wallet(SETTINGS['wallets'][0],CONFIG,req)['state'],'unavailable')

    def test_usd_change_and_quote_only(self):
        calls=[]
        def req(url, headers):
            calls.append(url)
            return {'bitcoin':{'brl':500000,'usd':100000,'brl_24h_change':-5,'usd_24h_change':3}}
        res=cw.refresh(SETTINGS,request=req,config=CONFIG,quotes_only=True,alchemy_key='test')
        self.assertEqual(len(calls),1)
        self.assertTrue(res['quotesOnly'])
        self.assertEqual(res['watchers'],[])
        self.assertEqual(res['healthAlerts'],[])
        self.assertEqual(res['quotes']['rows'][0]['change24h'],3)
        self.assertIn('USD',res['quotes']['note'])

    def test_alchemy_scaled_balances_and_partial_coverage(self):
        def req(url,headers,body):
            self.assertEqual(url,cw.ALCHEMY+'test/assets/tokens/by-address')
            self.assertEqual(body['addresses'],[{'address':ADDRESS,'networks':['eth-mainnet','base-mainnet']}])
            self.assertTrue(body['withPrices'])
            return {'data':{'tokens':[
                {'address':ADDRESS,'network':'eth-mainnet','tokenAddress':None,'tokenBalance':'0x0de0b6b3a7640000',
                 'tokenMetadata':{'decimals':18,'name':'Ether','symbol':'ETH'},'tokenPrices':[{'currency':'usd','value':'2500'}]},
                {'address':ADDRESS,'network':'eth-mainnet','tokenAddress':'0x'+'ab'*20,'tokenBalance':'1000000',
                 'tokenMetadata':{'decimals':6,'name':'USD Coin','symbol':'USDC'},'tokenPrices':[{'currency':'usd','value':'1'}]},
                {'address':ADDRESS,'network':'eth-mainnet','tokenAddress':'0x'+'cd'*20,'tokenBalance':'0x1',
                 'tokenMetadata':{'decimals':6,'name':'Unknown','symbol':'U'},'tokenPrices':[]}
            ]},'error':{'partialErrors':[{'network':'base-mainnet'}]}}
        res=cw._alchemy_wallet(SETTINGS['wallets'][0],'test',req)
        self.assertEqual(res['provider'],'Alchemy')
        self.assertEqual(res['state'],'partial')
        self.assertEqual(res['totalUsd'],2501)
        self.assertEqual(res['rows'][0]['balance'],1)
        self.assertIsNone(res['rows'][-1]['valueUsd'])
        self.assertIsNone(res['networks'][1]['valueUsd'])

    def test_alchemy_pagination_and_network_splitting(self):
        wallet={'address':ADDRESS,'label':'X','networks':['eth','base','arbitrum','optimism','bsc','avax'],'aave':False}
        requests=[]
        def req(url, headers, body):
            requests.append((body['addresses'][0]['networks'][:],body.get('pageKey')))
            if body.get('pageKey') or len(body['addresses'][0]['networks'])==1:
                return {'data':{'tokens':[]}}
            return {'data':{'tokens':[],'pageKey':'safe-opaque'}}
        res=cw._alchemy_wallet(wallet,'test',req)
        self.assertEqual(len(requests),3)
        self.assertEqual(len(requests[0][0]),5)
        self.assertEqual(requests[1][1],'safe-opaque')
        self.assertEqual(res['state'],'ok')
        self.assertEqual(res['totalUsd'],0)

    def test_alchemy_preferred_without_cg_pro(self):
        settings={'holdings':[],'wallets':[{'address':ADDRESS,'label':'X','networks':['eth'],'aave':False}]}
        seen=[]
        def req(url,headers,body=None):
            seen.append(url)
            if 'simple/price' in url:return {}
            return {'data':{'tokens':[]}}
        res=cw.refresh(settings,request=req,config=(cw.DEMO,{},'demo'),alchemy_key='not-a-secret')
        self.assertEqual(res['watchers'][0]['wallet']['provider'],'Alchemy')
        self.assertEqual(res['watchers'][0]['wallet']['state'],'ok')
        self.assertEqual(len(seen),2)
        self.assertNotIn('not-a-secret',str(res))

    def test_health_threshold_and_alerts(self):
        settings={**SETTINGS,'autoWatch':True,'wallets':[dict(SETTINGS['wallets'][0],healthThreshold=1.5)]}
        self.assertEqual(cw.validate_settings(settings),settings)
        self.assertEqual(cw.health_alerts(settings,[{'aave':{'address':ADDRESS,'state':'partial','markets':[
            {'market':'Safe','chainId':1,'healthFactor':1.5},
            {'market':'No debt','chainId':1,'healthFactor':None},
            {'market':'Watch','chainId':1,'healthFactor':1.4},
            {'market':'Critical','chainId':1,'healthFactor':0.9},
        ]}}])[-1]['severity'],'critical')
        self.assertEqual(len(cw.health_alerts(settings,[{'aave':{'address':ADDRESS,'state':'ok','markets':[{'healthFactor':1.4},{'healthFactor':0.9}]}}])),2)
        self.assertFalse(cw.health_alerts(settings,[{'aave':{'address':ADDRESS,'state':'unavailable','markets':[{'healthFactor':0.9}]}}]))
        for value in (True,0.5,101,float('nan')):
            with self.assertRaises(ValueError):
                cw.validate_settings({**SETTINGS,'wallets':[dict(SETTINGS['wallets'][0],healthThreshold=value)]})
        with self.assertRaises(ValueError):
            cw.validate_settings({**SETTINGS,'autoWatch':'true'})

if __name__=='__main__':
    unittest.main()
