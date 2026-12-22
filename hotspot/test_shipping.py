import os
from time import time
from unittest.mock import Mock, patch

import requests
from django.test import TestCase

from . import shipping as s
from .shipping_sync import OfficeCache, sync_loop, sync_once


BOX = {"grams": 510, "length_cm": 22, "width_cm": 18, "height_cm": 7, "price": 4990}
CITY = "Орёл"
PHONE = "+70000000000"
CDEK = dict(CDEK_CLIENT_ID="id", CDEK_CLIENT_SECRET="secret", CDEK_FROM_CITY_CODE="42")
ROCKET = dict(OZON_CLIENT_ID="id", OZON_CLIENT_SECRET="secret", OZON_FROM_PLACE_ID="43")
OZON = dict(OZON_DELIVERY_CLIENT_ID="id", OZON_DELIVERY_CLIENT_SECRET="secret")


def response(data=None, code=200):
    return Mock(status_code=code, json=Mock(return_value=data))


class ShippingTests(TestCase):
    def setUp(self):
        self.addCleanup(s._TOKENS.clear)
        s._TOKENS.clear()
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        for key in ("post", "request"):
            mock = patch.object(s.requests, key)
            setattr(self, key, mock.start())
            self.addCleanup(mock.stop)
        self.post.return_value = response({"access_token": "token", "expires_in": 1800})

    def test_simulator_cannot_contact_real_service(self):
        sync_loop()
        self.assertEqual([x["code"] for x in s.methods()], ["cdek", "ozon", "avito"])
        for method in s.methods():
            self.assertFalse(method["live"])
            code = method["code"]
            point = s.offices(code, CITY)[0]
            price = s.quote(code, CITY, "pickup", point["code"], [BOX])
            self.assertTrue(price["demo"])
            self.assertEqual(price["destination"], point["address"])
            self.assertIn("Учебный", point["address"])
            large = s.quote(code, CITY, "courier", "Площадь, 2", [BOX, BOX])
            self.assertGreater(large["price"], price["price"])
            self.assertEqual(s.track(code, "123"), "")
            with self.assertRaises(s.DeliveryError):
                s.quote(code, "Самара", "pickup", point["code"], [BOX])
        self.request.assert_not_called()
        self.post.assert_not_called()

    def test_partial_config_does_not_fall_back_to_demo(self):
        os.environ["CDEK_CLIENT_ID"] = "id"
        self.assertNotIn("cdek", [x["code"] for x in s.methods()])
        os.environ.update(EFIR_DELIVERY_DEMO="0")
        self.assertEqual(s.methods(), [])
        with self.assertRaises(s.DeliveryError):
            s.offices("ozon", CITY)
        with self.assertRaises(s.DeliveryError):
            s.quote("cdek", CITY, "courier", "улица, 5", [BOX])

    def test_reject_bad_inputs_before_network(self):
        os.environ.update(CDEK)
        for args in [
            ("other", CITY, "pickup", "1", [BOX]), ("cdek", "", "pickup", "2", [BOX]),
            ("cdek", CITY, "courier", " ", [BOX]), ("cdek", CITY, "other", "x", [BOX]),
            ("cdek", CITY, "courier", "улица, 4", []),
            ("cdek", CITY, "pickup", "1", [dict(BOX, grams=0)]),
            ("cdek", CITY, "pickup", "1", [dict(BOX, height_cm=None)]),
        ]:
            with self.subTest(args=args), self.assertRaises(s.DeliveryError):
                s.quote(*args)
        self.post.assert_not_called()

    def test_cdek_calculation(self):
        os.environ.update(CDEK)
        city = response([{"city": "Орел", "code": 300}])
        self.request.side_effect = [
            city, response([{"location": {"address_full": "Площадь, 3"}, "code": "ORL1"}]),
            city, response({"total_sum": 420.60, "calendar_min": 2, "calendar_max": 4}),
        ]
        price = s.quote("cdek", CITY, "pickup", "ORL1", [BOX, BOX])
        self.assertEqual(price, dict(destination="Площадь, 3", price=421, days_min=2, days_max=4, demo=False))
        payload = self.request.call_args.kwargs["json"]
        self.assertEqual(payload["tariff_code"], 136)
        self.assertEqual(payload["from_location"], {"code": 42})
        self.assertEqual(payload["to_location"], {"code": 300})
        self.assertEqual(payload["packages"], [dict(weight=510, length=22, width=18, height=7)] * 2)
        self.post.assert_called_once()
        self.assertNotIn("secret", self.post.call_args.args[0])

    def test_cdek_duplicate_city_and_tariff_failure(self):
        os.environ.update(CDEK)
        city = response([{"city": CITY, "code": 1, "region": "А"}, {"city": CITY, "code": 2, "region": "Б"}])
        self.request.side_effect = [city, city, response({"errors": [{"message": "secret"}]})]
        with self.assertRaisesRegex(s.DeliveryError, "регион"):
            s.offices("cdek", CITY)
        with self.assertRaisesRegex(s.DeliveryError, "нет тарифа"):
            s.quote("cdek", CITY + ", Б", "courier", "Площадь, 2", [BOX])
        self.assertEqual(self.request.call_args.kwargs["json"]["tariff_code"], 137)
        self.assertEqual(self.request.call_args.kwargs["json"]["to_location"]["code"], 2)

    def test_tracking_uses_latest_cdek_status(self):
        os.environ.update(CDEK)
        for code, expected in {
            "RECEIVED_AT_SHIPMENT_WAREHOUSE": "shipped", "ACCEPTED_AT_PICK_UP_POINT": "pickup",
            "DELIVERED": "delivered", "NOT_DELIVERED": "", "SENT_TO_RECIPIENT_CITY": "transit",
        }.items():
            self.request.return_value = response({"entity": {"cdek_number": "12", "statuses": [
                dict(code=code, date_time="2026-01-01T10:00:00+01:00"),
                dict(code="ACCEPTED", date_time="2026-01-01T11:00:00+03:00"),
            ]}})
            self.assertEqual(s.track("cdek", "12"), expected)
            self.assertEqual(s.track("cdek", "99"), "")

    def test_renew_on_unauthorized_only_once(self):
        os.environ.update(CDEK)
        self.request.return_value = response(code=401)
        with self.assertRaises(s.DeliveryError):
            s.offices("cdek", CITY)
        self.assertEqual(self.post.call_count, 2)
        self.assertEqual(self.request.call_count, 2)
        self.assertFalse(self.post.call_args.kwargs["allow_redirects"])
        self.assertFalse(self.request.call_args.kwargs["allow_redirects"])

    def test_fail_closed_on_malformed_response_or_timeout(self):
        os.environ.update(CDEK)
        self.request.side_effect = [requests.Timeout("secret"), response({"unknown": True}),
                                    response(None), response(code=302), response(code=500)]
        for _ in range(5):
            with self.assertRaises(s.DeliveryError) as error:
                s.offices("cdek", CITY)
            self.assertNotIn("secret", str(error.exception))

    def test_legacy_rocket_pagination_and_rates(self):
        os.environ.update(ROCKET)
        self.request.side_effect = [
            response({"data": [{"id": 8, "objectTypeName": "К", "address": "а"}], "nextPageToken": "next"}),
            response({"data": [{"id": 9, "objectTypeName": "С", "address": "б"}]}),
            response({"deliveryInfos": [{"deliveryType": "PickPoint", "price": 270, "deliveryTermInDays": 3}]}),
        ]
        price = s.quote("ozon_rocket", CITY, "pickup", "9", [BOX])
        self.assertEqual(price["price"], 270)
        self.assertEqual(self.request.call_args_list[1].kwargs["params"]["pagination.token"], "next")
        self.assertEqual(self.request.call_args.kwargs["json"]["packages"][0]["dimensions"]["length"], 220)
        self.request.side_effect = None
        self.request.return_value = response({"items": [{"eventId": 93}]})
        self.assertEqual(s.track("ozon_rocket", "A1"), "delivered")
        self.request.return_value = response({"trackingHeader": {"actualStatusCode": "DeliveredForResale"}})
        self.assertEqual(s.track("ozon_rocket", "A1"), "")

    def _ozon(self):
        os.environ.update(OZON)
        api = s._adapter("ozon")
        self.post.return_value = response({"access_token": "token", "expires_in": int(time()) + 600})
        self.page = response({"delivery_points": [
            {"delivery_point_id": 88, "shipment_method_ids": [99]},
            {"delivery_point_id": 12, "shipment_method_ids": []},
        ]})
        self.details = response({"delivery_points": [
            {"delivery_point_id": 88, "full_address": "Россия, г. Орел, ул. Городская, 1"},
        ]})
        self.request.side_effect = [self.page, self.details]
        self.assertEqual(sync_once(api, pause=Mock()), 1)
        self.request.side_effect = None
        return api

    def test_ozon_sync_and_checkout(self):
        self._ozon()
        method = next(x for x in s.methods() if x["code"] == "ozon")
        self.assertTrue(method["live"] and method["needs_phone"])
        self.assertFalse(method["courier"])
        self.assertEqual(s.offices("ozon", CITY)[0]["code"], "88")
        self.assertFalse(s.offices("ozon", "Орелец"))
        self.assertEqual(self.post.call_args.args[0], "https://xapi.ozon.ru/oauth/token")
        self.assertIn("delivery-api.order", self.post.call_args.kwargs["json"]["scope"])
        self.request.return_value = response({"results": [
            {"posting": {"estimated_delivery_cost": {"amount": "175.4", "currency_code": "RUB"},
                         "estimated_insurance_cost": {"amount": 5}, "estimated_delivery_days": 3}},
            {"posting": {"estimated_delivery_cost": {"amount": "175.2"}, "estimated_delivery_days": 4}},
        ]})
        offer = s.quote("ozon", CITY, "pickup", "88", [BOX, BOX], phone=PHONE)
        self.assertEqual((offer["price"], offer["days_min"], offer["days_max"]), (356, 3, 4))
        payload = self.request.call_args.kwargs["json"]
        self.assertEqual(payload["recipient"]["phone_number"], PHONE)
        self.assertEqual(payload["postings"][0]["shipment_method_id"], 99)
        self.assertEqual(payload["postings"][0]["dimensions"]["width_mm"], 180)
        self.assertEqual(payload["postings"][1]["declared_value"]["amount"], "4990")
        self.assertEqual(self.request.call_args.args[1], "https://api-delivery.ozon.ru/v1/order/checkout")
        self.post.assert_called_once()

    def test_no_phone_sent_for_invalid_office_or_unsupported_kind(self):
        self._ozon()
        self.request.reset_mock()
        for city, kind, phone in ((CITY, "pickup", ""), ("Москва", "pickup", PHONE), (CITY, "courier", PHONE)):
            with self.assertRaises(s.DeliveryError):
                s.quote("ozon", city, kind, "88", [BOX], phone=phone)
        self.request.assert_not_called()

    def test_incomplete_sync_keeps_existing_offices(self):
        api = self._ozon()
        self.request.return_value = response({"delivery_points": [], "next_cursor": "repeated"})
        with self.assertRaises(s.DeliveryError):
            sync_once(api, pause=Mock())
        self.assertEqual(OfficeCache.objects.count(), 1)
        self.request.return_value = self.page
        calls = self.request.call_count
        sync_once(api, pause=Mock())
        self.assertEqual(self.request.call_count, calls + 1)
        os.environ["OZON_DELIVERY_CLIENT_ID"] = "other"
        with self.assertRaises(s.DeliveryError):
            s.offices("ozon", CITY)

    def test_partial_delivery_not_delivered(self):
        os.environ.update(OZON)
        for stage, expected in [("in_transit", "transit"), ("delivered", "delivered"), ("unknown", "")]:
            self.request.return_value = response({"postings": [
                {"posting_number": "1", "status": "delivered"}, {"posting_number": "2", "status": stage},
            ]})
            self.assertEqual(s.track("ozon", "1, 2"), expected)
            self.assertEqual(s.track("ozon", "1, 2, 3"), "")
