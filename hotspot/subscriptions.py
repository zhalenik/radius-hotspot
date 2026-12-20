from datetime import timedelta
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Sum
from django.shortcuts import render,redirect,get_object_or_404
from django.utils import timezone
from .models import Company,Plan,Charge,Acceptance,Invoice,Site
from .access import current_policy
from .billing import allowed,following,usage,limits,cycle

def pay(org,plan,today):
    if org.balance<plan.monthly:raise ValueError('Недостаточно средств. Создайте заявку на пополнение.')
    org.balance-=plan.monthly
    org.period=today
    org.until=following(today)-timedelta(days=1)
    org.plan=plan
    Charge.objects.create(company=org,amount=plan.monthly,kind='Подписка · '+plan.title[:27])

@transaction.atomic
def settle(invoice_id):
    bill=Invoice.objects.select_for_update().get(pk=invoice_id)
    if bill.paid:return
    org=Company.objects.select_for_update().get(pk=bill.company_id)
    org.balance+=bill.amount
    org.save(update_fields=['balance'])
    bill.paid=timezone.now()
    bill.save(update_fields=['paid'])

@transaction.atomic
def apply(company,user,p):
    org=get_object_or_404(Company.objects.select_for_update(),pk=company.pk,admins=user)
    action=p.get('action')
    today=timezone.localdate()
    if action=='invoice':
        raw=p.get('amount','')
        if not raw.isdigit() or len(raw)>7 or not 1<=int(raw)<=1000000:raise ValueError('Проверьте сумму в рублях.')
        Invoice.objects.get_or_create(company=org,amount=int(raw)*100,paid=None)
        return 'Заявка на пополнение создана. Зачисление выполнит системный администратор после оплаты.'
    if action=='stop':org.renew=False
    elif action in ['choose','renew']:
        plan=get_object_or_404(Plan,pk=int(p.get('plan','0')),archived=False,promo=False) if action=='choose' else org.plan
        if not plan or plan.archived:raise ValueError('Тариф в архиве. Выберите действующий тариф.')
        policy=current_policy()
        if not policy or not p.get('offer') or p.get('version')!=str(policy.pk):raise ValueError('Примите действующую оферту.')
        limits(org,plan)
        if org.plan_id!=plan.pk or not org.until or org.until<today:pay(org,plan,today)
        org.renew=True
        Acceptance.objects.create(user=user,policy=policy,action=f'company:{org.pk}:plan:{plan.pk}')
    else:raise ValueError('Неизвестная операция.')
    org.save()
    return 'Подписка обновлена.'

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
        invoices=Invoice.objects.filter(company=org).order_by('-created')[:25],
        due=org.until+timedelta(days=1) if org.until and org.renew and plan and not plan.archived else None,
        sms_left=max(0,plan.sms_limit-totals['sms']) if plan and plan.sms_limit else None,**totals))
