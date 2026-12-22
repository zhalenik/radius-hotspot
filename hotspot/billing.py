from calendar import monthrange
from django.db import transaction
from django.utils import timezone
from datetime import timedelta
from .models import Charge, Site, Acceptance, Company
from .access import current_policy

TRIAL_DAYS=14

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
    elif action in ('subscribe','renew') and doc and str(doc.pk)==version and s.plan and not s.plan.trial:
        if not s.until or s.until<today:
            charge(s,today)
        s.renew=action=='renew'
    else:raise ValueError('Проверьте условия и подтвердите оферту.')
    if doc:Acceptance.objects.create(user=user,policy=doc,action=f'{action}:{s.pk}:{s.plan_id}')
    s.save(update_fields=['until','renew'])

def charge(s,day):
    Charge.objects.get_or_create(reference=f'month:{s.pk}:{day}',defaults=dict(site=s,kind='Подписка',amount=s.plan.monthly))
    s.until=following(day)-timedelta(days=1)

def cycle(org):
    today=timezone.localdate()
    if not org.until:return today.replace(day=1)
    start=org.period
    while following(start)<=today and following(start)<=org.until:start=following(start)
    return start

def allowed(org,today=None):
    if not org.plan:return False
    today=today or timezone.localdate()
    if org.plan.trial:
        return bool(org.until and org.period<=today<=org.until<org.period+timedelta(days=TRIAL_DAYS))
    if org.until:return org.until>=today
    return not org.plan.archived and org.plan.monthly==0

def usage(org):
    qs=Site.objects.filter(network__company=org,virtual=False)
    sent=Charge.objects.filter(company=org,kind='SMS',when__date__gte=cycle(org))
    if org.quota_reset:sent=sent.filter(when__gte=org.quota_reset)
    return dict(hotspots=org.networks.filter(mode='hotspot').count(),protected=org.networks.filter(mode='private').count(),
        points=qs.count(),mesh=qs.filter(role='ap').exists(),sms=sent.count())

def limits(org,plan=None,network=None,point=False,ap=False):
    if plan is None:
        if not allowed(org):raise ValueError('Выберите действующий тариф.')
        plan=org.plan
    used=usage(org)
    check_limits(plan,used,network,point,ap)
    if network or point or ap:
        from .models import Purchase
        scheduled=Purchase.objects.filter(company=org,deferred=True,paid__isnull=False,activated=None,cancelled=None).select_related('plan').first()
        if scheduled:check_limits(scheduled.plan,used,network,point,ap)

def check_limits(plan,used,network=None,point=False,ap=False):
    if used['hotspots']+(network=='hotspot')>plan.hotspots or used['protected']+(network=='private')>plan.protected:
        raise ValueError('Достигнут лимит сетей этого типа.')
    if used['points']+point>plan.point_limit:raise ValueError('Достигнут лимит точек.')
    if (used['mesh'] or ap) and not plan.mesh:raise ValueError('Тариф не поддерживает режим Mesh.')

@transaction.atomic
def reserve_sms(company_id,reference,site):
    org=Company.objects.select_for_update().get(pk=company_id)
    if not allowed(org):raise ValueError('Подписка неактивна.')
    plan=org.plan
    if plan.sms_limit and usage(org)['sms']>=plan.sms_limit:raise ValueError('Пакет SMS исчерпан.')
    # SMS are part of the tariff. Track sends for quota and itemisation only.
    return Charge.objects.create(site=site,company=org,reference=reference,kind='SMS',amount=0)

def release_sms(reservation):
    Charge.objects.filter(pk=reservation.pk,kind='SMS').delete()

def renewals():
    from .subscriptions import renew_due
    renew_due()
    today=timezone.localdate()
    for pk in Site.objects.filter(network=None,renew=True,until__lt=today,plan__isnull=False,active=True).values_list('pk',flat=True):
        with transaction.atomic():
            s=Site.objects.select_for_update().get(pk=pk)
            if s.renew and s.active and s.plan and not s.plan.trial and s.until and s.until<today:
                charge(s,today)
                s.save(update_fields=['until'])
