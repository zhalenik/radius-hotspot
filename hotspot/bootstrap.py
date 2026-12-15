import os
from .models import Retention,Plan,User,Policy,Site,Customer
from django.conf import settings
from django.db import transaction
from .access import phone
@transaction.atomic
def seed():
    e=os.environ
    Retention.objects.get_or_create(pk=1,defaults={'pilot':settings.PILOT})
    if not User.objects.filter(is_superuser=True).exists():
        User.objects.create_superuser(e['ADMIN_USER'],'',e['ADMIN_PASSWORD'])
    p,_=Plan.objects.get_or_create(title='Домашняя лаборатория',defaults={'conditions':'Пилот без реальных платежей.'})
    if not Policy.objects.exists():
        Policy.objects.create(name='Пилот 1',published=True,
            privacy='Закрытое испытание на тестовых данных. Номер, параметры устройства и время сеанса нужны для входа и проверки учёта. Не используйте личный номер.',
            consent='Согласен на обработку тестовых данных для подключения к демонстрационной сети.',
            offer='Демонстрационный режим. Расчёты условные, деньги не списываются.')
    if settings.PILOT_NAS:
        s,_=Site.objects.get_or_create(nas=settings.PILOT_NAS,defaults={'key':e['PILOT_SITE'],'label':'Эфир · Лаборатория','source':e['NAS_SOURCE'],'plan':p})
        if settings.PILOT:Customer.objects.get_or_create(site=s,phone=phone(e['TEST_PHONE']),defaults={'pilot':True})
