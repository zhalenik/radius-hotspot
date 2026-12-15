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
        site=Site.objects.get(Q(source=d['source'])|Q(tunnel=d['source']),nas=d['nas'])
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

def art(request,key):
    site=get_object_or_404(Site,key=key)
    if not site.image:raise Http404()
    return HttpResponse(bytes(site.image),content_type='image/webp')

def landing(request):
    if internal(request):
        return redirect('http://'+Site.objects.get(nas=cfg.PILOT_NAS).gateway+'/login')
    return redirect('/desk/')

@csrf_exempt
@require_POST
def arrive(request,key):
    site=get_object_or_404(Site,key=key)
    if (cfg.PILOT_NAS==site.nas and not internal(request)) or (internal(request) and cfg.PILOT_NAS!=site.nas):
        return HttpResponseForbidden('Откройте страницу из сети точки.')
    try:
        device=mac(request.POST.get('mac',''))
        ip=ip_for(site,request.POST.get('ip',''))
    except ValueError:return HttpResponse('Проверьте подключение к Wi-Fi.',status=400)
    request.session['entry']=[site.pk,device,ip,timezone.now().timestamp(),internal(request)]
    request.session.pop('challenge',None)
    return redirect('/join/')

def finish(request,customer,device,ip,method,binding=None):
    site=customer.site
    if not site.lifetime():return redirect('/join/')
    with transaction.atomic():
        ticket,raw=issue(customer,device,ip,method,binding)
    request.session.pop('entry',None)
    request.session['connected']=site.pk
    request.session.pop('challenge',None)
    response=render(request,'pass.html',{'url':'http://'+site.gateway+'/login#'+ticket.token+'.'+ticket_secret(ticket.token)})
    if raw and site.remember:
        response.set_cookie('hs_'+site.key,raw,max_age=site.remember*86400,secure=True,httponly=True,samesite='Lax')
    return response

@never_cache
def join(request):
    entry=request.session.get('entry')
    if not entry or timezone.now().timestamp()-entry[3]>900 or entry[4]!=internal(request):
        return render(request,'note.html',{'message':'Откройте уведомление о входе в сеть Wi-Fi ещё раз.'},status=400)
    pk,device,ip,*_=entry
    site=get_object_or_404(Site,pk=pk)
    scope=f'guest:{site.pk}:{device}:{ip}'
    policy=current_policy()
    info={'site':site,'style':site.theme,'closed':not site.lifetime(),'policy':policy,'number':'',
          'schedule':schedule(site),'challenge':bool(request.session.get('challenge'))}
    if info['closed']:return render(request,'join.html',info)
    if request.method=='GET':
        b=Binding.objects.filter(digest=digest('browser',request.COOKIES.get('hs_'+site.key,'')),mac=device,
            customer__site=site,revoked=False).first()
        if b and recent(b) and (not b.customer.pilot or (pilot(site) and internal(request))) and b.customer.document==policy:
            return finish(request,b.customer,device,ip,'return',b)
    if request.method=='POST':
        try:
            if request.POST.get('reset'):
                request.session.pop('challenge',None)
                return redirect('/join/')
            if info['challenge']:
                ch,number,doc=request.session['challenge']
                if not policy or policy.pk!=doc or not confirm(ch,scope,number,request.POST.get('otp','')):
                    raise ValueError('Код неверный или истёк.')
                customer,_=Customer.objects.get_or_create(site=site,phone=number)
                customer.document=policy
                return finish(request,customer,device,ip,'sms')
            info['number']=number=phone(request.POST.get('phone',''))
            if not request.POST.get('accept') or not policy:raise ValueError('Подтвердите согласие на обработку данных.')
            if request.POST.get('version')!=str(policy.pk):raise ValueError('Документы обновились. Ознакомьтесь с новой редакцией.')
            if internal(request) and pilot(site):
                customer=Customer.objects.filter(site=site,phone=number,pilot=True).first()
                if customer:
                    customer.document=policy
                    return finish(request,customer,device,ip,'test')
            if Customer.objects.filter(site=site,phone=number,pilot=True).exists():
                raise ValueError('Этот номер зарезервирован. Введите свой номер телефона.')
            ch=request_code(number,scope,device,site)
            request.session['challenge']=[ch,number,policy.pk]
            return redirect('/join/')
        except ValueError as exc:info['error']=str(exc)
    return render(request,'join.html',info)

def schedule(site):
    def t(x):return '%02d:%02d'%divmod(x,60)
    if not site.hours:return [('Каждый день','Круглосуточно')]
    return [(day,(t(s[0])+' – '+t(s[1])) if s else 'Закрыто') for day,s in zip('Пн Вт Ср Чт Пт Сб Вс'.split(),site.hours)]

def docs(request):
    return render(request,'policy.html',{'doc':current_policy(),'section':request.GET.get('section')})

def welcome(request):
    site=Site.objects.filter(pk=request.session.get('connected')).first()
    if not site and internal(request):site=Site.objects.filter(nas=cfg.PILOT_NAS).first()
    return render(request,'note.html',{'site':site,'message':'Вы в сети'})

@require_POST
def leave(request):
    site=get_object_or_404(Site,pk=request.session.get('connected'))
    Binding.objects.filter(digest=digest('browser',request.COOKIES.get('hs_'+site.key,'')),customer__site=site).update(revoked=True)
    request.session.pop('connected',None)
    response=redirect('http://'+site.gateway+'/logout')
    response.delete_cookie('hs_'+site.key,samesite='Lax')
    return response
