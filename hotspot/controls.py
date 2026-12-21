from datetime import timedelta
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import render,redirect,get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from zoneinfo import ZoneInfo
from django.db.models import Q
from .models import Site,Task,Customer,ServiceConfig
from .reports import sites,profiles
from .operations import validate_ssid

ZONES=[
 ('Europe/Kaliningrad','UTC+2 · Калининград'),
 ('Europe/Moscow','UTC+3 · Москва, Санкт-Петербург, Казань, Сочи'),
 ('Europe/Samara','UTC+4 · Самара, Ижевск, Саратов, Ульяновск'),
 ('Asia/Yekaterinburg','UTC+5 · Екатеринбург, Пермь, Уфа, Тюмень'),
 ('Asia/Omsk','UTC+6 · Омск'),
 ('Asia/Novosibirsk','UTC+7 · Новосибирск, Красноярск, Томск'),
 ('Asia/Irkutsk','UTC+8 · Иркутск, Улан-Удэ'),
 ('Asia/Yakutsk','UTC+9 · Якутск, Чита, Благовещенск'),
 ('Asia/Vladivostok','UTC+10 · Владивосток, Хабаровск'),
 ('Asia/Magadan','UTC+11 · Магадан, Южно-Сахалинск'),
 ('Asia/Kamchatka','UTC+12 · Петропавловск-Камчатский, Анадырь')]

@login_required
def designer(request):
    s=profiles(request.user).first()
    return redirect('/desk/point/'+s.key+'/' if s else '/desk/')

@login_required
def schedule(request,key=None):
    from .desk import minute,fmt
    points=profiles(request.user)
    site=get_object_or_404(points,key=key) if key else points.first()
    if not key:return redirect('/desk/schedule/'+site.key+'/' if site else '/desk/')
    p=request.POST
    zones=ZONES+([] if site.zone in dict(ZONES) else [(site.zone,site.zone)])
    if request.method=='POST':
        try:
            days=[] if 'always' in p else [[minute(p['a'+str(i)]),minute(p['b'+str(i)])] if 'day'+str(i) in p else None for i in range(7)]
            duration,remember=int(p['duration']),int(p['remember'])
            if p['zone'] not in dict(zones) or not 1<=duration<=10080 or not 0<=remember<=365:raise ValueError()
            with transaction.atomic():
                points.filter(pk=site.pk).update(hours=days,zone=p['zone'],duration=duration,remember=remember)
                if site.tunnel:Task.objects.create(site=site,action='kick')
            messages.success(request,'Расписание сохранено.')
            return redirect(request.path)
        except (ValueError,KeyError):messages.error(request,'Проверьте время, часовой пояс и срок доступа.')
    days=[]
    for i,day in enumerate('Понедельник Вторник Среда Четверг Пятница Суббота Воскресенье'.split()):
        slot=site.hours[i] if site.hours else [540,1260]
        a,b=slot or (540,1260)
        days.append((i,day,bool(slot),fmt(a),fmt(b)))
    return render(request,'schedule.html',dict(site=site,points=points,section='schedule',days=days,zones=zones))

@login_required
def guard(request,key=None):
    points=profiles(request.user)
    site=get_object_or_404(points,key=key) if key else points.first()
    if not key:return redirect('/desk/guard/'+site.key+'/' if site else '/desk/')
    people=Customer.objects.filter(site=site)
    p=request.POST
    from os import getenv
    ready=getenv('EFIR_SMTP_ENABLED')=='1' or ServiceConfig.objects.exclude(smtp_host='').exclude(sender='').exists()
    if request.method=='POST':
        try:
            if p.get('unblock'):
                get_object_or_404(people,pk=int(p['unblock']),blocked=True)
                people.filter(pk=p['unblock']).update(blocked=False,alerted_at=timezone.now())
                messages.success(request,'Доступ возвращён. Повторная проверка через 7 дней.')
            else:
                mode=p.get('guard')
                email=p.get('email','').strip()
                threshold=int(p['threshold'])
                if mode not in ('off','ban','email') or not 1<=threshold<=10000:raise ValueError()
                if mode=='email' or email:validate_email(email)
                if mode=='email' and not ready:raise ValidationError('Сначала настройте почту в системном кабинете.')
                if len(email)>254:raise ValidationError('Слишком длинный адрес.')
                points.filter(pk=site.pk).update(guard=mode,threshold=threshold,notify_email=email)
                if site.network_id:
                    net=site.network
                    net.events=[n for n in net.events if n!='guard']+(['guard'] if mode=='email' or (mode=='ban' and 'guard' in net.events) else [])
                    net.save(update_fields=['events'])
                messages.success(request,'Правила сохранены.')
            return redirect(request.path)
        except (ValueError,KeyError):messages.error(request,'Проверьте значение порога.')
        except ValidationError as e:messages.error(request,e.messages[0])
    return render(request,'guard.html',dict(site=site,points=points,section='guard',ready=ready,blocked=people.filter(blocked=True),
        events=Task.objects.filter(site=site,action__in=['kick','email']).exclude(value='').order_by('-created')[:20]))

@login_required
@require_POST
@transaction.atomic
def router(request,key):
    s=get_object_or_404(Site.objects.select_for_update().filter(pk__in=sites(request.user).values('pk')),key=key)
    action=request.POST.get('action')
    try:
        if action=='ssid' and s.network_id:raise ValueError('Имя Wi-Fi задаётся в настройках сети.')
        if action not in ('speed','ssid') or not s.connected or not s.wifi_ready:raise ValueError('Управление точкой недоступно.')
        if action=='speed' and not s.internet:raise ValueError('Точка без доступа в интернет.')
        value=validate_ssid(request.POST.get('ssid','')) if action=='ssid' else ''
        recent=Task.objects.filter(site=s,action=action,created__gt=timezone.now()-timedelta(seconds=300 if action=='speed' else 30))
        if action=='speed':recent=recent.filter(Q(completed=None)|Q(success=True))
        if recent.exists():raise ValueError('Следующий замер через 5 минут после запуска.' if action=='speed' else 'Подождите 30 секунд.')
        job=Task.objects.create(site=s,action=action,value=value)
        return JsonResponse({'id':job.pk})
    except ValueError as exc:return JsonResponse({'error':str(exc)},status=400)

@login_required
@never_cache
def status(request,key):
    s=get_object_or_404(sites(request.user),key=key)
    value=request.GET.get('id','')
    if not value.isascii() or not value.isdigit() or len(value)>18:return JsonResponse({},status=400)
    job=get_object_or_404(Task,site=s,pk=value,action__in=['speed','ssid'])
    return JsonResponse(dict(done=bool(job.completed),ok=job.success,result=job.result,wifi=s.wifi_name,speed=s.speed,measured=timezone.localtime(s.speed_time,ZoneInfo(s.zone)).strftime('%d.%m %H:%M') if s.speed_time else ''))
