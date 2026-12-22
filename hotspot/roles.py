"""Apply a network role to an enrolled router over its independent management link."""
from contextlib import closing,ExitStack
from django.conf import settings
from .models import Site,Task
from .operations import connect,rows,sync_wifi,check

BR='/interface/bridge'
PORT=BR+'/port'
VLAN='/interface/vlan'
WIFI='/interface/wireless'
HOT='/ip/hotspot'
DHCP='/ip/dhcp-server'
ADDRESS='/ip/address'
FILTER='/ip/firewall/filter'
NAT='/ip/firewall/nat'

class Waiting(Exception):
    pass

def one(api,path,fields,**params):
    items=rows(api,path,fields,**params)
    if len(items)!=1:raise Waiting('Проверьте конфигурацию устройства и версию RouterOS.')
    return items[0]

def update(api,path,item,**args):
    list(api(path+'/set',**{'.id':item['.id'],**args}))

def identify(api,site):
    if one(api,'/system/identity','name')['name']!=site.nas:
        raise Waiting('Проверьте имя устройства и код на наклейке.')

def cable(api,root,site):
    lease=one(api,'/ip/dhcp-client','status,address,gateway',interface=site.uplink)
    mac=one(api,'/interface','mac-address',name=site.uplink)['mac-address']
    address=lease.get('address','').split('/')[0]
    servers={r['name'] for r in rows(root,DHCP,'name,disabled',interface='bridge') if not r.get('disabled')}
    leases=rows(root,DHCP+'/lease','status,active-server,active-address,active-mac-address',**{'active-address':address}) if address else []
    gateways={r['address'].split('/')[0] for r in rows(root,ADDRESS,'address,disabled',interface='bridge') if not r.get('disabled')}
    if lease.get('status')!='bound' or lease.get('gateway') not in gateways or not any(
            r.get('status')=='bound' and r.get('active-server') in servers and r.get('active-address')==address
            and r.get('active-mac-address')==mac for r in leases):
        raise Waiting(f'Подключите {site.uplink} точки к LAN-порту маршрутизатора этой сети.')

def undo(api,path,action,**kw):
    try:list(api(path+'/'+action,**kw))
    except Exception:pass

def ensure_bridge(api,main):
    wifi=main.radio_name
    if one(api,BR,'vlan-filtering',name='bridge').get('vlan-filtering'):
        raise Waiting('Проверьте параметры VLAN на маршрутизаторе.')
    if rows(api,BR,'name',name='efir-lan'):
        vlan=one(api,VLAN,'vlan-id,interface,disabled',name='efir-vlan')
        ports={r['interface'] for r in rows(api,PORT,'interface,disabled',bridge='efir-lan') if not r.get('disabled')}
        if vlan['interface']!='bridge' or str(vlan['vlan-id'])!='184' or vlan.get('disabled') or not {wifi,'efir-vlan'}<=ports:
            raise Waiting('Проверьте порты моста efir-lan на маршрутизаторе.')
        return
    # Only migrate the known single-radio Efir gateway, with all original guard rules present.
    if main.material or rows(api,VLAN,'name',**{'vlan-id':'184'}) or rows(api,PORT,'.id',interface=wifi):
        raise Waiting('Проверьте конфигурацию моста на маршрутизаторе.')
    radio=one(api,WIFI,'.id,disabled',name=wifi)
    changes=[]
    for path,field,key in [
        (FILTER,'out-interface','efir inbound'),(FILTER,'out-interface','efir portal replies'),
        (FILTER,'in-interface','efir guard'),(FILTER,'in-interface','efir restrict'),
        (FILTER,'in-interface','efir dhcp'),(NAT,'in-interface','efir tls'),
        (ADDRESS,'interface',None),(DHCP,'interface',None),(HOT,'interface',None)]:
        filters={field:wifi}
        if key:filters['comment']=key
        if path==HOT:filters['name']='efir'
        if path==NAT:filters['chain']='pre-hotspot'
        item=one(api,path,'.id,dynamic,disabled',**filters)
        if item.get('dynamic') or item.get('disabled'):raise Waiting('Проверьте правила гостевой сети.')
        changes.append((path,field,item))
    if radio.get('disabled') or rows(api,HOT+'/active','.id'):
        raise Waiting('Подключение начнётся после завершения гостевых сессий.')
    with ExitStack() as rollback:
        def add(path,**values):
            result=list(api(path+'/add',**values))
            rollback.callback(undo,api,path,'remove',**{'.id':result[-1]['ret']})
        def change(path,item,field,old,new):
            rollback.callback(undo,api,path,'set',**{'.id':item['.id'],field:old})
            update(api,path,item,**{field:new})
        add(BR,name='efir-lan',**{'protocol-mode':'rstp'})
        add(VLAN,name='efir-vlan',interface='bridge',disabled='yes',**{'vlan-id':184})
        add(PORT,bridge='efir-lan',interface='efir-vlan',horizon=184)
        if rows(api,HOT+'/active','.id'):
            raise Waiting('Подключение начнётся после завершения гостевых сессий.')
        change(WIFI,radio,'disabled','no','yes')
        for path,field,item in changes:change(path,item,field,wifi,'efir-lan')
        add(PORT,bridge='efir-lan',interface=wifi)
        vlan=one(api,VLAN,'.id',name='efir-vlan')
        change(VLAN,vlan,'disabled','yes','no')
        update(api,WIFI,radio,disabled='no')
        one(api,HOT,'.id',name='efir',interface='efir-lan')
        rollback.pop_all()

def apply_role(api,site,root=None):
    gateway=site.role=='gateway'
    portal=gateway and site.network.mode=='hotspot'
    rules=[
        (ADDRESS,{'interface':'efir-lan','address':'10.5.50.1/24'},gateway),
        (DHCP,{'name':'efir-mgmt'},gateway),
        (DHCP,{'name':'efir-dhcp'},gateway),
        ('/ip/dns/static',{'name':settings.PUBLIC_HOST,'address':'192.0.2.10'},portal),
        ('/radius',{'comment':'efir'},portal),
        (HOT,{'name':'efir'},portal),
        (FILTER,{'comment':'efir private'},gateway and not portal)]
    vlan=one(api,VLAN,'.id,vlan-id,interface,disabled',name='efir-vlan',comment='efir prepared')
    if str(vlan['vlan-id'])!='184':raise Waiting('Проверьте идентификатор VLAN.')
    selected=[(path,one(api,path,'.id,disabled',**params),enable) for path,params,enable in rules]
    for path,item,enable in selected:
        if bool(item.get('disabled'))==enable:update(api,path,item,disabled='no' if enable else 'yes')
    for path,params,enable in rules:
        if bool(one(api,path,'.id,disabled',**params).get('disabled'))==enable:
            raise Waiting('Не удалось подтвердить параметры сети.')
    if getattr(site,'wireless_link',False):
        from .backhaul import prepare
        prepare(api,root,site)
        site.role_ready=True
        sync_wifi(site,api)
        Site.objects.filter(pk=site.pk).update(role_ready=True,cable_attached=True)
        return
    interface='bridge' if gateway else site.uplink
    if vlan['interface']!=interface or vlan.get('disabled'):
        update(api,VLAN,vlan,interface=interface,disabled='no')
    if one(api,VLAN,'.id,disabled',name='efir-vlan',interface=interface).get('disabled'):
        raise Waiting('Проверьте служебное соединение.')
    site.role_ready=True
    sync_wifi(site,api)
    Site.objects.filter(pk=site.pk).update(role_ready=True)

def provision(site,job_id=None):
    if not site.active or not site.network_id or not site.universal:
        return 'Настройка отменена'
    if site.role_ready:return 'Настройки сети применены'
    with closing(connect(site,10,command_timeout=135)) as api:
        identify(api,site)
        if job_id:
            from django.utils import timezone
            from datetime import timedelta
            from .operations import read_hardware
            state={}
            read_hardware(api,site,state)
            Site.objects.filter(pk=site.pk).update(seen=timezone.now(),reachable=True,**state)
            site.refresh_from_db(fields=['seen','reachable','hardware','hardware_checked'])
            Task.objects.filter(pk=job_id).update(result='Настраиваем соединение. Оставьте кабель подключённым на несколько минут.',due=timezone.now()+timedelta(minutes=6))
        if not rows(api,VLAN,'.id',name='efir-vlan',comment='efir prepared'):
            raise Waiting('Завершите установку конфигурации устройства.')
        if site.role=='ap':
            main=site.network.profile
            if not main or main.virtual or not main.active or (main.universal and not main.role_ready):
                raise Waiting('Ожидание маршрутизатора сети.')
            with closing(connect(main,12,command_timeout=135)) as root:
                identify(root,main)
                cable(api,root,site)
                ensure_bridge(root,main)
                apply_role(api,site,root)
        else:apply_role(api,site)
    site.refresh_from_db()
    check(site)
    return 'Можно отключить кабель' if site.wireless_link else 'Настройки сети применены'
