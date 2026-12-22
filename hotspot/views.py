import json,secrets,hmac,re
from django.conf import settings as cfg
from django.http import HttpResponse,JsonResponse,Http404,HttpResponseForbidden
from django.shortcuts import get_object_or_404,render,redirect
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST,require_GET
from django.views.decorators.cache import never_cache
from django.utils import timezone
from django.db import transaction
from .access import *
from .channels import matches,request_call,active_call,call_token
from . import redial
from datetime import datetime,timezone as utc_zone
from .models import *

@csrf_exempt
@require_POST
def radius(request):
    if not cfg.BRIDGE_KEY or not hmac.compare_digest(request.headers.get('X-Bridge',''),cfg.BRIDGE_KEY) or request.get_host()!='web':
        return HttpResponseForbidden()
    try:
        d=json.loads(request.body)
        from django.db.models import Q
        if not d['source']:return HttpResponseForbidden()
        site=Site.objects.get(Q(source=d['source'],tunnel__isnull=True)|Q(tunnel=d['source']),nas=d['nas'])
        if d.get('status'):
            accounting(site,d)
            return JsonResponse({'ttl':0})
        ttl=authorize(site,d)
        if ttl:return JsonResponse({'ttl':ttl})
    except (ValueError,TypeError,KeyError,Site.DoesNotExist):pass
    return HttpResponseForbidden()

def health(request):
    return JsonResponse({'ready':Retention.objects.filter(pk=1).exists()})

def internal(request):
    return bool(cfg.PILOT_KEY and hmac.compare_digest(request.headers.get('X-Pilot',''),cfg.PILOT_KEY))

def logo(request,key):
    site=get_object_or_404(Site,key=key)
    if not site.logo:raise Http404()
    return HttpResponse(bytes(site.logo),content_type='image/png')

def art(request,key):
    site=get_object_or_404(Site,key=key)
    if not site.image:raise Http404()
    return HttpResponse(bytes(site.image),content_type='image/webp')

@never_cache
def landing(request):
    if internal(request):
        return redirect('http://'+get_object_or_404(Site,tunnel=request.headers.get('X-Efir-Peer'),role='gateway').gateway+'/login')
    if request.user.is_authenticated:return redirect('/desk/')
    from .marketing import landing_page
    return landing_page(request)

@csrf_exempt
@require_POST
def arrive(request,key):
    site=get_object_or_404(Site,key=key)
    source=request.headers.get('X-Efir-Peer')
    trusted=internal(request) and (site.tunnel==source if source else cfg.PILOT_NAS==site.nas)
    if site.virtual or (site.material and not site.network_id) or site.role!='gateway' or (site.network_id and site.network.mode!='hotspot') or not trusted:
        return HttpResponseForbidden('Откройте страницу из сети точки.')
    try:
        device=mac(request.POST.get('mac',''))
        ip=ip_for(site,request.POST.get('ip',''))
    except ValueError:return HttpResponse('Проверьте подключение к Wi-Fi.',status=400)
    old=request.session.get('entry')
    request.session['entry']=[site.pk,device,ip,timezone.now().timestamp(),internal(request)]
    scope=f'guest:{site.pk}:{device}:{ip}'
    pending_call=active_call(scope)
    if not pending_call and internal(request):
        from datetime import timedelta
        pending_call=Challenge.objects.filter(scope=scope,kind='call',used=True,payload__isnull=False,
            ticket__used__gt=timezone.now()-timedelta(seconds=60),ticket__binding__revoked=False,
            ticket__token__in=Visit.objects.filter(site=site,mac=device,ip=ip,end=None).values('token')).first()
    if pending_call:
        request.session['pending']=redial.unpack(pending_call)[:4]
        request.session['challenge']=[pending_call.key,'call']
        return redirect('/join/')
    if old and old[:3]==[site.pk,device,ip] and timezone.now().timestamp()-old[3]<300 and request.session.get('challenge',[None,None])[1]!='call':
        return redirect('/join/')
    request.session.pop('challenge',None)
    request.session.pop('pending',None)
    return redirect('/join/')

def finish(request,customer,device,ip,method,binding=None):
    site=customer.site
    if not site.lifetime():return redirect('/join/')
    if customer.blocked:return denied(request,site,blocked=True)
    with transaction.atomic():
        accepted=request.session.get('pending')
        stamp=datetime.fromtimestamp(accepted[2],utc_zone.utc) if accepted else None
        ticket,raw=issue(customer,device,ip,method,binding,stamp)
    request.session.pop('pending',None)
    request.session.pop('entry',None)
    request.session['connected']=site.pk
    request.session['connected_token']=ticket.token
    request.session['after_login']=True
    request.session.pop('challenge',None)
    response=render(request,'pass.html',{'url':'http://'+site.gateway+'/login#'+ticket.token+'.'+ticket_secret(ticket.token)})
    if raw and site.remember and method!='lookup':
        response.set_cookie('hs_'+site.key,raw,max_age=site.remember*86400,secure=True,httponly=True,samesite='Lax')
    return response

@never_cache
def join(request):
    entry=request.session.get('entry')
    if not entry or timezone.now().timestamp()-entry[3]>900 or entry[4]!=internal(request):
        return render(request,'note.html',{'message':'Откройте уведомление о входе в сеть Wi-Fi ещё раз.'},status=400)
    pk,device,ip,*_=entry
    site=get_object_or_404(Site,pk=pk)
    if request.headers.get('X-Efir-Peer') and request.headers['X-Efir-Peer']!=site.tunnel:return HttpResponseForbidden()
    scope=f'guest:{site.pk}:{device}:{ip}'
    policy=current_policy()
    pending=request.session.get('pending')
    challenge=request.session.get('challenge')
    info=dict(site=site,style=site.theme,closed=not site.lifetime(),policy=policy,number='',
              schedule=schedule(site),calls=bool(call_token(site)),messages_on=site.messages_enabled)
    if info['closed']:return render(request,'join.html',info)
    if request.method=='GET' and not pending and not site.only_clients:
        b=Binding.objects.filter(digest=digest('browser',request.COOKIES.get('hs_'+site.key,'')),
            customer__site=site,revoked=False).first()
        # A portal may open before the NAS gets its MAC response. The one-time ticket
        # can only be used by the same MAC and address at the matching RADIUS peer.
        if not b and site.tunnel and site.mac_secret and internal(request):
            latest=Binding.objects.filter(customer__site=site,mac=device).order_by('-created','-pk').first()
            if latest and recent(latest) and not latest.customer.pilot and not latest.customer.blocked and verified_binding(latest):
                b=latest
        if b and recent(b) and (not b.customer.pilot or (pilot(site) and internal(request))) and b.customer.document==policy:
            if b.mac!=device:
                if not b.customer.pilot and not b.customer.blocked and internal(request) and site.tunnel:
                    with transaction.atomic():
                        locked=Binding.objects.select_for_update().get(pk=b.pk)
                        if recent(locked) and locked.mac==b.mac and locked.digest==b.digest:
                            Binding.objects.filter(customer__site=site,mac=device,revoked=False).update(revoked=True)
                            raw=secrets.token_urlsafe(32)
                            locked.mac=device
                            locked.digest=digest('browser',raw)
                            locked.save(update_fields=['mac','digest'])
                            response=finish(request,b.customer,device,ip,'return',locked)
                            response.set_cookie('hs_'+site.key,raw,max_age=max(1,int((locked.until-timezone.now()).total_seconds())),secure=True,httponly=True,samesite='Lax')
                            return response
            else:return finish(request,b.customer,device,ip,'return',b)
    def reset():
        if challenge and challenge[1]=='call':redial.cancel(challenge[0],scope)
        request.session.pop('pending',None)
        request.session.pop('challenge',None)
        return redirect('/join/')
    def complete(method):
        customer,_=Customer.objects.get_or_create(site=site,phone=number)
        customer.document=policy
        return finish(request,customer,device,ip,method)
    if (pending and (not policy or pending[1]!=policy.pk or len(pending)<4 or pending[3]!=redial.mode(site))) or (challenge and not pending):return reset()
    if pending:
        number=pending[0]
        info.update(pending=True,number='+7 ••• ••• '+number[-4:])
    if challenge:
        key,kind=challenge
        info.update(challenge=kind)
        if kind=='call':
            ch=Challenge.objects.filter(key=key,scope=scope,kind='call').first()
            if not ch or not ch.expires:return reset()
            if ch.received:
                if request.POST.get('poll'):return JsonResponse({'waiting':False,'left':0})
                return redial.resume(request,site,ch,scope)
            if ch.used:return reset()
            info.update(receiver=ch.receiver,left=max(0,int((ch.expires-timezone.now()).total_seconds())))
    if request.method=='POST':
        try:
            p=request.POST
            if p.get('reset'):return reset()
            if p.get('back') and pending:
                if challenge and challenge[1]=='call':redial.cancel(challenge[0],scope)
                request.session.pop('challenge',None)
                return redirect('/join/')
            if challenge:
                if kind=='call':
                    if p.get('poll'):return JsonResponse({'waiting':not bool(ch.received),'left':info['left']})
                    raise ValueError('Звонок пока не получен.')
                elif not site.messages_enabled or kind!=site.delivery or not confirm(key,scope,number,p.get('otp','')):
                    raise ValueError('Код неверный или истёк.')
                return complete(kind)
            if pending:
                mode=p.get('method')
                if mode=='call' and info['calls']:
                    ch=request_call(number,scope,device,site,pending)
                    kind='call'
                elif mode=='message' and site.messages_enabled:
                    ch=request_code(number,scope,device,site)
                    kind=site.delivery
                else:raise ValueError('Выберите доступный способ подтверждения.')
                request.session['challenge']=[ch,kind]
                return redirect('/join/')
            info['number']=number=phone(p.get('phone',''))
            if not p.get('accept') or not policy:raise ValueError('Подтвердите согласие на обработку данных.')
            if p.get('version')!=str(policy.pk):raise ValueError('Документы обновились. Ознакомьтесь с новой редакцией.')
            reserved=Customer.objects.filter(site=site,phone=number,pilot=True).exists()
            if reserved and not (internal(request) and pilot(site)):
                raise ValueError('Этот номер зарезервирован. Введите свой номер телефона.')
            if not reserved and not info['calls'] and not (site.messages_enabled and (cfg.SMS or site.delivery=='service')):
                raise ValueError('Отправка SMS выключена. Обратитесь к администратору.')
            if Customer.objects.filter(site=site,phone=number,blocked=True).exists():return denied(request,site,blocked=True)
            found=matches(site,number,scope,device)
            if site.only_clients and not found:return denied(request,site)
            request.session['pending']=[number,policy.pk,timezone.now().timestamp(),redial.mode(site)]
            if reserved:return complete('test')
            if site.auto_confirm and found:return complete('lookup')
            return redirect('/join/')
        except ValueError as exc:info['error']=str(exc)
    return render(request,'join.html',info)

def denied(request,site,blocked=False):
    request.session.pop('pending',None)
    request.session.pop('challenge',None)
    return render(request,'join.html',dict(site=site,style=site.theme,denied=True,blocked=blocked))

def schedule(site):
    def t(x):return '%02d:%02d'%divmod(x,60)
    if not site.hours:return [('Каждый день','Круглосуточно')]
    return [(day,(t(s[0])+' – '+t(s[1])) if s else 'Закрыто') for day,s in zip('Пн Вт Ср Чт Пт Сб Вс'.split(),site.hours)]

def docs(request):
    doc=current_policy()
    section=request.GET.get('section','privacy')
    if not doc:raise Http404()
    if section=='pdf' and doc.original:
        return HttpResponse(bytes(doc.original),content_type='application/pdf',headers={'Content-Disposition':'inline; filename="privacy.pdf"'})
    if section=='offer' and not request.user.is_authenticated:raise Http404()
    if section not in ('privacy','consent','owner','offer'):raise Http404()
    return render(request,'policy.html',{'doc':doc,'section':section})

from django.views.decorators.clickjacking import xframe_options_sameorigin

@never_cache
@xframe_options_sameorigin
def ad_content(request):
    if request.GET.get('preview') and request.user.is_authenticated:
        from .reports import profiles as sites
        site=get_object_or_404(sites(request.user),key=request.GET['preview'])
    else:
        site=get_object_or_404(Site,pk=request.session.get('connected'),landing_mode='html')
    response=HttpResponse(site.landing_html,content_type='text/html; charset=utf-8')
    response['Content-Security-Policy']="sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src https: data:; font-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
    response['Referrer-Policy']='no-referrer'
    return response

@never_cache
def welcome(request):
    site=Site.objects.filter(pk=request.session.get('connected')).first()
    if not site and internal(request):
        site=Site.objects.filter(tunnel=request.headers.get('X-Efir-Peer'),role='gateway',virtual=False).first()
        if site:request.session['connected']=site.pk
    fresh=request.session.pop('after_login',False)
    if site and fresh and site.landing_mode=='url' and site.landing_url and not request.GET.get('stay'):
        return redirect(site.landing_url)
    return render(request,'note.html',{'site':site,'style':site.theme if site else {},'message':'Вы подключены'})

@require_POST
def leave(request):
    site=get_object_or_404(Site,pk=request.session.get('connected'))
    Binding.objects.filter(digest=digest('browser',request.COOKIES.get('hs_'+site.key,'')),customer__site=site).update(revoked=True)
    token=request.session.pop('connected_token',None)
    if token:Binding.objects.filter(customer__site=site,grant__token=token,grant__used__isnull=False).update(revoked=True)
    request.session.pop('connected',None)
    request.session.pop('after_login',None)
    response=redirect('http://'+site.gateway+'/logout')
    response.delete_cookie('hs_'+site.key,samesite='Lax')
    return response
