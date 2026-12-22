import hashlib
import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.core.validators import validate_email
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render, redirect
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .. import shipping
from ..models import Account, Product
from . import core, access
from .models import Order, OrderManager, ManagerInvite, OrderNotice


def mobile(user):
    return Account.objects.filter(user=user).values_list('mobile',flat=True).first() or ''


@never_cache
@login_required
def catalog(request, supported=False):
    items = Product.objects.filter(active=True).defer('photo').prefetch_related('specs')
    for item in items:
        item.highlights = [s for s in item.specs.all() if s.key][:3]
    cart = None
    if not supported and request.company:
        basket = core.basket(request.user,request.company)
        cart = dict(core.summary(basket),basket=basket.pk)
    from ..marketing import offers
    mesh_plan = offers().filter(mesh=True, point_limit__gt=1).first() if any(p.mesh_band for p in items) else None
    return render(request,'shop/catalog.html',dict(supported=supported,products=items,cart=cart,mesh_plan=mesh_plan))


def photo(request,pk):
    qs = Product.objects.all()
    if not request.user.is_superuser:
        qs = qs.filter(active=True)
    obj = get_object_or_404(qs.only('photo'),pk=pk)
    if not obj.photo:
        return HttpResponse('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 220 140"><g fill="none" stroke="#92a9a2" stroke-width="4" stroke-linecap="round"><path d="M56 77h108v28H56z M65 77V36 M155 77V36 M75 91h3 M88 91h3 M101 91h3"/></g></svg>',content_type='image/svg+xml')
    response = HttpResponse(bytes(obj.photo),content_type='image/jpeg')
    response['Cache-Control'] = 'private, max-age=60'
    return response


@never_cache
@login_required
@require_POST
def api(request,op):
    cart = core.basket(request.user,request.company)
    data = request.POST
    if op=='cart' and data.get('cart')!=str(cart.pk):
        return JsonResponse({'error':'Кабинет изменился. Обновите страницу.'},status=400)
    try:
        if op=='cart':
            result = core.change(cart,data.get('action'),data.get('id',''),data.get('value',''))
        elif op=='offices':
            result = dict(offices=shipping.offices(data.get('carrier'),data.get('city')))
        else:
            result = core.quote(cart,data)
        return JsonResponse(result)
    except ValueError as exc:
        cart.refresh_from_db()
        return JsonResponse(dict(error=str(exc),cart=core.summary(cart)),status=400)


@never_cache
@login_required
def checkout(request):
    if not request.company:
        return redirect('/desk/store/')
    cart = core.basket(request.user,request.company)
    if request.method=='POST':
        try:
            order = core.checkout(cart,request.POST)
            return redirect('/desk/orders/?open='+str(order.pk))
        except ValueError as exc:
            messages.error(request,str(exc))
            cart.refresh_from_db()
    try:
        state = core.summary(cart,paying=True)
    except ValueError as exc:
        messages.error(request,str(exc))
        return redirect('/desk/store/?cart=1')
    return render(request,'shop/checkout.html',dict(cart=state,methods=shipping.methods(),snapshot=core.snapshot(cart,state),
        recipient=request.POST.get('recipient',request.user.get_full_name()),
        email=request.POST.get('email',request.user.email),phone=request.POST.get('phone',mobile(request.user))))


def manager_role(request):
    if not access.manager(request.user):
        raise PermissionDenied
    if request.user.is_superuser:
        return OrderManager.objects.get_or_create(user=request.user,defaults={'enabled':True})[0]
    return get_object_or_404(OrderManager,user=request.user,enabled=True)


@never_cache
@login_required
def orders(request,staff=False,pk=None):
    if staff:
        manager_role(request)
        qs = Order.objects.select_related('company')
    else:
        qs = Order.objects.filter(user=request.user,company=request.company)
    if pk:
        target = get_object_or_404(qs.prefetch_related('events'),pk=pk)
        if request.method=='POST':
            try:
                core.act(pk,request.user,request.company,staff,request.POST)
            except ValueError as exc:
                messages.error(request,str(exc))
            return redirect(('/desk/fulfillment/' if staff else '/desk/orders/')+'?open='+str(pk))
        reply = any(e.staff and not e.stage for e in target.events.all())
        return render(request,'shop/detail.html',dict(order=target,staff=staff,reply=reply))
    status = request.GET.get('stage','')
    if status in Order.Stage.values:
        qs = qs.filter(stage=status)
    number = request.GET.get('number','').strip().strip('№').strip()
    if number:
        qs = qs.filter(pk=int(number)) if number.isascii() and number.isdigit() and len(number)<15 else qs.none()
    page = Paginator(qs,24).get_page(request.GET.get('page'))
    return render(request,'shop/orders.html',dict(page=page,staff=staff,stage=status,
          stages=Order.Stage.choices,number=number,section='orders'))


@never_cache
@login_required
def team(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    if request.method=='POST':
        try:
            messages.success(request,access.team_action(request.user,request.POST))
        except ValueError as exc:
            messages.error(request,str(exc))
        return redirect(request.path)
    return render(request,'shop/team.html',dict(staff=True,section='team',
         roles=OrderManager.objects.filter(enabled=True,user__is_superuser=False).select_related('user__account'),
         pending=ManagerInvite.objects.filter(accepted=None,expires__gt=timezone.now())))


@never_cache
@login_required
def preferences(request):
    from .push import public_key
    role = manager_role(request)
    number = mobile(request.user)
    if request.method=='POST':
        email = request.POST.get('email','').strip()
        try:
            if email or 'mail' in request.POST:
                validate_email(email)
                if len(email)>254:
                    raise ValidationError('email')
            if 'sms' in request.POST and not number:
                raise ValueError('Для SMS нужен подтверждённый номер.')
            with transaction.atomic():
                request.user.email = email
                request.user.save(update_fields=['email'])
                role.email = 'mail' in request.POST
                role.sms = 'sms' in request.POST
                role.save(update_fields=['email','sms'])
            messages.success(request,'Настройки сохранены.')
        except ValidationError:
            messages.error(request,'Проверьте электронную почту.')
        except ValueError as exc:
            messages.error(request,str(exc))
        return redirect(request.path)
    failed = OrderNotice.objects.filter(manager=role,due=None,delivered=None).order_by('-pk').first()
    if failed and OrderNotice.objects.filter(manager=role,pk__gt=failed.pk,channel=failed.channel,delivered__isnull=False).exists():
        failed = None
    return render(request,'shop/preferences.html',dict(staff=True,section='settings',role=role,
        public_key=public_key(),device_keys=[hashlib.sha256(e.encode()).hexdigest() for e in role.devices.values_list('endpoint',flat=True)],
        has_device=role.devices.exists(),mobile=number,failed=failed))


@never_cache
@login_required
@require_POST
def push_subscription(request):
    from .push import subscribe, unsubscribe
    role = manager_role(request)
    try:
        data = json.loads(request.body)
        if not isinstance(data,dict):
            raise ValueError()
        if data.get('action')=='subscribe':
            subscribe(role,data.get('subscription'))
        elif data.get('action')=='unsubscribe':
            unsubscribe(role,data.get('endpoint'))
        else:
            raise ValueError()
    except (ValueError,TypeError):
        return JsonResponse(dict(error='Проверьте разрешение на уведомления в браузере.'),status=400)
    return JsonResponse(dict(ok=True))
