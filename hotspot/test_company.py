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
        self.org.plan=self.plan
        self.org.until=None
        self.org.save(update_fields=['plan','until'])
        self.client.force_login(self.user)
        self.url='/desk/networks/'
        self.new={'label':'Main','ssid':'Guests','mode':'hotspot'}
        self.client.post(self.url,self.new)
        self.net=self.org.networks.get()
        self.page=self.url+self.net.key+'/'
    def own(self):
        self.assertEqual(self.client.post(self.page,{'action':'own','label':'Router'}).status_code,302)
        return self.net.devices.last()
    def test_wifi_qr(self):
        from .wifiqr import payload
        self.assertEqual(payload(self.net),'WIFI:T:nopass;S:Guests;;')
        self.net.mode='private'
        self.net.ssid='Сеть;:,'
        self.net.passphrase=vault().encrypt(b'wifi;demo')
        self.net.save()
        self.assertEqual(payload(self.net),r'WIFI:T:WPA;S:Сеть\;\:\,;P:wifi\;demo;;')
        path=self.page+'qr/'
        self.assertEqual(self.client.get(path).status_code,405)
        res=self.client.post(path)
        self.assertEqual(res['Content-Type'],'image/png')
        self.assertIn('no-store',res['Cache-Control'])
        self.assertNotContains(self.client.get(self.page),'wifi;demo')
        self.assertEqual(self.client.post(path,dict(save='1',caption='custom',custom='Для гостей')).status_code,204)
        self.net.refresh_from_db()
        self.assertEqual(self.net.qr_style['custom'],'Для гостей')
        self.client.force_login(User.objects.create(username='unknown'))
        self.assertEqual(self.client.post(path).status_code,404)
    def test_profile(self):
        self.assertTrue(self.net.profile.virtual)
        self.assertContains(self.client.get(self.page),'Привязать')
        self.assertNotContains(self.client.get('/desk/'),'Привязать')
        for part in ('profile','billing','notifications/'+self.net.key,'point/'+self.net.key,'guard/'+self.net.key,'integrations/'+self.net.key):
            self.assertEqual(self.client.get('/desk/'+part+'/').status_code,200)
        guest=User.objects.create(username='guest')
        self.client.force_login(guest)
        self.assertEqual(self.client.get(self.page).status_code,404)
        self.assertEqual(self.client.get('/desk/factory/').status_code,403)
    def test_extra_radio(self):
        main=self.own()
        data=dict(self.new,label='Staff',mode='private',ssid='Staff',passphrase='Secret-Wifi',host=main.key)
        self.client.post(self.url,data)
        net=self.org.networks.get(mode='private')
        self.assertEqual(net.host,main)
        self.assertEqual(net.devices.get(),main)
        self.assertEqual(self.org.networks.count(),2)
        self.assertEqual(Site.objects.filter(virtual=False).count(),1)
        self.assertEqual(self.client.get('/desk/',{'network':net.key}).status_code,404)
        self.assertNotContains(self.client.get('/desk/'),'Staff')
        self.assertNotContains(self.client.get('/desk/live/'),'Staff')
        self.assertEqual(Task.objects.get(action='radio').site,main)
        Network.objects.filter(pk=net.pk).update(syncing=False,on_air=True)
        self.client.post(self.url+net.key+'/',{'action':'delete','confirm':'on'})
        net.refresh_from_db()
        self.assertTrue(net.removing)
        self.assertEqual(Task.objects.filter(action='radio').count(),2)
        self.assertEqual(self.client.post(self.page,{'action':'delete','confirm':'on'}).status_code,404)
        self.assertEqual(self.net.profile,main)
    def test_dashboard_scope(self):
        main=self.own()
        ap=self.own()
        other=Network.objects.create(company=self.org,mode='private',label='Team',ssid='Private')
        separate=Site.objects.create(network=other,owner=self.user,label='Office',nas='efir-999')
        now=timezone.now()
        for i,point in enumerate((main,ap,separate)):
            customer=Customer.objects.create(site=point,phone=str(i))
            Visit.objects.create(site=point,customer=customer,start=now,last=now,sid='x',tx=i+1,rx=2*i)
        response=self.client.get('/desk/',{'network':self.net.key})
        self.assertNotContains(response,'/desk/notifications/')
        self.assertContains(self.client.get(self.page),main.nas)
        self.assertContains(self.client.get(self.page),'/desk/notifications/'+self.net.key+'/')
        self.assertEqual(response.context['totals'],[2,2,3,2])
        self.assertEqual(response.context['online'],2)
        self.assertNotContains(response,separate.nas)
        query={'network':self.net.key,'site':ap.key}
        self.assertEqual(self.client.get('/desk/',query).context['totals'],[1,1,2,2])
        self.assertEqual(self.client.get('/desk/live/',query).json()['clients'],1)
        self.assertEqual(self.client.get('/desk/clients/',query).context['page'].paginator.count,1)
        query['site']=separate.key
        for path in ('/desk/','/desk/live/'):
            self.assertEqual(self.client.get(path,query).status_code,404)
        self.client.force_login(User.objects.create(username='outside'))
        self.assertEqual(self.client.get('/desk/',{'network':other.key}).status_code,404)
    def test_clients_merged_in_each_interval(self):
        first=self.own()
        second=self.own()
        now=timezone.now()
        for i,point in enumerate([first,second,second]):
            client,_=Customer.objects.get_or_create(site=point,phone='12')
            Visit.objects.create(site=point,customer=client,start=now,last=now,sid=str(i))
        page=self.client.get('/desk/')
        self.assertEqual(page.context['totals'][1],3)
        self.assertEqual(page.context['unique'],1)
        self.assertEqual(page.context['chart'][-1][5],1)
        self.assertNotContains(page,'Сессия учитывается')
    def test_catalog(self):
        plan=Plan.objects.create(title='Next',monthly=50000,conditions='Unlimited coverage')
        Plan.objects.create(title='Hidden',promo=True)
        Plan.objects.create(title='OldPlan',archived=True)
        for url,tab in [('billing','subscription'),('tariffs','plans'),('billing/history','history')]:
            page=self.client.get('/desk/'+url+'/')
            self.assertEqual(page.context['tab'],tab)
            if tab=='plans':
                self.assertContains(page,'Unlimited coverage')
                self.assertContains(page,f'data-buy="plan-{plan.pk}"')
                self.assertContains(page,'Ваш тариф')
                for word in ('Hidden','OldPlan'):self.assertNotContains(page,word)
            else:self.assertNotContains(page,'Unlimited coverage')
    def test_cancel_at_period_end(self):
        from .subscriptions import next_period
        date=next_period(self.org)
        response=self.client.get('/desk/billing/')
        self.assertNotContains(response,'Сравнить тарифы')
        self.assertNotContains(response,'billing/payments')
        self.assertContains(response,'Отменить подписку')
        self.assertContains(response,'Списаний нет')
        self.assertRedirects(self.client.get('/desk/billing/payments/'),'/desk/billing/')
        self.client.post('/desk/billing/',dict(action='stop',current=self.plan.pk))
        self.org.refresh_from_db()
        self.assertTrue(self.org.ending)
        self.assertEqual(self.org.until,date-timedelta(days=1))
        self.assertTrue(allowed(self.org))
        self.client.post('/desk/billing/',dict(action='repeat',current=self.plan.pk))
        self.org.refresh_from_db()
        self.assertIsNone(self.org.until)
        self.assertFalse(self.org.ending)
        self.assertFalse(Charge.objects.exists())

    def test_checkout_and_future_activation(self):
        from .subscriptions import renew_due
        from .billing import usage
        now=timezone.localdate()
        self.org.until=now+timedelta(days=6)
        self.org.plan.monthly=20000
        self.org.plan.save()
        self.org.renew=True
        self.org.save()
        start=self.org.until+timedelta(days=1)
        self.assertEqual(self.client.get('/desk/billing/').context['due'],start)
        reserve_sms(self.org.pk,'previous',None)
        plan=Plan.objects.create(title='Next',monthly=50000)
        data=dict(action='choose',plan=plan.pk,offer='on',version=self.policy.pk,start='later',auto='on')
        res=self.client.post('/desk/tariffs/',data,follow=True)
        self.assertContains(res,'Деньги не списаны')
        self.assertNotContains(res,'href="/desk/billing/payments/"')
        self.assertFalse(Charge.objects.filter(kind__startswith='Тариф').exists())
        bill=Purchase.objects.get()
        self.assertFalse(bill.paid)
        self.assertEqual(bill.start,start)
        self.assertTrue(settle(bill.pk))
        self.assertFalse(settle(bill.pk))
        renew_due()
        self.org.refresh_from_db()
        self.assertEqual(self.org.plan_id,self.plan.pk)
        self.assertEqual(usage(self.org)['sms'],1)
        self.assertFalse(self.org.renew)
        self.assertEqual(self.client.get('/desk/billing/').context['upcoming'],bill)
        with patch('django.utils.timezone.localdate',return_value=start):
            renew_due()
            renew_due()
            self.org.refresh_from_db()
            self.assertEqual(self.org.period,start)
            self.assertEqual(self.org.plan_id,plan.pk)
            self.assertTrue(self.org.renew)
            self.assertEqual(usage(self.org)['sms'],0)
        self.assertEqual(Charge.objects.filter(kind__startswith='Тариф').count(),1)

    def test_switch_resets_allowance_without_deleting_history(self):
        from .billing import usage
        reserve_sms(self.org.pk,'sent-this-morning',None)
        plan=Plan.objects.create(title='Next',sms_limit=1)
        data=dict(action='choose',plan=plan.pk,offer='on',version=self.policy.pk,start='now')
        self.assertRedirects(self.client.post('/desk/tariffs/',data),'/desk/billing/')
        self.org.refresh_from_db()
        self.assertEqual(self.org.plan,plan)
        self.assertEqual(usage(self.org)['sms'],0)
        reserve_sms(self.org.pk,'sent-this-evening',None)
        self.assertEqual(usage(self.org)['sms'],1)
        self.assertEqual(Charge.objects.filter(kind='SMS').count(),2)
        self.assertEqual(self.client.get('/desk/billing/history/?kind=sms').context['history'].paginator.count,2)

    def test_hardware_on_connect_and_reconnect(self):
        from .operations import check,signature
        point=self.own()
        point.role_ready=True
        point.applied=signature(point)
        point.save()
        path=f'/desk/devices/{point.key}/'
        self.assertContains(self.client.get(path),'Параметры точки')
        self.assertContains(self.client.get(path),'<dt>Модель</dt><dd>—</dd>')
        api=Mock(return_value=[{'received':1}])
        def result(path,columns,*args):
            if path=='/interface/wireless/print':return [{'ssid':'Guests','disabled':False}]
            if path=='/ip/hotspot/print':return [{'name':'efir'}]
            if path=='/system/resource/print':return [{'board-name':'hAP lite'}]
            if path=='/system/routerboard/print':return [{'model':'RB941-2nD'}]
            raise ValueError()
        api.rawCmd.side_effect=result
        with patch('hotspot.operations.connect',return_value=api):
            check(point)
            point.refresh_from_db()
            self.assertTrue(point.online)
            self.assertContains(self.client.get(path),'MikroTik hAP lite (RB941-2nD)')
            api.rawCmd.reset_mock()
            point.hardware_checked=timezone.now()-timedelta(days=2)
            check(point)
            self.assertFalse(any(c.args[0].startswith('/system/') for c in api.rawCmd.call_args_list))
            point.reachable=False
            point.save()
            self.assertContains(self.client.get(path),'MikroTik hAP lite (RB941-2nD)')
            api.rawCmd.side_effect=lambda path,*a: [{'board-name':'hAP ac'}] if path=='/system/resource/print' else ([] if path=='/system/routerboard/print' else result(path,*a))
            check(point)
            point.refresh_from_db()
            self.assertTrue(point.online)
            self.assertEqual(point.hardware,'hAP ac')
            def unsupported(path,*args):
                if path.startswith('/system/'):raise ValueError()
                return result(path,*args)
            api.rawCmd.side_effect=unsupported
            point.reachable=False
            check(point)
            point.refresh_from_db()
            self.assertTrue(point.online)
            self.assertEqual(point.hardware,'hAP ac')

    def test_equipment_page(self):
        response=self.client.post(self.page,dict(action='own',label='Lobby'))
        main=self.net.profile
        path='/desk/devices/'+main.key+'/'
        self.assertRedirects(response,path+'setup/')
        self.assertContains(self.client.get(path+'setup/'),'Настройка MikroTik')
        page=self.client.get(path)
        self.assertNotContains(page,'Настройка MikroTik')
        self.assertNotContains(page,'Тест скорости')
        self.assertNotContains(page,'Применить настройки сети')
        self.assertContains(page,'<details id="wan"')
        self.assertContains(page,'id="changes" hidden')
        self.client.post(path,dict(action='save',label='Entrance'))
        main.refresh_from_db()
        self.assertEqual(main.label,'Entrance')
        self.assertEqual(main.branch_name,self.net.label)
        self.assertContains(self.client.get('/desk/'),'Entrance')
        self.assertFalse(Task.objects.filter(site=main,action='sync').exists())
        Site.objects.filter(pk=main.pk).update(seen=timezone.now(),reachable=True,internet=True,wifi_ready=True)
        data=dict(action='save',method='dhcp',dns='1.1.1.1',label='Changed')
        self.assertEqual(self.client.post(path,data).status_code,200)
        main.refresh_from_db()
        self.assertEqual(main.label,'Entrance')
        self.client.post(path,dict(data,accept='on'))
        self.assertEqual(Task.objects.get(action='wan').value,'1.1.1.1')
        main.refresh_from_db()
        self.assertEqual(main.label,'Changed')
        self.assertEqual(main.wan,{})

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
    def test_purchase(self):
        plan=Plan.objects.create(title='Next',monthly=50100)
        data=dict(action='choose',plan=plan.pk,version=self.policy.pk,offer='on')
        self.client.post('/desk/billing/',data)
        self.client.post('/desk/billing/',data)
        bill=Purchase.objects.get()
        self.assertEqual(bill.amount,50100)
        self.org.refresh_from_db()
        self.assertEqual(self.org.plan_id,self.plan.pk)
        self.assertTrue(settle(bill.pk))
        self.org.refresh_from_db()
        until=self.org.until
        self.assertFalse(settle(bill.pk))
        self.org.refresh_from_db()
        self.assertEqual(self.org.plan,plan)
        self.assertEqual(self.org.until,until)
        self.assertEqual(Charge.objects.filter(company=self.org).count(),1)
        self.assertNotContains(self.client.get('/desk/billing/'),'Баланс')
        self.client.post('/desk/billing/',dict(data,action='renew'))
        plan.archived=True
        plan.save()
        with self.assertRaises(ValueError):settle(Purchase.objects.get(paid=None).pk)
        self.org.refresh_from_db()
        self.assertEqual(self.org.until,until)
    def test_cancel_order_and_renewal(self):
        plan=Plan.objects.create(title='Next',monthly=2200)
        data=dict(action='choose',plan=plan.pk,version=self.policy.pk,offer='on')
        self.client.post('/desk/billing/',data)
        bill=Purchase.objects.get()
        self.client.post('/desk/billing/',dict(action='cancel',order=bill.pk))
        self.assertFalse(settle(bill.pk))
        self.assertFalse(Charge.objects.exists())
        self.org.plan=plan
        self.org.renew=True
        self.org.until=timezone.localdate()+timedelta(days=2)
        self.org.save()
        from .subscriptions import renew_due
        renew_due()
        renew_due()
        self.assertEqual(Purchase.objects.filter(paid=None,cancelled=None).count(),1)
        self.assertFalse(Charge.objects.exists())
    @patch.dict(os.environ,EFIR_RADIUS_SEED='example',EFIR_WG_PUBLIC='example',EFIR_WG_ENDPOINT='192.0.2.123')
    def test_prepared_pair(self):
        admin=User.objects.create(username='sys',is_superuser=True,is_staff=True)
        for i,role in enumerate(('gateway','ap')):
            self.client.force_login(admin)
            r=self.client.post('/desk/factory/',dict(label='Device'))
            point=r.context['point']
            self.assertEqual(point.nas,f'efir-{i+1:03d}')
            response=self.client.post('/desk/download/'+point.key+'/')
            script=zipfile.ZipFile(io.BytesIO(response.content)).read('efir.rsc').decode()
            self.assertIn('efir-mgmt',script)
            self.assertIn('efir prepared',script)
            self.assertIn('vlan-id=184 disabled=yes',script)
            self.assertNotIn('disabled=no',script.split('wps-mode=disabled')[-1])
            self.client.force_login(self.user)
            self.assertEqual(self.client.post(self.page,dict(action='claim',code=r.context['token'])).status_code,302)
            point.refresh_from_db()
            self.assertTrue(point.setup_ready and point.universal and not point.role_ready)
            self.assertEqual(point.role,role)
            self.assertTrue(Task.objects.filter(site=point,action='provision').exists())
    @patch.dict(os.environ,EFIR_RADIUS_SEED='example',EFIR_WG_PUBLIC='example',EFIR_WG_ENDPOINT='192.0.2.123')
    def test_universal_sticker_wifi(self):
        main=self.own()
        self.client.force_login(User.objects.create(username='sys',is_superuser=True,is_staff=True))
        issued=self.client.post('/desk/factory/',dict(label='Device'))
        point=issued.context['point']
        download='/desk/download/'+point.key+'/'
        before=self.client.post(download,{'format':'rsc'}).content
        self.client.force_login(self.user)
        self.assertContains(self.client.get(self.page),'id="ap-link"')
        self.assertEqual(self.client.post(self.page,dict(action='claim',code=issued.context['token'],link='wifi')).status_code,302)
        point.refresh_from_db()
        self.assertEqual(point.role,'ap')
        self.assertTrue(point.universal and point.wireless_link)
        self.assertFalse(point.role_ready)
        self.assertEqual(before,self.client.post(download,{'format':'rsc'}).content)
        self.assertEqual(Task.objects.filter(site=point,action='provision').count(),1)
        self.assertContains(self.client.get('/desk/devices/'+point.key+'/setup/'),'Можно отключить кабель')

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
    @patch.dict(os.environ,EFIR_RADIUS_SEED='example',EFIR_WG_PUBLIC='example',EFIR_WG_ENDPOINT='192.0.2.123')
    def test_configuration(self):
        gateway=self.own()
        ap=self.own()
        for s in [gateway,ap]:
            response=self.client.post('/desk/download/'+s.key+'/')
            self.assertEqual(response.status_code,200)
            z=zipfile.ZipFile(io.BytesIO(response.content))
            rsc=z.read('efir.rsc').decode()
            self.assertIn(s.tunnel,rsc)
            self.assertIn('уже',z.read('README.md').decode())
            self.assertNotIn('отсканируйте наклейку',z.read('README.md').decode())
            self.assertIn('endpoint-address=192.0.2.123 ',rsc)
            self.assertIn('vlan-id=184',rsc)
            if s==gateway:
                self.assertIn('/login.html',rsc)
                self.assertIn('http-pap,mac',rsc)
            else:
                self.assertIn('efir-mgmt',rsc)
                for line in rsc.splitlines():
                    if line.startswith(('/ip dhcp-server add','/ip hotspot add','/interface wireless set','/interface vlan add')):
                        self.assertIn('disabled=yes',line)
        self.assertEqual(self.client.get('/internal/peers/').status_code,403)
        self.assertEqual(len(self.client.get('/internal/peers/',HTTP_HOST='web',HTTP_X_BRIDGE='test').json()),2)
        self.client.force_login(User.objects.create(username='foreign'))
        self.assertEqual(self.client.post('/desk/download/'+ap.key+'/').status_code,404)
    @patch.dict(os.environ,EFIR_RADIUS_SEED='example',EFIR_WG_PUBLIC='example',EFIR_WG_ENDPOINT='192.0.2.123')
    def test_private(self):
        self.client.post(self.url,dict(self.new,mode='private',passphrase='Secret-Wifi'))
        self.net=self.org.networks.get(mode='private')
        self.page=self.url+self.net.key+'/'
        s=self.own()
        response=self.client.post('/desk/download/'+s.key+'/')
        z=zipfile.ZipFile(io.BytesIO(response.content))
        cfg=z.read('efir.rsc')
        self.assertIn(b'/ip hotspot add name=efir profile=efir address-pool=none interface=efir-lan disabled=yes',cfg)
        self.assertNotIn(b'wpa2-pre-shared-key=',cfg)
        self.assertIn(b'efir prepared',cfg)
        self.assertNotIn('efir/login.html',z.namelist())
        self.assertNotContains(self.client.get(self.page),'Secret-Wifi')
    @patch.dict(os.environ,EFIR_RADIUS_SEED='example',EFIR_WG_PUBLIC='example',EFIR_WG_ENDPOINT='192.0.2.123')
    def test_link_and_wan(self):
        main=self.own()
        self.client.post(self.page,dict(action='own',link='wifi',label='AP'))
        ap=self.net.devices.get(role='ap')
        self.assertTrue(ap.wireless_link)
        data=self.client.post('/desk/download/'+ap.key+'/')
        z=zipfile.ZipFile(io.BytesIO(data.content))
        cfg=z.read('efir.rsc')
        self.assertEqual(set(z.namelist()),{'efir.rsc','README.md'})
        self.assertIn(b'efir prepared',cfg)
        self.assertNotIn(b'mode=station ',cfg)
        self.assertNotIn(b'efir-link-',cfg)
        self.assertIn('Можно отключить кабель',z.read('README.md').decode())
        ap.refresh_from_db()
        self.assertTrue(ap.universal)
        self.assertTrue(Task.objects.filter(site=ap,action='provision').exists())
        self.assertEqual(self.client.post('/desk/download/'+ap.key+'/',{'format':'rsc'}).content,cfg)
        path='/desk/devices/'+ap.key+'/'
        data=dict(action='wan-file',method='static',address='192.0.2.20/24',gateway='192.0.2.1',dns='1.1.1.1')
        self.assertEqual(self.client.post(path,data).status_code,404)
        self.assertNotContains(self.client.get(path),'Интернет · WAN')
        self.assertNotContains(self.client.get(path),'Можно отключить кабель')
        Site.objects.filter(pk=ap.pk).update(role_ready=True,reachable=True,internet=True,seen=timezone.now(),wifi_ready=True,cable_attached=True)
        self.assertContains(self.client.get(path),'Можно отключить кабель')
        Site.objects.filter(pk=ap.pk).update(cable_attached=False)
        self.assertNotContains(self.client.get(path),'Можно отключить кабель')
        path='/desk/devices/'+main.key+'/'
        self.assertContains(self.client.get(path),'Интернет · WAN')
        self.assertContains(self.client.post(path,data),'gateway=192.0.2.1')
        self.assertContains(self.client.post(path,dict(action='wifi-file')),'/interface wireless set')
        self.assertEqual(self.client.post(path,dict(data,action='wan',accept='on')).status_code,200)
        self.assertEqual(self.client.post(path,dict(data,gateway='192.0.2.1;invalid')).get('Content-Disposition'),None)
        self.assertFalse(Task.objects.filter(action='wan').exists())
        Site.objects.filter(pk=main.pk).update(seen=timezone.now(),reachable=True)
        self.client.post(path,dict(action='wan',method='dhcp',accept='on',dns='1.1.1.1'))
        self.assertEqual(Task.objects.get(action='wan').site,main)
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
