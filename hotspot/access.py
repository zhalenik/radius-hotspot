import hashlib,hmac,re,secrets,ipaddress
from datetime import timedelta
import requests
from django.conf import settings as cfg
from django.db import transaction
from django.utils import timezone
from .models import Binding,Grant,Customer,Challenge,Charge,Retention,Site,Visit,Policy,Traffic,Task

def digest(*values):
    return hmac.new(cfg.SECRET_KEY.encode(),'\0'.join(map(str,values)).encode(),'sha256').hexdigest()

def phone(raw):
    v=re.sub(r'[\s()+-]','',raw)
    if re.fullmatch(r'9[0-9]{9}',v):return '+7'+v
    if re.fullmatch(r'[78][0-9]{10}',v):return '+7'+v[1:]
    raise ValueError('Укажите номер с кодом страны +7.')

def mac(raw):
    v=raw.upper().replace('-',':')
    if not re.fullmatch(r'(?:[A-F0-9]{2}:){5}[A-F0-9]{2}',v):raise ValueError('Нет данных устройства.')
    return v

def ip_for(site,raw):
    addr=ipaddress.IPv4Address(raw)
    net=ipaddress.IPv4Network(site.gateway+'/24',strict=False)
    if addr not in net or addr in (net.network_address,net.broadcast_address) or str(addr)==site.gateway:raise ValueError()
    return str(addr)

def current_policy():
    return Policy.objects.filter(published=True,archived=False).order_by('-created').first()

def pilot(site):
    return cfg.PILOT and cfg.PILOT_NAS==site.nas and site.source==cfg.NAS_SOURCE and Retention.objects.filter(pk=1,pilot=True).exists()

def recent(binding):
    return not binding.revoked and binding.until>timezone.now() and binding.created+timedelta(days=binding.customer.site.remember)>timezone.now()

def issue(customer,device,ip,method,binding=None,accepted_at=None):
    now=timezone.now()
    raw=None
    if not binding:
        raw=secrets.token_urlsafe(32)
        Binding.objects.filter(customer=customer,mac=device,revoked=False).update(revoked=True)
        binding=Binding.objects.create(customer=customer,mac=device,digest=digest('browser',raw),
            until=now+timedelta(days=0 if method=='lookup' else customer.site.remember))
    customer.last=now
    customer.save(update_fields=['last','document'])
    ticket=Grant.objects.create(binding=binding,policy=customer.document,accepted_at=accepted_at,ip=ip,expires=now+timedelta(seconds=75),method=method)
    return ticket,raw

def ticket_secret(token):
    return digest('radius-ticket',token)[:40]

def request_code(number,scope,remote,site=None):
    from .channels import reserve,post,credential,selected,template
    kind=site.delivery if site else 'sms'
    if site and not site.messages_enabled:raise ValueError('Подтверждение сообщением выключено.')
    from .channels import service_token
    token=service_token()
    path='codes/sms'
    body={'phone':number,'template':'Код регистрации в Эфире — {code}. Действует 5 минут.'}
    if site:
        body['template']=template(site.message_template,site.label)
    if kind=='service':
        link=selected(site)
        if not link.allows_delivery:raise ValueError('Сервис рассылки недоступен.')
        token=credential(link)
        path=f'branches/{link.branch}/codes/chatpush' if link.branch else 'codes'
        body['template']=site.message_template
    elif not cfg.SMS or not token:raise ValueError('Отправка SMS выключена.')
    ch=reserve(kind,number,scope,remote,site)
    r=post(path,body,token)
    try:
        otp=r.json() if r.status_code==200 else None
        if not isinstance(otp,str) or not re.fullmatch('[0-9]{6}',otp):raise ValueError()
    except ValueError:
        raise ValueError('Не удалось подтвердить отправку сообщения. Повторите позже.') from None
    with transaction.atomic():
        ch.proof=digest('otp',ch.key,otp)
        ch.save(update_fields=['proof'])
        if site and kind=='sms':
            Charge.objects.create(site=site,kind='SMS',amount=site.plan.sms if site.plan else 0,reference=ch.key)
    return ch.key

@transaction.atomic
def confirm(key,scope,number,otp):
    ch=Challenge.objects.select_for_update().filter(key=key,scope=scope,number_hash=digest('number',number),used=False,
        created__gt=timezone.now()-timedelta(minutes=5),attempts__lt=5).first()
    if not ch or not ch.proof:return False
    ok=hmac.compare_digest(ch.proof,digest('otp',key,otp))
    ch.attempts+=1
    if ok or ch.attempts>=5:ch.used=True;ch.proof=''
    ch.save()
    return ok

@transaction.atomic
def authorize(site,d):
    now=timezone.now()
    ttl=site.lifetime(now)
    if ttl<1:return 0
    g=Grant.objects.select_for_update().select_related('binding__customer').filter(
        token=d['user'],expires__gt=now,binding__customer__site=site,binding__revoked=False,binding__mac=mac(d['mac'])).first()
    if not g or (d.get('ip') and d['ip']!=g.ip):return 0
    if g.binding.customer.blocked:return 0
    if g.method=='lookup' and not site.auto_confirm:return 0
    if site.only_clients and g.method=='return':return 0
    if g.binding.customer.pilot and (not pilot(site) or d.get('source',site.source)!=site.source):return 0
    if g.method=='return' and not recent(g.binding):return 0
    if not hmac.compare_digest(ticket_secret(g.token),d['pass']):return 0
    fingerprint=digest('radius',site.pk,d['user'],d.get('sid'),d['mac'],d.get('ip'))
    if g.used and (not d.get('sid') or g.request_id!=fingerprint or g.used<now-timedelta(seconds=8)):return 0
    if not g.used:
        g.used=now;g.request_id=fingerprint;g.save()
        Challenge.objects.filter(ticket=g).update(used=True)
    return ttl

@transaction.atomic
def accounting(site,d):
    kind=d['status']
    if kind not in ('Start','Stop','Interim-Update','Alive'):return
    if not d.get('sid') or len(d['sid'])>128:return
    g=Grant.objects.select_for_update().filter(token=d['user'],binding__customer__site=site,used__isnull=False).first()
    if not g:return
    dev=g.binding
    if d.get('mac') and dev.mac!=mac(d['mac']):return
    def n(key):return max(0,int(d.get(key) or 0))
    now=timezone.now()-timedelta(seconds=min(n('delay'),86400))
    uptime=n('seconds')
    ip=d.get('ip') or g.ip
    v,created=Visit.objects.get_or_create(site=site,sid=d['sid'],token=g.token,defaults=dict(
        customer=dev.customer,accepted_at=g.accepted_at,policy=g.policy or dev.customer.document,ip=ip,mac=dev.mac,method=g.method,start=now-timedelta(seconds=uptime),last=now))
    if v.end and not v.estimated:return
    if created:
        from .operations import guard_check
        guard_check(site,dev.customer,now)
    if kind=='Start':
        if v.started:return
        v.started=True
        v.start=min(v.start,now)
    elif kind=='Stop':
        v.end=max(v.start,now);v.estimated=False;v.cause=d.get('cause','')[:90] or 'Stop'
    else:
        if not created and uptime<=v.uptime:return
        v.updates+=1;v.end=None;v.estimated=False;v.cause=''
    v.last=max(v.last,now)
    v.uptime=max(v.uptime,uptime)
    previous=(v.rx,v.tx)
    v.rx=max(v.rx,n('rx')+(n('rx_hi')<<32))
    v.tx=max(v.tx,n('tx')+(n('tx_hi')<<32))
    v.packets_in=max(v.packets_in,n('pin'))
    v.packets_out=max(v.packets_out,n('pout'))
    v.save()
    if previous!=(v.rx,v.tx):
        bucket,_=Traffic.objects.get_or_create(visit=v,hour=now.replace(minute=0,second=0,microsecond=0))
        bucket.up+=v.rx-previous[0]
        bucket.down+=v.tx-previous[1]
        bucket.save()

def cleanup(now=None):
    from django.db.models import F,Q
    now=now or timezone.now()
    policy=Retention.objects.get(pk=1)
    def age(days):return now-timedelta(days=max(1,days))
    Visit.objects.filter(end=None,last__lt=now-timedelta(seconds=210)).update(end=F('last'),estimated=True,cause='Нет обновлений')
    Challenge.objects.filter(created__lt=now-timedelta(minutes=5)).exclude(proof='').update(used=True,proof='')
    Challenge.objects.filter(created__lt=age(policy.challenges)).delete()
    Charge.objects.filter(when__lt=age(policy.events)).delete()
    if policy.sessions:Visit.objects.filter(end__lt=age(policy.sessions)).delete()
    Task.objects.filter(completed__lt=age(7)).delete()
    Challenge.objects.filter(kind='call',expires__lt=now-timedelta(minutes=5)).exclude(payload=None).update(payload=None)
    Grant.objects.filter(expires__lt=age(1)).exclude(token__in=Visit.objects.filter(end=None).values('token')).delete()
    Binding.objects.filter(Q(until__lt=age(policy.bindings))|Q(revoked=True,created__lt=age(policy.bindings))).exclude(grant__isnull=False).delete()
    Customer.objects.filter(last__lt=age(policy.clients),pilot=False,blocked=False,binding__isnull=True).delete()
