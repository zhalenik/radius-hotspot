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
        Binding.objects.filter(customer__site=customer.site,mac=device,revoked=False).update(revoked=True)
        binding=Binding.objects.create(customer=customer,mac=device,digest=digest('browser',raw),
            until=now+timedelta(days=0 if method=='lookup' else customer.site.remember))
    customer.last=now
    customer.save(update_fields=['last','document'])
    ticket=Grant.objects.create(binding=binding,policy=customer.document,accepted_at=accepted_at,ip=ip,expires=now+timedelta(seconds=75),method=method)
    return ticket,raw

def ticket_secret(token):
    return digest('radius-ticket',token)[:40]

def request_code(number,scope,remote,site=None,custom=None):
    from .channels import reserve,post,credential,selected,template
    kind=site.delivery if site else 'sms'
    if site and not site.messages_enabled:raise ValueError('Подтверждение сообщением выключено.')
    from .channels import service_token
    token=service_token()
    path='codes/sms'
    body={'phone':number,'template':'Код регистрации в Эфире — {code}. Действует 5 минут.'}
    if scope=='login':body['template']='Код входа в Эфир — {code}. Никому не сообщайте код.'
    if custom:body['template']=custom
    if site:
        body['template']=template(site.message_template,site.branch_name)
    if kind=='service':
        link=selected(site)
        if not link.allows_delivery:raise ValueError('Сервис рассылки недоступен.')
        token=credential(link)
        path=f'branches/{link.branch}/codes/chatpush' if link.branch else 'codes'
        body['template']=site.message_template
    elif not cfg.SMS or not token:raise ValueError('Отправка SMS выключена.')
    ch=reserve(kind,number,scope,remote,site)
    reservation=None
    if kind=='sms' and site and site.network_id:
        from .billing import reserve_sms
        reservation=reserve_sms(site.network.company_id,ch.key,site)
    try:
        r=post(path,body,token)
        otp=r.json() if r.status_code==200 else None
        if not isinstance(otp,str) or not re.fullmatch('[0-9]{6}',otp):raise ValueError()
    except ValueError:
        if reservation:
            from .billing import release_sms
            release_sms(reservation)
        raise ValueError('Не удалось подтвердить отправку сообщения. Повторите позже.') from None
    with transaction.atomic():
        ch.proof=digest('otp',ch.key,otp)
        ch.save(update_fields=['proof'])
        if site and kind=='sms' and not reservation:
            Charge.objects.create(site=site,kind='SMS',amount=site.plan.sms if site.plan else 0,reference=ch.key)
    if reservation and site.network.company.plan.sms_limit:
        from .billing import usage
        from .operations import queue_event
        if usage(site.network.company)['sms']>=site.network.company.plan.sms_limit:queue_event(site,'limit')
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

def device_name(value):
    return bool(re.fullmatch(r'(?i)[a-f0-9]{2}([:-][a-f0-9]{2}){5}',value))

def verified_binding(b):
    if Grant.objects.filter(binding=b,method__in=['call','sms','service'],used__isnull=False).exists():return True
    return Visit.objects.filter(site=b.customer.site,customer=b.customer,mac=b.mac,start__gte=b.created-timedelta(seconds=5),method__in=['sms','call','service']).exists()

def restore_device(site,d,ttl,now):
    from .channels import vault
    # The per-router password is submitted only by the authenticated NAS in the tunnel.
    if not site.tunnel or not site.mac_secret or d.get('source')!=site.tunnel or site.only_clients:return 0
    if not hmac.compare_digest(vault().decrypt(bytes(site.mac_secret)),d.get('pass','').encode()):return 0
    device=mac(d['mac'])
    if mac(d['user'])!=device:return 0
    sid=d.get('sid','')
    if len(sid)>128:return 0
    ip=ip_for(site,d['ip']) if d.get('ip') else None
    b=Binding.objects.select_for_update().filter(customer__site=site,mac=device).order_by('-created','-pk').first()
    if not b or b.revoked or b.customer.pilot or b.customer.blocked or not b.customer.document_id or b.customer.document!=current_policy():return 0
    prior=verified_binding(b)
    fresh=Challenge.objects.filter(ticket__binding=b,kind='call',received__gt=now-timedelta(minutes=4),used=False).first()
    if not fresh and (not prior or not recent(b)):return 0
    if sid and Grant.objects.filter(binding=b,method='device',router_sid=sid,used__gte=now-timedelta(seconds=12)).exists():return ttl
    if not ip:
        ip=Visit.objects.filter(site=site,mac=device,customer=b.customer).order_by('-start').values_list('ip',flat=True).first()
        if not ip and fresh:ip=fresh.ticket.ip
        if not ip:return 0
    if fresh:
        if not site.calls_enabled:return 0
        g=fresh.ticket
        if g.used:return 0
        g.ip=ip
        fresh.used=True
        fresh.save(update_fields=['used'])
    else:g,_=issue(b.customer,device,ip,'device',b)
    g.used=now
    g.router_sid=sid or '-'
    g.save(update_fields=['used','router_sid','ip'])
    return ttl

@transaction.atomic
def authorize(site,d):
    now=timezone.now()
    ttl=site.lifetime(now)
    if ttl<1 or site.role!='gateway' or (site.network_id and site.network.mode!='hotspot'):return 0
    if device_name(d['user']):return restore_device(site,d,ttl,now)
    g=Grant.objects.select_for_update().select_related('binding__customer').filter(
        token=d['user'],expires__gt=now,binding__customer__site=site,binding__revoked=False,binding__mac=mac(d['mac'])).first()
    if not g or (d.get('ip') and d['ip']!=g.ip):return 0
    if g.binding.customer.blocked:return 0
    if g.method=='lookup' and not site.auto_confirm:return 0
    if g.method=='call' and not site.calls_enabled:return 0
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
    if device_name(d['user']):
        device=mac(d['user'])
        previous=Visit.objects.filter(site=site,mac=device,sid=d['sid']).first()
        candidates=Grant.objects.select_for_update().filter(binding__customer__site=site,binding__mac=device,used__isnull=False).exclude(router_sid='')
        g=candidates.filter(token=previous.token).first() if previous else candidates.filter(router_sid__in=[d['sid'],'-'],used__gte=timezone.now()-timedelta(minutes=3)).order_by('-used').first()
        if g and g.router_sid=='-':
            g.router_sid=d['sid']
            g.save(update_fields=['router_sid'])
    else:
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
    Grant.objects.filter(expires__lt=age(1)).exclude(binding__revoked=False,binding__until__gt=now,method__in=['call','sms','service'],used__isnull=False).exclude(token__in=Visit.objects.filter(end=None).values('token')).delete()
    Binding.objects.filter(Q(until__lt=age(policy.bindings))|Q(revoked=True,created__lt=age(policy.bindings))).exclude(grant__isnull=False).delete()
    Customer.objects.filter(last__lt=age(policy.clients),pilot=False,blocked=False,binding__isnull=True).delete()
