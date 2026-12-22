from django.test import TestCase

from .billing import usage
from .business import create_company
from .models import Plan, Policy, Purchase, User
from .subscriptions import apply, settle


class OptimalPlanTests(TestCase):
    def setUp(self):
        self.optimal = Plan.objects.get(title="Оптимальный")
        self.basic = Plan.objects.get(title="Базовый")
        self.owner = User.objects.create_user(username="owner")
        self.org = create_company(self.owner)
        self.client.force_login(self.owner)

    def test_public_and_company_offers(self):
        p = self.optimal
        self.assertEqual((p.monthly, p.hotspots, p.protected, p.mesh, p.point_limit), (69900, 1, 1, True, 2))
        self.assertEqual((p.sms, p.sms_limit), (self.basic.sms, self.basic.sms_limit))
        self.assertFalse(p.promo or p.trial or p.archived)
        self.assertTrue(self.org.plan.trial)
        for page in (self.client.get("/desk/"), self.client.get("/desk/tariffs/")):
            for text in ("Базовый", "399 ₽", "Оптимальный", "699 ₽", "Mesh"):
                self.assertContains(page, text)
        self.client.logout()
        page = self.client.get("/")
        self.assertContains(page, "До 2 точек в гостевой сети")
        self.assertContains(page, "Для одной точки, без автопродления.")
        self.basic.archived = True
        self.basic.save()
        page = self.client.get("/")
        self.assertContains(page, "До 2 точек в гостевой сети")
        self.assertNotContains(page, "399 ₽")
        p.promo = True
        p.save()
        self.assertNotContains(self.client.get("/"), "Оптимальный")

    def test_gateway_plus_one_access_point(self):
        policy = Policy.objects.create(name="p1", published=True)
        data = dict(action="choose", plan=self.optimal.pk, offer="on", version=str(policy.pk))
        path = "/desk/networks/"
        self.client.post(path, dict(mode="hotspot", ssid="Guest"))
        network = self.org.networks.get()
        url = f"{path}{network.key}/"
        self.assertEqual(self.client.post(url, dict(action="own", label="Вход")).status_code, 302)
        router = network.devices.get()
        self.client.post(path, dict(mode="private", ssid="Team", passphrase="Private-demo", host=router.key))
        self.assertEqual(self.org.networks.get(mode="private").host, router)
        self.assertRedirects(self.client.post("/desk/tariffs/", data), "/desk/tariffs/?checkout=1")
        bill = Purchase.objects.get(company=self.org)
        self.assertEqual((bill.plan, bill.amount), (self.optimal, 69900))
        second = dict(action="own", label="Зал", link="wifi")
        self.assertContains(self.client.post(url, second), "лимит точек")
        self.assertTrue(settle(bill.pk))
        self.org.refresh_from_db()
        self.assertEqual(self.org.plan, self.optimal)
        self.assertEqual(self.client.post(url, second).status_code, 302)
        self.assertTrue(network.devices.get(role="ap").wireless_link)
        self.assertContains(self.client.post(url, dict(action="own", label="Терраса")), "лимит точек")
        self.assertEqual(usage(self.org), dict(hotspots=1, protected=1, points=2, mesh=True, sms=0))
        self.assertContains(self.client.get("/desk/billing/"), 'aria-label="Точки в компании"')
        with self.assertRaisesMessage(ValueError, "лимит точек"):
            apply(self.org, self.owner, dict(data, plan=self.basic.pk))
        self.assertEqual(Purchase.objects.count(), 1)
