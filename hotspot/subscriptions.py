from datetime import timedelta
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.core.paginator import Paginator
from django.views.decorators.cache import never_cache
from django.shortcuts import render,redirect,get_object_or_404
from django.utils import timezone
from .models import Company,Plan,Charge,Acceptance,Purchase
from .access import current_policy
from .billing import allowed,following,usage,limits,cycle,check_limits

DAY=timedelta(days=1)

def next_period(org):
    if not allowed(org):return None
    return org.until+DAY if org.until else following(cycle(org))

def scheduled(org):
    return Purchase.objects.filter(company=org,paid__isnull=False,cancelled=None,plan__trial=False,
        deferred=True,activated=None).select_related('plan').first()

def order(org,plan,deferred=False,auto=False):
    if plan.trial or plan.archived or (plan.promo and org.plan_id!=plan.pk):raise ValueError('Тариф недоступен.')
    if scheduled(org):raise ValueError('Смена тарифа уже запланирована.')
    pending=Purchase.objects.filter(company=org,paid=None,cancelled=None).first()
    if pending:
        if pending.plan_id==plan.pk and pending.deferred==deferred and pending.auto==auto:return pending
        raise ValueError('Завершите или отмените предыдущий заказ.')
    today=timezone.localdate()
    same=org.plan_id==plan.pk and allowed(org)
    start=next_period(org) if same or deferred else today
    if not start:raise ValueError('Текущий период уже завершён. Выберите подключение сейчас.')
    if same and start>following(today):raise ValueError('Следующий месяц уже оплачен.')
    bill=Purchase.objects.create(company=org,plan=plan,amount=plan.monthly,start=start,end=following(start)-DAY,
                                  deferred=deferred,auto=auto)
    if not bill.amount:settle(bill.pk)
    return bill

def activate(org,bill,now):
    if bill.plan.trial:raise ValueError('Пробный период доступен только при регистрации.')
    if org.plan_id!=bill.plan_id or not allowed(org):
        org.period=bill.start
        org.quota_reset=now if not bill.deferred else None
    org.plan=bill.plan
    org.until=bill.end if bill.amount else None
    org.renew=bill.auto and bool(bill.amount) and not bill.plan.archived
    org.ending=False
    org.save(update_fields=['plan','period','until','renew','ending','quota_reset'])
    bill.activated=now
    bill.save(update_fields=['activated'])

@transaction.atomic
def settle(purchase_id):
    cid=Purchase.objects.values_list('company_id',flat=True).get(pk=purchase_id)
    org=Company.objects.select_for_update().get(pk=cid)
    bill=Purchase.objects.select_for_update().get(pk=purchase_id)
    if bill.paid or bill.cancelled:return False
    plan=bill.plan
    if plan.trial or plan.archived or (plan.promo and org.plan_id!=plan.pk):raise ValueError('Этот тариф недоступен для подключения.')
    if scheduled(org):raise ValueError('Смена тарифа уже запланирована.')
    limits(org,plan)
    today=timezone.localdate()
    if bill.deferred:
        if allowed(org) and (bill.start>today or org.until) and next_period(org)!=bill.start:
            raise ValueError('Период подписки изменился. Оформите новый заказ.')
        bill.start=max(today,bill.start)
    elif plan.pk==org.plan_id and allowed(org):
        bill.start=next_period(org)
    else:bill.start=today
    bill.end=following(bill.start)-DAY
    bill.paid=timezone.now()
    bill.save(update_fields=['start','end','paid'])
    if bill.deferred and bill.start>today:
        org.renew=False
        org.save(update_fields=['renew'])
    else:activate(org,bill,bill.paid)
    Charge.objects.create(company=org,amount=bill.amount,kind='Тариф · '+plan.title[:30],reference='purchase:'+str(bill.pk))
    return True

def renew_due():
    today=timezone.localdate()
    due=Purchase.objects.filter(deferred=True,activated=None,paid__isnull=False,cancelled=None,start__lte=today,plan__trial=False)
    for cid in due.values_list('company_id',flat=True):
        with transaction.atomic():
            org=Company.objects.select_for_update().get(pk=cid)
            bill=due.select_for_update().filter(company=org).first()
            if bill:activate(org,bill,timezone.now())
    for pk in Company.objects.filter(renew=True,until__lte=today+3*DAY).values_list('pk',flat=True):
        with transaction.atomic():
            org=Company.objects.select_for_update().get(pk=pk)
            if not org.renew or not org.until or org.until>today+3*DAY:continue
            if not org.plan or org.plan.trial or org.plan.archived or org.ending or scheduled(org):
                org.renew=False
                org.save(update_fields=['renew'])
                continue
            if Purchase.objects.filter(company=org,paid=None,cancelled=None).exists():continue
            if org.plan.monthly or org.until<today:
                try:
                    limits(org,org.plan)
                    order(org,org.plan,auto=True)
                except ValueError:continue

@transaction.atomic
def apply(company,user,p):
    org=get_object_or_404(Company.objects.select_for_update(),pk=company.pk,admins=user)
    action=p.get('action')
    if action=='cancel':
        bill=get_object_or_404(Purchase,company=org,pk=int(p.get('order','0')),paid=None,cancelled=None)
        bill.cancelled=timezone.now()
        bill.save(update_fields=['cancelled'])
        if bill.auto and bill.plan_id==org.plan_id:
            org.renew=False
            org.save(update_fields=['renew'])
        return 'Заказ отменён.'
    if action in ('stop','repeat'):
        if not allowed(org) or scheduled(org):raise ValueError('Проверьте текущий тариф.')
        if org.plan.trial:raise ValueError('Пробный период завершится автоматически.')
        if p.get('current') and p['current']!=str(org.plan_id):raise ValueError('Тариф изменился. Обновите страницу.')
        if action=='repeat':
            if org.plan.archived:raise ValueError('Тариф недоступен для продления.')
            org.renew=bool(org.plan.monthly)
            org.ending=False
            if not org.plan.monthly:org.until=None
        else:
            org.until=next_period(org)-DAY
            org.renew=False
            org.ending=True
            Purchase.objects.filter(company=org,paid=None,cancelled=None).update(cancelled=timezone.now())
        org.save(update_fields=['ending','until','renew'])
        return 'Подписка действует по '+org.until.strftime('%d.%m.%Y')+'.' if org.ending else 'Подписка возобновлена.'
    if action not in ('choose','renew'):raise ValueError('Проверьте выбранное действие.')
    plan=get_object_or_404(Plan,pk=int(p.get('plan','0')),archived=False,promo=False,trial=False) if action=='choose' else org.plan
    if plan and plan.trial:raise ValueError('Пробный период доступен только при регистрации.')
    if not plan or plan.archived:raise ValueError('Тариф в архиве. Выберите действующий тариф.')
    if action=='choose' and plan.pk==org.plan_id and allowed(org):raise ValueError('Этот тариф уже подключён.')
    policy=current_policy()
    if not policy or not p.get('offer') or p.get('version')!=str(policy.pk):raise ValueError('Примите действующую оферту.')
    if p.get('start','now') not in ('now','later'):raise ValueError('Укажите дату подключения.')
    if 'current' in p and (p['current']!=str(org.plan_id or '') or p.get('price')!=str(plan.monthly)):
        raise ValueError('Условия изменились. Проверьте сумму и дату подключения.')
    deferred=p.get('start')=='later'
    if deferred and 'date' in p and p['date']!=str(next_period(org)):raise ValueError('Период изменился. Проверьте дату подключения.')
    limits(org,plan)
    bill=order(org,plan,deferred,auto=bool(plan.monthly and (p.get('auto') or action=='renew' and org.renew)))
    Acceptance.objects.get_or_create(user=user,policy=policy,action=f'purchase:{bill.pk}:plan:{plan.pk}')
    if bill.amount:return ''
    return 'Смена тарифа запланирована на '+bill.start.strftime('%d.%m.%Y')+'.' if deferred else 'Тариф подключён.'

@login_required
def old_payments(request):
    return redirect('/desk/billing/')

@login_required
@never_cache
def billing_page(request,tab='subscription'):
    org=request.company
    if not org:return redirect('/desk/profile/')
    if request.method=='POST':
        try:
            notice=apply(org,request.user,request.POST)
            if notice:messages.success(request,notice)
            if request.POST.get('action') in ('choose','renew'):
                return redirect('/desk/tariffs/?checkout=1' if not notice else '/desk/billing/')
        except ValueError as exc:messages.error(request,str(exc))
        return redirect(request.path)
    date=cycle(org)
    totals=usage(org)
    plan=org.plan
    records=Charge.objects.filter(company=org).select_related('site').order_by('-when','-pk')
    kind=request.GET.get('kind','all')
    if kind=='sms':records=records.filter(kind='SMS')
    elif kind=='plan':records=records.filter(kind__startswith='Тариф')
    else:kind='all'
    page=Paginator(records,30).get_page(request.GET.get('page')) if tab=='history' else None
    caps=[]
    if plan:
        for name,value,cap in [('Гостевые сети',totals['hotspots'],plan.hotspots),('Защищённые сети',totals['protected'],plan.protected),('Точки в компании',totals['points'],plan.point_limit),('SMS',totals['sms'],plan.sms_limit or None)]:
            caps.append((name,value,cap,min(100,round(value*100/cap,1)) if cap else 0))
    pending=Purchase.objects.filter(company=org,paid=None,cancelled=None).select_related('plan').first()
    upcoming=scheduled(org)
    active=allowed(org)
    change_date=next_period(org)
    auto=bool(active and not plan.trial and plan.monthly and not plan.archived and org.renew and not org.ending and not upcoming)
    plans=Plan.objects.filter(archived=False,promo=False,trial=False).order_by('monthly','title') if tab=='plans' else []
    for option in plans:
        option.current=option.pk==org.plan_id and active
        option.reason=''
        try:check_limits(option,totals)
        except ValueError:
            option.reason='Лимиты тарифа ниже текущего использования.'
        if pending or upcoming:option.reason='Уже есть заказ' if pending else 'Смена запланирована'
    return render(request,'billing.html',dict(tab=tab,org=org,plan=plan,period=date,policy=current_policy(),active=active,caps=caps,kind=kind,
        plans=plans,history=page,pending=pending,upcoming=upcoming,auto=auto,change_date=change_date,
        due=change_date if auto else None,cancel_end=change_date-DAY if change_date else None,checkout=pending and request.GET.get('checkout')=='1',**totals))
