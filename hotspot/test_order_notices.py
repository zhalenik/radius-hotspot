from datetime import timedelta
import json
import secrets
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone
from requests import Response

from . import shipping
from .models import Account, Company, ServiceConfig
from .shop import core, notices, push
from .shop.models import Order, OrderEvent, OrderManager, OrderNotice, PushDevice, PushKey


def subscription(endpoint="https://fcm.googleapis.com/fcm/send/endpoint-test"):
    # Stand-in browser credentials. No external push service is contacted.
    pub = ec.generate_private_key(ec.SECP256R1()).public_key()
    key = pub.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return {"endpoint": endpoint, "expirationTime": None,
            "keys": {"auth": push._urlsafe(secrets.token_bytes(16)), "p256dh": push._urlsafe(key)}}


def response(status=201):
    result = Response()
    result.status_code = status
    result._content = b""
    return result


class PushTests(TestCase):
    def setUp(self):
        self.role = OrderManager.objects.create(user=User.objects.create(username="manager"), enabled=True)

    def test_public_key_is_stable(self):
        key = push.public_key()
        self.assertEqual(len(key), 87)
        self.assertEqual(push.public_key(), key)
        self.assertEqual(PushKey.objects.count(), 1)
        self.assertNotIn(key.encode(), bytes(PushKey.objects.get().private))

    def test_known_endpoints(self):
        for endpoint in ("https://updates.push.services.mozilla.com/wpush/v2/aAa_55-3",
                         "https://web.push.apple.com/AhXl_9-",
                         "https://wns2-db5p.notify.windows.com/w/?token=uE%2b5r%3d",
                         "https://fcm.googleapis.com/wp/a_b:c"):
            push.subscribe(self.role, subscription(endpoint))
        self.assertTrue(self.role.push)
        self.assertEqual(self.role.devices.count(), 4)
        for endpoint in list(self.role.devices.values_list("endpoint", flat=True)):
            push.unsubscribe(self.role, endpoint)
            self.assertEqual(self.role.push, self.role.devices.exists())
        self.assertFalse(self.role.push)

    def test_bad_endpoints_and_keys(self):
        data = subscription()
        for bad in (None, {}, {"endpoint": []}, dict(data, keys={}),
                    dict(data, keys={"auth": "123", "p256dh": "abc"}),
                    dict(data, keys=dict(data["keys"], p256dh="A"*87))):
            with self.assertRaises(ValueError):
                push.subscribe(self.role, bad)
        for bad in ("http://fcm.googleapis.com/fcm/send/abc", "https://127.0.0.1/",
                    "https://fcm.googleapis.com.example.org/fcm/send/abc",
                    "https://fcm.googleapis.com@localhost/fcm/send/example",
                    "https://fcm.googleapis.com:8443/fcm/send/example",
                    "https://fcm.googleapis.com/fcm/send/../path", "https://web.push.apple.com/a#example",
                    "https://example.org/wns2-a.notify.windows.com/w/?token=x", "https://web.push.apple.com/a\tb"):
            with self.subTest(endpoint=bad), self.assertRaises(ValueError):
                push.subscribe(self.role, dict(data, endpoint=bad))
        self.assertFalse(PushDevice.objects.exists())

    def test_subscription_ownership(self):
        user = User.objects.create(username="other")
        other = OrderManager.objects.create(user=user, enabled=False)
        data = subscription()
        with self.assertRaises(ValueError):
            push.subscribe(other, data)
        push.subscribe(self.role, data)
        push.subscribe(self.role, data)
        self.assertEqual(self.role.devices.count(), 1)
        self.assertNotIn(data["keys"]["auth"], json.dumps(self.role.devices.get().keys))
        other.enabled = True
        other.save()
        with self.assertRaises(ValueError):
            push.subscribe(other, data)
        push.unsubscribe(other, data["endpoint"])
        self.assertTrue(self.role.devices.exists())

    @patch("requests.Session.post")
    def test_encode_and_send_no_redirects(self, post):
        data = subscription()
        push.subscribe(self.role, data)
        post.return_value = response()
        message = {"title": "Эфир", "body": "Оформлен", "id": 1}
        self.assertTrue(push.send(self.role, message))
        args, kwargs = post.call_args
        self.assertEqual(args[0], data["endpoint"])
        self.assertFalse(kwargs["allow_redirects"])
        self.assertNotIn("Оформлен".encode(), kwargs["data"])
        self.assertIn("authorization", {k.lower() for k in kwargs["headers"]})
        post.return_value = response(307)
        self.assertFalse(push.send(self.role, message))
        self.assertTrue(self.role.devices.exists())
        post.return_value = response(410)
        self.assertFalse(push.send(self.role, message))
        self.assertFalse(self.role.devices.exists())
        self.role.refresh_from_db()
        self.assertFalse(self.role.push)


class WorkerTests(TestCase):
    def setUp(self):
        user = User.objects.create(username="staff", email="staff@example.org")
        Account.objects.create(user=user, mobile="+79000000011")
        self.role = OrderManager.objects.create(user=user, enabled=True, email=True, sms=True, push=True)
        client = User.objects.create(username="customer")
        self.order = Order.objects.create(user=client, company=Company.objects.create(owner=client),
            items=[], subtotal=100, discount=0, shipping=50, total=150, recipient="Тайное имя",
            phone="+79000000022", email="buyer@example.org", tracking="123456", carrier="cdek",
            kind="pickup", days_min=1, days_max=2)
        self.event = OrderEvent.objects.create(order=self.order, text="Скрытый текст",
                                                title="Скрытые данные", stage=Order.Stage.NEW)

    def create_notice(self, channel):
        return OrderNotice.objects.create(event=self.event, manager=self.role, channel=channel)

    @patch("hotspot.shop.notices.push.send", return_value=True)
    @patch("hotspot.shop.notices.smtp")
    @patch("hotspot.channels.post")
    @override_settings(SMS=True, GATEBOT_TOKEN="unit")
    def test_notifications(self, sms, smtp, web):
        Account.objects.filter(user=self.role.user).update(mobile="+77000000011")
        ServiceConfig.objects.update_or_create(pk=1, defaults={"sender": "noreply@example.org"})
        smtp.return_value = mail.get_connection("django.core.mail.backends.locmem.EmailBackend")
        sms.return_value.status_code = 200
        sms.return_value.json.return_value = "123456"
        for channel in ("email", "sms", "push"):
            row = self.create_notice(channel)
            self.assertTrue(notices.deliver_next())
            row.refresh_from_db()
            self.assertIsNotNone(row.delivered)
            self.assertIsNone(row.due)
        self.assertFalse(notices.deliver_next())
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["staff@example.org"])
        self.assertIn(f"/desk/fulfillment/?open={self.order.pk}", mail.outbox[0].body)
        self.assertEqual(sms.call_args.args[1]["phone"], "+77000000011")
        self.assertIn("{code}", sms.call_args.args[1]["template"])
        self.assertEqual(web.call_args.args[1]["id"], self.order.pk)
        for body in (mail.outbox[0].body, str(web.call_args.args), sms.call_args.args[1]["template"]):
            self.assertNotIn(self.order.phone, body)
            self.assertNotIn("Скрыт", body)
            self.assertNotIn(self.order.recipient, body)

    @patch("hotspot.shop.notices.push.send")
    def test_disabled_manager_or_channel(self, send):
        for target, attr in ((self.role, "enabled"), (self.role.user, "is_active"), (self.role, "push")):
            row = self.create_notice("push")
            setattr(target, attr, False)
            target.save()
            self.assertTrue(notices.deliver_next())
            self.assertFalse(OrderNotice.objects.filter(pk=row.pk).exists())
            send.assert_not_called()
            setattr(target, attr, True)
            target.save()

    @patch("hotspot.shop.notices.push.send", return_value=False)
    def test_lease_and_retry_limit(self, send):
        row = self.create_notice("push")
        leased = notices._claim_notice()
        self.assertEqual(leased.pk, row.pk)
        self.assertFalse(notices.deliver_next())
        self.assertFalse(send.called)
        for attempt in range(2, notices._MAX_ATTEMPTS + 1):
            OrderNotice.objects.filter(pk=row.pk).update(due=timezone.now())
            self.assertTrue(notices.deliver_next())
            row.refresh_from_db()
            self.assertEqual(row.attempts, attempt)
            self.assertIsNone(row.delivered)
        self.assertIsNone(row.due)
        self.assertFalse(notices.deliver_next())

    def ready_order(self):
        self.order.stage = Order.Stage.SHIPPED
        self.order.next_check = timezone.now()
        self.order.save()

    @patch("hotspot.shipping.track")
    def test_tracking_progress(self, track):
        self.ready_order()
        track.side_effect = ("transit", "shipped", "pickup", "delivered")
        for stage in ("transit", "transit", "pickup", "delivered"):
            before = timezone.now()
            Order.objects.filter(pk=self.order.pk).update(next_check=before)
            self.assertTrue(notices.track_next())
            self.order.refresh_from_db()
            self.assertEqual(self.order.stage, stage)
            self.assertGreaterEqual(self.order.tracked, before)
            self.assertFalse(self.order.track_issue)
            if stage != "delivered":
                self.assertGreaterEqual(self.order.next_check, before + timedelta(minutes=30))
            else:
                self.assertIsNone(self.order.next_check)
            self.assertFalse(notices.track_next())
        self.assertEqual(track.call_count, 4)
        self.assertEqual(self.order.events.count(), 4)
        self.assertEqual(OrderNotice.objects.count(), 9)

    @patch("hotspot.shipping.track", side_effect=shipping.DeliveryError("Недоступно"))
    def test_tracking_issue_and_simulator(self, track):
        self.ready_order()
        self.assertTrue(notices.track_next())
        self.order.refresh_from_db()
        self.assertTrue(self.order.track_issue)
        self.assertEqual(self.order.stage, "shipped")
        self.order.demo_delivery = True
        self.ready_order()
        self.assertFalse(notices.track_next())
        self.assertEqual(track.call_count, 1)

    @patch("hotspot.shipping.track")
    def test_manual_delivery_during_poll(self, track):
        self.ready_order()

        def during_poll(*_):
            self.assertFalse(notices.track_next())
            core.track_update(self.order.pk, self.order.tracking, Order.Stage.DELIVERED)
            return "transit"

        track.side_effect = during_poll
        self.assertTrue(notices.track_next())
        self.order.refresh_from_db()
        self.assertEqual(self.order.stage, "delivered")
        self.assertIsNone(self.order.next_check)
        self.assertEqual(track.call_count, 1)

    @patch("hotspot.shipping.track")
    def test_corrected_tracking_during_poll(self, track):
        self.ready_order()

        def during_poll(*_):
            core.act(self.order.pk, self.role.user, None, True, {"action": "retrack", "tracking": "888888"})
            return "delivered"

        track.side_effect = during_poll
        self.assertTrue(notices.track_next())
        self.order.refresh_from_db()
        self.assertEqual(self.order.tracking, "888888")
        self.assertEqual(self.order.stage, "shipped")
        self.assertIsNone(self.order.tracked)
        self.assertLessEqual(self.order.next_check, timezone.now())
