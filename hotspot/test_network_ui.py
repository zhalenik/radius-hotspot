from django.test import TestCase
from django.utils import timezone
from .business import create_company
from .models import Network, Plan, Retention, Site, User, Visit


class NetworkUITests(TestCase):
    def setUp(self):
        Retention.objects.create(pk=1)
        mesh=Plan.objects.create(title='Base',mesh=True,point_limit=5)
        self.owner=User.objects.create_user(username='owner')
        self.org=create_company(self.owner)
        self.org.plan=mesh
        self.org.until=None
        self.org.save(update_fields=['plan','until'])
        self.client.force_login(self.owner)
        self.client.post('/desk/networks/',dict(label='Студия',ssid='Guest',mode='hotspot'))
        self.net=self.org.networks.get()
        self.path='/desk/networks/'+self.net.key+'/'

    def point(self,label,**params):
        response=self.client.post(self.path,dict(action='own',label=label,**params))
        self.assertEqual(response.status_code,302)
        return self.net.devices.get(label=label)

    def test_group_scope_and_order(self):
        router=self.point('Ясень')
        ap=self.point('Абрикос')
        Site.objects.filter(pk=router.pk).update(seen=timezone.now(),internet=True,reachable=True,wifi_ready=True)
        other=Network.objects.create(company=self.org,label='Салон',ssid='Salon')
        private=Network.objects.create(company=self.org,label='Офис',ssid='Work',mode='private')
        hidden=Network.objects.create(company=create_company(User.objects.create(username='second')),
                                      label='Чужая сеть',ssid='Other')
        page=self.client.get('/desk/')
        groups={g['network'].pk:g for g in page.context['groups']}
        self.assertEqual(groups[self.net.pk]['points'],[router,ap])
        self.assertEqual(groups[self.net.pk]['online'],1)
        self.assertEqual(groups[other.pk]['points'],[])
        self.assertNotContains(page,private.label)
        self.assertNotContains(page,hidden.label)
        self.assertContains(page,'data-point="'+ap.key+'"',count=1)
        filtered=self.client.get('/desk/',{'site':ap.key})
        self.assertEqual(filtered.context['groups'],[dict(network=self.net,points=[ap],online=0)])
        self.assertNotContains(filtered,'data-network="'+other.key+'"')
        self.assertNotContains(filtered,'data-point="'+router.key+'"')
        self.assertEqual(self.client.get('/desk/',{'network':other.key}).context['groups'][0]['points'],[])

    def test_point_name_first(self):
        point=self.point('Ресепшен')
        now=timezone.now()
        Visit.objects.create(site=point,start=now,last=now,sid='test')
        for path in ('/desk/',self.path,'/desk/devices/'+point.key+'/', '/desk/sessions/'):
            html=self.client.get(path).content.decode()
            self.assertLess(html.index(point.label),html.index(point.nas))
        self.assertContains(self.client.get('/desk/sessions/'),'<small>· '+point.nas+'</small>')
        csv=self.client.post('/desk/sessions/',dict(col='site'))
        self.assertContains(csv,point.label+' · '+point.nas)

    def test_setup_only_at_correct_step(self):
        first=self.client.get(self.path)
        self.assertContains(first,'href="/desk/devices/supported/"')
        self.assertNotContains(first,'data-open="extend"')
        self.point('Вход')
        page=self.client.get(self.path)
        self.assertContains(page,'data-open="extend"')
        self.assertContains(page,'<dialog id="extend"')
        self.assertContains(page,'role="tooltip"',count=3)
        self.assertContains(page,'Добавить дополнительную точку доступа в Mesh сеть.')
        self.assertNotContains(page,'Файлы и инструкции MikroTik')
        self.assertNotContains(page,'/setup/')
        ap=self.point('Зал',link='wifi')
        path='/desk/devices/'+ap.key+'/'
        self.assertContains(self.client.get(path),path+'setup/')
        guide=self.client.get(path+'setup/')
        self.assertContains(guide,'/desk/devices/supported/')
        self.assertContains(guide,'/desk/download/'+ap.key+'/')
        self.assertContains(guide,'Можно отключить кабель')
        self.assertNotContains(guide,'Изменить Wi-Fi через WinBox')
        Site.objects.filter(pk=ap.pk).update(material=None)
        self.assertNotContains(self.client.get(path),path+'setup/')
        self.assertNotContains(self.client.get(path+'setup/'),'WinBox')


class CompanyStartTests(TestCase):
    def setUp(self):
        Retention.objects.create(pk=1)
        Plan.objects.create(title='Base')
        self.owner=User.objects.create_user(username='owner')
        self.org=create_company(self.owner)
        self.client.force_login(self.owner)

    def nav(self,page):
        self.assertEqual(page.status_code,200)
        return page.content.decode().split('<nav>',1)[1].split('</nav>',1)[0]

    def assert_start(self):
        page=self.client.get('/desk/')
        self.assertTemplateUsed(page,'start.html')
        self.assertContains(page,'href="/desk/profile/"')
        menu=self.nav(page)
        self.assertEqual(menu.count('<a '),3)
        for label in ('Как начать','Магазин','Мои заказы'):
            self.assertIn(label+'</a>',menu)
        self.assertNotContains(page,'id="active-clients"')

    def assert_dashboard(self):
        page=self.client.get('/desk/')
        self.assertTemplateUsed(page,'home.html')
        menu=self.nav(page)
        for label in ('Обзор','Сессии','Клиенты','Сети','Подписка','Магазин','Мои заказы'):
            self.assertIn(label+'</a>',menu)
        self.assertNotIn('Как начать',menu)
        self.assertContains(page,'id="active-clients"')

    def test_company_without_networks(self):
        self.assert_start()
        self.assertEqual(self.client.post('/desk/').status_code,403)
        for path in ('clients','sessions','networks','billing','store','profile','orders'):
            page=self.client.get('/desk/'+path+'/')
            self.assertIn('Как начать</a>',self.nav(page))
        self.assertContains(self.client.get('/desk/store/'),'<h1>Магазин</h1>')
        self.assertContains(self.client.get('/desk/devices/supported/'),'<h1>Поддерживаемые устройства</h1>')
        self.assertEqual(self.client.get('/desk/factory/').status_code,403)

    def test_create_first_guest(self):
        path='/desk/networks/'
        self.assertNotContains(self.client.get(path),'data-create=')
        self.assertNotContains(self.client.get(path,{'create':'unknown'}),'data-create=')
        self.assertContains(self.client.get(path,{'create':'hotspot'}),'data-create="hotspot"')
        self.assertFalse(self.org.networks.exists())
        response=self.client.post(path,dict(mode='hotspot',ssid='Guest'))
        self.assertRedirects(response,path+self.org.networks.get().key+'/')
        self.assert_dashboard()

    def test_private_network_and_last_removal(self):
        path='/desk/networks/'
        self.client.post(path,dict(mode='private',ssid='Staff',passphrase='Private-demo'))
        self.assert_dashboard()
        self.assertContains(self.client.get('/desk/'),'href="/desk/networks/?create=hotspot"')
        self.client.post(path+self.org.networks.get().key+'/',dict(action='delete',confirm='on'))
        self.assert_start()

    def test_workspace_switch_and_global_view(self):
        active=create_company(User.objects.create(username='second'))
        active.admins.add(self.owner)
        active.networks.create(mode='hotspot',label='Салон',ssid='Salon')

        def switch(pk):
            return self.client.post('/desk/profile/',dict(action='switch',company=pk))
        self.assert_start()
        switch(active.pk)
        self.assert_dashboard()
        switch(self.org.pk)
        self.assert_start()
        self.owner.is_superuser=True
        self.owner.save(update_fields=['is_superuser'])
        switch('all')
        self.assert_dashboard()
        self.assertContains(self.client.get('/desk/'),'href="/system/hotspot/product/"')
        self.assertNotContains(self.client.get('/desk/networks/?create=hotspot'),'id="newnet"')

    def test_manager_without_company(self):
        from .shop.models import OrderManager
        user=User.objects.create(username='manager')
        OrderManager.objects.create(user=user,enabled=True)
        self.client.force_login(user)
        self.assertRedirects(self.client.get('/desk/'),'/desk/fulfillment/')
        menu=self.nav(self.client.get('/desk/fulfillment/'))
        self.assertNotIn('Как начать',menu)
        self.assertNotIn('Мои заказы',menu)
        self.assertIn('href="/desk/fulfillment/"',menu)
