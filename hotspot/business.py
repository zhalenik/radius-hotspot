from datetime import timedelta
import re
from django.contrib import messages
from django.contrib.auth import login,update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError, PermissionDenied
from django.core.validators import validate_email
from django.db import transaction, IntegrityError
from django.db.models import Exists, OuterRef
from django.shortcuts import render,redirect,get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.conf import settings
from .models import Company,Account,Invitation,Plan,User,Acceptance,Site,Challenge,Network
from .access import phone,confirm,request_code,current_policy

def company_for(user):
    if not user.is_authenticated:return None
    return user.companies.filter(pk=user.company_id).first() if getattr(user,'company_id',None) else user.companies.order_by('pk').first()

class CurrentCompany:
    def __init__(self,get_response):self.get_response=get_response
    def __call__(self,request):
        if request.path.startswith('/desk/') and request.user.is_authenticated:
            u=request.user
            cid=request.session.get('company')
            companies=u.companies.annotate(has_networks=Exists(Network.objects.filter(company_id=OuterRef('pk'))))
            org=companies.filter(pk=cid).first() if cid else None
            if not org and not (u.is_superuser and request.session.get('system_view')):
                org=companies.order_by('pk').first()
            from .shop.access import manager
            request.order_manager=manager(u)
            request.company=org
            request.starting=org is not None and not org.has_networks
            u.company_id=org.pk if org else None
        return self.get_response(request)

@transaction.atomic
def accept_invites(user,number):
    org=None
    for invite in Invitation.objects.select_for_update().filter(mobile=number,accepted=None,expires__gt=timezone.now()).order_by('created'):
        org=invite.company
        org.admins.add(user)
        invite.accepted=timezone.now()
        invite.save(update_fields=['accepted'])
    return org

@transaction.atomic
def create_company(user):
    from .billing import TRIAL_DAYS
    today=timezone.localdate()
    plan=Plan.objects.get(trial=True)
    org=Company.objects.create(owner=user,title='Моя компания',plan=plan,period=today,
        until=today+timedelta(days=TRIAL_DAYS-1),renew=False)
    org.admins.add(user)
    return org

def enter(request,user,org):
    login(request,user)
    if org:request.session['company']=org.pk
    from .shop.access import accept_manager,manager
    accepted=accept_manager(user)
    target=request.session.pop('order_next','')
    product=request.session.pop('return_product',None)
    if target and manager(user):return redirect(target)
    if accepted or (manager(user) and not user.is_superuser and not user.companies.exists()):return redirect('/desk/fulfillment/')
    if product and user.companies.exists():return redirect('/desk/store/?product='+str(product))
    return redirect('/desk/')

@never_cache
@sensitive_post_parameters('otp','phone')
def signin(request):
    from .marketing import remember_product
    remember_product(request)
    p=request.POST
    target=request.GET.get('next','')
    if re.fullmatch(r'/desk/fulfillment/(?:[?]open=[1-9][0-9]{0,13}|settings/|team/)?',target):request.session['order_next']=target
    pending=request.session.get('owner_login')
    if request.method=='POST':
        try:
            if p.get('reset'):
                request.session.pop('owner_login',None)
                return redirect('/login/')
            if not pending:
                number=phone(p.get('phone',''))
                account=Account.objects.filter(mobile=number,user__is_active=True).first()
                if not account:raise ValueError('Номер не зарегистрирован. Зарегистрируйтесь или проверьте номер.')
                code=request_code(number,'login',request.META.get('HTTP_X_REAL_IP',request.META.get('REMOTE_ADDR','')))
                request.session['owner_login']=[number,code]
                return redirect('/login/')
            number,key=pending
            if not confirm(key,'login',number,p.get('otp','')):raise ValueError('Код неверный или истёк. Запросите новый код через минуту.')
            user=Account.objects.get(mobile=number,user__is_active=True).user
            request.session.pop('owner_login',None)
            return enter(request,user,accept_invites(user,number))
        except (ValueError,Account.DoesNotExist) as exc:messages.error(request,str(exc) if isinstance(exc,ValueError) else 'Вход недоступен.')
    return render(request,'login.html',dict(pending=pending))

def invite_user(org,user,value):
    from .billing import reserve_sms
    number=phone(value)
    if org.admins.filter(account__mobile=number).exists():raise ValueError('У администратора уже есть доступ.')
    if Invitation.objects.filter(company=org,created__gt=timezone.now()-timedelta(days=1)).count()>=20:raise ValueError('Лимит приглашений исчерпан.')
    import secrets
    reference=secrets.token_hex(16)
    charge=reserve_sms(org.pk,reference,None)
    try:
        # The provider sends OTP templates. The reference code in this message cannot authenticate.
        key=request_code(number,'invite:'+reference,str(user.pk),custom='Вас пригласили в Эфир. Войдите или зарегистрируйтесь по этому номеру на https://'+settings.PUBLIC_HOST+'/login/ · Приглашение № {code}')
    except ValueError:
        from .billing import release_sms
        release_sms(charge)
        raise
    Challenge.objects.filter(key=key).update(used=True,proof='')
    Invitation.objects.create(company=org,inviter=user,mobile=number,expires=timezone.now()+timedelta(days=7))

@never_cache
@login_required
@sensitive_post_parameters('password','old_password','repeat','phone')
def profile(request):
    org=request.company
    u=request.user
    p=request.POST
    if request.method=='POST':
        try:
            action=p.get('action')
            if action=='switch':
                if u.is_superuser and p.get('company')=='all':
                    request.session.pop('company',None)
                    request.session['system_view']=True
                else:
                    selected=get_object_or_404(u.companies,pk=int(p.get('company','0')))
                    request.session['company']=selected.pk
                    request.session['system_view']=False
                return redirect('/desk/')
            if action=='save':
                email=p.get('email','').strip()
                if email:validate_email(email)
                if len(email)>254:raise ValueError('Слишком длинный адрес.')
                u.first_name=p.get('name','').strip()[:100]
                u.email=email
                u.save(update_fields=['first_name','email'])
                if org and p.get('title','').strip():
                    org.title=p['title'].strip()[:100]
                    org.save(update_fields=['title'])
            elif action=='password':
                if not u.is_superuser:raise PermissionDenied
                value=p.get('password','')
                if not u.check_password(p.get('old_password','')) or value!=p.get('repeat'):raise ValueError('Проверьте пароль и его повтор.')
                validate_password(value,u)
                u.set_password(value)
                u.save(update_fields=['password'])
                update_session_auth_hash(request,u)
            elif org and action=='invite':
                invite_user(org,u,p.get('phone',''))
                messages.success(request,'Приглашение отправлено. Оно действует семь дней.')
                return redirect(request.path)
            elif org and action=='cancel':
                Invitation.objects.filter(company=org,pk=int(p['invitation']),accepted=None).update(expires=timezone.now())
            elif org and action=='revoke' and (u.pk==org.owner_id or u.is_superuser):
                org.admins.remove(get_object_or_404(org.admins.exclude(pk=org.owner_id),pk=int(p['member'])))
            else:raise PermissionDenied
            messages.success(request,'Изменения сохранены.')
            return redirect(request.path)
        except (ValidationError,ValueError) as e:messages.error(request,e.messages[0] if isinstance(e,ValidationError) else str(e))
    return render(request,'profile.html',dict(org=org,pending=Invitation.objects.filter(company=org,accepted=None,expires__gt=timezone.now())))
