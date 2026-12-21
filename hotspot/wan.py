"""Constrained WAN settings for a network gateway. No commands from form input."""
import ipaddress,re
from contextlib import closing
from django.db import transaction
from django.http import HttpResponse
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404
from .models import Site,Task
from .operations import connect,rows

def parse(p):
    method=p.get('method')
    if method not in ('dhcp','static'):raise ValueError('Выберите способ подключения.')
    config={'method':method}
    try:
        dns=[ipaddress.IPv4Address(x.strip()) for x in p.get('dns','').split(',') if x.strip()]
        if len(dns)>2 or any(x.is_multicast or x.is_loopback or x.is_unspecified for x in dns):raise ValueError()
        config['dns']=','.join(str(ip) for ip in dns)
        if method=='static':
            if not dns:raise ValueError()
            addr=ipaddress.IPv4Interface(p['address'].strip())
            gateway=ipaddress.IPv4Address(p['gateway'].strip())
            if (addr.network.prefixlen>30 or addr.network.prefixlen<8 or gateway not in addr.network or gateway==addr.ip
                or any(i in (addr.network.network_address,addr.network.broadcast_address) or i.is_multicast or i.is_loopback or i.is_unspecified for i in [addr.ip,gateway])
                or any(addr.network.overlaps(ipaddress.ip_network(x)) for x in ('10.245.91.0/24','10.5.50.0/24','10.221.0.0/16'))):raise ValueError()
            config.update(address=str(addr),gateway=str(gateway))
        return config
    except (ValueError,KeyError):raise ValueError('Проверьте IPv4 с маской, шлюз в той же подсети и до двух DNS. При статическом адресе DNS обязателен.')

def script(site,cfg):
    if site.role!='gateway' or not re.fullmatch(r'ether[1-9][0-9]?',site.uplink):raise PermissionDenied
    from .provision import q
    port=site.uplink
    dns=cfg['dns']
    auto='no' if dns else 'yes'
    lines=[f':if ([/system identity get name] != {q(site.nas)}) do={{ :error "Wrong router" }}',
           f':if ([:len [/ip dhcp-client find interface={port}]] != 1) do={{ :error "Check WAN DHCP" }}',
           f':if ([:len [/interface bridge port find interface={port}]] != 0) do={{ :error "WAN is in a bridge" }}',
           '/ip route remove [find comment="efir-static-wan"]',
           '/ip address remove [find comment="efir-static-wan"]']
    if cfg['method']=='static':
        lines.extend([f'/ip address add interface={port} address={cfg["address"]} comment="efir-static-wan"',
            f'/ip route add dst-address=0.0.0.0/0 gateway={cfg["gateway"]} comment="efir-static-wan"',
            f'/ip dhcp-client disable [find interface={port}]'])
    else:lines.append(f'/ip dhcp-client set [find interface={port}] disabled=no use-peer-dns={auto} add-default-route=yes')
    lines.append(f'/ip dns set servers="{dns}"')
    return '\r\n'.join(lines)+'\r\n'

def attachment(file,body):
    return HttpResponse(body,content_type='application/octet-stream',headers={'Content-Disposition':f'attachment; filename="{file}.rsc"','Cache-Control':'private, no-store'})

@transaction.atomic
def configure(point,p):
    site=get_object_or_404(Site.objects.select_for_update(),pk=point.pk,virtual=False,role='gateway')
    cfg=parse(p)
    if p.get('action')=='wan-file':
        return attachment('efir-wan',script(site,cfg))
    if not site.connected or not p.get('accept'):raise ValueError('Нужны связь с устройством и подтверждение изменения WAN.')
    if cfg['method']!='dhcp':raise ValueError('Статический адрес применяется локально через WinBox.')
    if Task.objects.filter(site=site,action='wan',completed=None).exists():raise ValueError('Дождитесь окончания настройки WAN.')
    Task.objects.create(site=site,action='wan',value=cfg['dns'])

def apply_wan(job):
    site=job.site
    if site.role!='gateway' or not site.network_id:raise PermissionDenied
    config=parse({'method':'dhcp','dns':job.value})
    if config['method']!='dhcp':raise PermissionDenied
    dns=config['dns']
    with closing(connect(site,20)) as api:
        path='/ip/dhcp-client'
        existing=rows(api,path,'.id,status,disabled,use-peer-dns,add-default-route',interface=site.uplink)
        if len(existing)!=1 or existing[0].get('status')!='bound' or existing[0].get('disabled'):raise ValueError()
        old=rows(api,'/ip/dns','servers')[0].get('servers','')
        client=existing[0]
        def set_address(servers,automatic):
            if servers:list(api('/ip/dns/set',servers=servers))
            list(api(path+'/set',**{'.id':client['.id'],'use-peer-dns':'yes' if automatic else 'no'}))
            if not servers:list(api('/ip/dns/set',servers=''))
        try:
            if old!=dns or bool(client.get('use-peer-dns'))!=bool(not dns):set_address(dns,not dns)
            if rows(api,'/ip/dns','servers')[0].get('servers','')!=dns:raise ValueError()
            if not any(r.get('received') for domain in ('one.one.one.one','dns.google') for r in list(api('/ping',address=domain,count=2))):raise ValueError()
        except Exception:
            if old!=dns or bool(client.get('use-peer-dns'))!=bool(not dns):set_address(old,client.get('use-peer-dns'))
            raise
    Site.objects.filter(pk=site.pk).update(wan=config)
    return 'Параметры DHCP и DNS проверены'
