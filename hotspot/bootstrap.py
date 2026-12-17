import os
from .models import Retention,Plan,User,Policy,Site,Customer
from django.conf import settings
from django.db import transaction
from .access import phone
@transaction.atomic
def seed():
    e=os.environ
    from .models import ServiceConfig
    ServiceConfig.objects.get_or_create(pk=1)
    Retention.objects.get_or_create(pk=1,defaults={'pilot':settings.PILOT})
    if not User.objects.filter(is_superuser=True).exists():
        User.objects.create_superuser(e['ADMIN_USER'],'',e['ADMIN_PASSWORD'])
    p,_=Plan.objects.get_or_create(title='Старт',defaults={'conditions':'Включены гостевой Wi-Fi, конструктор и отчёты. Оплата пока не подключена.'})
    if not Policy.objects.exists():
        Policy.objects.create(name='Черновик',published=False,
            privacy='Заполните данные оператора, цели, основания, сроки и контакты до публикации.',
            consent='Укажите цели и условия согласия до публикации.',
            offer='Добавьте условия обслуживания, оплаты и отмены.')
    if settings.PILOT_NAS:
        s,_=Site.objects.get_or_create(nas=settings.PILOT_NAS,defaults={'key':e['PILOT_SITE'],'label':'Эфир','source':e.get('NAS_SOURCE') or None,'plan':p})
        if settings.PILOT:Customer.objects.get_or_create(site=s,phone=phone(e['TEST_PHONE']),defaults={'pilot':True})
