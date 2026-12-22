import io,base64,secrets,re
import qrcode
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied,ValidationError
from django.core.validators import validate_email
from django.db import transaction,IntegrityError
from django.http import HttpResponse
from django.conf import settings
from django.shortcuts import get_object_or_404,redirect,render
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST
from .models import Network,Company,Site,Task,Retention
from .reports import sites,profiles,networks
from .billing import limits
from .operations import validate_ssid
from .channels import vault
from .desk import claim_key

def locked_org(request):
    if not request.company:raise ValueError('Выберите компанию в меню профиля.')
    return get_object_or_404(Company.objects.select_for_update(),pk=request.company.pk,admins=request.user)

def label(p):
    name=p.get('label','').strip()
    if not name or len(name)>80:raise ValueError('Укажите название до 80 символов.')
    return name

def password(p):
    value=p.get('passphrase','')
    if not re.fullmatch(r'[ -~]{8,63}',value):raise ValueError('Пароль Wi-Fi должен содержать 8–63 латинские буквы, цифры или символы ASCII.')
    return vault().encrypt(value.encode())

@transaction.atomic
def create_network(request):
    org=locked_org(request)
    p=request.POST
    mode=p.get('mode')
    if mode not in ('private','hotspot'):raise ValueError('Проверьте тип сети.')
    limits(org,network=mode)
    ssid=validate_ssid(p.get('ssid',''))
    net=Network.objects.create(company=org,mode=mode,label=label(p) if p.get('label','').strip() else ssid,ssid=ssid,
        passphrase=password(p) if mode=='private' else None)
    if mode=='private' and p.get('host'):
        bind_radio(org,net,p['host'])
    Site.objects.create(network=net,owner=org.owner,key=net.key,virtual=True,nas='waiting-'+net.key,label=net.label)
    return net

def bind_radio(org,net,key):
    from .shared import request_change
    host=get_object_or_404(Site.objects.select_for_update(),network__company=org,virtual=False,active=True,role='gateway',key=key)
    if not host.tunnel:raise ValueError('Сначала подключите маршрутизатор к сервису.')
    if host.network.ssid==net.ssid or host.extra_networks.filter(ssid=net.ssid).exclude(pk=net.pk).exists():
        raise ValueError('Такой SSID уже есть на этом маршрутизаторе.')
    net.host=host
    net.save(update_fields=['host'])
    request_change(net)

@transaction.atomic
def remove_private(request,net):
    from .shared import request_change
    org=locked_org(request)
    net=get_object_or_404(org.networks.select_for_update(),pk=net.pk,mode='private')
    if not request.POST.get('confirm'):raise ValueError('Подтвердите удаление сети.')
    if net.host_id:
        request_change(net,delete=True)
        return
    if net.devices.exists():raise ValueError('Сеть содержит самостоятельные устройства. Удаление недоступно.')
    net.points.filter(virtual=True).delete()
    net.delete()

def queue_sync(net):
    if net.host_id:
        from .shared import request_change
        request_change(net)
        return
    for point in net.devices.filter(tunnel__isnull=False):
        if point.connected:Task.objects.create(site=point,action='sync')

@transaction.atomic
def save_network(request,net):
    p=request.POST
    org=locked_org(request)
    net=get_object_or_404(org.networks.select_for_update(),pk=net.pk)
    if net.removing:raise ValueError('Идёт удаление сети.')
    net.label=label(p)
    net.ssid=validate_ssid(p.get('ssid',''))
    if net.mode=='private' and p.get('passphrase'):net.passphrase=password(p)
    if net.host_id:
        if net.host.network.ssid==net.ssid or net.host.extra_networks.exclude(pk=net.pk).filter(ssid=net.ssid).exists():raise ValueError('Выберите другой SSID.')
    elif Network.objects.filter(host__network=net,ssid=net.ssid).exists():raise ValueError('Этот SSID уже занят.')
    net.save()
    if not net.host_id and net.mode=='private' and net.profile.virtual and p.get('host'):
        bind_radio(org,net,p['host'])
    else:queue_sync(net)

def allocate():
    Retention.objects.select_for_update().get_or_create(pk=1)
    taken=set(Site.objects.exclude(tunnel=None).values_list('tunnel',flat=True))
    for i in range(3,254):
        addr='10.245.91.'+str(i)
        if addr not in taken:return addr
    raise ValueError('Пул адресов исчерпан.')

def inventory(name):
    from .provision import generate
    tunnel=allocate()
    used=set(Site.objects.values_list('nas',flat=True))
    number=1
    while f'efir-{number:03d}' in used:number+=1
    s=Site(label=name,nas=f'efir-{number:03d}',tunnel=tunnel,active=True)
    s.material=generate()
    s.mac_secret=vault().encrypt(secrets.token_hex(16).encode())
    s.save()
    return s

@transaction.atomic
def attach(request,network):
    org=locked_org(request)
    net=get_object_or_404(org.networks.select_for_update(),pk=network.pk)
    p=request.POST
    if net.host_id:raise ValueError('Эта сеть уже использует маршрутизатор.')
    head=net.profile
    ap=not head.virtual
    limits(org,point=True,ap=ap)
    if p.get('action')=='claim':
        key=p.get('code','').strip()
        if not re.fullmatch(r'[A-Za-z0-9_-]{20,64}',key):raise ValueError('Неверный формат кода.')
        point=Site.objects.select_for_update().filter(owner=None,network=None,virtual=False,claim_hash=claim_key(key)).first()
        if not point:raise ValueError('Код недействителен или уже использован.')
        if point.material and point.setup_ready and not point.universal and not ap and net.mode=='private':
            raise ValueError('Этот маршрутизатор поддерживает только гостевую сеть. Выберите другое устройство.')
        if point.material and point.setup_ready and not point.universal and point.role!=('ap' if ap else 'gateway'):
            raise ValueError('Роль подготовленной точки не совпадает. Выберите подходящую сеть.')
    elif p.get('action')=='own':
        point=inventory(label(p) if p.get('label','').strip() else '')
        if not point.label:point.label=point.nas
    else:raise ValueError('Выберите способ подключения.')
    if point.material and not point.setup_ready:
        point.universal=True
        point.uplink='ether1'
        point.radio_name='wlan1'
    if ap and p.get('link')=='wifi':
        if not point.universal or not point.material:raise ValueError('Эта точка поддерживает подключение по кабелю.')
        point.wireless_link=True
    if not ap:
        # Keep the actual gateway key (including preprinted hardware IDs). Move all profile settings.
        for field in ('theme','hours','zone','duration','remember','landing_mode','landing_url','landing_html','image','logo','only_clients',
                      'guard','threshold','notify_email','calls_enabled','messages_enabled','message_template','auto_confirm','delivery','integration'):
            setattr(point,field,getattr(head,field))
        head.connections.update(site=point)
        head.integration=None
        head.delete()
    point.network=net
    point.owner=org.owner
    point.role='ap' if ap else 'gateway'
    point.claim_hash=''
    point.save()
    if point.setup_ready and point.universal:Task.objects.create(site=point,action='provision')
    elif point.connected:Task.objects.create(site=point,action='sync')
    return point

@never_cache
@login_required
@sensitive_post_parameters('code','passphrase')
def network_view(request,key=None):
    records=networks(request)
    net=get_object_or_404(records,key=key) if key else None
    if request.method=='POST':
        try:
            if not net:
                obj=create_network(request)
                return redirect('/desk/networks/'+obj.key+'/')
            if request.POST.get('action')=='delete':
                remove_private(request,net)
                messages.success(request,'Запрошено удаление сети.' if net.host_id else 'Сеть удалена.')
                return redirect('/desk/networks/')
            if request.POST.get('action') in ('claim','own'):
                obj=attach(request,net)
                return redirect('/desk/devices/'+obj.key+('/setup/' if not obj.setup_ready else '/'))
            save_network(request,net)
            messages.success(request,'Параметры сети сохранены. Подключённые точки получат изменения автоматически.')
            return redirect(request.path)
        except (ValueError,IntegrityError) as exc:messages.error(request,str(exc) if isinstance(exc,ValueError) else 'Не удалось сохранить. Обновите страницу.')
    gateways=sites(request.user).filter(role='gateway',active=True,tunnel__isnull=False,network__company=request.company) if request.company else []
    syncing=net.syncing if net else records.filter(syncing=True).exists()
    devices=net.devices.defer('image','logo','landing_html').order_by('-role','label','nas') if net else []
    return render(request,'networks.html',dict(networks=records,net=net,site=net.profile if net else None,
        section='network',gateways=gateways,syncing=syncing,devices=devices))

@never_cache
@login_required
def devices(request,key=None,setup=False):
    qs=sites(request.user)
    if request.user.is_superuser and not request.company:qs=Site.objects.filter(virtual=False)
    elif request.user.is_superuser:qs=qs|Site.objects.filter(virtual=False,network=None,owner=None)
    if not key:return redirect('/desk/networks/')
    point=get_object_or_404(qs,key=key)
    if not point.network_id and not setup:return redirect('/desk/devices/'+point.key+'/setup/')
    if request.method=='POST' and point.network_id:
        try:
            if request.POST.get('action') in ('wan','wan-file'):
                from .wan import configure
                file=configure(point,request.POST)
                if file is not None:return file
                messages.success(request,'Запрошена настройка WAN.')
                return redirect(request.path)
            if request.POST.get('action')=='wifi-file':
                from .wan import attachment
                from .provision import wifi_update
                return attachment('efir-wifi',wifi_update(point))
            if request.POST.get('action') not in ('save',None):raise ValueError('Недоступная операция.')
            with transaction.atomic():
                name=label(request.POST)
                if 'dns' in request.POST and point.role=='gateway' and point.connected and request.POST.get('method')=='dhcp':
                    from .wan import configure,parse
                    cfg=parse(request.POST)
                    if cfg['dns']!=point.wan.get('dns',''):
                        configure(point,request.POST)
                if name!=point.label:
                    point.label=name
                    point.save(update_fields=['label'])
            messages.success(request,'Сохранено.')
            return redirect(request.path)
        except ValueError as exc:messages.error(request,str(exc))
    if setup:return render(request,'setup.html',dict(s=point,net=point.network))
    return render(request,'device.html',dict(s=point,net=point.network,wan_job=Task.objects.filter(site=point,action='wan').order_by('-created').first(),job=Task.objects.filter(site=point,action__in=['sync','provision']).order_by('-created').first()))

@never_cache
@login_required
def factory(request):
    if not request.user.is_superuser:raise PermissionDenied
    info=dict(free=Site.objects.filter(owner=None,network=None,virtual=False))
    if request.method=='POST':
        try:
            with transaction.atomic():
                p=request.POST
                if p.get('issue'):
                    point=get_object_or_404(info['free'].select_for_update(),key=p['issue'])
                else:
                    point=inventory(label(p))
                    point.universal=True
                token=secrets.token_urlsafe(24)
                point.claim_hash=claim_key(token)
                point.save()
                payload='https://'+settings.PUBLIC_HOST+'/desk/networks/#'+token
                stream=io.BytesIO()
                qrcode.make(payload).save(stream,format='PNG')
                info.update(point=point,token=token,qr=base64.b64encode(stream.getvalue()).decode())
        except ValueError as exc:messages.error(request,str(exc))
    return render(request,'factory.html',info)

@never_cache
@login_required
@require_POST
@transaction.atomic
def download(request,key):
    from .provision import package
    qs=sites(request.user)
    if request.user.is_superuser:qs=Site.objects.all() if not request.company else Site.objects.filter(pk__in=qs.values('pk'))|Site.objects.filter(network=None,owner=None)
    s=get_object_or_404(Site.objects.select_for_update().filter(pk__in=qs.values('pk')),key=key,virtual=False)
    if not s.network_id and not request.user.is_superuser:raise PermissionDenied
    if not s.material:raise PermissionDenied
    if s.network_id:limits(s.network.company)
    if not s.setup_ready:s.universal=True
    raw=request.POST.get('format')=='rsc'
    try:content=package(s,raw=raw)
    except ValueError as exc:
        messages.error(request,str(exc))
        return redirect('/desk/devices/'+s.key+'/setup/')
    s.setup_ready=True
    s.save(update_fields=['setup_ready','universal'])
    if s.universal and s.network_id and not s.role_ready and not Task.objects.filter(site=s,action='provision',completed=None).exists():
        Task.objects.create(site=s,action='provision')
    if raw:return HttpResponse(content,content_type='application/octet-stream',headers={'Content-Disposition':'attachment; filename="efir.rsc"'})
    return HttpResponse(content,content_type='application/zip',headers={'Content-Disposition':'attachment; filename="efir-'+s.key+'.zip"'})

EVENTS={'offline':'Точка недоступна','online':'Связь восстановлена','guard':'Сторож обнаружил частые входы','limit':'Пакет SMS исчерпан'}
@login_required
def notifications(request,key=None):
    nets=networks(request)
    net=get_object_or_404(nets,key=key) if key else nets.first()
    if not key and net:return redirect('/desk/notifications/'+net.key+'/')
    site=net.profile if net else None
    if site and request.method=='POST':
        p=request.POST
        try:
            email=p.get('email','').strip()
            events=[k for k in EVENTS if k in p.getlist('event')]
            if email or events:validate_email(email)
            if len(email)>254:raise ValueError('Слишком длинный адрес.')
            with transaction.atomic():
                net.events=events
                net.save(update_fields=['events'])
                site.notify_email=email
                if site.guard=='email' and 'guard' not in events:site.guard='off'
                elif site.guard=='off' and 'guard' in events:site.guard='email'
                site.save(update_fields=['notify_email','guard'])
            messages.success(request,'Уведомления обновлены.')
            return redirect(request.path)
        except (ValidationError,ValueError):messages.error(request,'Проверьте почту администратора.')
    return render(request,'notifications.html',dict(networks=nets,net=net,site=site,events=EVENTS.items(),section='notifications'))
