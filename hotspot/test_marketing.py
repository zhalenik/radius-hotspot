import re
from unittest.mock import patch
from django.test import TestCase, override_settings
from .models import Plan, Product, Site, User, Account, Policy, Basket
from .business import create_company


class MarketingTests(TestCase):
    def setUp(self):
        self.plan=Plan.objects.get(title='Базовый')
        self.free=Plan.objects.create(title='Старт')
        self.p=Product.objects.first()
        self.owner=User.objects.create_user(username='owner')
        self.org=create_company(self.owner)

    def test_public_page(self):
        hidden=Product.objects.last()
        hidden.active=False
        hidden.save()
        Plan.objects.create(title='OldPlan',archived=True,monthly=5000)
        Plan.objects.create(title='PrivatePlan',promo=True,monthly=5000)
        res=self.client.get('/')
        self.assertTemplateUsed(res,'landing.html')
        for s in ('126-ФЗ','399 ₽','dashboard.webp','sessions.webp','guest.webp','promo.webp','offer.webp','Повышайте лояльность и продажи',
                  'Начать пользоваться','/register/','/login/','В корзину',self.p.title):
            self.assertContains(res,s)
        self.assertContains(res,'с учётом 126-ФЗ')
        self.assertContains(res,'Ст. 44 закона «О связи»')
        self.assertContains(res,'Бесплатный тестовый период — 14 дней')
        self.assertNotContains(res,'бесплатный тариф')
        self.assertNotContains(res,'Вы в сети')
        self.assertNotRegex(res.content.decode(),r'(?i)вы видите,? кто в сети')
        self.assertContains(res,'Привлекайте клиентов в свои соцсети, размещайте ссылки')
        self.assertContains(res,'VK и MAX')
        self.assertContains(res,'сколько клиентов пользуются вашим Wi-Fi')
        self.assertContains(res,'Контролируйте объём трафика')
        self.assertContains(res,'ч. 5 ст. 18 закона № 152-ФЗ')
        self.assertContains(res,'cbf4e15b7c330f9372e876cdf2bc928bad7950ef/')
        self.assertContains(res,'Данные хранятся на серверах в России.')
        self.assertNotContains(res,'Персональные данные гостей хранятся')
        self.assertContains(res,'Разместите<br>свой логотип')
        self.assertContains(res,'Нет назойливой<br>рекламы провайдера')
        self.assertNotRegex(re.sub(r'<article.*?</article>', '', res.content.decode(), flags=re.S), r'(?i)mikrotik')
        self.assertContains(res,'требования к идентификации гостей')
        for word in ('OldPlan','PrivatePlan',hidden.title,'cart-data','/system/'):
            self.assertNotContains(res,word)
        self.assertEqual(self.client.get('/desk/store/photo/%s/'%self.p.pk).status_code,200)
        self.assertEqual(self.client.get('/desk/store/photo/%s/'%hidden.pk).status_code,404)
        self.assertEqual(self.client.post('/desk/store/cart/',{'action':'add'}).status_code,302)
        self.assertFalse(Basket.objects.exists())

    def test_landing_benefits_and_plan(self):
        page=self.client.get('/')
        for text in ('Работает с любым провайдером','мобильный интернет','Акции и скидки','Пример:',
                     'Быстрый старт: настройка не требует специальных навыков, занимает несколько минут.'):
            self.assertContains(page,text)
        cards=re.findall(r'<article class="gear-item">(.*?)</article>',page.content.decode(),re.S)
        self.assertEqual(len(cards), 5)
        self.assertContains(page, 'Одна сеть на два зала')
        self.assertContains(page, 'Mesh Эфира', count=5)
        self.assertContains(page, 'только 5 ГГц')
        for card in cards:
            self.assertIn('Устройство предварительно настроено',card)
        for old in ('У гостей появится своя сеть','В кофейне «Полдень» это скидка',
                    'Подключите кабель и отсканируйте QR-код на наклейке.'):
            self.assertNotContains(page,old)
        self.client.force_login(self.owner)
        for res in (page,self.client.get('/desk/')):
            self.assertContains(res,'Тариф «Базовый»')
            contents=res.content.decode()
            summary=re.search(r'<ul class="price-features">(.*?)</ul>',contents,re.S).group(1)
            self.assertEqual(re.findall(r'<li>(.*?)</li>',summary),
                             ['Гостевые сети <b>1</b>','Защищённые сети <b>1</b>'])
            law=re.search(r'<details class="law-note" id="law">(.*?)</details>',contents,re.S).group(1)
            self.assertEqual(law.count('<p>'),2)
            self.assertEqual(law.count('<a href='),3)
            for ref in ('пунктом 2 статьи 44','пунктом 21','пунктом 28','на оператора связи.'):
                self.assertIn(ref,law)

    def test_public_price_changes_and_stock(self):
        self.plan.monthly=48500
        self.plan.save()
        self.p.stock=0
        self.p.save()
        res=self.client.get('/')
        self.assertNotContains(res,'399 ₽')
        self.assertContains(res,'485 ₽')
        self.assertNotContains(res,'data-purchase="%d"'%self.p.pk)
        self.assertContains(res,'Нет в наличии')
        self.client.force_login(self.owner)
        self.assertRedirects(self.client.get('/'),'/desk/')
        welcome=self.client.get('/desk/')
        self.assertContains(welcome,'485 ₽')
        self.assertContains(welcome,'Бесплатный тестовый период — 14 дней')
        self.assertNotContains(welcome,'бесплатный тариф')
        self.assertContains(welcome,'/desk/networks/?create=hotspot')
        self.assertContains(welcome,'Хотспот роутер Эфир')
        self.assertNotContains(welcome,'data-purchase=')

    def test_expired_onboarding_no_reactivation(self):
        from datetime import timedelta
        self.client.force_login(self.owner)
        self.org.period-=timedelta(days=14)
        self.org.until-=timedelta(days=14)
        self.org.save()
        welcome=self.client.get('/desk/')
        self.assertContains(welcome,'тестовый период завершился')
        self.assertNotContains(welcome,'?create=hotspot')
        self.assertContains(welcome,'Выбрать тариф для первого хотспота')
        self.assertContains(self.client.get('/desk/tariffs/'),'399 ₽')

    @override_settings(PILOT_KEY='local-envelope')
    def test_captive_gateway_has_priority(self):
        site=Site.objects.create(nas='gate',key='guest',tunnel='192.0.2.41')
        self.client.force_login(self.owner)
        res=self.client.get('/',HTTP_X_PILOT='local-envelope',HTTP_X_EFIR_PEER=site.tunnel)
        self.assertEqual(res.status_code,302)
        self.assertEqual(res.url,'http://'+site.gateway+'/login')

    @override_settings(SMS=True,CAPTCHA='enabled',CAPTCHA_SECRET='enabled')
    def test_return_to_model_after_registration(self):
        doc=Policy.objects.create(name='v1',published=True)
        self.client.get('/register/',dict(product=self.p.pk))
        with patch('hotspot.desk.captcha',return_value=True),patch('hotspot.desk.request_code',return_value='challenge'):
            self.client.post('/register/',dict(privacy='on',phone='80000000009',version=doc.pk))
        with patch('hotspot.desk.confirm',return_value=True):
            self.assertRedirects(self.client.post('/register/',dict(otp='000000')),'/desk/store/?product='+str(self.p.pk))
        self.assertNotIn('return_product',self.client.session)
        self.assertFalse(Basket.objects.exclude(items={}).exists())

    def test_return_to_model_after_login(self):
        Account.objects.create(user=self.owner,mobile='+70000000009')
        self.client.get('/login/',dict(product='https://invalid.example'))
        self.assertNotIn('return_product',self.client.session)
        self.client.get('/login/',dict(product=self.p.pk))
        with patch('hotspot.business.request_code',return_value='challenge'):
            self.client.post('/login/',dict(phone='80000000009'))
        with patch('hotspot.business.confirm',return_value=True):
            self.assertRedirects(self.client.post('/login/',dict(otp='000000')),'/desk/store/?product='+str(self.p.pk))
        self.assertFalse(Basket.objects.exclude(items={}).exists())
