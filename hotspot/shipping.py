"""Read-only delivery adapters. No Django, database or shipment creation."""

import hashlib
import os
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps
from threading import Lock
from time import monotonic, time

import requests


class DeliveryError(ValueError):
    """A message safe to display to the customer."""


_TITLES = {"cdek": "СДЭК", "ozon": "Ozon Доставка", "avito": "Авито Доставка",
           "ozon_rocket": "Ozon Rocket"}
_UNAVAILABLE = "Служба доставки не ответила. Попробуйте ещё раз или выберите другую службу."
_NO_RATE = "Для этого адреса и состава заказа нет тарифа. Выберите другой способ доставки."
_TOKENS = {}
_LOCK = Lock()


def _safe(func):
    @wraps(func)
    def wrapped(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except DeliveryError:
            raise
        except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError,
                InvalidOperation, OverflowError):
            raise DeliveryError(_UNAVAILABLE) from None
    return wrapped


def _text(value, limit, message):
    if not isinstance(value, str) or not value.isprintable():
        raise DeliveryError(message)
    value = " ".join(value.split())
    if not value or len(value) > limit:
        raise DeliveryError(message)
    return value


def _city(value):
    return _text(value, 120, "Укажите город доставки.")


def _package(item):
    fields = ("grams", "length_cm", "width_cm", "height_cm")
    if not isinstance(item, dict) or any(
        type(item.get(k)) is not int or not 1 <= item[k] <= 1_000_000 for k in fields
    ):
        raise DeliveryError("Не удалось определить вес и размеры отправления.")
    return dict(zip(("weight", "length", "width", "height"), (item[k] for k in fields)))


def _result(price, low, high, address, demo=False):
    if price is None or low is None or high is None:
        raise DeliveryError(_NO_RATE)
    rub = Decimal(str(price))
    if not rub.is_finite() or not 0 <= rub <= 10_000_000:
        raise DeliveryError(_NO_RATE)
    if type(low) is not int or type(high) is not int or not 0 <= low <= high <= 365:
        raise DeliveryError(_NO_RATE)
    return dict(price=int(rub.quantize(1, rounding=ROUND_HALF_UP)), days_min=low,
                days_max=high, destination=address, demo=demo)


def _latest(rows, fields):
    if not rows:
        return {}
    if len(rows) == 1:
        return rows[0]

    def when(item):
        raw = next((item.get(key) for key in fields if item.get(key)), None)
        if not raw:
            raise DeliveryError("Служба доставки не указала время изменения статуса.")
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

    return max(rows, key=when)


class _Remote:
    json_auth = False

    def __init__(self, client, secret, origin):
        self.client, self.secret, self.origin = client, secret, origin

    def _token(self, rejected=None):
        # Only one cached token per carrier and worker. Never send secrets in URLs.
        with _LOCK:
            token, deadline, client = _TOKENS.get(self.base, (None, 0, None))
            if client == self.client and token and token != rejected and deadline > monotonic():
                return token
            body = {"grant_type": "client_credentials", "client_id": self.client,
                    "client_secret": self.secret}
            if self.json_auth:
                body["scope"] = self.scope
            response = requests.post(self.oauth, timeout=(3, 5), allow_redirects=False,
                                     **{"json" if self.json_auth else "data": body})
            if response.status_code != 200:
                raise DeliveryError(_UNAVAILABLE)
            data = response.json()
            token = _text(data["access_token"], 16384, _UNAVAILABLE)
            ttl = int(data.get("expires_in", 0))
            # Ozon Delivery returns an absolute Unix timestamp. Rocket and CDEK use seconds.
            if ttl >= 1_000_000_000:
                ttl -= int(time())
            lifetime = max(0, ttl - 60)
            _TOKENS[self.base] = (token, monotonic() + lifetime, self.client)
            return token

    def _request(self, path, *, params=None, payload=None):
        token = self._token()
        for attempt in range(2):
            response = requests.request(
                "GET" if payload is None else "POST", self.base + path, params=params,
                json=payload, headers={"Authorization": "Bearer " + token},
                timeout=(3, 6), allow_redirects=False,
            )
            if response.status_code == 401 and not attempt:
                token = self._token(rejected=token)
                continue
            if response.status_code in (400, 404, 422):
                raise DeliveryError(_NO_RATE)
            if response.status_code != 200:
                raise DeliveryError(_UNAVAILABLE)
            result = response.json()
            if isinstance(result, dict) and result.get("errors"):
                raise DeliveryError(_NO_RATE)
            return result


class _Cdek(_Remote):
    base = "https://api.cdek.ru/v2/"
    oauth = base + "oauth/token"
    origin_var = "CDEK_FROM_CITY_CODE"

    def _city_code(self, city):
        name, _, region = city.partition(",")
        cities = self._request("location/cities", params={
            "country_codes": "RU", "city": name.strip(), "size": 100,
        })

        def normalized(s):
            return s.strip().casefold().replace("ё", "е")

        matches = {row["code"] for row in cities
                   if normalized(row["city"]) == normalized(name)
                   and (not region or normalized(row.get("region", "")) == normalized(region))}
        if not matches:
            raise DeliveryError("Город не найден. Проверьте название.")
        if len(matches) > 1:
            raise DeliveryError("Укажите регион через запятую после города.")
        return matches.pop()

    def offices(self, city):
        offices = self._request("deliverypoints", params={
            "city_code": self._city_code(city), "country_code": "RU",
            "type": "PVZ", "is_handout": "true",
        })
        for office in offices:
            if office.get("is_handout") is False:
                continue
            location = office["location"]
            yield office["code"], location.get("address_full") or location.get("address")

    def quote(self, city, kind, address, packages):
        destination = {"code": self._city_code(city)}
        if kind == "courier":
            destination["address"] = address
        data = self._request("calculator/tariff", payload={
            "type": 1, "tariff_code": 136 if kind == "pickup" else 137,
            "from_location": {"code": self.origin}, "to_location": destination,
            "packages": packages,
        })
        low, high = data.get("calendar_min"), data.get("calendar_max")
        if low is None or high is None:
            low, high = data.get("period_min"), data.get("period_max")
        return _result(data.get("total_sum", data.get("delivery_sum")), low, high, address)

    def track(self, number):
        data = self._request("orders", params={"cdek_number": number})["entity"]
        if str(data.get("cdek_number", "")) != number or data.get("is_return"):
            return ""
        status = _latest(data.get("statuses"), ("date_time",)).get("code")
        if status in {"RECEIVED_AT_SHIPMENT_WAREHOUSE", "READY_FOR_SHIPMENT_IN_SENDER_CITY"}:
            return "shipped"
        if status in {"SENT_TO_TRANSIT_CITY", "ACCEPTED_AT_TRANSIT_WAREHOUSE",
                      "SENT_TO_RECIPIENT_CITY", "ACCEPTED_IN_RECIPIENT_CITY",
                      "ACCEPTED_AT_RECIPIENT_CITY_WAREHOUSE", "TAKEN_BY_COURIER",
                      "TAKEN_BY_TRANSPORTER_FROM_SENDER_CITY", "TAKEN_BY_TRANSPORTER_FROM_TRANSIT_CITY",
                      "ENTERED_TO_TRANSIT_WAREHOUSE", "ENTERED_TO_RECIPIENT_CITY_WAREHOUSE",
                      "ACCEPTED_IN_TRANSIT_CITY", "READY_FOR_SHIPMENT_IN_TRANSIT_CITY"}:
            return "transit"
        return {"ACCEPTED_AT_PICK_UP_POINT": "pickup", "DELIVERED": "delivered"}.get(status, "")


class _Rocket(_Remote):
    base = "https://xapi.ozon.ru/principal/v1/"
    oauth = "https://xapi.ozon.ru/principal-auth-api/connect/token"
    origin_var = "OZON_FROM_PLACE_ID"

    def offices(self, city):
        params = {"cityName": city, "pagination.size": 500}
        deadline = monotonic() + 12
        for _ in range(25):
            page = self._request("delivery/variants", params=params.copy())
            for office in page["data"] or []:
                if office.get("enabled") is False:
                    continue
                if office.get("objectTypeName") == "С" or office.get("deliveryType") == "PickPoint":
                    yield office["id"], office.get("address") or office.get("description")
            token = page.get("nextPageToken")
            if not token:
                return
            if token == params.get("pagination.token") or monotonic() > deadline:
                break
            params["pagination.token"] = token
        raise DeliveryError(_UNAVAILABLE)

    def quote(self, city, kind, address, packages):
        items = []
        for package in packages:
            # Ozon expects dimensions in millimetres. Weight stays in grams.
            mm = {k: v if k == "weight" else v * 10 for k, v in package.items()}
            items.append(dict(count=1, dimensions=mm, price=0, estimatedPrice=0,
                              isReturnAccompanyingDocument=False))
        data = self._request("delivery/calculate/information", payload={
            "fromPlaceId": self.origin, "destinationAddress": address,
            "recipientType": "NaturalPerson", "packages": items,
        })
        mode = "PickPoint" if kind == "pickup" else "Courier"
        for rate in data.get("deliveryInfos") or []:
            if rate.get("deliveryType") == mode:
                days = rate.get("deliveryTermInDays")
                return _result(rate.get("price"), days, days, address)
        raise DeliveryError(_NO_RATE)

    def track(self, number):
        data = self._request("tracking/bypostingnumber", params={"postingNumber": number})
        header = data.get("trackingHeader") or {}
        if str(header.get("postingNumber", number)) != number:
            return ""
        current = header.get("actualStatusCode") or data.get("actualStatusCode")
        if not current:
            event = _latest(data.get("items"), ("moment", "eventDate", "dateTime", "eventDateTime"))
            current = event.get("eventId") or event.get("actualStatusCode")
        return {
            "10": "shipped", "Sent": "shipped", "20": "transit", "Delivering": "transit",
            "40": "transit", "ArrivedToCity": "transit", "45": "pickup",
            "ReadyForPickup": "pickup", "90": "transit", "91": "transit",
            "92": "transit", "DeliveringToClient": "transit", "50": "delivered",
            "93": "delivered", "Delivered": "delivered",
        }.get(str(current), "")


class _Ozon(_Remote):
    base = "https://api-delivery.ozon.ru/v1/"
    oauth = "https://xapi.ozon.ru/oauth/token"
    json_auth = True
    scope = ["delivery-api.delivery", "delivery-api.delivery-point",
             "delivery-api.order", "delivery-api.posting"]

    @property
    def account(self):
        return hashlib.sha256(f"{self.client}:{self.origin}".encode()).hexdigest()

    def offices(self, city):
        from .shipping_sync import offices_in
        yield from offices_in(self.account, city)

    def pickup(self, city, code, parcels, phone):
        from .shipping_sync import office_details
        if not isinstance(phone, str) or not re.fullmatch(r"\+7[0-9]{10}", phone):
            raise DeliveryError("Укажите телефон получателя для расчёта Ozon Доставки.")
        address, shipment = office_details(self.account, city, code)
        if len(parcels) > 100:
            raise DeliveryError("Для Ozon Доставки разделите покупку на заказы до 100 устройств.")
        postings = []
        for index, parcel in enumerate(parcels, 1):
            amount = parcel.get("price")
            if type(amount) is not int or not 1 <= amount <= 500_000:
                raise DeliveryError(_NO_RATE)
            postings.append({
                "request_id": index, "shipment_method_id": shipment,
                "declared_value": {"amount": str(amount), "currency_code": "RUB"},
                "dimensions": {"weight_g": parcel["grams"], "length_mm": parcel["length_cm"] * 10,
                               "width_mm": parcel["width_cm"] * 10, "height_mm": parcel["height_cm"] * 10},
            })
        data = self._request("order/checkout", payload={
            "recipient": {"phone_number": phone}, "postings": postings,
            "delivery": {"delivery_point": {"delivery_point_id": int(code)}},
        })
        results = data.get("results")
        if not results or len(results) != len(postings):
            raise DeliveryError(_NO_RATE)
        total, days = Decimal(0), []
        for item in results:
            if item.get("error"):
                raise DeliveryError(_NO_RATE)
            rate = item.get("posting") or item
            for fee in (rate["estimated_delivery_cost"], rate.get("estimated_insurance_cost")):
                if fee is None:
                    continue
                amount = Decimal(str(fee["amount"]))
                if fee.get("currency_code", "RUB") != "RUB" or not amount.is_finite() or amount < 0:
                    raise DeliveryError(_NO_RATE)
                total += amount
            term = rate["estimated_delivery_days"]
            if type(term) is not int or not 0 <= term <= 365:
                raise DeliveryError(_NO_RATE)
            days.append(term)
        return _result(total, min(days), max(days), address)

    def track(self, number):
        numbers = {n.strip() for n in number.split(",")}
        if "" in numbers:
            raise DeliveryError("Проверьте номера отправлений.")
        data = self._request("posting/info", payload={"posting_numbers": sorted(numbers)})
        statuses = {str(row["posting_number"]): row.get("status")
                    for row in data.get("postings") or []}
        if statuses.keys() != numbers:
            return ""
        stages = {"shipped": "shipped", "in_transit": "transit", "delivering": "transit",
                  "ready_for_pickup": "pickup", "ready_for_issue": "pickup", "delivered": "delivered"}
        # Show a multi-parcel order as delivered only after every posting is delivered.
        route = ["", "shipped", "transit", "pickup", "delivered"]
        return min((stages.get(status, "") for status in statuses.values()), key=route.index)


class _Simulator:
    """Clearly marked fictional pickup locations and estimates for mock checkout."""

    def __init__(self, carrier):
        self.carrier = carrier

    def offices(self, city):
        ref = hashlib.sha256(city.casefold().encode()).hexdigest()[:12]
        for i in (1, 2):
            yield f"demo-{self.carrier}-{ref}-{i}", f"{city} · Учебный пункт №{i} (пример)"

    def quote(self, city, kind, address, packages):
        kg = (sum(p["weight"] for p in packages) + 999) // 1000
        return _result(200 + 50 * kg + (150 if kind == "courier" else 0), 2, 4, address, demo=True)

    def track(self, number):
        return ""


def _adapter(code):
    if not isinstance(code, str) or code not in _TITLES:
        raise DeliveryError("Выберите службу доставки.")
    if code == "ozon":
        client, secret, shipment = (os.getenv("OZON_DELIVERY_" + k, "").strip()
                                    for k in ("CLIENT_ID", "CLIENT_SECRET", "SHIPMENT_METHOD_ID"))
        if client or secret or shipment:
            if client and secret and (not shipment or re.fullmatch("[1-9][0-9]{0,17}", shipment)):
                return _Ozon(client, secret, int(shipment) if shipment else None)
            raise DeliveryError("Служба доставки временно недоступна.")
    cls = {"cdek": _Cdek, "ozon_rocket": _Rocket}.get(code)
    if cls:
        prefix = "CDEK" if cls is _Cdek else "OZON"
        client, secret, origin = (os.getenv(k, "").strip() for k in (
            prefix + "_CLIENT_ID", prefix + "_CLIENT_SECRET", cls.origin_var))
        if client or secret or origin:
            if client and secret and origin.isascii() and origin.isdigit() and len(origin) <= 18 and int(origin):
                return cls(client, secret, int(origin))
            raise DeliveryError("Служба доставки временно недоступна.")
    if code != "ozon_rocket" and os.getenv("EFIR_DELIVERY_DEMO", "1") == "1":
        return _Simulator(code)
    raise DeliveryError("Выберите другую службу доставки.")


def methods():
    available = []
    for code, title in _TITLES.items():
        try:
            adapter = _adapter(code)
        except DeliveryError:
            continue
        available.append(dict(code=code, title=title, live=isinstance(adapter, _Remote),
                              needs_phone=isinstance(adapter, _Ozon), courier=not isinstance(adapter, _Ozon)))
    return available


def _offices(adapter, city):
    points = {}
    for code, address in adapter.offices(city):
        if code and isinstance(address, str) and address.strip():
            points[str(code)] = " ".join(address.split())
    return points


@_safe
def offices(carrier, city):
    points = _offices(_adapter(carrier), _city(city))
    return [dict(code=code, address=address)
            for code, address in sorted(points.items(), key=lambda item: item[1].casefold())]


@_safe
def quote(carrier, city, kind, destination, parcels, *, phone=""):
    adapter = _adapter(carrier)
    city = _city(city)
    if not isinstance(parcels, (list, tuple)) or not parcels:
        raise DeliveryError("Добавьте товары в заказ.")
    packages = [_package(item) for item in parcels]
    if kind == "pickup":
        message = "Выберите пункт выдачи из списка."
        code = _text(destination, 128, message)
        if isinstance(adapter, _Ozon):
            return adapter.pickup(city, code, parcels, phone)
        address = _offices(adapter, city).get(code)
        if not address:
            raise DeliveryError(message)
    elif kind == "courier":
        if isinstance(adapter, _Ozon):
            raise DeliveryError("Выберите пункт выдачи Ozon.")
        message = "Укажите улицу и дом."
        street = _text(destination, 300, message)
        if len(street) < 3 or street.casefold() == city.casefold():
            raise DeliveryError(message)
        address = f"{city}, {street}"
    else:
        raise DeliveryError("Выберите способ получения.")
    return adapter.quote(city, kind, address, packages)


@_safe
def track(carrier, tracking_no):
    number = _text(tracking_no, 128, "Укажите номер отправления.")
    return _adapter(carrier).track(number)
