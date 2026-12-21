from types import SimpleNamespace
from unittest.mock import patch,Mock
from django.test import SimpleTestCase
from django.conf import settings
from .roles import apply_role,ensure_bridge,cable,Waiting,DHCP,ADDRESS,HOT,BR,PORT,VLAN,WIFI,FILTER,NAT
from .operations import download_speed

class Router:
    def __init__(self):
        self.items={}
        self.calls=[]
    def add(self,path,**params):
        obj={'.id':str(len(self.items.setdefault(path,[]))+1),'disabled':False,**params}
        self.items[path].append(obj)
        return obj
    def rawCmd(self,path,cols,*args):
        return [r.copy() for r in self.items.get(path.removesuffix('/print'),[]) if
                all(str(r.get(k))==v for k,v in (a[1:].split('=',1) for a in args))]
    def __call__(self,route,**params):
        self.calls.append(route)
        path,action=route.rsplit('/',1)
        if 'disabled' in params:params['disabled']=params['disabled']=='yes'
        if action=='add':return [{'ret':self.add(path,**params)['.id']}]
        obj=next(i for i in self.items[path] if i['.id']==params['.id'])
        if action=='remove':self.items[path].remove(obj)
        else:obj.update(params)
        return []

class Roles(SimpleTestCase):
    def test_measurement(self):
        api=Mock(return_value=[dict(status='finished',duration='3s',downloaded=1024,total=1024)])
        self.assertEqual(download_speed(api),2.8)
        api.return_value=[dict(status='finished',downloaded=21,total=1024)]
        with self.assertRaises(ValueError):download_speed(api)

    def test_incomplete_import(self):
        api=Router()
        api.add('/system/identity',name='efir-012')
        api.add(VLAN,name='efir-vlan',disabled=True)
        device=SimpleNamespace(nas='efir-012',active=True,network_id=1,universal=True,role_ready=False,wireless_link=False)
        from .roles import provision
        with patch('hotspot.roles.connect',return_value=api),patch.object(Router,'close',create=True):
            with self.assertRaisesRegex(Waiting,'Завершите установку'):provision(device)
        self.assertFalse(api.calls)

    def test_cable_matches_gateway(self):
        sat,root=Router(),Router()
        device=SimpleNamespace(uplink='ether1')
        sat.add('/ip/dhcp-client',status='bound',address='192.0.2.2/24',gateway='192.0.2.1',interface='ether1')
        sat.add('/interface',name='ether1',**{'mac-address':'02:00:00:00:00:01'})
        root.add(DHCP,interface='bridge',name='lan')
        root.add(ADDRESS,interface='bridge',address='192.0.2.1/24')
        lease=root.add(DHCP+'/lease',status='bound',**{'active-address':'192.0.2.2','active-server':'lan','active-mac-address':'other'})
        with self.assertRaises(Waiting):cable(sat,root,device)
        lease['active-mac-address']='02:00:00:00:00:01'
        cable(sat,root,device)
        self.assertFalse(root.calls or sat.calls)

    def test_migrate_only_when_idle(self):
        api=Router()
        main=SimpleNamespace(radio_name='wlan1',material=None)
        api.add(BR,name='bridge')
        wifi=api.add(WIFI,name='wlan1')
        api.add(ADDRESS,interface='wlan1')
        api.add(DHCP,interface='wlan1')
        hotspot=api.add(HOT,interface='wlan1',name='efir')
        for label in ('guard','restrict','dhcp','inbound','portal replies'):
            field='out-interface' if label in ('inbound','portal replies') else 'in-interface'
            api.add(FILTER,comment='efir '+label,**{field:'wlan1'})
        api.add(NAT,comment='efir tls',chain='pre-hotspot',**{'in-interface':'wlan1'})
        api.add(HOT+'/active')
        with self.assertRaises(Waiting):ensure_bridge(api,main)
        self.assertFalse(api.calls)
        api.items[HOT+'/active'].clear()
        with patch('hotspot.roles.update',side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):ensure_bridge(api,main)
        self.assertEqual(len(api.items[BR]),1)
        self.assertFalse(api.items[VLAN] or api.items[PORT] or wifi['disabled'])
        ensure_bridge(api,main)
        self.assertEqual(hotspot['interface'],'efir-lan')
        self.assertFalse(wifi['disabled'])
        api.calls.clear()
        ensure_bridge(api,main)
        self.assertFalse(api.calls)

    @patch('hotspot.roles.Site')
    @patch('hotspot.roles.sync_wifi')
    def test_roles(self,sync,model):
        for role,mode in [('gateway','hotspot'),('gateway','private'),('ap','hotspot'),('ap','private')]:
            api=Router()
            device=SimpleNamespace(pk=1,role=role,network=SimpleNamespace(mode=mode),uplink='ether1')
            vlan=api.add(VLAN,interface='bridge',name='efir-vlan',disabled=True,comment='efir prepared',**{'vlan-id':184})
            guest=api.add(ADDRESS,interface='efir-lan',address='10.5.50.1/24',disabled=True)
            api.add(DHCP,name='efir-mgmt',disabled=True)
            api.add(DHCP,name='efir-dhcp',disabled=True)
            api.add('/ip/dns/static',name=settings.PUBLIC_HOST,address='192.0.2.10',disabled=True)
            api.add('/radius',comment='efir',disabled=True)
            portal=api.add(HOT,name='efir',disabled=True)
            allow=api.add(FILTER,comment='efir private',disabled=True)
            apply_role(api,device)
            self.assertTrue(device.role_ready)
            self.assertEqual(vlan['interface'],'bridge' if role=='gateway' else 'ether1')
            self.assertEqual(guest['disabled'],role=='ap')
            self.assertEqual(portal['disabled'],role=='ap' or mode=='private')
            self.assertEqual(allow['disabled'],role=='ap' or mode=='hotspot')
            self.assertTrue(all(d['disabled']==(role=='ap') for d in api.items[DHCP]))
            api.calls.clear()
            apply_role(api,device)
            self.assertFalse(api.calls)
