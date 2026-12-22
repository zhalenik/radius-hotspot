"""Refresh the merchant's Ozon pickup directory outside checkout requests."""

import logging
import re
from datetime import timedelta
from time import sleep

from django.db import DatabaseError, close_old_connections, models
from django.utils import timezone

from . import shipping


class OfficeCache(models.Model):
    account = models.CharField(max_length=64)
    code = models.PositiveBigIntegerField()
    shipment = models.PositiveBigIntegerField()
    address = models.TextField()
    city = models.TextField()
    checked = models.DateTimeField()
    seen = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=("account", "code"), name="unique_ozon_office")]


def _norm(city):
    city = " ".join(city.split()).casefold().replace("ё", "е")
    return re.sub(r"^(?:(?:город|г|поселок|село)\s+|г\.\s*)", "", city).strip()


def _cities(info):
    # Full addresses vary in the number of segments before the city.
    parts = [info.get("city_name") or "", *info["full_address"].split(",")]
    return "|" + "|".join(filter(None, map(_norm, parts))) + "|"


def _available(account, city):
    city = _norm(city)
    if not city or "|" in city:
        raise shipping.DeliveryError("Укажите город доставки.")
    return OfficeCache.objects.filter(
        account=account, city__contains=f"|{city}|", seen__gte=timezone.now() - timedelta(days=3))


def offices_in(account, city):
    try:
        rows = list(_available(account, city).values_list("code", "address"))
        if not rows and not OfficeCache.objects.filter(
                account=account, seen__gte=timezone.now() - timedelta(days=3)).exists():
            raise shipping.DeliveryError("Справочник Ozon обновляется. Попробуйте позже.")
        return rows
    except DatabaseError:
        raise shipping.DeliveryError("Справочник Ozon временно недоступен.") from None


def office_details(account, city, code):
    if re.fullmatch(r"[1-9][0-9]{0,17}", code):
        try:
            row = _available(account, city).filter(code=int(code)).values_list("address", "shipment").first()
            if row:
                return row
        except DatabaseError:
            raise shipping.DeliveryError("Справочник Ozon временно недоступен.") from None
    raise shipping.DeliveryError("Выберите пункт выдачи Ozon из списка.")


def _id(value):
    if not re.fullmatch("[1-9][0-9]{0,17}", str(value)):
        raise shipping.DeliveryError("Проверьте данные справочника Ozon.")
    return int(value)


def _refresh(api, entries, started, pause):
    account = api.account
    recent = set(OfficeCache.objects.filter(
        account=account, code__in=entries, checked__gte=started - timedelta(days=7)
    ).values_list("code", "shipment"))
    pending = [code for code, method in entries.items() if (code, method) not in recent]
    if recent:
        OfficeCache.objects.filter(account=account, code__in=[code for code, _ in recent]).update(seen=started)
    for i in range(0, len(pending), 100):
        ids = pending[i:i + 100]
        pause(0.35)
        details = api._request("delivery-point/info", payload={"delivery_point_ids": ids})
        rows = {}
        for info in details["delivery_points"]:
            code = _id(info["delivery_point_id"])
            if code not in ids or not info.get("full_address"):
                continue
            rows[code] = OfficeCache(
                account=account, code=code, shipment=entries[code], address=info["full_address"],
                city=_cities(info), checked=started, seen=started)
        if len(rows) != len(ids):
            raise shipping.DeliveryError("Получен неполный справочник Ozon.")
        OfficeCache.objects.bulk_create(
            list(rows.values()), update_conflicts=True, unique_fields=("account", "code"),
            update_fields=("address", "city", "shipment", "checked", "seen"))


@shipping._safe
def sync_once(api, pause=sleep):
    started = timezone.now()
    cursor, cursors = None, set()
    count = 0
    while True:
        data = api._request("delivery-point/list", payload={
            "pagination": {"cursor": cursor, "limit": 100}})
        entries = {}
        for point in data["delivery_points"]:
            ids = {_id(x) for x in point["shipment_method_ids"] or []}
            if api.origin:
                ids &= {api.origin}
            if len(ids) == 1:
                entries[_id(point["delivery_point_id"])] = ids.pop()
        _refresh(api, entries, started, pause)
        count += len(entries)
        cursor = data.get("next_cursor")
        if not cursor:
            break
        if cursor in cursors or len(cursors) >= 5000:
            raise shipping.DeliveryError("Не удалось дочитать справочник Ozon.")
        cursors.add(cursor)
        pause(0.35)
    if not count:
        raise shipping.DeliveryError("Проверьте метод отгрузки Ozon.")
    # Never remove the previous directory after a partial refresh.
    OfficeCache.objects.filter(account=api.account, seen__lt=started).delete()
    return count


def sync_loop():
    try:
        api = shipping._adapter("ozon")
    except shipping.DeliveryError:
        return
    if not isinstance(api, shipping._Ozon):
        return
    logger = logging.getLogger(__name__)
    while True:
        close_old_connections()
        try:
            count = sync_once(api)
        except (shipping.DeliveryError, DatabaseError):
            logger.warning("Ozon delivery directory refresh failed. Check API access and shipment method.")
            delay = 1800
        else:
            logger.info("Ozon delivery directory refreshed (%d entries).", count)
            delay = 86400
        finally:
            close_old_connections()
        sleep(delay)
