"""Small, fixed RouterOS command set. Runs in the WireGuard namespace only."""
import os,time,re,ipaddress
from datetime import timedelta
from contextlib import closing
from django.utils import timezone
from django.db import transaction,close_old_connections
from django.core.mail import get_connection,EmailMessage
from .models import Site,Task,Visit,Customer,Binding,Challenge,ServiceConfig,Retention
from .channels import vault
from .access import ticket_secret

def configured(site):
    if site.material and site.setup_ready and site.active and site.tunnel:
        ip=ipaddress.ip_address(site.tunnel)
        return ip in ipaddress.ip_network('10.245.91.0/24') and 3<=ip.packed[-1]<=253
    return bool(site.tunnel and site.tunnel==os.getenv('ROUTER_ADDRESS') and site.nas==os.getenv('ROUTER_ID') and os.getenv('ROUTER_PASSWORD'))

def connect(site,timeout=5):
    import librouteros
    if not configured(site):raise ValueError('Не настроено управление точкой.')
    if site.material:
        from .provision import material
        return librouteros.connect(site.tunnel,'efir-control',material(site)['control'],timeout=timeout,encoding='UTF-8')
    return librouteros.connect(site.tunnel,os.environ['ROUTER_USER'],os.environ['ROUTER_PASSWORD'],timeout=timeout,encoding='UTF-8')

def rows(api,path,columns,**filters):
    return list(api.rawCmd(path+'/print','=.proplist='+columns,*['?'+k+'='+str(v) for k,v in filters.items()]))

def radio(api,site=None,disabled=False):
    row=rows(api,'/interface/wireless','.id,ssid,disabled,name',name=('efir-ap' if site.wireless_link else site.radio_name) if site else 'wlan1')
    if len(row)!=1 or not disabled and row[0].get('disabled',True):return None
    return row[0]

def signature(site):
    from .access import digest
    net=site.network
    return digest('radio',net.ssid,net.mode,bytes(net.passphrase or b'').hex(),net.pk)

def sync_wifi(site,api):
    if not site.network_id or (site.universal and not site.role_ready):return
    net=site.network
    wifi=radio(api,site,True)
    if not wifi:raise ValueError('Не найден радиомодуль.')
    desired=validate_ssid(net.ssid)
    args={'.id':wifi['.id'],'ssid':desired,'disabled':'no'}
    if net.mode=='private':
        value=vault().decrypt(bytes(net.passphrase)).decode()
        path='/interface/wireless/security-profiles'
        profiles=rows(api,path,'.id,name',name='efir-private')
        if profiles:list(api(path+'/set',**{'.id':profiles[0]['.id'],'wpa2-pre-shared-key':value}))
        else:list(api(path+'/add',**{'name':'efir-private','mode':'dynamic-keys','authentication-types':'wpa2-psk','wpa2-pre-shared-key':value}))
        args['security-profile']='efir-private'
    elif site.material:args['security-profile']='efir-open'
    if wifi['ssid']!=desired or wifi.get('disabled') or net.mode=='private':list(api('/interface/wireless/set',**args))
    if radio(api,site)['ssid']!=desired:raise ValueError()
    Site.objects.filter(pk=site.pk).update(wifi_name=desired,applied=signature(site))

def queue_event(site,event):
    if site.network_id and event in site.network.events and site.network.profile.notify_email:
        if not Task.objects.filter(site=site,action='notice',value=event,created__gt=timezone.now()-timedelta(minutes=15)).exists():
            Task.objects.create(site=site,action='notice',value=event)

def extra_event(site,event):
    for net in site.extra_networks.all():
        value=event+':'+net.key
        if event in net.events and net.profile.notify_email and not Task.objects.filter(site=site,action='notice',value=value,created__gt=timezone.now()-timedelta(minutes=15)).exists():
            Task.objects.create(site=site,action='notice',value=value)

def check(site):
    state=dict(reachable=False,internet=False,wifi_ready=False)
    try:
        with closing(connect(site,15)) as api:
            wifi=radio(api,site)
            if site.universal and site.role_ready and not wifi:
                # A factory archive may have been imported again after a device replacement.
                if rows(api,'/interface/vlan','disabled',name='efir-vlan')==[{'disabled':True}]:
                    Site.objects.filter(pk=site.pk).update(role_ready=False,wifi_ready=False)
                    Task.objects.get_or_create(site=site,action='provision',completed=None)
                    return
            if site.network_id and site.applied!=signature(site):
                try:
                    sync_wifi(site,api)
                    wifi=radio(api,site)
                except Exception:pass
            hs=rows(api,'/ip/hotspot','interface,disabled,invalid,name',name='efir')
            state.update(reachable=True,wifi_ready=bool(wifi and (site.role=='ap' or (site.network_id and site.network.mode=='private') or any(not r.get('disabled') and not r.get('invalid') for r in hs))))
            if site.universal and not site.role_ready:state['wifi_ready']=False
            if wifi:state['wifi_name']=wifi['ssid']
            if site.wireless_link:state['internet']=site.network.profile.online
            for addr in (() if site.wireless_link else ('1.1.1.1','8.8.8.8')):
                if any(r.get('received') for r in list(api('/ping',address=addr,count=1))):
                    state['internet']=True
                    break
            if site.role=='gateway' and not site.lifetime():disconnect(api,site)
    except Exception:pass
    up=all(state[k] for k in ('reachable','internet','wifi_ready'))
    if not up and site.online and site.seen>timezone.now()-timedelta(seconds=100):return
    Site.objects.filter(pk=site.pk).update(seen=timezone.now(),**state)
    if site.seen and up!=bool(site.reachable and site.internet and site.wifi_ready):
        event='online' if up else 'offline'
        queue_event(site,event)
        extra_event(site,event)

def disconnect(api,site,customer_id=None):
    if customer_id is None and site.lifetime():return
    tokens=None
    if customer_id is not None:
        active=Visit.objects.filter(site=site,customer_id=customer_id,end=None)
        tokens=set(active.values_list('token',flat=True))|set(active.values_list('mac',flat=True))
    for row in rows(api,'/ip/hotspot/active','.id,user,server'):
        if row.get('server')=='efir' and (tokens is None or row.get('user') in tokens):
            list(api('/ip/hotspot/active/remove',**{'.id':row['.id']}))

def validate_ssid(value):
    if not value.strip() or len(value.encode('utf-8'))>32 or re.search(r'[\x00-\x1f\x7f]',value):
        raise ValueError('Введите имя сети длиной от 1 до 32 байт без управляющих символов.')
    return value

def download_speed(api):
    start=time.monotonic()
    result=list(api('/tool/fetch',url='https://10.245.91.1/static/type/probe.bin',output='none',
                    **{'http-header-field':'Range:bytes=0-1048575'}))[-1]
    elapsed=time.monotonic()-start
    size=result.get('downloaded')
    if result.get('status')!='finished' or size not in (1024,4096) or result.get('total')!=size:
        raise ValueError('Неполная загрузка')
    duration=re.fullmatch(r'(?:(\d+)m)?(?:(\d+(?:\.\d+)?)s)?(?:(\d+)ms)?',str(result.get('duration','')))
    if duration:
        minutes,seconds,millis=map(float,duration.groups('0'))
        elapsed=minutes*60+seconds+millis/1000 or elapsed
    return round(size*1024*8/elapsed/1e6,1)

def operation(task):
    site=task.site
    if task.action=='email':return notify(task)
    if task.action=='notice':
        from .fleet import EVENTS
        event,_,key=task.value.partition(':')
        net=site.extra_networks.filter(key=key).first() if key else site.network
        if not net or event not in net.events:return 'Уведомления выключены'
        dest=net.profile.notify_email
        config=ServiceConfig.objects.get(pk=1)
        with smtp(config) as connection:
            if not EmailMessage('Эфир · '+EVENTS[event],net.label+' · '+site.nas+' — '+EVENTS[event],config.sender,[dest],connection=connection).send():raise ValueError()
        return 'Уведомление отправлено'
    if task.action=='login':
        ch=Challenge.objects.filter(key=task.value,received__isnull=False,used=False,ticket__expires__gt=timezone.now(),
            ticket__binding__customer__site=site,ticket__binding__customer__blocked=False,ticket__binding__revoked=False).first()
        if not ch or not site.calls_enabled or not site.lifetime():return 'Заявка завершена'
        g=ch.ticket
        with closing(connect(site)) as api:
            hosts=rows(api,'/ip/hotspot/host','address,mac-address,server,authorized',address=g.ip)
            if not any(r.get('mac-address')==g.binding.mac and r.get('server')=='efir' and not r.get('authorized') for r in hosts):
                raise ValueError('Устройство не найдено')
            list(api('/ip/hotspot/active/login',**{'ip':g.ip,'mac-address':g.binding.mac,'user':g.token,'password':ticket_secret(g.token)}))
        return 'Запрос на вход передан'
    with closing(connect(site,45 if task.action=='speed' else 12)) as api:
        if task.action=='sync':
            sync_wifi(site,api)
            return 'Настройки сети применены'
        if task.action=='kick':
            if task.value and Customer.objects.filter(pk=task.value,site=site,blocked=True).exists():
                disconnect(api,site,int(task.value))
            elif not task.value:disconnect(api,site)
            return 'Правила доступа применены'
        if task.action=='ssid':
            wifi=radio(api)
            if not wifi or not site.connected:raise ValueError('Радиомодуль недоступен')
            ssid=validate_ssid(task.value)
            if wifi['ssid']!=ssid:list(api('/interface/wireless/set',**{'.id':wifi['.id'],'ssid':ssid}))
            if radio(api)['ssid']!=ssid:raise ValueError('Изменение не применено')
            Site.objects.filter(pk=site.pk).update(wifi_name=ssid)
            return 'Название сети обновлено'
        if task.action=='speed':
            rate=download_speed(api)
            Site.objects.filter(pk=site.pk).update(speed=rate,speed_time=timezone.now())
            return f'До сервера Эфира · {rate} Мбит/с'
        raise ValueError()

@transaction.atomic
def guard_check(site,customer,at):
    if site.guard=='off' or not customer:return
    customer=Customer.objects.select_for_update().get(pk=customer.pk)
    if customer.blocked:
        Task.objects.create(site=site,action='kick',value=str(customer.pk))
        return
    if customer.alerted_at and customer.alerted_at>at-timedelta(days=7):return
    count=Visit.objects.filter(customer=customer,site=site,start__gt=at-timedelta(days=7)).count()
    if count<site.threshold:return
    customer.alerted_at=at
    if site.guard=='ban':
        customer.blocked=True
        Binding.objects.filter(customer=customer).update(revoked=True)
        Task.objects.create(site=site,action='kick',value=str(customer.pk))
    if site.guard=='email' or (site.network_id and 'guard' in site.network.events):
        Task.objects.create(site=site,action='email',value=str(customer.pk))
    customer.save(update_fields=['alerted_at','blocked'])

def smtp(config):
    if config and not config.smtp_host and os.getenv('EFIR_SMTP_HOST'):
        config.smtp_host=os.environ['EFIR_SMTP_HOST']
        config.smtp_port=int(os.environ['EFIR_SMTP_PORT'])
        config.smtp_login=os.environ['EFIR_SMTP_LOGIN']
        config.smtp_mode=os.environ['EFIR_SMTP_MODE']
        config.sender=os.environ['EFIR_SMTP_FROM']
        config.smtp_password=vault().encrypt(os.environ['EFIR_SMTP_PASSWORD'].encode())
    if not config or not config.smtp_host or not config.sender:raise ValueError('SMTP не настроен')
    password=vault().decrypt(bytes(config.smtp_password)).decode() if config.smtp_password else ''
    return get_connection('django.core.mail.backends.smtp.EmailBackend',host=config.smtp_host,port=config.smtp_port,
        username=config.smtp_login,password=password,use_ssl=config.smtp_mode=='ssl',use_tls=config.smtp_mode=='tls',timeout=10)

def notify(task):
    site=task.site
    if not site.notify_email or (site.guard!='email' and not (site.network_id and 'guard' in site.network.events)):return 'Уведомления выключены'
    customer=Customer.objects.get(pk=task.value,site=site)
    n=Visit.objects.filter(site=site,customer=customer,start__gt=task.created-timedelta(days=7)).count()
    config=ServiceConfig.objects.get(pk=1)
    body=f'Точка {site.label}\nКлиент № {customer.pk} · телефон оканчивается на {customer.phone[-4:]}\nВходов за семь дней — {n}. Порог — {site.threshold}.'
    from django.conf import settings
    body+=f'\nhttps://{settings.PUBLIC_HOST}/desk/clients/?site={site.key}&client={customer.pk}'
    with smtp(config) as connection:
        if not EmailMessage('Эфир · частые входы в Wi-Fi',body,config.sender,[site.notify_email],connection=connection).send():
            raise ValueError()
    return 'Уведомление отправлено'

def run_task(job):
    now=timezone.now()
    job.attempts+=1
    try:
        if job.action in ('ssid','speed') and job.created<now-timedelta(minutes=2):
            raise ValueError()
        job.result=operation(job)
        job.success=True
    except Exception:
        if job.action in ('email','notice','login','kick') and job.attempts<4:
            job.due=now+timedelta(seconds=(60 if job.action in ('email','notice') else 3)*job.attempts)
            job.save(update_fields=['attempts','due'])
            return
        job.result='Устройство не завершило замер. Повторите попытку.' if job.action=='speed' else 'Не удалось выполнить. Проверьте подключение и настройки.'
    job.completed=timezone.now()
    job.save()

def measure(pk):
    from django.db import connections
    try:
        job=Task.objects.select_related('site').filter(pk=pk,action='speed',completed=None).first()
        if job:run_task(job)
    finally:connections.close_all()

def poll_site(pk):
    from django.db import connections
    try:
        site=Site.objects.get(pk=pk)
        if not site.network_id:return
        if Task.objects.filter(site=site,action__in=['wan','radio','provision'],completed=None).exists():return
        check(site)
    except Exception as exc:print('poll',type(exc).__name__,flush=True)
    finally:connections.close_all()

def loop():
    from .access import cleanup
    from .billing import renewals
    from .channels import update_call_status
    from django.contrib.sessions.models import Session
    from threading import Thread
    from .shared import work_queue
    Thread(target=work_queue,daemon=True).start()
    from concurrent.futures import ThreadPoolExecutor
    executor=ThreadPoolExecutor(max_workers=4)
    checking={}
    measuring={}
    tick=0
    while True:
        try:
            close_old_connections()
            for pk in Task.objects.filter(completed=None,action='speed').values_list('pk',flat=True)[:4]:
                if pk in measuring and not measuring[pk].done():continue
                measuring={k:v for k,v in measuring.items() if not v.done()}
                measuring[pk]=executor.submit(measure,pk)
            for job in Task.objects.filter(completed=None,due__lte=timezone.now()).exclude(action__in=['radio','wan','provision','speed']).select_related('site').order_by('due')[:8]:
                run_task(job)
            if time.monotonic()>=tick:
                tick=time.monotonic()+60
                busy=Task.objects.filter(action='speed',completed=None).values('site_id')
                for site in Site.objects.filter(tunnel__isnull=False,network__isnull=False).exclude(pk__in=busy).defer('image','logo','landing_html'):
                    if site.pk in checking and not checking[site.pk].done():continue
                    if configured(site):checking[site.pk]=executor.submit(poll_site,site.pk)
                cleanup()
                renewals()
                Session.objects.filter(expire_date__lt=timezone.now()).delete()
                if not Retention.objects.filter(pk=1,calls_ready=True).exists() or timezone.now().minute%5==0:update_call_status()
        except Exception as exc:
            print('worker',type(exc).__name__,flush=True)
        time.sleep(2)
