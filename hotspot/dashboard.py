from bisect import bisect_right,bisect_left
from datetime import date,datetime,time,timedelta
from zoneinfo import ZoneInfo
from django.db.models import Q,Sum,Min
from django.utils import timezone
from django.shortcuts import get_object_or_404
from django.contrib.auth.decorators import login_required
from django.views.decorators.cache import never_cache
from django.http import JsonResponse
from django.contrib import messages
from .models import Visit,Traffic
from .reports import sites,networks

def scope(request,points):
    choices=networks(request).filter(mode='hotspot').select_related('company')
    points=points.filter(Q(network__mode='hotspot')|Q(network=None,owner__isnull=False))
    q=request.GET
    network=get_object_or_404(choices,key=q['network']) if q.get('network') else None
    if network:points=points.filter(network=network)
    points=points.select_related('network__company').order_by('label','nas')
    site=get_object_or_404(points,key=q['site']) if q.get('site') else None
    selected=[site] if site else list(points)
    return choices,network,points,site,selected

@login_required
@never_cache
def counters(request):
    _,network,_,_,selected=scope(request,sites(request.user).select_related('network'))
    active=Visit.objects.filter(site__in=selected,end=None,last__gt=timezone.now()-timedelta(seconds=210)).exclude(customer=None).values('site__network__company_id','customer__phone').distinct().count()
    return JsonResponse(dict(clients=active,online=sum(s.online for s in selected),points=[
        dict(key=s.key,online=s.online,ready=s.wifi_ready,connected=s.connected,internet=s.internet,open=s.open_now,
             allowed=bool(s.lifetime()),seen=s.seen.astimezone(ZoneInfo(s.zone)).strftime('%d.%m %H:%M') if s.seen else '',name=s.wifi_name)
        for s in selected]))

def next_month(d):
    return (d.replace(day=1)+timedelta(days=32)).replace(day=1)

def network_groups(choices,network,site,selected):
    """Reuse the scoped points for the cards, including empty guest networks."""
    grouped={}
    for point in selected:
        grouped.setdefault(point.network_id,[]).append(point)
    for net in [network] if network else choices:
        if site and site.network_id!=net.pk:continue
        points=sorted(grouped.get(net.pk,[]),key=lambda p:p.role!='gateway')
        yield dict(network=net,points=points,online=sum(p.online for p in points))
    if None in grouped:
        points=grouped[None]
        yield dict(network=None,points=points,online=sum(p.online for p in points))

def overview(request,points):
    q=request.GET
    choices,network,points,site,selected=scope(request,points)
    zones={point.zone for point in selected}
    tz=ZoneInfo(zones.pop() if len(zones)==1 else 'Europe/Moscow')
    now=timezone.now().astimezone(tz)
    today=now.date()
    day=timedelta(days=1)
    first=today.replace(day=1)
    ranges={'today':('Сегодня',today,today),'yesterday':('Вчера',today-day,today-day),
            'week':('Неделя',today-day*6,today),'month':('Месяц',first,today),
            'previous':('Прошлый месяц',(first-day).replace(day=1),first-day),
            'year':('Год',today.replace(month=1,day=1),today)}
    period=q.get('period','week')
    try:
        if period in ranges:_,a,b=ranges[period]
        else:
            a,b=date.fromisoformat(q['start']),date.fromisoformat(q['end'])
            if a>b or a.year<1970 or b.year>2100 or (b-a).days>3660:raise ValueError()
    except (ValueError,KeyError):
        period='week'
        _,a,b=ranges[period]
        messages.error(request,'Выберите период до 10 лет с начальной датой не позже конечной.')
    group=q.get('group','')
    if group not in ('hour','day','month'):group='hour' if a==b else 'month' if period=='year' else 'day'
    if (b-a).days>92 and group=='hour' or (b-a).days>1095 and group=='day':
        group='day' if (b-a).days<=1095 else 'month'
        messages.info(request,'Для длинного периода выбрана более крупная группировка.')
    start=datetime.combine(a,time.min,tz)
    end=datetime.combine(b+day,time.min,tz)
    edges=[start]
    data=[]
    while edges[-1]<end:
        d=edges[-1]
        if group=='month':label=d.strftime('%m.%Y');nxt=next_month(d)
        elif group=='hour':label=d.strftime('%d.%m %H:00');nxt=d+timedelta(hours=1)
        else:label='пн вт ср чт пт сб вс'.split()[d.weekday()]+' '+d.strftime('%d.%m');nxt=d+day
        data.append([label,0,0,0,0,0])
        edges.append(min(nxt,end))
    measured=selected
    visits=Visit.objects.filter(site__in=measured)
    online=visits.filter(end=None,last__gt=now-timedelta(seconds=210))
    active=visits.filter(start__lt=end).filter(Q(end__gte=start)|Q(end=None,last__gte=start-timedelta(seconds=210)))
    firsts=visits.exclude(customer=None).values('site__network__company_id','customer__phone').annotate(t=Min('start')).filter(t__gte=start,t__lt=end)
    for row in firsts.iterator():data[bisect_right(edges,row['t'])-1][1]+=1
    diff=[0]*len(edges)
    total=0
    clients=[0]*len(edges)
    last_client=None
    unique=0
    # Merge bucket ranges per phone inside each company. Separate customers can
    # have different ids at two gateways, even for the same verified number.
    ordered=active.values_list('site__network__company_id','customer__phone','start','end').order_by('site__network__company_id','customer__phone','start')
    for company,phone,s,e in ordered.iterator():
        i=max(0,bisect_right(edges,s)-1)
        j=bisect_left(edges,e or now)
        if j==0 and s<start:continue
        diff[i]+=1
        end_index=max(i+1,min(len(data),j))
        diff[end_index]-=1
        total+=1
        if phone:
            if last_client!=(company,phone):
                last_client=(company,phone)
                unique+=1
                covered=0
            left=max(i,covered)
            if left<end_index:
                clients[left]+=1
                clients[end_index]-=1
                covered=end_index
    n=people=0
    for i,row in enumerate(data):
        n+=diff[i]
        row[2]=n
        people+=clients[i]
        row[5]=people
    def add(t,down,up):
        bucket=data[bisect_right(edges,t)-1]
        bucket[3]+=down
        bucket[4]+=up
    samples=Traffic.objects.filter(visit__site__in=measured,hour__gte=start,hour__lt=end)
    for row in samples.values('hour').annotate(d=Sum('down'),u=Sum('up')).iterator():add(row['hour'],row['d'],row['u'])
    for s,down,up in visits.filter(traffic=None,start__gte=start,start__lt=end).values_list('start','tx','rx').iterator():add(s,down,up)
    from .controls import ZONES
    zone=dict(ZONES).get(tz.key,tz.key).split(' · ')[0]
    return dict(groups=list(network_groups(choices,network,site,selected)),unique=unique,networks=choices,network=network,points=points,selected=selected,site=site,chart=data,totals=[sum(r[1] for r in data),total,sum(r[3] for r in data),sum(r[4] for r in data)],
        online=online.exclude(customer=None).values('site__network__company_id','customer__phone').distinct().count(),connected=sum(p.online for p in selected),
        period=period,periods=[(k,v[0]) for k,v in ranges.items()],start=a.isoformat(),end=b.isoformat(),group=group,zone=zone)
