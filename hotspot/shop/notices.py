"""Database-backed manager alerts and automatic shipment updates."""

from datetime import timedelta
import re
import time

from django.conf import settings
from django.core.mail import EmailMessage
from django.core.validators import validate_email
from django.db import close_old_connections, transaction
from django.utils import timezone

from .. import channels, shipping
from ..access import phone
from ..models import Account, ServiceConfig
from ..operations import smtp
from . import push
from .core import ROUTE, track_update
from .models import Order, OrderNotice


_CHANNELS = ("push", "email", "sms")
_CHECK_INTERVAL = timedelta(minutes=30)
_LEASE = timedelta(minutes=5)
_MAX_ATTEMPTS = 4


def _payload(event):
    # No customer details or free-form messages on a lock screen.
    if event.stage in Order.Stage.values:
        body = Order.Stage(event.stage).label
    elif event.title in ("Вопрос о доставке", "Возврат товара"):
        body = event.title
    else:
        body = "Сообщение покупателя"
    return {"id": event.order_id, "title": f"Эфир · Заказ №{event.order_id:06d}", "body": body}


def _email(role, payload):
    address = role.user.email
    validate_email(address)
    config = ServiceConfig.objects.filter(pk=1).first() or ServiceConfig()
    link = f"https://{settings.PUBLIC_HOST}/desk/fulfillment/?open={payload['id']}"
    with smtp(config) as connection:
        mail = EmailMessage(payload["title"], f"{payload['body']}\n\n{link}", config.sender,
                            [address], connection=connection)
        return mail.send() == 1


def _sms(role, payload):
    number = Account.objects.filter(user=role.user).values_list("mobile", flat=True).first()
    if not settings.SMS or not number:
        return False
    number = phone(number)
    # The system SMS endpoint requires a numeric reference. Never issue a login challenge.
    template = f"{payload['title']} · {payload['body']}. Сообщение №{{code}}"
    response = channels.post("codes/sms", {"phone": number, "template": template},
                             channels.service_token())
    if response.status_code != 200:
        return False
    code = response.json()
    return isinstance(code, str) and bool(re.fullmatch(r"[0-9]{6}", code))


@transaction.atomic
def _claim_notice():
    now = timezone.now()
    # Claim and commit before any network call. The lease recovers abandoned tasks.
    row = OrderNotice.objects.select_for_update(skip_locked=True).filter(
        delivered=None, due__lte=now
    ).order_by("due", "pk").first()
    if not row:
        return
    if row.attempts >= _MAX_ATTEMPTS:
        row.due = None
    else:
        row.attempts += 1
        row.due = now + _LEASE
    row.save(update_fields=["attempts", "due"])
    return row


def deliver_next():
    notice = _claim_notice()
    if not notice:
        return False
    if not notice.due:
        return True
    pending = OrderNotice.objects.filter(pk=notice.pk, due=notice.due,
                                         attempts=notice.attempts, delivered=None)
    channel = notice.channel
    enabled = None
    if channel in _CHANNELS:
        enabled = pending.select_related("manager__user", "event").filter(
            manager__enabled=True, manager__user__is_active=True, **{f"manager__{channel}": True}
        ).first()
    if enabled is None:
        pending.delete()
        return True
    try:
        send = {"email": _email, "sms": _sms, "push": push.send}[channel]
        success = send(enabled.manager, _payload(enabled.event))
    except Exception as exc:
        # Provider exception text can include a push endpoint, credentials or a phone.
        print("order alert", channel, type(exc).__name__, flush=True)
        success = False
    if success:
        pending.update(delivered=timezone.now(), due=None)
    else:
        retry = (timezone.now() + timedelta(minutes=3 ** (notice.attempts - 1))
                 if notice.attempts < _MAX_ATTEMPTS else None)
        pending.update(due=retry)
    return True


@transaction.atomic
def _claim_shipment():
    now = timezone.now()
    order = Order.objects.select_for_update(skip_locked=True).filter(
        stage__in=ROUTE[:-1], demo_delivery=False, next_check__lte=now
    ).exclude(tracking="").order_by("next_check", "pk").first()
    if order:
        order.next_check = now + _CHECK_INTERVAL
        order.save(update_fields=["next_check"])
    return order


def track_next():
    order = _claim_shipment()
    if not order:
        return False
    try:
        stage = shipping.track(order.carrier, order.tracking)
    except shipping.DeliveryError:
        stage = ""
    with transaction.atomic():
        current = Order.objects.select_for_update().filter(
            pk=order.pk, tracking=order.tracking, next_check=order.next_check,
            stage__in=ROUTE[:-1], demo_delivery=False,
        ).first()
        if current:
            current.track_issue = stage not in ROUTE
            current.tracked = timezone.now()
            current.save(update_fields=["track_issue", "tracked"])
            if not current.track_issue:
                track_update(current.pk, current.tracking, stage)
    return True


def notification_loop():
    while True:
        try:
            close_old_connections()
            worked = deliver_next()
            tracked = track_next()
            if worked or tracked:
                continue
        except Exception as exc:
            print("order worker", type(exc).__name__, flush=True)
        time.sleep(5)
