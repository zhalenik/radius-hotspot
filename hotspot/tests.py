from django.test import TestCase,override_settings
from django.utils import timezone
from unittest.mock import patch,Mock
from datetime import datetime,timedelta,timezone as tz
from .access import *
from .models import *
@override_settings(PILOT=True,PILOT_NAS='demo',PILOT_KEY='lab',BRIDGE_KEY='test',NAS_SOURCE='192.0.2.9')
class TestAccess(TestCase):
    def setUp(self):
        self.site=Site.objects.create(nas='demo',source='192.0.2.9',label='Test')
        self.p=Policy.objects.create(name='1',published=True)
        Retention.objects.create(pk=1,pilot=True)
        self.user=Customer.objects.create(site=self.site,phone='+70000000000',pilot=True,document=self.p)
        self.device='02:00:00:00:00:01'
        self.ip='10.5.50.10'
        self.h={'HTTP_X_PILOT':'lab'}
    def enter(self):
        return self.client.post('/a/'+self.site.key+'/',{'mac':self.device,'ip':self.ip},**self.h)
    def test_only_local(self):
        self.assertEqual(self.client.post('/a/'+self.site.key+'/',{'mac':self.device,'ip':self.ip}).status_code,403)
        self.assertEqual(self.enter().status_code,302)
        with patch('hotspot.access.requests.post') as send:
            r=self.client.post('/join/',{'phone':'80000000001','accept':'on','version':self.p.pk},**self.h)
            self.assertContains(r,'выключена')
            self.assertFalse(Grant.objects.exists())
            r=self.client.post('/join/',{'phone':'80000000000','accept':'on','version':self.p.pk},**self.h)
            self.assertContains(r,'/login#')
            send.assert_not_called()
        self.enter()
        self.assertContains(self.client.get('/join/',**self.h),'/login#')
        self.device='02:00:00:00:00:02'
        self.enter()
        self.assertNotContains(self.client.get('/join/',**self.h),'/login#')
        self.device='02:00:00:00:00:01'
        Binding.objects.update(revoked=True)
        self.enter()
        self.assertNotContains(self.client.get('/join/',**self.h),'/login#')
    def test_visit(self):
        g,_=issue(self.user,self.device,self.ip,'test')
        d={'user':g.token,'pass':ticket_secret(g.token),'ip':self.ip,'mac':self.device,'sid':'a'}
        self.assertFalse(authorize(self.site,dict(d,ip='10.5.50.40')))
        self.assertTrue(authorize(self.site,d))
        self.assertFalse(authorize(self.site,dict(d,sid='b')))
        for status,n in [('Start',0),('Start',0),('Interim-Update',60),('Interim-Update',60)]:
            accounting(self.site,dict(d,status=status,seconds=n,tx_hi=1,tx=25))
        v=Visit.objects.get()
        self.assertEqual((v.updates,v.tx),(1,4294967321))
        cleanup(timezone.now()+timedelta(minutes=5))
        self.assertTrue(Visit.objects.get().estimated)
        accounting(self.site,dict(d,status='Stop',seconds=61))
        accounting(self.site,dict(d,status='Start'))
        v.refresh_from_db()
        self.assertTrue(v.end and not v.estimated)
    @override_settings(SMS=True,GATEBOT_TOKEN='test',GATEBOT_URL='https://example.org')
    def test_otp(self):
        with patch('hotspot.access.requests.post',return_value=Mock(status_code=200,json=lambda:'001234')):
            key=request_code(self.user.phone,'scope','source',self.site)
        check=lambda code:confirm(key,'scope',self.user.phone,code)
        self.assertFalse(check('1234'))
        self.assertTrue(check('001234'))
        self.assertFalse(check('001234'))
        self.assertFalse(Challenge.objects.get().proof)
        self.assertEqual(Charge.objects.count(),1)
    def test_week(self):
        self.site.hours=[[1320,120]]+[None]*6
        self.assertEqual(self.site.lifetime(datetime(2026,1,5,22,10,tzinfo=tz.utc)),3000)
        self.assertFalse(self.site.lifetime(datetime(2026,1,5,23,10,tzinfo=tz.utc)))
    def test_public_bridge(self):
        self.assertEqual(self.client.post('/radius/',{}).status_code,403)
    def test_tunnel(self):
        self.site.tunnel='10.245.91.2'
        self.site.save()
        g,_=issue(self.user,self.device,self.ip,'test')
        data=dict(user=g.token,ip=self.ip,mac=self.device,nas=self.site.nas,source=self.site.tunnel)
        data['pass']=ticket_secret(g.token)
        def verify():return self.client.post('/radius/',data,content_type='application/json',HTTP_HOST='web',HTTP_X_BRIDGE='test')
        self.assertEqual(verify().status_code,403)
        self.user.pilot=False
        self.user.save()
        data['source']='10.245.91.3'
        self.assertEqual(verify().status_code,403)
        data['source']=self.site.tunnel
        self.assertEqual(verify().status_code,200)
    def test_phone(self):
        for raw in ('89000000000','79000000000','9000000000','+7 (900) 000-00-00'):
            self.assertEqual(phone(raw),'+79000000000')
        for raw in ('912','90000000000','700000000000','+7abc'):
            with self.assertRaises(ValueError):phone(raw)
