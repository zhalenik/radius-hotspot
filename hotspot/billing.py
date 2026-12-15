from calendar import monthrange
from django.db import transaction
from django.utils import timezone
from datetime import timedelta
from .models import Charge, Site, Acceptance
from .access import current_policy

def following(d):
    y,m=divmod(d.year*12+d.month,12)
    return d.replace(year=y,month=m+1,day=min(d.day,monthrange(y,m+1)[1]))

@transaction.atomic
def billing(site,user,action,version):
    s=Site.objects.select_for_update().get(pk=site.pk)
    if not user.is_superuser and s.owner_id!=user.id:raise ValueError('Нет доступа.')
    today=timezone.localdate()
    doc=current_policy()
    if action=='cancel':
        s.renew=False
    elif action in ('subscribe','renew') and doc and str(doc.pk)==version and s.plan:
        if not s.until or s.until<today:
            charge(s,today)
        s.renew=action=='renew'
    else:raise ValueError('Проверьте условия и подтвердите оферту.')
    if doc:Acceptance.objects.create(user=user,policy=doc,action=f'{action}:{s.pk}:{s.plan_id}')
    s.save(update_fields=['until','renew'])

def charge(s,day):
    Charge.objects.get_or_create(reference=f'month:{s.pk}:{day}',defaults=dict(site=s,kind='Подписка',amount=s.plan.monthly))
    s.until=following(day)-timedelta(days=1)

def renewals():
    today=timezone.localdate()
    for pk in Site.objects.filter(renew=True,until__lt=today,plan__isnull=False,active=True).values_list('pk',flat=True):
        with transaction.atomic():
            s=Site.objects.select_for_update().get(pk=pk)
            if s.renew and s.active and s.plan and s.until and s.until<today:
                charge(s,today)
                s.save(update_fields=['until'])
