import unittest,json
from datetime import date
from insights import build_insights

TODAY=date(2026,12,29)
def expense(i,d,amount,*,month=None,origin='conta',status='POSTED',desc='IFOOD Restaurante',**extra):
    return dict(id=i,date=d,fatura=month or d[:7],origem=origin,banco='banco',amount=amount,status=status,desc=desc,**extra)
def entry(i,d,amount,kind):
    return dict(id=i,date=d,amount=amount,kind=kind,status='POSTED',currency='BRL',banco='banco',desc='Crédito')
def sec(rows,state='ok',at='2026-12-29T12:00:00+00:00'):
    return {'rows':rows,'state':state,'lastSuccessAt':at}
def invest(i,amount,**extra):
    return {'id':i,'name':i,'balance':amount,'currency':'BRL','type':'FIXED_INCOME',**extra}
def payload():
    return {'txs':[],'entries':[],'entriesCoverage':{'from':'2026-01-01','to':'2026-12-29','state':'ok'},
            'syncStatus':{'state':'success'},'regras':{}}
class InsightsTests(unittest.TestCase):
    def test_calendar_defaults(self):
        for period,expected in [('month',('2026-11-01','2026-11-30')),('quarter',('2026-07-01','2026-09-30')),('semester',('2026-01-01','2026-06-30')),('year',('2025-01-01','2025-12-31'))]:
            with self.subTest(period=period):
                d=build_insights(payload(),period=period,today=TODAY)
                self.assertEqual((d['current']['from'],d['current']['to']),expected)
                self.assertTrue(d['complete'])
    def test_noncalendar_future_rejected(self):
        for month in ('2026-13','2027-01','bad'):
            with self.assertRaises(ValueError): build_insights(payload(),month=month,today=TODAY)
        with self.assertRaises(ValueError): build_insights(payload(),period='daily',today=TODAY)
    def test_open_period_comparison(self):
        p=build_insights(payload(),period='quarter',month='2026-12',today=TODAY)
        self.assertFalse(p['complete']);self.assertEqual(p['current']['to'],'2026-12-29')
        self.assertEqual(p['previous']['from'],'2026-07-01')
        self.assertEqual(p['previous']['to'],'2026-09-28')
    def test_known_income_is_not_gross_entries(self):
        p=payload()
        p['txs']=[expense('t1','2026-11-02',300),expense('t2','2026-11-03',-100),expense('t3','2026-11-05',400,status='PENDING')]
        p['entries']=[entry('e1','2026-11-01',2500,'income'),entry('e2','2026-11-02',1000,'internal'),
                      entry('e3','2026-11-03',300,'external'),entry('e4','2026-11-04',100,'refund'),
                      entry('e5','2026-11-05',200,'investment'),entry('e6','2026-11-06',50,'unknown')]
        d=build_insights(p,today=TODAY)['current']
        self.assertEqual(d['received'],2900)
        self.assertEqual(d['entryKinds']['internal'],1000)
        self.assertEqual(d['entryKinds']['unknown'],50)
        self.assertEqual(d['income'],2500)
        self.assertEqual(d['expense'],200)
        self.assertEqual(d['refunds'],100)
        self.assertEqual(d['pending'],400)
        self.assertEqual(d['margin'],2300)
        self.assertEqual(d['savingsRate'],92)
    def test_card_month_not_purchase_date(self):
        p=payload()
        p['txs']=[expense('1','2026-10-20',150,month='2026-11',origin='cartao',totalInstallments=3),
                  expense('2','2026-10-20',150,month='2026-12',origin='cartao',totalInstallments=3),
                  expense('3','2026-10-20',90,month='2026-11',origin='conta')]
        a=build_insights(p,today=TODAY)['current']
        self.assertEqual(a['expense'],150);self.assertEqual(a['installmentCount'],1)
    def test_missing_coverage_not_zero(self):
        p={'txs':[expense('t','2026-11-02',100)]}
        d=build_insights(p,today=TODAY)
        self.assertIsNone(d['current']['received']);self.assertIsNone(d['current']['income']);self.assertIsNone(d['current']['margin'])
        self.assertIsNone(d['previous']['expense']);self.assertIsNone(d['changes']['expense'])
        self.assertIsNone(d['health']['score'])
    def test_third_party_override_is_per_transaction_and_still_outflow(self):
        p=payload();p['txs']=[expense('one','2026-11-03',100,desc='IFOOD'),expense('two','2026-11-04',50,desc='IFOOD')]
        p['regras']={'ifood':'delivery'}
        p['categoryOverrides']={'one':'terceiros'}
        d=build_insights(p,today=TODAY)['current']
        self.assertEqual(d['expense'],150)
        self.assertEqual({c['category']:c['amount'] for c in d['categories']},{'terceiros':100,'delivery':50})
    def test_manual_entry_overrides(self):
        p=payload();p['entries']=[entry('e1','2026-11-01',100,'unknown'),entry('e2','2026-11-01',500,'external'),entry('e3','2026-11-02',200,'income')]
        p['entryOverrides']={'e1':'income','e2':'internal','e3':'invalid'}
        d=build_insights(p,today=TODAY)['current']
        self.assertEqual(d['entryManualCount'],2)
        self.assertEqual(d['received'],300)
        self.assertEqual(d['income'],300)
        self.assertEqual(d['entryKinds']['internal'],500)
    def test_partial_credit_observed(self):
        p=payload();p['entries']=[entry('x','2026-11-02',200,'income')];p['syncStatus']['state']='partial'
        p['txs']=[expense('t','2026-11-02',30)]
        d=build_insights(p,today=TODAY)['current']
        self.assertEqual(d['income'],200);self.assertFalse(d['incomeCovered']);self.assertIsNone(d['margin'])
    def test_return_weights_and_missing_rates(self):
        p=payload();p['wealth']={'updatedAt':'2026-12-29','items':[{'name':'Banco A','accounts':sec([]),
            'investments':sec([invest('a',100,lastMonthRate=1,original=80,profit=20),
                               invest('b',300,lastMonthRate=3),
                               invest('c',600,fixedAnnualRate=12,rate=110)])}]}
        a=build_insights(p,today=TODAY)['wealth']['currencies']['BRL']
        self.assertEqual(a['rates']['lastMonthRate']['rate'],2.5)
        self.assertEqual(a['rates']['lastMonthRate']['coverage'],40)
        self.assertIsNone(a['rates']['annualRate']['rate'])
        self.assertEqual(a['sincePurchase']['rate'],25)
        self.assertEqual(a['sincePurchase']['positions'],1)
    def test_stale_rate_not_treated_as_current(self):
        p=payload();p['wealth']={'items':[{'name':'Banco A','accounts':sec([]),
                'investments':sec([invest('a',100,lastMonthRate=2)],state='stale')}]}
        a=build_insights(p,today=TODAY)['wealth']['currencies']['BRL']
        self.assertIsNone(a['rates']['lastMonthRate']['rate'])
        self.assertFalse(a['investmentsFresh'])
    def test_health_coverage_and_equal_currency(self):
        p=payload()
        for m in ('09','10','11'):
            p['txs'].append(expense('t'+m,'2026-'+m+'-04',1000))
            p['entries'].append(entry('e'+m,'2026-'+m+'-03',2000,'income'))
        p['wealth']={'items':[{'name':'Banco A','accounts':sec([{'id':'a','currency':'BRL','balance':6000},
                                                             {'id':'b','currency':'USD','balance':999999}]),
                  'investments':sec([])}]}
        d=build_insights(p,today=TODAY)['health']
        self.assertEqual(d['coveredWeight'],75)
        self.assertEqual(d['score'],100)
        self.assertEqual(d['cashMonths'],6)
        self.assertEqual(d['status'],'provisional')
        p['exemplo']=True
        self.assertIsNone(build_insights(p,today=TODAY)['health']['score'])
    def test_partial_section_valid_rows_remain_available(self):
        p=payload();p['wealth']={'items':[{'name':'Banco A','accounts':sec([]),
            'investments':sec([invest('a',120,original=100),invest('b',None)],state='partial')}]}
        a=build_insights(p,today=TODAY)['wealth']['currencies']['BRL']
        self.assertEqual(a['positionPerformance']['estimatedVariation'],20)
        self.assertFalse(a['investmentsFresh'])
    def test_estimated_variation_not_official_return(self):
        p=payload();p['wealth']={'items':[{'name':'Banco A','accounts':sec([]),
            'investments':sec([invest('a',110,original=100),invest('b',70,original=100),
                               invest('c',400,original=300,profit=40),invest('d',200,original=None),
                               invest('e',0,original=100,status='TOTAL_WITHDRAWAL')])}]}
        a=build_insights(p,today=TODAY)['wealth']['currencies']['BRL']
        self.assertEqual(a['sincePurchase']['profit'],40)
        self.assertEqual(a['positionPerformance']['estimatedVariation'],-20)
        self.assertEqual(a['positionPerformance']['variation'],20)
        self.assertEqual(a['positionPerformance']['rate'],4)
        self.assertEqual(a['positionPerformance']['positions'],3)
        self.assertIsNone(a['rates']['annualRate']['rate'])
    def test_reserve_score_without_income_coverage(self):
        p=payload();p['entriesCoverage']['state']='partial'
        p['txs']=[expense('t11','2026-11-04',1000)]
        p['wealth']={'items':[{'name':'Banco A','accounts':sec([{'id':'a','currency':'BRL','balance':3000}]),'investments':sec([])}]}
        d=build_insights(p,today=TODAY)['health']
        self.assertEqual(d['coveredWeight'],35);self.assertEqual(d['score'],50)
        self.assertEqual(d['status'],'provisional');self.assertEqual(d['cashMonths'],3)
        self.assertEqual(d['observedExpenseMonths'],1);self.assertEqual(d['range'],{'min':17.5,'max':82.5})
        p['wealth']['items'][0]['accounts']['state']='stale'
        self.assertIsNone(build_insights(p,today=TODAY)['health']['score'])
    def test_distributions_coverage_and_no_double_count(self):
        p=payload();p['wealth']={'items':[{'name':'Banco A','accounts':sec([]),
            'investments':sec([invest('a',110,original=100,distributions={
                'state':'ok','lastSuccessAt':'2026-12-29','gross':15,'net':10,'count':2}),
                invest('b',70,original=100,distributions={'state':'stale','gross':70,'net':40,'count':3}),
                invest('c',10,original=10)])}]}
        a=build_insights(p,today=TODAY)['wealth']['currencies']['BRL']
        self.assertEqual(a['positionPerformance']['variation'],-20)
        self.assertEqual(a['distributions']['gross'],15)
        self.assertEqual(a['distributions']['net'],10)
        self.assertEqual(a['distributions']['observedPositions'],1)
    def test_discretionary_feedback_no_orders(self):
        p=payload();p['txs']=[expense('t','2026-11-01',100,desc='NETFLIX'),expense('x','2026-11-02',200,desc='IFOOD')]
        d=build_insights(p,today=TODAY)
        self.assertTrue(any(a['kind']=='saving' for a in d['feedback']))
        self.assertTrue(any(a['kind']=='investment' for a in d['feedback']))
        self.assertEqual(d['current']['categories'][0]['category'],'delivery')
        self.assertEqual(d['current']['categories'][1]['category'],'assinaturas')
        json.dumps(d,allow_nan=False,ensure_ascii=False)
if __name__=='__main__':unittest.main()
