from datetime import timedelta
import secrets

from django.db import transaction
from django.utils import timezone
from django.conf import settings
from django.core.exceptions import PermissionDenied

from ..models import Account,Challenge
from ..access import phone, request_code
from .models import ManagerInvite,OrderManager,OrderNotice


def manager(user):
    return user.is_authenticated and user.is_active and (
        user.is_superuser or OrderManager.objects.filter(user=user,enabled=True).exists())


def pending_manager(mobile):
    return ManagerInvite.objects.filter(mobile=mobile,accepted=None,expires__gt=timezone.now()).exists()


@transaction.atomic
def accept_manager(user):
    mobile=Account.objects.filter(user=user).values_list('mobile',flat=True).first()
    invite=ManagerInvite.objects.select_for_update().filter(mobile=mobile,accepted=None,expires__gt=timezone.now()).first()
    if not invite:return False
    OrderManager.objects.update_or_create(user=user,defaults={'enabled':True})
    invite.accepted=timezone.now()
    invite.save(update_fields=['accepted'])
    return True


@transaction.atomic
def team_action(user,post):
    if not user.is_superuser:raise PermissionDenied
    action=post.get('action')
    if action=='invite':
        mobile=phone(post.get('mobile',''))
        if Account.objects.filter(mobile=mobile,user__is_superuser=True).exists() or OrderManager.objects.filter(user__account__mobile=mobile,enabled=True).exists():
            raise ValueError('У этого сотрудника уже есть доступ.')
        if pending_manager(mobile):raise ValueError('Приглашение уже отправлено.')
        text='Эфир · Менеджер заказов. Войдите или зарегистрируйтесь по этому номеру на https://'+settings.PUBLIC_HOST+'/login/ · Приглашение № {code}'
        challenge=request_code(mobile,'invite:manager:'+secrets.token_hex(10),str(user.pk),custom=text)
        Challenge.objects.filter(key=challenge).update(used=True,proof='')
        ManagerInvite.objects.update_or_create(mobile=mobile,defaults={'inviter':user,'accepted':None,
                                            'created':timezone.now(),'expires':timezone.now()+timedelta(days=7)})
        return 'Приглашение отправлено. Срок действия — 7 дней.'
    if action=='revoke':
        role=OrderManager.objects.select_for_update().filter(pk=int(post.get('id',0)),user__is_superuser=False).first()
        if not role:raise ValueError('Сотрудник не найден.')
        role.enabled=role.push=role.email=role.sms=False
        role.save()
        role.devices.all().delete()
        OrderNotice.objects.filter(manager=role,delivered=None).delete()
        return 'Доступ отозван.'
    if action=='withdraw':
        ManagerInvite.objects.filter(pk=int(post.get('id',0)),accepted=None).delete()
        return 'Приглашение отозвано.'
    raise PermissionDenied
