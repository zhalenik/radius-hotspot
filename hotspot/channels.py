"""Server-side verification. Only the branch selected for this site may be used."""
import base64, hmac, re, json
from datetime import timedelta
import requests
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings as cfg
from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from .models import Challenge, Retention, ServiceConfig,Task
from .access import digest, phone

def vault():
    return Fernet(base64.urlsafe_b64encode(bytes.fromhex(digest('branch-token-v1'))))

def selected(site):
    link=site.integration
    if not link or link.site_id!=site.pk or link.provider!='gatebot':
        raise ValueError('Выберите подключение для этой точки.')
    return link

def credential(link):
    try:return vault().decrypt(bytes(link.credential)).decode()
    except InvalidToken:raise ValueError('Обновите подключение в кабинете.') from None

def post(path,body,token,timeout=9):
    if not token or not cfg.GATEBOT_URL.startswith('https://'):
        raise ValueError('Сервис подтверждения недоступен.')
    try:
        return requests.post(cfg.GATEBOT_URL.rstrip('/')+'/api/v1/'+path,
            headers={'Authorization':'Bearer '+token},json=body,timeout=(3,timeout),allow_redirects=False)
    except requests.RequestException:
        raise ValueError('Сервис временно недоступен. Повторите позже.') from None

def permissions(token):
    if not re.fullmatch(r'[\x21-\x7e]{16,512}',token):raise ValueError('Проверьте API-токен.')
    # An empty payload checks method permissions without sending a code or querying a client.
    def check(method):
        status=post(method,{},token,4).status_code
        if status==400:return True
        if status==403:return False
        raise ValueError('Проверьте токен или повторите подключение позже.')
    lookup,delivery=check('clients/lookup'),check('codes')
    if not lookup and not delivery:raise ValueError('Нужен токен филиала с правом поиска клиентов или отправки кодов.')
    return lookup,delivery

def service_token():
    config=ServiceConfig.objects.filter(pk=1).first()
    if config and config.token:
        try:return vault().decrypt(bytes(config.token)).decode()
        except InvalidToken:return ''
    return cfg.GATEBOT_TOKEN

def update_call_status():
    # A probe contains neither phone nor callback address and cannot create a request.
    token=service_token()
    if not token:return
    try:status=post('calls/verify',{},token,4).status_code
    except ValueError:return
    if status in (400,401,403,404):
        Retention.objects.filter(pk=1).update(calls_ready=status==400)

def call_token(site):
    if not site.calls_enabled:return ''
    if cfg.CALLS or Retention.objects.filter(pk=1,calls_ready=True).exists():
        return service_token()
    return ''

def template(value,label):
    text=value.strip()
    rest=text.replace('{code}','').replace('{branch_name}','')
    if '{code}' not in text or '{' in rest or '}' in rest:
        raise ValueError('Добавьте тег {code}. Также доступен {branch_name}.')
    result=text.replace('{branch_name}',label)
    if len(text)>1024 or len(result)>1024 or '{' in label or '}' in label:
        raise ValueError('Проверьте название и длину сообщения. Максимум 1024 символа с подстановками.')
    return result

def reserve(kind,number,scope,remote,site):
    now=timezone.now()
    nh=digest('number',number)
    rh=digest('source',remote)
    with transaction.atomic():
        Retention.objects.select_for_update().get(pk=1)
        window=Challenge.objects.filter(created__gte=now-timedelta(hours=1))
        own=window.filter(number_hash=nh)
        if kind in ('sms','service'):
            group=own.filter(kind__in=['sms','service'])
            if scope in ('login','signup'):group=group.exclude(scope__startswith='invite:')
        else:group=own.filter(kind=kind)
        if (group.filter(created__gte=now-timedelta(seconds=12 if kind=='lookup' else 60)).exists()
            or group.count()>=10 or window.filter(source_hash=rh).count()>=35
            or (site and window.filter(scope__startswith=f'guest:{site.pk}:',kind=kind).count()>=60)):
            raise ValueError('Слишком много запросов. Попробуйте позже.')
        return Challenge.objects.create(number_hash=nh,source_hash=rh,scope=scope,kind=kind)

def matches(site,number,scope,remote):
    if not (site.auto_confirm or site.only_clients):return False
    try:
        link=selected(site)
        if not link.allows_lookup:raise ValueError()
        reserve('lookup',number,scope,remote,site)
        path=f'branches/{link.branch}/clients/lookup' if link.branch else 'clients/lookup'
        r=post(path,{'phone':number},credential(link),5)
        if r.status_code!=200 or type(r.json().get('found')) is not bool:raise ValueError()
        return r.json()['found']
    except (ValueError,AttributeError):
        if site.only_clients:raise ValueError('Не удалось проверить доступ. Попробуйте позже или обратитесь к администратору.') from None
        return False

def call_secret(key):
    return digest('incoming-call-v1',key)

def request_call(number,scope,remote,site,pending=None):
    previous=active_call(scope)
    if previous and previous.number_hash==digest('number',number):return previous.key
    token=call_token(site)
    if not token:raise ValueError('Звонки временно недоступны.')
    ch=reserve('call',number,scope,remote,site)
    r=post('calls/verify',{'phone':number,'reference':ch.key,'webhook_secret':call_secret(ch.key),
        'webhook_url':f'https://{cfg.PUBLIC_HOST}/callback/call/{ch.key}/'},token)
    if r.status_code==409:raise ValueError('Для номера уже ожидается звонок. Повторите через две минуты.')
    try:
        if r.status_code!=202:raise ValueError()
        data=r.json()
        ch.receiver=phone(data['modem_phone'])
        ch.external_id=data['request_id']
        until=parse_datetime(data['expires_at'])
        if not isinstance(ch.external_id,str) or not 1<=len(ch.external_id)<=128 or not until or timezone.is_naive(until):
            raise ValueError()
        ch.expires=min(until,timezone.now()+timedelta(seconds=120))
        if ch.expires<=timezone.now():raise ValueError()
        ch.payload=vault().encrypt(json.dumps(pending).encode()) if pending else None
        ch.save(update_fields=['receiver','external_id','expires','payload'])
        return ch.key
    except (ValueError,KeyError,TypeError):
        raise ValueError('Сейчас звонок недоступен. Попробуйте позже.') from None

@csrf_exempt
@require_POST
@transaction.atomic
def callback(request,key):
    if not re.fullmatch('[a-f0-9]{24}',key) or int(request.META.get('CONTENT_LENGTH') or 0)>8192:
        return HttpResponse(status=400)
    raw=request.body
    expected='sha256='+hmac.digest(call_secret(key).encode(),raw,'sha256').hex()
    sig=request.headers.get('X-GateBot-Signature','')
    if not sig.isascii() or not hmac.compare_digest(sig,expected):return HttpResponse(status=403)
    ch=Challenge.objects.select_for_update().filter(kind='call',key=key).first()
    if not ch or not ch.external_id:return HttpResponse(status=409)
    try:
        data=json.loads(raw)
        when=parse_datetime(data['received_at'])
        valid=(data['event']=='call_received' and data['request_id']==ch.external_id
            and request.headers.get('Idempotency-Key')==ch.external_id and data['reference']==key
            and digest('number',phone(data['phone']))==ch.number_hash and phone(data['modem_phone'])==ch.receiver
            and when and timezone.is_aware(when) and ch.created-timedelta(seconds=2)<=when<=ch.expires
            and when<=timezone.now()+timedelta(seconds=2))
    except (KeyError,ValueError,TypeError):valid=False
    if not valid:return HttpResponse(status=400)
    if not ch.received and not ch.used and timezone.now()<=ch.expires+timedelta(seconds=90):
        ch.received=when
        ch.save(update_fields=['received'])
        if ch.payload:
            from .redial import prepare
            ticket=prepare(ch)
            if ticket and ticket.binding.customer.site.tunnel:
                Task.objects.create(site_id=ticket.binding.customer.site_id,action='login',value=ch.key)
    return HttpResponse(status=204)

def active_call(scope):
    from django.db.models import Q
    now=timezone.now()
    return Challenge.objects.filter(scope=scope,kind='call',used=False,payload__isnull=False).filter(
        Q(expires__gt=now)|Q(received__isnull=False,expires__gt=now-timedelta(seconds=90))).order_by('-created').first()

@transaction.atomic
def consume_call(key,scope,number):
    ch=Challenge.objects.select_for_update().filter(key=key,scope=scope,kind='call',
        number_hash=digest('number',number),used=False,received__isnull=False,
        expires__gt=timezone.now()-timedelta(seconds=90)).first()
    if not ch:return False
    ch.used=True
    ch.save(update_fields=['used'])
    return True
