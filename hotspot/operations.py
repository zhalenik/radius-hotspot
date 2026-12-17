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
    return bool(site.tunnel and site.tunnel==os.getenv('ROUTER_ADDRESS') and site.nas==os.getenv('ROUTER_ID') and os.getenv('ROUTER_PASSWORD'))

def connect(site,timeout=5):
    import librouteros
    if not configured(site):raise ValueError('Не настроено управление точкой.')
    return librouteros.connect(site.tunnel,os.environ['ROUTER_USER'],os.environ['ROUTER_PASSWORD'],timeout=timeout,encoding='UTF-8')

def rows(api,path,columns,**filters):
    return list(api.rawCmd(path+'/print','=.proplist='+columns,*['?'+k+'='+str(v) for k,v in filters.items()]))

def radio(api):
    row=rows(api,'/interface/wireless','.id,ssid,disabled,name',name='wlan1')
    if len(row)!=1 or row[0].get('disabled',True):return None
    return row[0]

def check(site):
    state=dict(reachable=False,internet=False,wifi_ready=False)
    try:
        with closing(connect(site)) as api:
            wifi=radio(api)
            hs=rows(api,'/ip/hotspot','interface,disabled,invalid,name',interface='wlan1',name='efir')
            state.update(reachable=True,wifi_ready=bool(wifi and any(not r.get('disabled') and not r.get('invalid') for r in hs)))
            if wifi:state['wifi_name']=wifi['ssid']
            for addr in ('1.1.1.1','8.8.8.8'):
                if any(r.get('received') for r in api('/ping',address=addr,count=1)):
                    state['internet']=True
                    break
            if not site.lifetime():disconnect(api,site)
    except Exception:pass
    Site.objects.filter(pk=site.pk).update(seen=timezone.now(),**state)

def disconnect(api,site,customer_id=None):
    if customer_id is None and site.lifetime():return
    tokens=None
    if customer_id is not None:
        tokens=set(Visit.objects.filter(site=site,customer_id=customer_id,end=None).values_list('token',flat=True))
    for row in rows(api,'/ip/hotspot/active','.id,user,server'):
        if row.get('server')=='efir' and (tokens is None or row.get('user') in tokens):
            list(api('/ip/hotspot/active/remove',**{'.id':row['.id']}))

def validate_ssid(value):
    if not value.strip() or len(value.encode('utf-8'))>32 or re.search(r'[\x00-\x1f\x7f]',value):
        raise ValueError('Введите имя сети длиной от 1 до 32 байт без управляющих символов.')
    return value

def operation(task):
    site=task.site
    if task.action=='email':return notify(task)
    if task.action=='login':
        ch=Challenge.objects.filter(key=task.value,received__isnull=False,used=False,ticket__expires__gt=timezone.now(),
            ticket__binding__customer__site=site,ticket__binding__customer__blocked=False,ticket__binding__revoked=False).first()
        if not ch or not site.lifetime():return 'Заявка завершена'
        g=ch.ticket
        with closing(connect(site)) as api:
            hosts=rows(api,'/ip/hotspot/host','address,mac-address,server,authorized',address=g.ip)
            if not any(r.get('mac-address')==g.binding.mac and r.get('server')=='efir' and not r.get('authorized') for r in hosts):
                raise ValueError('Устройство не найдено')
            list(api('/ip/hotspot/active/login',**{'ip':g.ip,'mac-address':g.binding.mac,'user':g.token,'password':ticket_secret(g.token)}))
        return 'Запрос на вход передан'
    with closing(connect(site,15 if task.action=='speed' else 5)) as api:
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
            start=time.monotonic()
            result=list(api('/tool/fetch',url='https://10.245.91.1/static/type/probe.bin',output='none'))[-1]
            elapsed=time.monotonic()-start
            if result.get('status')!='finished' or result.get('downloaded')!=4096:raise ValueError()
            rate=round(4*1024*1024*8/elapsed/1e6,1)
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
    elif site.guard=='email':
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
    if site.guard!='email' or not site.notify_email:return 'Уведомления выключены'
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
        if job.action in ('email','login','kick') and job.attempts<4:
            job.due=now+timedelta(seconds=(60 if job.action=='email' else 3)*job.attempts)
            job.save(update_fields=['attempts','due'])
            return
        job.result='Не удалось выполнить. Проверьте подключение и настройки.'
    job.completed=timezone.now()
    job.save()

def loop():
    from .access import cleanup
    from .billing import renewals
    from .channels import update_call_status
    from django.contrib.sessions.models import Session
    tick=0
    while True:
        try:
            close_old_connections()
            for job in Task.objects.filter(completed=None,due__lte=timezone.now()).select_related('site').order_by('due')[:8]:
                run_task(job)
            if time.monotonic()>=tick:
                tick=time.monotonic()+60
                for site in Site.objects.filter(tunnel__isnull=False):
                    if configured(site):check(site)
                cleanup()
                renewals()
                Session.objects.filter(expire_date__lt=timezone.now()).delete()
                if not Retention.objects.filter(pk=1,calls_ready=True).exists() or timezone.now().minute%5==0:update_call_status()
        except Exception as exc:
            print('worker',type(exc).__name__,flush=True)
        time.sleep(2)
