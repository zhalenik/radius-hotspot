from django.test import TestCase
from django.utils import timezone
from .business import create_company
from .models import Network, Plan, Retention, Site, User, Visit


class NetworkUITests(TestCase):
    def setUp(self):
        Retention.objects.create(pk=1)
        Plan.objects.create(title='Base')
        self.owner=User.objects.create_user(username='owner')
        self.org=create_company(self.owner)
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
