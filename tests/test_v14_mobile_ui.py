import json
import unittest
from collections import Counter
from html.parser import HTMLParser
import cloud

class PanelParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags=[]
    def handle_starttag(self,tag,attrs):
        self.tags.append((tag,dict(attrs)))

class MobileUiTests(unittest.TestCase):
    def test_controls_and_pages_preserved(self):
        parser=PanelParser()
        data=json.loads((cloud.ROOT/'data/demo.json').read_text())
        html=cloud.panel_html(data,'testnonce').decode()
        parser.feed(html)
        ids=Counter(a['id'] for tag,a in parser.tags if 'id' in a)
        for control in ('cloud-sync','cloud-export','cloud-import','cloud-file','cloud-privacy','cloud-logout','cloud-status','af-settings','af-more','af-notification-settings','af-theme-toggle','af-settings-status'):
            self.assertEqual(ids[control],1,control)
        pages={a['data-page'] for tag,a in parser.tags if 'data-page' in a}
        button_routes={a['data-nav'] for tag,a in parser.tags if tag=='button' and 'data-nav' in a}
        self.assertTrue({'geral','lanc','patrimonio','crypto','entradas','avisos','analise','relatorios','alertas'}<=pages & button_routes)
        self.assertIn(('a',{'href':'/api/export','id':'cloud-export','download':None}),parser.tags)
        self.assertIn('settingsDialog.showModal()',html)
        self.assertIn('moreDialog.showModal()',html)
        self.assertIn('/api/import',html)
        self.assertIn('/api/logout',html)
        self.assertIn("id=\"af-push-panel\"",html)
        self.assertIn("body.af-cloud .side{display:none!important}",html)
        self.assertIn('grid-template-columns:repeat(5,minmax(0,1fr))',html)

if __name__=='__main__':
    unittest.main()
