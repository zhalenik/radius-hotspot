from django.test import TestCase,override_settings
from django.contrib.auth.models import User
from django.utils import timezone
from datetime import timedelta
from unittest.mock import patch
from .models import *
from .access import issue,authorize,ticket_secret
from .billing import billing,renewals
from .desk import claim_key,claim

class TestDesk(TestCase):
    def setUp(self):
        self.u=User.objects.create(username='owner')
        self.p=Policy.objects.create(name='p1',published=True)
        self.plan=Plan.objects.create(title='Basic',monthly=11500,sms=480)
        self.s=Site.objects.create(nas='=My',source='192.0.2.31',label='=My',owner=self.u,plan=self.plan)
        self.other=Site.objects.create(nas='their',source='192.0.2.32',label='OtherCo',owner=User.objects.create(username='their'))
        self.new=Site.objects.create(nas='new',source='192.0.2.33',label='New',claim_hash=claim_key('once'))
        now=timezone.now()
        for i,s in enumerate([self.s,self.other]):
            c=Customer.objects.create(site=s,phone='+7000000000'+str(i))
            b=Binding.objects.create(customer=c,mac='02:00:00:00:00:11',digest='cookie'+str(i),until=now+timedelta(days=7))
            for j in ('sms','return'):
                Visit.objects.create(site=s,mac=b.mac,customer=c,start=now,last=now,sid='id'+j,token='example',method=j)
        self.client.force_login(self.u)
    def test_owner(self):
        for url in ('/desk/','/desk/clients/','/desk/sessions/','/desk/point/'+self.s.key+'/',
                    '/desk/plan/'+self.s.key+'/','/desk/preview/'+self.s.key+'/','/terms/','/register/','/login/'):
            r=self.client.get(url)
            self.assertEqual(r.status_code,200,url)
            for x in ('OtherCo','+70000000000','02:00:00:00:00:11'):
                self.assertNotContains(r,x)
        for endpoint in ['point','plan','preview']:
            self.assertEqual(self.client.get('/desk/'+endpoint+'/'+self.other.key+'/').status_code,404)
        self.assertEqual(self.client.post('/desk/revoke/'+str(Binding.objects.last().pk)+'/').status_code,404)
        self.assertEqual(self.client.post('/desk/factory/',{'issue':self.new.key}).status_code,403)
        self.assertEqual(self.client.get('/system/').status_code,302)
    def test_columns(self):
        r=self.client.post('/desk/sessions/',{'col':['site','method','sid','ip'],'method':'sms'})
        self.assertEqual(r.content.decode('utf-8-sig').splitlines(),['Точка;Вход',"'=My;SMS"])
        self.assertEqual(self.client.post('/desk/clients/',{'col':['ip']}).status_code,400)
        r=self.client.post('/desk/clients/',{'col':['site','phone'],'site':self.other.key})
        self.assertEqual(len(r.content.decode('utf-8-sig').splitlines()),1)
        self.assertEqual(self.client.get('/desk/clients/').context['page'].paginator.count,1)
    def test_claim(self):
        claim(self.u,'once')
        self.new.refresh_from_db()
        self.assertEqual(self.new.owner,self.u)
        with self.assertRaises(ValueError):claim(self.other.owner,'once')
    def test_qr(self):
        self.u.is_superuser=True
        self.u.save()
        self.assertContains(self.client.post('/desk/factory/',{'issue':self.new.key}),'data:image/png;base64,')
    def test_subscription(self):
        ver=str(self.p.pk)
        billing(self.s,self.u,'renew',ver)
        billing(self.s,self.u,'renew',ver)
        self.assertEqual(Charge.objects.count(),1)
        billing(self.s,self.u,'cancel',None)
        Site.objects.filter(pk=self.s.pk).update(until=timezone.localdate()-timedelta(days=1))
        renewals()
        self.assertEqual(Charge.objects.count(),1)
        self.s.refresh_from_db()
        self.assertFalse(self.s.renew)
    def test_designer(self):
        url='/desk/point/'+self.s.key+'/'
        data=dict(radius='0',layout='compact',remember='0',duration='60',day0='on',a0='21:00',b0='02:00',promo='<i>ok</i>')
        self.assertRedirects(self.client.post(url,data),url)
        self.s.refresh_from_db()
        self.assertFalse(self.s.hours)
        schedule='/desk/schedule/'+self.s.key+'/'
        self.assertRedirects(self.client.post(schedule,dict(data,zone='Europe/Moscow')),schedule)
        self.s.refresh_from_db()
        self.assertEqual(self.s.hours,[[1260,120]]+[None]*6)
        self.assertEqual(self.s.remember,0)
        self.assertContains(self.client.get('/desk/preview/'+self.s.key+'/'),'&lt;i&gt;ok')
        self.client.post(url,dict(data,ink='url(x)',duration=900))
        self.s.refresh_from_db()
        self.assertEqual(self.s.duration,60)
    @override_settings(CAPTCHA='enabled',CAPTCHA_SECRET='enabled',SMS=True)
    def test_signup(self):
        payload=dict(privacy='on',name='Pat',phone='80000000009',version=self.p.pk)
        with patch('hotspot.desk.captcha',return_value=False),patch('hotspot.desk.request_code') as mock:
            self.client.post('/register/',payload)
            mock.assert_not_called()
        with patch('hotspot.desk.captcha',return_value=True),patch('hotspot.desk.request_code',return_value='challenge'):
            self.client.post('/register/',payload)
        with patch('hotspot.desk.confirm',return_value=True):
            self.assertRedirects(self.client.post('/register/',dict(otp='000000',password=secrets.token_urlsafe(24))),'/desk/')
        self.assertTemplateUsed(self.client.get('/desk/'),'start.html')
        self.new.refresh_from_db()
        self.assertIsNone(self.new.owner)
        claim(User.objects.get(username='+70000000009'),'once')
        self.new.refresh_from_db()
        self.assertEqual(self.new.owner.username,'+70000000009')
        self.assertFalse(self.new.owner.is_staff)
    def test_leave(self):
        session=self.client.session
        session['connected']=self.s.pk
        session.save()
        self.assertContains(self.client.get('/welcome/'),'забыть устройство')
        self.assertEqual(self.client.post('/leave/')['Location'],'http://10.5.50.1/logout')
