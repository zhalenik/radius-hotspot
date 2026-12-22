"""VAPID key ownership, subscription validation and Web Push transport."""

import base64
import json
import re
from urllib.parse import urlsplit

import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.conf import settings
from django.db import IntegrityError, transaction
from py_vapid import Vapid
from pywebpush import WebPushException, webpush

from ..channels import vault
from .models import OrderManager, PushDevice, PushKey


# Treat subscription URLs as untrusted input at registration and again before sending.
_TARGETS = {
    "fcm.googleapis.com": r"/(?:fcm/send|wp)/[A-Za-z0-9_=:.-]+",
    "updates.push.services.mozilla.com": r"/(?:wpush/v[12]|push)/[A-Za-z0-9_=:.-]+",
    "web.push.apple.com": r"/[A-Za-z0-9_=:.-]+",
}
_WNS = re.compile(r"wns[0-9]*-[a-z0-9-]{1,48}\.notify\.windows\.com")
_BAD = "Проверьте подписку на уведомления в браузере."


def _endpoint(value):
    if (not isinstance(value, str) or not 1 <= len(value) <= 1600
            or not value.isascii() or not value.isprintable()
            or not value.startswith("https://") or "#" in value):
        raise ValueError(_BAD)
    url = urlsplit(value)
    if _WNS.fullmatch(url.netloc):
        if url.path == "/w/" and re.fullmatch(r"token=[a-zA-Z0-9+/%_.~=-]+", url.query):
            return value
    elif (url.netloc in _TARGETS and "?" not in value
          and re.fullmatch(_TARGETS[url.netloc], url.path)
          and url.path.split("/")[-1] not in (".", "..")):
        return value
    raise ValueError(_BAD)


def _urlsafe(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _keys(data):
    if not isinstance(data, dict):
        raise ValueError(_BAD)
    clean = {}
    for name, length in (("p256dh", 65), ("auth", 16)):
        field = data.get(name)
        if not isinstance(field, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{20,88}={0,2}", field):
            raise ValueError(_BAD)
        raw = base64.urlsafe_b64decode(field + "=" * (-len(field) % 4))
        if len(raw) != length:
            raise ValueError(_BAD)
        if name == "p256dh":
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
        clean[name] = _urlsafe(raw)
    return clean


def _generate_key():
    key = ec.generate_private_key(ec.SECP256R1())
    data = key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())
    return vault().encrypt(data)


def _private_key():
    row, _ = PushKey.objects.get_or_create(pk=1, defaults={"private": _generate_key})
    return serialization.load_der_private_key(vault().decrypt(bytes(row.private)), password=None)


def public_key():
    data = _private_key().public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return _urlsafe(data)


@transaction.atomic
def subscribe(role, data):
    if not isinstance(data, dict):
        raise ValueError(_BAD)
    endpoint = _endpoint(data.get("endpoint"))
    keys = _keys(data.get("keys"))
    current = OrderManager.objects.select_for_update().filter(
        pk=role.pk, enabled=True, user__is_active=True
    ).first()
    if not current:
        raise ValueError(_BAD)
    if current.devices.exclude(endpoint=endpoint).count() >= 8:
        raise ValueError("Можно подключить до восьми устройств.")
    sealed = vault().encrypt(json.dumps(keys).encode()).decode("ascii")
    try:
        # Never transfer a different user's subscription by guessing the endpoint.
        PushDevice.objects.update_or_create(
            manager=current, endpoint=endpoint, defaults={"keys": {"sealed": sealed}}
        )
    except IntegrityError:
        raise ValueError(_BAD) from None
    current.push = role.push = True
    current.save(update_fields=["push"])


@transaction.atomic
def unsubscribe(role, endpoint, *, expected_keys=None):
    endpoint = _endpoint(endpoint)
    current = OrderManager.objects.select_for_update().filter(pk=role.pk).first()
    if not current:
        raise ValueError(_BAD)
    rows = current.devices.filter(endpoint=endpoint)
    if expected_keys is not None:
        rows = rows.filter(keys=expected_keys)
    rows.delete()
    role.push = current.push = current.enabled and current.devices.exists()
    current.save(update_fields=["push"])


class _PushSession(requests.Session):
    def post(self, url, **kwargs):
        kwargs["allow_redirects"] = False
        return super().post(_endpoint(url), **kwargs)


def _send_one(device, private_key, payload, session):
    endpoint = _endpoint(device.endpoint)
    keys = json.loads(vault().decrypt(device.keys["sealed"].encode("ascii")))
    headers = {"X-WNS-Type": "wns/raw"} if _WNS.fullmatch(urlsplit(endpoint).netloc) else {}
    try:
        response = webpush(
            subscription_info={"endpoint": endpoint, "keys": _keys(keys)},
            data=json.dumps(payload, ensure_ascii=False),
            vapid_private_key=private_key, vapid_claims={"sub": f"https://{settings.PUBLIC_HOST}"},
            requests_session=session, timeout=8, ttl=1800, headers=headers,
        )
        return response.status_code in (200, 201, 202)
    except WebPushException as exc:
        if exc.response is None or exc.response.status_code not in (404, 410):
            raise
        unsubscribe(device.manager, endpoint, expected_keys=device.keys)
        return False


def send(role, payload):
    """Retry a notice only if none of the manager's devices accepted it."""
    private_key = Vapid(private_key=_private_key())
    sent = False
    with _PushSession() as session:
        session.trust_env = False
        for device in role.devices.all():
            if not role.devices.filter(pk=device.pk, manager__enabled=True, manager__push=True,
                                       manager__user__is_active=True, keys=device.keys).exists():
                continue
            try:
                accepted = _send_one(device, private_key, payload, session)
            except (WebPushException, requests.RequestException, ValueError):
                continue
            sent = sent or accepted
    return sent
