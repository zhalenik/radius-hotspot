import hashlib
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import render,redirect,get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from .models import Integration
from .reports import profiles as sites
from .channels import permissions,template,vault,call_token

def as_number(value):
    if not value.isascii() or not value.isdigit() or not 1<=len(value)<=18 or int(value)<1:
        raise ValueError('Проверьте выбранное подключение.')
    return int(value)

def save(user,point,p):
    action=p.get('action')
    if action=='connect':
        if p.get('provider')!='gatebot':raise ValueError('Выберите интеграцию.')
        title=p.get('title','').strip()[:70] or 'GateBot'
        token=p.get('secret','').strip()
        lookup,delivery=permissions(token)
    with transaction.atomic():
        site=get_object_or_404(sites(user).select_for_update(),pk=point.pk)
        if action=='connect':
            link,_=Integration.objects.update_or_create(site=site,fingerprint=hashlib.sha256(token.encode()).hexdigest(),provider='gatebot',
                defaults=dict(network=site.network,credential=vault().encrypt(token.encode()),allows_lookup=lookup,allows_delivery=delivery,title=title))
            if not site.integration_id:site.integration=link
            if site.integration_id==link.pk:
                if not lookup and site.only_clients:raise ValueError('Сначала отключите ограничение для клиентов.')
                if not lookup:site.auto_confirm=False
                if not delivery and site.delivery=='service':site.delivery='sms';site.messages_enabled=False
            notice='GateBot подключён. Проверьте настройки подтверждения.'
        elif action=='select':
            link=get_object_or_404(site.connections,pk=as_number(p.get('select','')))
            if not link.allows_lookup and (site.auto_confirm or site.only_clients):raise ValueError('Для выбранных настроек требуется поиск клиентов.')
            if not link.allows_delivery and site.delivery=='service':raise ValueError('Для выбранных настроек требуется рассылка.')
            site.integration=link
            notice='Подключение выбрано.'
        elif action=='remove':
            link=get_object_or_404(site.connections,pk=as_number(p.get('remove','')))
            if site.integration_id==link.pk:
                if site.only_clients:raise ValueError('Сначала выберите другое подключение или отключите вход только для клиентов.')
                site.integration=None
                site.auto_confirm=False
                if site.delivery=='service':
                    site.delivery='sms'
                    site.messages_enabled=False
            link.delete()
            notice='Подключение удалено.'
        elif action=='settings':
            link=get_object_or_404(site.connections,pk=as_number(p['connection'])) if p.get('connection') else site.integration
            if p.get('connection') and link.pk!=site.integration_id:raise ValueError('Выберите подключение в интеграциях.')
            service=p.get('delivery')=='service' and bool(p.get('messages_enabled'))
            auto=bool(p.get('auto_confirm'))
            if service and not (link and link.allows_delivery):raise ValueError('Выберите филиал с правом рассылки.')
            only=bool(p.get('only_clients'))
            if (only or auto) and not (link and link.allows_lookup):raise ValueError('Выберите филиал с правом поиска клиентов.')
            site.integration=link
            site.delivery='service' if service else 'sms'
            site.only_clients=only
            site.auto_confirm=auto
            site.messages_enabled=bool(p.get('messages_enabled'))
            site.calls_enabled=bool(p.get('calls_enabled'))
            site.message_template=p.get('template','').strip()
            template(site.message_template,site.branch_name)
            notice='Изменения сохранены.'
        else:raise ValueError('Неизвестная операция.')
        if not site.messages_enabled and not call_token(site):
            raise ValueError('Включите хотя бы один доступный способ подтверждения.')
        site.save(update_fields=['integration','delivery','only_clients','auto_confirm','calls_enabled','messages_enabled','message_template'])
        return notice

@sensitive_post_parameters('secret')
@login_required
@never_cache
def manage(request,key=None,section='integrations'):
    points=sites(request.user).order_by('label')
    site=get_object_or_404(points,key=key) if key else points.first()
    if not key and site:return redirect('/desk/'+section+'/'+site.key+'/')
    if site and request.method=='POST':
        try:
            if request.POST.get('action') not in (['settings'] if section=='verification' else ['remove','connect','select']):
                raise ValueError('Выберите действие.')
            messages.success(request,save(request.user,site,request.POST))
            return redirect(request.path)
        except ValueError as exc:messages.error(request,str(exc))
    return render(request,section+'.html',dict(section=section,site=site,points=points,calls=bool(site and call_token(site))))
