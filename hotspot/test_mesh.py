from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase
from .roles import Waiting,WIFI,VLAN,PORT,FILTER,ADDRESS
from .backhaul import prepare,linked,EOIP,ROUTE
from .test_roles import Router
from .provision import generate

class Mesh(SimpleTestCase):
    def setUp(self):
        main=SimpleNamespace(pk=11,radio_name='wlan1',uplink='ether1')
        self.site=SimpleNamespace(pk=12,wireless_link=True,universal=True,role='ap',radio_name='wlan1',
            key='unit',tunnel='10.245.91.18',material=generate(),network=SimpleNamespace(profile=main,ssid='Guest'))
        self.api=Router()
        self.root=Router()
        for api in (self.api,self.root):
            api.add(WIFI,name='wlan1',mode='ap-bridge',running=True,band='2ghz-b/g/n',**{'wireless-protocol':'802.11'})
            api.add(FILTER,chain='input',action='drop')
            api.add(VLAN,name='efir-vlan',disabled=(api==self.api))
            api.add(PORT,bridge='efir-lan',interface='wlan1')
        self.api.add('/interface/wireguard/peers',interface='efir-wg',**{'endpoint-address':'192.0.2.10','endpoint-port':51821})
    def setup_link(self):
        with patch('hotspot.backhaul.time.sleep'):
            prepare(self.api,self.root,self.site)
    def test_wait_for_both_sides_then_retry(self):
        with self.assertRaises(Waiting):self.setup_link()
        self.assertFalse(linked(self.api,self.site))
        self.api.items[EOIP][0]['running']=True
        with self.assertRaises(Waiting):self.setup_link()
        self.assertFalse(any(row.get('name')=='efir-ap' for row in self.api.items[WIFI]))
        self.root.items[EOIP][0]['running']=True
        self.setup_link()
        self.setup_link()
        self.assertTrue(linked(self.api,self.site))
        self.assertTrue(self.api.items[VLAN][0]['disabled'])
        self.assertEqual(self.api.items[WIFI][0]['mode'],'station')
        self.assertEqual(self.root.items[WIFI][0]['mode'],'ap-bridge')
        self.assertEqual([row['name'] for row in self.api.items[WIFI]],['wlan1','efir-ap'])
        self.assertEqual(self.api.items[ROUTE][0]['distance'],10)
        self.assertNotIn('wlan1',[p['interface'] for p in self.api.items[PORT]])
        for api in (self.root,self.api):
            self.assertEqual(len(api.items[EOIP]),1)
            self.assertEqual(len(api.items[ADDRESS]),1)
            self.assertEqual(len(api.items[FILTER]),6)
        self.assertEqual(self.root.items[EOIP][0]['local-address'],self.api.items[EOIP][0]['remote-address'])
        self.api.items[WIFI][0]['running']=False
        self.assertFalse(linked(self.api,self.site))
    @patch('time.sleep')
    def test_private_radio_requires_valid_dhcp_and_broadcast(self,sleep):
        from .shared import verify_radio,DHCP
        radio={'name':'wlan1','.id':'*7'}
        self.api.add(WIFI,name='extra',ssid='Staff',**{'security-profile':'extra','master-interface':'*7'})
        pool=self.api.add(DHCP,name='extra',interface='extra',invalid=True)
        with self.assertRaises(ValueError):verify_radio(self.api,radio,'extra','Staff')
        pool['invalid']=False
        def monitor(api,path,**options):
            self.assertEqual(path,WIFI+'/monitor')
            return [{'status':'running-ap','registered-clients':0}]
        with patch.object(Router,'__call__',monitor):
            verify_radio(self.api,radio,'extra','Staff')
        with patch.object(Router,'__call__',return_value=[{'status':'disabled'}]):
            with self.assertRaises(ValueError):verify_radio(self.api,radio,'extra','Staff')

    def test_master_reference(self):
        from .shared import correct_radio
        radio={'name':'wlan1','.id':'*7'}
        for value in ('*7','wlan1'):
            self.assertTrue(correct_radio({'master-interface':value},radio))
        for value in ('wlan2','*8',None):
            self.assertFalse(correct_radio({'master-interface':value},radio))

    def test_incompatible_before_changes(self):
        self.api.items[WIFI][0]['band']='5ghz-a/n'
        with self.assertRaises(Waiting):self.setup_link()
        self.assertFalse(self.api.calls or self.root.calls)
    def test_existing_addresses_and_ports(self):
        self.root.add(ADDRESS,address='10.222.18.1/24')
        with self.assertRaises(Waiting):self.setup_link()
        self.root.items[ADDRESS].clear()
        self.api.items[VLAN][0]['disabled']=False
        with self.assertRaises(Waiting):self.setup_link()
        self.assertFalse(self.api.calls or self.root.calls)
