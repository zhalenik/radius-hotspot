import io,os,zipfile,secrets
from django.test import TestCase,override_settings
from django.utils import timezone
from datetime import timedelta
from unittest.mock import patch,Mock
from .models import *
from .business import create_company
from .channels import vault
from .access import issue,authorize,accounting,ticket_secret
from .billing import allowed,reserve_sms
from .subscriptions import settle

@override_settings(SMS=True,GATEBOT_TOKEN='test',GATEBOT_URL='https://example.org',BRIDGE_KEY='test',CAPTCHA='demo',CAPTCHA_SECRET='demo')
class CompaniesTests(TestCase):
    def setUp(self):
        Retention.objects.create(pk=1)
        self.policy=Policy.objects.create(name='p1',published=True)
        self.plan=Plan.objects.create(title='Base')
        self.user=User.objects.create_user(username='owner')
        self.org=create_company(self.user)
        self.client.force_login(self.user)
        self.url='/desk/networks/'
        self.new={'label':'Main','ssid':'Guests','mode':'hotspot'}
        self.client.post(self.url,self.new)
        self.net=self.org.networks.get()
        self.page=self.url+self.net.key+'/'
    def own(self):
        self.assertEqual(self.client.post(self.page,{'action':'own','label':'Router'}).status_code,302)
        return self.net.devices.last()
    def test_profile(self):
        self.assertTrue(self.net.profile.virtual)
        self.assertContains(self.client.get(self.page),'Привязать')
        self.assertNotContains(self.client.get('/desk/'),'Привязать')
        for part in ('devices','profile','billing','notifications/'+self.net.key,'point/'+self.net.key,'guard/'+self.net.key,'integrations/'+self.net.key):
            self.assertEqual(self.client.get('/desk/'+part+'/').status_code,200)
        guest=User.objects.create(username='guest')
        self.client.force_login(guest)
        self.assertEqual(self.client.get(self.page).status_code,404)
        self.assertEqual(self.client.get('/desk/factory/').status_code,403)
    def test_limits(self):
        self.assertContains(self.client.post(self.url,self.new),'лимит сетей')
        self.plan.mesh=False
        self.plan.sms_limit=1
        self.plan.save()
        self.own()
        self.assertContains(self.client.post(self.page,{'action':'own','label':'AP'}),'не поддерживает')
        reserve_sms(self.org.pk,'one',None)
        with self.assertRaises(ValueError):reserve_sms(self.org.pk,'two',None)
        self.assertEqual(Charge.objects.count(),1)
        p=Plan.objects.create(title='Hidden',promo=True)
        Plan.objects.create(title='OldPlan',archived=True)
        for word in ('Hidden','OldPlan'):self.assertNotContains(self.client.get('/desk/billing/'),word)
        self.assertEqual(self.client.post('/desk/billing/',{'action':'choose','plan':p.pk}).status_code,404)
        self.plan.archived=True
        self.plan.save()
        self.org.refresh_from_db()
        self.assertFalse(allowed(self.org))
        self.org.until=timezone.localdate()
        self.assertTrue(allowed(self.org))
    def test_invoice(self):
        self.client.post('/desk/billing/',dict(action='invoice',amount=501))
        bill=Invoice.objects.get()
        settle(bill.pk)
        settle(bill.pk)
        self.org.refresh_from_db()
        self.assertEqual(self.org.balance,50100)
    def test_sticker(self):
        admin=User.objects.create(username='sys',is_superuser=True,is_staff=True)
        self.client.force_login(admin)
        r=self.client.post('/desk/factory/',dict(label='AP',role='ap'))
        self.assertContains(r,'data:image/png;base64,')
        token=r.context['token']
        self.client.force_login(self.user)
        self.own()
        body=dict(action='claim',code=token)
        self.assertEqual(self.client.post(self.page,body).status_code,302)
        self.assertEqual(self.client.post(self.page,body).status_code,200)
        self.assertEqual(self.net.devices.count(),2)
        self.assertEqual(self.net.devices.get(role='ap').profile,self.net.profile)
    @patch.dict(os.environ,EFIR_RADIUS_SEED='example',EFIR_WG_PUBLIC='example')
    def test_configuration(self):
        gateway=self.own()
        ap=self.own()
        for s in [gateway,ap]:
            response=self.client.post('/desk/download/'+s.key+'/')
            self.assertEqual(response.status_code,200)
            z=zipfile.ZipFile(io.BytesIO(response.content))
            rsc=z.read('efir.rsc').decode()
            self.assertIn(s.tunnel,rsc)
            self.assertIn('vlan-id=184',rsc)
            if s==gateway:
                self.assertIn('efir/login.html',z.namelist())
                self.assertIn('http-pap,mac',rsc)
            else:self.assertNotIn('/ip dhcp-server add',rsc)
        self.assertEqual(self.client.get('/internal/peers/').status_code,403)
        self.assertEqual(len(self.client.get('/internal/peers/',HTTP_HOST='web',HTTP_X_BRIDGE='test').json()),2)
        self.client.force_login(User.objects.create(username='foreign'))
        self.assertEqual(self.client.post('/desk/download/'+ap.key+'/').status_code,404)
    @patch.dict(os.environ,EFIR_RADIUS_SEED='example',EFIR_WG_PUBLIC='example')
    def test_private(self):
        self.client.post(self.url,dict(self.new,mode='private',passphrase='Secret-Wifi'))
        self.net=self.org.networks.get(mode='private')
        self.page=self.url+self.net.key+'/'
        s=self.own()
        response=self.client.post('/desk/download/'+s.key+'/')
        z=zipfile.ZipFile(io.BytesIO(response.content))
        cfg=z.read('efir.rsc')
        self.assertNotIn(b'/ip hotspot add',cfg)
        self.assertIn(b'wpa2-psk',cfg)
        self.assertNotIn('efir/login.html',z.namelist())
        self.assertNotContains(self.client.get(self.page),'Secret-Wifi')
    def test_remember_without_cookie(self):
        s=self.own()
        c=Customer.objects.create(site=s,phone='+70000000009',document=self.policy)
        device='02:00:00:00:00:07'
        g,_=issue(c,device,'10.5.50.10','call')
        d=dict(user=g.token,mac=device,sid='first',ip=g.ip,source=s.tunnel)
        d['pass']=ticket_secret(g.token)
        self.assertTrue(authorize(s,d))
        for kind in ('Start','Stop'):accounting(s,dict(d,status=kind))
        d.update(user=device,ip='10.5.50.33',sid='rejoin')
        self.assertFalse(authorize(s,d))
        d['pass']=vault().decrypt(bytes(s.mac_secret)).decode()
        self.assertTrue(authorize(s,d))
        self.assertTrue(authorize(s,d))
        for kind in ('Start','Start','Stop'):accounting(s,dict(d,status=kind))
        self.assertEqual(Visit.objects.count(),2)
        self.assertEqual(Visit.objects.get(sid='rejoin').customer,c)
        self.assertFalse(authorize(s,dict(d,mac='02:00:00:00:00:99')))
        s.hours=[None]*7
        self.assertFalse(authorize(s,d))
        s.hours=[]
        s.only_clients=True
        self.assertFalse(authorize(s,d))
        s.only_clients=False
        Binding.objects.update(revoked=True)
        self.assertFalse(authorize(s,d))
    @patch('hotspot.channels.post',return_value=Mock(status_code=200,json=lambda:'003411'))
    def test_invite_and_login(self,post):
        number='+79000000011'
        self.client.post('/desk/profile/',dict(action='invite',phone=number))
        self.assertFalse(Invitation.objects.get().accepted)
        self.client.logout()
        with patch('hotspot.desk.captcha',return_value=True):
            self.client.post('/register/',dict(privacy='on',phone=number,version=self.policy.pk))
        self.client.post('/register/',dict(otp='003411'))
        account=Account.objects.get(mobile=number)
        self.assertTrue(account.user.companies.filter(pk=self.org.pk).exists())
        self.assertFalse(account.user.has_usable_password())
        self.assertTrue(Invitation.objects.get().accepted)
        self.client.logout()
        Challenge.objects.update(created=timezone.now()-timedelta(minutes=6))
        self.client.post('/login/',dict(phone=number))
        self.assertEqual(self.client.post('/login/',dict(otp='999999')).status_code,200)
        self.assertEqual(self.client.post('/login/',dict(otp='003411')).status_code,302)
        self.assertEqual(self.client.get(self.page).status_code,200)
        self.org.admins.remove(account.user)
        self.assertEqual(self.client.get(self.page).status_code,404)
