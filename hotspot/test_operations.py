from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
from unittest.mock import patch,MagicMock
from django.test import TestCase
from django.utils import timezone
from django.core.files.uploadedfile import SimpleUploadedFile
from .models import User,Retention,Site,Customer,Visit,Task,Traffic,ServiceConfig
from .access import cleanup
from .operations import guard_check,disconnect,run_task,validate_ssid

class OperationsTests(TestCase):
    def setUp(self):
        self.owner=User.objects.create(username='owner')
        self.client.force_login(self.owner)
        self.s=Site.objects.create(owner=self.owner,label='Demo',nas='main',tunnel='192.0.2.11',seen=timezone.now(),internet=True,reachable=True,wifi_ready=True)
        self.c=Customer.objects.create(site=self.s,phone='+70000000001')
        self.now=timezone.now()
        Retention.objects.create(pk=1,sessions=0)
    def visit(self,start,end=None,**kw):
        return Visit.objects.create(customer=self.c,site=self.s,start=start,last=end or self.now,end=end,token='demo',sid=str(Visit.objects.count()),**kw)

    def test_stats(self):
        d=datetime(2026,1,1,23,30,tzinfo=ZoneInfo(self.s.zone))
        v=self.visit(d,d+timedelta(hours=2),tx=120,rx=30)
        Traffic.objects.create(visit=v,hour=d.replace(minute=0),down=20,up=20)
        Traffic.objects.create(visit=v,hour=d.replace(minute=0)+timedelta(hours=1),down=100,up=10)
        self.visit(d+timedelta(days=1),d+timedelta(days=1,hours=1),tx=50,rx=30)
        q=dict(period='custom',start='2026-01-01',end='2026-01-02',group='day')
        response=self.client.get('/desk/',q)
        self.assertEqual(response.context['chart'],[['чт 01.01',1,1,20,20,1],['пт 02.01',0,2,150,40,1]])
        self.assertEqual(response.context['unique'],1)
        self.assertEqual(response.context['totals'],[1,2,170,60])
        for group,n in [('hour',48),('month',1)]:
            self.assertEqual(len(self.client.get('/desk/',dict(q,group=group)).context['chart']),n)
        cleanup(self.now+timedelta(days=365))
        self.assertEqual(Visit.objects.count(),2)

    def test_cutoff(self):
        t=datetime(2026,1,5,21,59,45,tzinfo=ZoneInfo(self.s.zone))
        self.s.hours=[[480,1320]]+[None]*6
        self.assertEqual(self.s.lifetime(t),15)
        self.assertEqual(self.s.lifetime(t+timedelta(seconds=15)),0)
        api=MagicMock()
        api.rawCmd.return_value=[{'.id':'*5','server':'efir'},{'.id':'*6','server':'other'}]
        with patch('hotspot.models.timezone.now',return_value=t+timedelta(seconds=20)):
            disconnect(api,self.s)
        api.assert_called_once_with('/ip/hotspot/active/remove',**{'.id':'*5'})

    def test_guard(self):
        url='/desk/guard/'+self.s.key+'/'
        self.client.post(url,dict(guard='ban',threshold=2))
        self.s.refresh_from_db()
        for delta in (8,1,0):
            self.visit(self.now-timedelta(days=delta))
            guard_check(self.s,self.c,self.now)
            self.c.refresh_from_db()
            self.assertEqual(self.c.blocked,delta==0)
        self.assertEqual(Task.objects.get().action,'kick')
        self.client.post(url,dict(unblock=self.c.pk))
        self.c.refresh_from_db()
        self.assertFalse(self.c.blocked)
        self.s.guard='email'
        self.s.notify_email='owner@example.org'
        self.s.save()
        guard_check(self.s,self.c,self.now+timedelta(minutes=1))
        self.assertEqual(Task.objects.count(),1)
        self.c.alerted_at=None
        self.c.save()
        guard_check(self.s,self.c,self.now)
        ServiceConfig.objects.create(pk=1)
        with patch('hotspot.operations.smtp'),patch('hotspot.operations.EmailMessage') as mail:
            run_task(Task.objects.get(action='email'))
            mail.return_value.send.assert_called_once()
            self.assertNotIn(self.c.phone,mail.call_args.args[1])
    def test_router(self):
        url='/desk/router/'+self.s.key+'/'
        self.assertTrue(self.s.open_now)
        self.assertEqual(self.client.get('/desk/live/').json()['online'],1)
        with self.assertRaises(ValueError):validate_ssid('я'*17)
        self.assertEqual(self.client.post(url,dict(action='speed')).status_code,200)
        self.assertEqual(self.client.post(url,dict(action='speed')).status_code,400)
        self.assertEqual(self.client.post(url,dict(action='ssid',ssid='Guest')).status_code,200)
        self.s.seen=self.now-timedelta(minutes=4)
        self.s.save()
        self.assertFalse(self.s.open_now)
        self.assertEqual(self.client.post(url,dict(action='ssid',ssid='Test')).status_code,400)
        self.client.force_login(User.objects.create(username='elsewhere'))
        self.assertEqual(self.client.post(url,dict(action='speed')).status_code,404)
        self.assertEqual(self.client.get(url+'status/',dict(id=Task.objects.first().pk)).status_code,404)
    def test_designer(self):
        url='/desk/point/'+self.s.key+'/'
        preview='/desk/preview/'+self.s.key+'/'
        for page in ['sms','success','denied','closed','blocked','call','choice','entry']:
            self.assertEqual(self.client.get(preview,dict(page=page)).status_code,200)
        self.client.post(url,dict(radius=20,landing_mode='url',landing_url='javascript:alert(1)'))
        self.s.refresh_from_db()
        self.assertEqual(self.s.landing_mode,'standard')
        html=SimpleUploadedFile('info.html',b'<h1>Hello</h1><script>alert(1)</script>')
        self.client.post(url,dict(radius=20,landing_mode='html',landing_html=html))
        self.assertContains(self.client.get(preview,dict(page='success')),'sandbox=""')
        response=self.client.get('/welcome/content/',dict(preview=self.s.key))
        self.assertIn("default-src 'none'",response['Content-Security-Policy'])
        self.assertEqual(response['X-Frame-Options'],'SAMEORIGIN')
        self.client.post(url,dict(radius=20,landing_mode='url',landing_url='https://example.org/'))
        session=self.client.session
        session.update(dict(after_login=True,connected=self.s.pk))
        session.save()
        self.assertEqual(self.client.get('/welcome/')['Location'],'https://example.org/')
        self.assertContains(self.client.get('/welcome/'),'забыть устройство')
