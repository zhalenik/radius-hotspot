import csv,re
from datetime import date,timedelta
from django.core.paginator import Paginator
from django.http import HttpResponse,HttpResponseBadRequest
from django.db.models import Q,OuterRef,Subquery
from django.utils import timezone
from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from .models import Visit,Site,Binding
from .access import recent

def sites(user):
    qs=Site.objects.filter(virtual=False).defer('image','logo','landing_html').order_by('label')
    if user.is_superuser and not getattr(user,'company_id',None):return qs
    if getattr(user,'company_id',None):return qs.filter(network__company_id=user.company_id,network__company__admins=user)
    return qs.filter(Q(network__isnull=True,owner=user)|Q(network__company__admins=user)).distinct()

def networks(request):
    from .models import Network
    org=getattr(request,'company',None)
    if org:return Network.objects.filter(company=org,company__admins=request.user).order_by('label')
    if request.user.is_superuser:return Network.objects.order_by('company__title','label')
    return Network.objects.none()

def in_network(points,network):
    return points.filter(Q(network__key=network)|Q(extra_networks__key=network)).distinct()

def profiles(user):
    # A gateway doubles as the network profile before the first physical device is attached.
    qs=Site.objects.filter(role='gateway').defer('image','logo','landing_html').order_by('label')
    if user.is_superuser and not getattr(user,'company_id',None):return qs
    if getattr(user,'company_id',None):return qs.filter(network__company_id=user.company_id,network__company__admins=user)
    return qs.filter(Q(network__isnull=True,owner=user)|Q(network__company__in=user.companies.all()))

def stamp(t):
    return timezone.localtime(t).strftime('%d.%m.%Y %H:%M:%S') if t else '—'

def protect(v):
    v=str(v)
    return "'"+v if v.lstrip().startswith(('=','+','-','@')) or v.startswith(('\t','\r','\n')) else v

methods={'device':'Повторный · роутер','test':'Пилот','sms':'SMS','return':'Повторный','service':'Рассылка','call':'Звонок','lookup':'Совпадение номера без проверки'}
@login_required
def report(request,kind):
    q=request.POST if request.method=='POST' else request.GET
    people=kind=='clients'
    system=request.user.is_superuser
    points=sites(request.user).order_by('label','nas')
    if q.get('network'):points=in_network(points,q['network'])
    allowed=points
    if q.get('site'):
        allowed=points.filter(key=q['site'])
    qs=Visit.objects.filter(site__in=allowed)
    if q.get('network'):qs=qs.filter(site__network__key=q['network'])
    try:
        if q.get('start'):qs=qs.filter(start__date__gte=date.fromisoformat(q['start']))
        if q.get('finish'):qs=qs.filter(start__date__lte=date.fromisoformat(q['finish']))
    except ValueError:return HttpResponseBadRequest('Проверьте даты.')
    if q.get('method'):qs=qs.filter(method=q['method'])
    state=q.get('state')
    if state=='open':qs=qs.filter(end=None,last__gt=timezone.now()-timedelta(seconds=210))
    if state=='closed':qs=qs.filter(end__isnull=False,estimated=False)
    if state=='lost':qs=qs.filter(estimated=True)
    if q.get('phone'):
        digits=re.sub('[^0-9]','',q['phone'])
        if len(digits)==11 and digits.startswith('8'):digits='7'+digits[1:]
        qs=qs.filter(customer__phone__contains=digits) if system else qs.filter(customer__phone__endswith=digits[-4:])
    if q.get('mac'):
        key=q['mac'].strip().upper().replace('-',':')
        qs=qs.filter(mac__contains=key) if system else qs.filter(mac__endswith=key[-5:])
    if q.get('client'):
        if not re.fullmatch('[0-9]{1,14}',q['client']):return HttpResponseBadRequest('Проверьте номер клиента.')
        qs=qs.filter(customer_id=int(q['client']))
    if people:
        # Keep the latest matching session per customer and device, including on SQLite.
        ids=qs.filter(customer_id=OuterRef('customer_id'),mac=OuterRef('mac')).order_by('-start','-pk').values('pk')[:1]
        qs=qs.filter(pk=Subquery(ids),customer__isnull=False)
    qs=qs.select_related('site','customer').defer('site__image').order_by('-start','-pk')
    fields=dict(site='Точка',client='Клиент',phone='Телефон' if system else 'Номер · 4 цифры',mac='MAC' if system else 'Устройство',
                method='Вход',state='Состояние',start='Начало',last='Обновление',end='Конец',rx='От гостя, Б',tx='К гостю, Б',cause='Причина')
    if system:fields.update(ip='IP',sid='ID сессии',updates='Обновлений',pin='Пакетов от',pout='Пакетов к')
    if people:
        fields={k:v for k,v in fields.items() if k in ['client','phone','site','method','mac','state','last']}
        fields.update(binding='Запоминание',until='До')
    selected=[key for key in fields if key in q.getlist('col')]
    def rows(items):
        for v in items:
            c=v.customer
            ph=c.phone if c else ''
            state=('Оценка' if v.estimated else 'Закрыта') if v.end else 'В сети'
            data=dict(site=v.site,client=v.customer_id or '—',phone=ph if system else ('••• '+ph[-4:] if ph else '—'),
                      mac=v.mac if system else '••:'+v.mac[-5:],method=methods.get(v.method,'—'),state=state,
                      start=stamp(v.start),last=stamp(v.last),end=stamp(v.end),rx=v.rx,tx=v.tx,cause=v.cause,ip=v.ip,
                      sid=v.sid,updates=v.updates,pin=v.packets_in,pout=v.packets_out)
            bid=None
            if people:
                b=Binding.objects.filter(customer=c,mac=v.mac).select_related('customer__site').defer('customer__site__image').order_by('-created').first()
                valid=b and recent(b)
                data['binding']='Сохранено' if valid else ('Отозвано' if b and b.revoked else 'Нет')
                data['until']=stamp(min(b.until,b.created+timedelta(days=v.site.remember))) if valid else '—'
                if valid:bid=b.pk
            yield data,bid
    if request.method=='POST':
        if not selected:return HttpResponseBadRequest('Выберите столбцы.')
        if qs.count()>25000:return HttpResponseBadRequest('Больше 25 000 записей. Уточните период.')
        res=HttpResponse(content_type='text/csv; charset=utf-8')
        res['Content-Disposition']='attachment; filename="'+kind+'.csv"'
        res.write('\ufeff')
        w=csv.writer(res,delimiter=';')
        w.writerow([fields[k] for k in selected])
        for data,_ in rows(qs.iterator(chunk_size=200)):
            point=data['site']
            data['site']=f'{point.label} · {point.nas}' if point.label and point.label!=point.nas else point.nas
            w.writerow([protect(data[k]) for k in selected])
        return res
    page=Paginator(qs,35).get_page(q.get('page'))
    keep=q.copy()
    keep.pop('page',None)
    return render(request,'report.html',dict(page=page,fields=fields,kind=kind,people=people,points=points,networks=networks(request),
        rows=[([data[k] for k in fields],bid) for data,bid in rows(page)],filters=keep,query=keep.urlencode(),methods=methods))
