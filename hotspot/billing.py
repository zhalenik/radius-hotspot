from calendar import monthrange
from django.db import transaction
from django.utils import timezone
from datetime import timedelta
from .models import Charge, Site, Acceptance, Company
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

def cycle(org):
    today=timezone.localdate()
    return org.period if org.until and org.until>=today else today.replace(day=1)

def allowed(org):
    if not org.plan:return False
    if org.until:return org.until>=timezone.localdate()
    return not org.plan.archived and org.plan.monthly==0

def usage(org):
    qs=Site.objects.filter(network__company=org,virtual=False)
    return dict(hotspots=org.networks.filter(mode='hotspot').count(),protected=org.networks.filter(mode='private').count(),
        points=qs.count(),mesh=qs.filter(role='ap').exists(),sms=Charge.objects.filter(company=org,kind='SMS',when__date__gte=cycle(org)).count())

def limits(org,plan=None,network=None,point=False,ap=False):
    if plan is None:
        if not allowed(org):raise ValueError('Выберите действующий тариф.')
        plan=org.plan
    used=usage(org)
    if used['hotspots']+(network=='hotspot')>plan.hotspots or used['protected']+(network=='private')>plan.protected:
        raise ValueError('Достигнут лимит сетей этого типа.')
    if used['points']+point>plan.point_limit:raise ValueError('Достигнут лимит точек.')
    if (used['mesh'] or ap) and not plan.mesh:raise ValueError('Тариф не поддерживает проводные точки Mesh.')

@transaction.atomic
def reserve_sms(company_id,reference,site):
    org=Company.objects.select_for_update().get(pk=company_id)
    if not allowed(org):raise ValueError('Подписка неактивна.')
    plan=org.plan
    if plan.sms_limit and usage(org)['sms']>=plan.sms_limit:raise ValueError('Пакет SMS исчерпан.')
    if org.balance<plan.sms:raise ValueError('Недостаточно средств на SMS.')
    org.balance-=plan.sms
    org.save(update_fields=['balance'])
    return Charge.objects.create(site=site,company=org,reference=reference,kind='SMS',amount=plan.sms)

@transaction.atomic
def refund(reservation):
    org=Company.objects.select_for_update().get(pk=reservation.company_id)
    if Charge.objects.filter(pk=reservation.pk).delete()[0]:
        org.balance+=reservation.amount
        org.save(update_fields=['balance'])

def renewals():
    from .subscriptions import pay
    today=timezone.localdate()
    for pk in Company.objects.filter(renew=True,until__lt=today).values_list('pk',flat=True):
        with transaction.atomic():
            org=Company.objects.select_for_update().get(pk=pk)
            if not org.renew or org.until>=today:continue
            if not org.plan or org.plan.archived:org.renew=False
            elif org.balance>=org.plan.monthly:pay(org,org.plan,today)
            org.save()

    today=timezone.localdate()
    for pk in Site.objects.filter(network=None,renew=True,until__lt=today,plan__isnull=False,active=True).values_list('pk',flat=True):
        with transaction.atomic():
            s=Site.objects.select_for_update().get(pk=pk)
            if s.renew and s.active and s.plan and s.until and s.until<today:
                charge(s,today)
                s.save(update_fields=['until'])
