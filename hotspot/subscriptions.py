from datetime import timedelta
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Sum
from django.shortcuts import render,redirect,get_object_or_404
from django.utils import timezone
from .models import Company,Plan,Charge,Acceptance,Purchase
from .access import current_policy
from .billing import allowed,following,usage,limits,cycle

def period_for(org,plan):
    today=timezone.localdate()
    same=org.plan_id==plan.pk
    start=org.until+timedelta(days=1) if same and org.until and org.until>=today else today
    return start,following(start)-timedelta(days=1)

def order(org,plan):
    if plan.archived or (plan.promo and org.plan_id!=plan.pk):raise ValueError('Тариф недоступен.')
    existing=Purchase.objects.filter(company=org,paid=None,cancelled=None).first()
    if existing:
        if existing.plan_id==plan.pk:return existing
        raise ValueError('Завершите или отмените предыдущий заказ.')
    start,end=period_for(org,plan)
    if start>following(timezone.localdate()):raise ValueError('Следующий месяц уже оплачен.')
    bill=Purchase.objects.create(company=org,plan=plan,amount=plan.monthly,start=start,end=end)
    if not bill.amount:settle(bill.pk)
    return bill

@transaction.atomic
def settle(purchase_id):
    cid=Purchase.objects.values_list('company_id',flat=True).get(pk=purchase_id)
    org=Company.objects.select_for_update().get(pk=cid)
    bill=Purchase.objects.select_for_update().get(pk=purchase_id)
    if bill.paid or bill.cancelled:return False
    plan=Plan.objects.get(pk=bill.plan_id)
    if plan.archived or (plan.promo and org.plan_id!=plan.pk):raise ValueError('Этот тариф недоступен для подключения.')
    limits(org,plan)
    bill.start,bill.end=period_for(org,plan)
    if bill.start<=timezone.localdate():
        org.period=bill.start
        if org.plan_id!=plan.pk:org.renew=False
    org.until=bill.end
    org.plan=plan
    org.save(update_fields=['until','plan','period','renew'])
    bill.paid=timezone.now()
    bill.save(update_fields=['start','end','paid'])
    Charge.objects.create(company=org,amount=bill.amount,kind='Тариф · '+plan.title[:30],reference='purchase:'+str(bill.pk))
    return True

def renew_due():
    today=timezone.localdate()
    for pk in Company.objects.filter(renew=True,until__lte=today+timedelta(days=3)).values_list('pk',flat=True):
        with transaction.atomic():
            org=Company.objects.select_for_update().get(pk=pk)
            if not org.renew or not org.until or org.until>today+timedelta(days=3):continue
            if not org.plan or org.plan.archived:
                org.renew=False
                org.save(update_fields=['renew'])
                continue
            if Purchase.objects.filter(company=org,paid=None,cancelled=None).exists():continue
            if org.plan.monthly or org.until<today:
                try:
                    limits(org,org.plan)
                    order(org,org.plan)
                except ValueError:continue

@transaction.atomic
def apply(company,user,p):
    org=get_object_or_404(Company.objects.select_for_update(),pk=company.pk,admins=user)
    action=p.get('action')
    if action=='cancel':
        bill=get_object_or_404(Purchase,company=org,pk=int(p.get('order','0')),paid=None,cancelled=None)
        bill.cancelled=timezone.now()
        bill.save(update_fields=['cancelled'])
        org.renew=False
        org.save(update_fields=['renew'])
        return 'Заказ отменён.'
    if action in ('stop','repeat'):
        if action=='repeat' and (not org.plan or org.plan.archived or not allowed(org)):raise ValueError('Тариф недоступен для продления.')
        org.renew=action=='repeat'
        org.save(update_fields=['renew'])
        return 'Настройки продления обновлены.'
    if action not in ('choose','renew'):raise ValueError('Проверьте выбранное действие.')
    plan=get_object_or_404(Plan,pk=int(p.get('plan','0')),archived=False,promo=False) if action=='choose' else org.plan
    if not plan or plan.archived:raise ValueError('Тариф в архиве. Выберите действующий тариф.')
    if action=='choose' and plan.pk==org.plan_id:raise ValueError('Этот тариф уже подключён.')
    policy=current_policy()
    if not policy or not p.get('offer') or p.get('version')!=str(policy.pk):raise ValueError('Примите действующую оферту.')
    limits(org,plan)
    bill=order(org,plan)
    Acceptance.objects.get_or_create(user=user,policy=policy,action=f'purchase:{bill.pk}:plan:{plan.pk}')
    return 'Заказ оформлен. Доступ изменится после подтверждения оплаты.' if bill.amount else 'Тариф подключён.'

@login_required
def billing_page(request):
    org=request.company
    if not org:return redirect('/desk/profile/')
    if request.method=='POST':
        try:messages.success(request,apply(org,request.user,request.POST))
        except ValueError as exc:messages.error(request,str(exc))
        return redirect(request.path)
    date=cycle(org)
    totals=usage(org)
    plan=org.plan
    spent=Charge.objects.filter(company=org,when__date__gte=date)
    return render(request,'billing.html',dict(org=org,plan=plan,period=date,policy=current_policy(),active=allowed(org),
        plans=Plan.objects.filter(archived=False,promo=False).exclude(pk=org.plan_id).order_by('monthly'),
        total=spent.aggregate(v=Sum('amount'))['v'] or 0,history=Charge.objects.filter(company=org).order_by('-when')[:150],
        pending=Purchase.objects.filter(company=org,paid=None,cancelled=None).first(),
        purchases=Purchase.objects.filter(company=org,paid__isnull=False).order_by('-paid')[:25],
        due=org.until+timedelta(days=1) if org.until and plan and not plan.archived else None,
        sms_left=max(0,plan.sms_limit-totals['sms']) if plan and plan.sms_limit else None,**totals))
