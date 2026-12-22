from datetime import datetime, time, timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from .billing import allowed, limits, reserve_sms, usage
from .business import create_company
from .models import Charge, Plan, Policy, Purchase, Site, User
from .subscriptions import apply, next_period, order, renew_due, settle


class TrialTests(TestCase):
    def setUp(self):
        self.user=User.objects.create_user(username='owner')
        self.paid=Plan.objects.get(title='Базовый')
        self.org=create_company(self.user)
        self.trial=self.org.plan
        self.today=timezone.localdate()
        self.client.force_login(self.user)

    def test_registration_grants_fourteen_calendar_days(self):
        self.assertTrue(self.trial.trial and self.trial.promo)
        self.assertEqual(self.trial.monthly,0)
        self.assertEqual(self.paid.monthly,39900)
        self.assertFalse(self.paid.promo or self.paid.archived or self.paid.trial)
        self.assertEqual((self.paid.hotspots,self.paid.protected,self.paid.point_limit,self.paid.mesh),(1,1,1,False))
        for field in ('hotspots','protected','point_limit','mesh','sms_limit'):
            self.assertEqual(getattr(self.trial,field),getattr(self.paid,field))
        self.assertEqual(self.org.period,self.today)
        self.assertEqual(self.org.until,self.today+timedelta(days=13))
        self.assertEqual(next_period(self.org),self.today+timedelta(days=14))
        self.assertFalse(self.org.renew)
        self.assertFalse(Purchase.objects.exists() or Charge.objects.exists())
        self.assertTrue(allowed(self.org,self.org.until))
        self.assertFalse(allowed(self.org,self.org.until+timedelta(days=1)))
        self.assertFalse(allowed(self.org,self.today-timedelta(days=1)))
        self.org.until=None
        self.assertFalse(allowed(self.org))
        self.org.until=self.today+timedelta(days=14)
        self.assertFalse(allowed(self.org,self.org.until))

    def test_guest_and_password_on_one_router(self):
        path='/desk/networks/'
        self.client.post(path,dict(mode='hotspot',ssid='Guest'))
        guest=self.org.networks.get(mode='hotspot')
        detail=path+guest.key+'/'
        self.assertEqual(self.client.post(detail,dict(action='own',label='Вход')).status_code,302)
        router=guest.devices.get()
        data=dict(mode='private',ssid='Team',passphrase='Private-demo',host=router.key)
        self.assertEqual(self.client.post(path,data).status_code,302)
        private=self.org.networks.get(mode='private')
        self.assertEqual(private.host_id,router.pk)
        self.assertEqual(private.devices.get(),router)
        self.assertEqual(usage(self.org),dict(hotspots=1,protected=1,points=1,mesh=False,sms=0))
        for plan in (self.trial,self.paid):
            limits(self.org,plan)
            for change in (dict(network='hotspot'),dict(network='private'),dict(point=True),dict(ap=True)):
                with self.subTest(plan=plan.title,change=change),self.assertRaises(ValueError):
                    limits(self.org,plan,**change)
        self.assertContains(self.client.post(detail,dict(action='own',label='Зал')),'лимит точек')
        self.assertEqual(usage(self.org)['points'],1)
        bill=order(self.org,self.paid)
        self.assertTrue(settle(bill.pk))
        self.org.refresh_from_db()
        self.assertEqual(self.org.plan,self.paid)
        self.assertEqual(usage(self.org)['points'],1)

    def test_trial_midnight_caps_sessions_and_quota(self):
        network=self.org.networks.create(label='Guest',ssid='Guest')
        point=Site.objects.create(network=network,nas='efir-001',zone='Asia/Vladivostok')
        midnight=datetime.combine(next_period(self.org),time.min,timezone.get_current_timezone())
        self.assertEqual(point.lifetime(midnight-timedelta(seconds=35)),35)
        self.assertEqual(point.lifetime(midnight),0)
        self.assertEqual(point.lifetime(midnight+timedelta(seconds=1)),0)
        with patch('django.utils.timezone.localdate',return_value=midnight.date()):
            with self.assertRaises(ValueError):reserve_sms(self.org.pk,'expired',point)
            self.assertFalse(self.client.get('/desk/billing/').context['active'])
            self.client.post('/desk/networks/',dict(ssid='Office',mode='private',passphrase='password1'))
            self.assertEqual(self.org.networks.count(),1)

    def test_no_purchase_or_extension(self):
        policy=Policy.objects.create(name='p1',published=True)
        self.assertNotIn(self.trial,self.client.get('/desk/tariffs/').context['plans'])
        self.assertEqual(self.client.post('/desk/billing/',dict(action='choose',plan=self.trial.pk)).status_code,404)
        for action in ('renew','repeat','stop'):
            with self.assertRaises(ValueError):
                apply(self.org,self.user,dict(action=action,offer='on',version=str(policy.pk)))
        with self.assertRaises(ValueError):order(self.org,self.trial)
        self.org.renew=True
        self.org.save(update_fields=['renew'])
        with patch('django.utils.timezone.localdate',return_value=self.org.until+timedelta(days=1)):
            renew_due()
            self.org.refresh_from_db()
            self.assertFalse(self.org.renew or allowed(self.org))
        self.assertFalse(Purchase.objects.exists())
        bill=Purchase.objects.create(company=self.org,plan=self.trial,amount=0,start=self.today,end=self.org.until)
        with self.assertRaises(ValueError):settle(bill.pk)
        self.assertFalse(Charge.objects.exists())

    def test_paid_switch_after_trial(self):
        start=next_period(self.org)
        bill=order(self.org,self.paid,deferred=True)
        self.assertEqual(bill.start,start)
        self.assertTrue(settle(bill.pk))
        self.org.refresh_from_db()
        self.assertTrue(self.org.plan.trial)
        with patch('django.utils.timezone.localdate',return_value=start):
            renew_due()
            self.org.refresh_from_db()
            self.assertEqual(self.org.plan,self.paid)
            self.assertTrue(allowed(self.org))
            self.assertFalse(self.org.renew)
        with self.assertRaises(ValueError):order(self.org,self.trial)

    def test_existing_start_access_unchanged(self):
        from .bootstrap import seed
        User.objects.create(username='sys',is_superuser=True)
        seed()
        self.org.plan=Plan.objects.get(title='Старт')
        self.assertTrue(self.org.plan.promo)
        self.org.until=None
        self.assertTrue(allowed(self.org))
        self.org.until=self.today-timedelta(days=1)
        self.assertFalse(allowed(self.org))
