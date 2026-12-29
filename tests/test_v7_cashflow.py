"""Regressões V7 de entradas, titularidade e cartões (fixtures sem dados reais)."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pluggy_client import PluggyError
from sync_engine import build_payload
from sync_pluggy import sync_once, merge_preserving_previous
from test_v6_financial_data import NOW, ITEMS, ACCOUNTS, tx, bill, fixture

CPF='12345678901'
OTHER='12345678902'


class V7CashflowTests(unittest.TestCase):
    def test_entry_method_independent_from_ownership_and_no_document_leaks(self):
        accounts=deepcopy(ACCOUNTS)
        accounts['i1'][0].update(taxNumber=CPF,owner='Pessoa Titular Exemplo')
        rows=[
            tx('own','PIX recebido',100,paymentData={'payer':{'documentNumber':{'type':'CPF','value':CPF}},'paymentMethod':'PIX'}),
            tx('external','PIX recebido',200,paymentData={'payer':{'documentNumber':{'type':'CPF','value':OTHER}},'paymentMethod':'PIX'}),
            tx('deposit','Depósito em dinheiro',300,paymentData={'payer':{'documentNumber':OTHER}}),
            tx('own-name','Pix',400,paymentData={'payer':{'name':'Pessoa Titular Exemplo'},'paymentMethod':'PIX'}),
            tx('uncertain','PIX recebido',500),
            tx('deposit-cash','Depósito em dinheiro',600),
            tx('transfer-operator','TED',700,operationType='TRANSFERENCIA_MESMA_TITULARIDADE'),
            tx('ambiguous','PIX',800,paymentData={'payer':{'documentNumber':'123456'},'receiver':{'documentNumber':'123456'}}),
        ]
        fresh=build_payload(ITEMS,accounts,{}, {'a1':rows,'a2':[],'c1':[]},now=NOW)
        got={r['id']:(r['kind'],r['method']) for r in fresh['entries']}
        self.assertEqual(got,{'own':('internal','pix'),'external':('external','pix'),
                             'deposit':('external','deposit'),'own-name':('internal','pix'),
                             'uncertain':('unknown','pix'),'deposit-cash':('unknown','deposit'),
                             'transfer-operator':('internal','transfer'),'ambiguous':('unknown','pix')})
        self.assertNotIn(CPF,str(fresh['entries']))
        self.assertNotIn(OTHER,str(fresh['entries']))
        self.assertNotIn('Pessoa Titular Exemplo',str(fresh['entries']))
        self.assertEqual(sum(r['amount'] for r in fresh['entries'] if r['kind'] in ('income','external','refund')),500)

    def test_card_direction_documented_and_explicit_loan_not_a_card(self):
        accounts=deepcopy(ACCOUNTS)
        accounts['i1'].append({'id':'loan','type':'CREDIT','subtype':'LOAN','currencyCode':'BRL'})
        card=tx('purchase','Mercado',-100,'DEBIT',creditCardMetadata={'billForecastDate':'2027-01'})
        refund=tx('refund','Estorno',25,'CREDIT',creditCardMetadata={'billForecastDate':'2027-01'})
        pay=tx('payment','Pagamento recebido',90,'CREDIT',operationType='PAGAMENTO_FATURA')
        fake_loan=tx('loan-debit','Financiamento',-1000,'DEBIT')
        p=build_payload(ITEMS,accounts,{'loan':[bill('loan-bill',1000,payments=[])]},{'a1':[],'a2':[],'c1':[card,refund,pay],'loan':[fake_loan]},now=NOW)
        self.assertEqual({r['id']:r['amount'] for r in p['txs']},{'purchase':100,'refund':-25})
        self.assertEqual({r['fatura'] for r in p['txs']},{'2027-01'})
        self.assertEqual(p['bills'],[])
        self.assertEqual(p['excludedCardAccounts'],[('i1','loan')])
        old=deepcopy(p)
        old['txs'].append(dict(p['txs'][0],id='legacy-loan',sourceAccountId='loan'))
        old['bills']=[{'id':'legacy-bill','sourceAccountId':'loan','sourceItemId':'i1'}]
        merged=merge_preserving_previous(p,old,{'i1','i2'},[])
        self.assertNotIn('legacy-loan',{r['id'] for r in merged['txs']})
        self.assertFalse(merged['bills'])

    def test_unavailable_bill_does_not_discard_actual_bank_receipts(self):
        class Fake:
            def item(self,iid): return ITEMS[0]
            def accounts(self,iid):
                return [*ACCOUNTS[iid],{'id':'loan','type':'CREDIT','subtype':'LOAN'}]
            def bills(self,aid):
                self.assert_not_loan(aid)
                raise PluggyError('Produto de faturas indisponível')
            def transactions(self,aid,from_date):
                self.assert_not_loan(aid)
                return [tx('deposit','Depósito',150)] if aid=='a1' else []
            @staticmethod
            def assert_not_loan(aid):
                if aid=='loan': raise AssertionError('Empréstimo não é cartão')
        with TemporaryDirectory() as td:
            got,_=sync_once(Fake(),Path(td)/'db',wanted={'i1'},now=NOW)
        self.assertEqual(got['syncStatus']['state'],'partial')
        self.assertEqual(got['entries'][0]['method'],'deposit')
        self.assertEqual(got['entries'][0]['amount'],150)

    def test_failed_card_transactions_keep_valid_receipts(self):
        class Fake:
            def item(self,iid): return ITEMS[0]
            def accounts(self,iid): return ACCOUNTS[iid]
            def bills(self,aid): return []
            def transactions(self,aid,from_date):
                if aid=='c1': raise PluggyError('timeout')
                return [tx('pix','PIX recebido',150)]
        with TemporaryDirectory() as td:
            got,_=sync_once(Fake(),Path(td)/'db',wanted={'i1'},now=NOW)
        self.assertEqual(got['syncStatus']['state'],'partial')
        self.assertEqual(got['entries'][0]['method'],'pix')
        self.assertEqual(got['entries'][0]['amount'],150)

    def test_absent_new_metadata_preserves_proven_own_transfer(self):
        p=fixture({'a1':[tx('own','PIX recebido',100)]})
        old=deepcopy(p)
        old['entries'][0]['kind']='internal'
        old['entries'][0]['method']='pix'
        p['entries'][0]['method']='other'
        got=merge_preserving_previous(p,old,{'i1','i2'},[])
        self.assertEqual((got['entries'][0]['kind'],got['entries'][0]['method']),('internal','pix'))


if __name__=='__main__':
    unittest.main()
