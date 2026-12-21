from unittest.mock import patch,Mock
from datetime import timedelta
import hmac,json
from django.test import TestCase,override_settings
from django.utils import timezone
from .models import *
from .channels import call_secret,vault

@override_settings(CALLS=True,SMS=True,GATEBOT_URL='https://example.org',GATEBOT_TOKEN='unit',PILOT_NAS='unit',PILOT_KEY='k')
class VerificationTests(TestCase):
    def setUp(self):
        Retention.objects.create(pk=1)
        self.owner=User.objects.create_user(username='owner',password='random-unit')
        self.p=Policy.objects.create(name='initial',published=True,consent='guest-only',owner_consent='owner-only',privacy='privacy-only',offer='offer-only')
        self.site=Site.objects.create(nas='unit',source='192.0.2.1',label='Sample',owner=self.owner)
        self.secret=secrets.token_urlsafe(34)
        self.h={'HTTP_X_PILOT':'k'}
        self.url='/desk/integrations/'+self.site.key+'/'
        self.mobile='+70000000001'
    def join(self,**params):
        return self.client.post('/join/',params,**self.h)
    def enter(self):
        self.client.post('/a/'+self.site.key+'/',dict(mac='02:00:00:00:00:01',ip='10.5.50.4'),**self.h)
        return self.join(phone=self.mobile,accept='on',version=self.p.pk)
    def link(self):
        self.client.force_login(self.owner)
        with patch('hotspot.channels.post',return_value=Mock(status_code=400)):
            for i,secret in enumerate([self.secret,self.secret+'2']):
                self.assertEqual(self.client.post(self.url,dict(action='connect',provider='gatebot',title=str(i),secret=secret)).status_code,302)
        link=self.site.connections.get(title='0')
        self.assertNotContains(self.client.get(self.url),self.secret)
        self.assertNotIn(self.secret.encode(),bytes(link.credential))
        self.assertEqual(vault().decrypt(bytes(link.credential)),self.secret.encode())
        self.verify=self.url.replace('integrations','verification')
        return link
    @patch('hotspot.channels.post')
    def test_choice_and_template(self,post):
        self.enter()
        post.assert_not_called()
        view=self.client.get('/join/',**self.h)
        self.assertContains(view,'Подтвердить звонком')
        self.assertContains(view,'Получить код по SMS')
        post.return_value=Mock(status_code=200,json=lambda:'003412')
        self.join(method='message')
        self.assertIn('Sample',post.call_args.args[1]['template'])
        self.assertContains(self.join(otp='003412'),'/login#')
        self.assertEqual(Grant.objects.get().method,'sms')
        self.assertEqual(Charge.objects.count(),1)
        self.assertTrue(Grant.objects.get().accepted_at)
    def test_confirmation_switches(self):
        self.client.force_login(self.owner)
        url=self.url.replace('integrations','verification')
        page=self.client.get(url)
        self.assertNotContains(page,'GateBot')
        for field in ('calls_enabled','messages_enabled'):self.assertContains(page,'name="'+field+'"')
        data=dict(action='settings',template='{code}')
        self.assertContains(self.client.post(url,data),'Включите хотя бы один')
        self.assertEqual(self.client.post(url,dict(data,messages_enabled='on')).status_code,302)
        self.site.refresh_from_db()
        self.assertFalse(self.site.calls_enabled)
        self.enter()
        self.assertNotContains(self.client.get('/join/',**self.h),'Подтвердить звонком')
        with patch('hotspot.channels.post') as post:
            self.join(method='call')
            post.assert_not_called()
        self.link()
        page=self.client.get(url)
        for key in ('delivery','auto_confirm','only_clients'):self.assertContains(page,'name="'+key+'"')
        self.assertNotContains(page,'name="connection"')
        self.assertNotContains(page,'прежний ключ')
    def test_service_and_scope(self):
        link=self.link()
        other=Site.objects.create(nas='other',source='192.0.2.3',label='Other')
        foreign=Integration.objects.create(site=other,branch=123,credential=b'dummy')
        self.assertEqual(self.client.post(self.url,dict(action='remove',remove=foreign.pk)).status_code,404)
        self.assertEqual(self.client.get('/desk/integrations/'+other.key+'/').status_code,404)
        update=dict(action='settings',connection=link.pk,delivery='service',messages_enabled='on',template='{branch_name} {code}')
        self.assertEqual(self.client.post(self.verify,dict(update,connection=foreign.pk)).status_code,404)
        self.assertContains(self.client.post(self.verify,dict(update,template='{code} {bad}')),'Добавьте тег')
        self.client.post(self.verify,update)
        self.enter()
        with patch('hotspot.channels.post',return_value=Mock(status_code=200,json=lambda:'003412')) as post:
            self.join(method='message')
            self.assertEqual(post.call_args.args[0],'codes')
            self.assertEqual(post.call_args.args[2],self.secret)
            self.assertFalse(Charge.objects.exists())
        self.assertContains(self.join(otp='003412'),'/login#')
        self.assertEqual(Grant.objects.get().method,'service')
    def test_only_clients(self):
        link=self.link()
        self.client.post(self.verify,dict(action='settings',connection=link.pk,calls_enabled='on',only_clients='on',template='{code}'))
        with patch('hotspot.channels.post',return_value=Mock(status_code=200,json=lambda:{'found':False})) as post:
            self.assertContains(self.enter(),'Эта сеть для клиентов')
            self.assertEqual(post.call_args.args[0],'clients/lookup')
        self.assertFalse(Grant.objects.exists())
        self.assertFalse(self.client.session.get('pending'))

    def test_lookup(self):
        link=self.link()
        self.client.post(self.verify,dict(action='settings',connection=link.pk,calls_enabled='on',auto_confirm='on',template='{code}'))
        with patch('hotspot.channels.post',return_value=Mock(status_code=200,json=lambda:{'found':True,'name':'Secret'})):
            response=self.enter()
        self.assertContains(response,'/login#')
        self.assertNotContains(response,'Secret')
        self.assertEqual(Grant.objects.get().method,'lookup')
        self.assertLessEqual(Binding.objects.get().until,timezone.now())
    def test_call(self):
        self.site.tunnel='192.0.2.77'
        self.site.messages_enabled=False
        self.site.save()
        self.enter()
        with patch('hotspot.channels.post') as post:
            self.join(method='message')
            post.assert_not_called()
            post.return_value=Mock(status_code=202,json=lambda:dict(request_id='once',modem_phone='+70000000002',
                expires_at=(timezone.now()+timedelta(seconds=120)).isoformat()))
            self.join(method='call')
        ch=Challenge.objects.get()
        self.assertContains(self.client.get('/join/',**self.h),'tel:+70000000002')
        self.assertTrue(self.join(poll=1).json()['waiting'])
        from django.test import Client
        def reopen():
            browser=Client()
            browser.post('/a/'+self.site.key+'/',dict(mac='02:00:00:00:00:01',ip='10.5.50.4'),**self.h)
            return browser.get('/join/',**self.h)
        self.assertContains(reopen(),'tel:+70000000002')
        def event(secret,number):
            raw=json.dumps(dict(request_id='once',event='call_received',reference=ch.key,modem_phone=ch.receiver,
                phone=number,received_at=timezone.now().isoformat())).encode()
            sig='sha256='+hmac.digest(secret.encode(),raw,'sha256').hex()
            return self.client.post('/callback/call/'+ch.key+'/',raw,content_type='application/json',
                HTTP_X_GATEBOT_SIGNATURE=sig,HTTP_IDEMPOTENCY_KEY='once').status_code
        self.assertEqual(event('wrong',self.mobile),403)
        self.assertEqual(event(call_secret(ch.key),ch.receiver),400)
        for i in range(2):self.assertEqual(event(call_secret(ch.key),self.mobile),204)
        self.assertEqual(Task.objects.get().action,'login')
        self.assertContains(reopen(),'/login#')
        self.assertEqual(Grant.objects.count(),1)
        self.assertFalse(self.join(poll=1).json()['waiting'])
        from .operations import operation
        with patch('hotspot.operations.connect') as connect,patch('hotspot.operations.rows',return_value=[{'server':'efir','mac-address':'02:00:00:00:00:01'}]):
            operation(Task.objects.get())
            self.assertEqual(connect.return_value.call_args.args[0],'/ip/hotspot/active/login')
            self.assertEqual(connect.return_value.call_args.kwargs['ip'],'10.5.50.4')
        self.assertContains(self.join(),'/login#')
        self.join()
        self.assertEqual(Grant.objects.get().method,'call')
        from .access import authorize,accounting,ticket_secret
        g=Grant.objects.get()
        d=dict(user=g.token,mac=g.binding.mac,ip=g.ip,sid='call',status='Start')
        d['pass']=ticket_secret(g.token)
        self.assertGreater(authorize(self.site,d),0)
        accounting(self.site,d)
        self.assertEqual(reopen()['Location'],'/welcome/')
        self.assertEqual(Visit.objects.count(),1)
    @override_settings(CALLS=False)
    def test_calls_only_use_system_key(self):
        self.link()
        ServiceConfig.objects.create(pk=1,token=vault().encrypt(b'system'))
        Retention.objects.update(calls_ready=True)
        self.enter()
        self.assertContains(self.client.get('/join/',**self.h),'Подтвердить звонком')
        with patch('hotspot.channels.post',return_value=Mock(status_code=503)) as post:
            self.join(method='call')
            self.assertEqual(post.call_args.args[2],'system')

    @override_settings(CALLS=False)
    def test_refresh_permission(self):
        from .channels import update_call_status,call_token
        for status,ready in [(403,False),(400,True),(429,True),(403,False)]:
            with patch('hotspot.channels.post',return_value=Mock(status_code=status)) as post:
                update_call_status()
                self.assertEqual(post.call_args.args[1],{})
                self.assertEqual(bool(call_token(self.site)),ready)

    def test_documents(self):
        creds=dict(username='owner',password='random-unit',version=self.p.pk)
        self.assertNotContains(self.client.get('/login/'),'privacy')
        for key in ('owner','consent','privacy'):
            r=self.client.get('/terms/?section='+key)
            self.assertNotContains(r,'offer-only')
            self.assertEqual(r.content.decode().count('-only'),1)
        self.assertEqual(self.client.get('/terms/?section=offer').status_code,404)
        self.assertEqual(self.client.post('/login/',creds).status_code,200)
        self.client.force_login(self.owner)
        self.assertFalse(Acceptance.objects.exists())
        self.assertContains(self.client.get('/terms/?section=offer'),'offer-only')
