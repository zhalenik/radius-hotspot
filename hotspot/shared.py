"""Additional password-protected SSIDs use the gateway radio, never its HotSpot bridge."""
import ipaddress
from contextlib import closing
from django.db import transaction
from django.utils import timezone
from .models import Network,Task
from .channels import vault
from .operations import connect,rows,validate_ssid

WIFI='/interface/wireless'
SEC=WIFI+'/security-profiles'
DHCP='/ip/dhcp-server'
V4='/ip/firewall/filter'
V6='/ipv6/firewall/filter'
PATHS=(DHCP,DHCP+'/network','/ip/pool','/ip/address','/ip/firewall/nat',V4,V6,WIFI,SEC)

def request_change(net,delete=False):
    if net.syncing:raise ValueError('Дождитесь окончания настройки.')
    net.syncing=True
    net.failed=False
    net.removing=delete
    net.save(update_fields=['syncing','failed','removing'])
    Task.objects.create(site=net.host,action='radio',value=net.key)

def invoke(api,path,**options):
    return list(api(path,**{k.replace('_','-'):v for k,v in options.items()}))

def marker(net):
    return 'efir-v'+net.key[:10]

def tagged(api,path,name):
    return [r for r in rows(api,path,'.id,comment') if r.get('comment','').startswith(name+'/')]

def cleanup(api,name):
    for w in rows(api,WIFI,'.id,comment,disabled'):
        if w.get('comment')!=name+'/ap' or w.get('disabled'):continue
        invoke(api,WIFI+'/set',**{'.id':w['.id'],'disabled':'yes'})
    for path in PATHS:
        for r in tagged(api,path,name):
            invoke(api,path+'/remove',**{'.id':r['.id']})
    for path in PATHS:
        if tagged(api,path,name):raise ValueError('Остались параметры сети.')

def correct_radio(item,master):
    # RouterOS 7 can return either the interface name or its internal ID.
    return item.get('master-interface') in ({master.get('name'),master.get('.id')}-{None,''})

def verify_radio(api,master,name,ssid):
    import time
    found=rows(api,WIFI,'ssid,security-profile,disabled,master-interface,disable-running-check',name=name)
    if len(found)!=1 or found[0].get('disabled',True) or found[0].get('ssid')!=ssid or found[0].get('security-profile')!=name or not correct_radio(found[0],master):
        raise ValueError('Не удалось проверить Wi-Fi.')
    # An idle virtual AP otherwise marks DHCP invalid until the first station joins.
    for attempt in range(6):
        server=rows(api,DHCP,'disabled,invalid',name=name,interface=name)
        if len(server)==1 and not server[0].get('disabled',True) and not server[0].get('invalid',True):
            status=list(api(WIFI+'/monitor',numbers=name,once=''))
            if status and status[0].get('status')=='running-ap':return
        if attempt<5:time.sleep(2)
    raise ValueError('Сеть ещё не готова к подключению.')

def set_wifi(api,net):
    site=net.host
    name=marker(net)
    ssid=validate_ssid(net.ssid)
    password=vault().decrypt(bytes(net.passphrase)).decode()
    master=rows(api,WIFI,'.id,name,mode,disabled,ssid,wireless-protocol',name=site.radio_name)
    if not master or master[0].get('wireless-protocol') in ('nv2','nstreme'):raise ValueError('Нужен wireless с протоколом 802.11.')
    if not rows(api,'/interface','name',name=site.uplink):raise ValueError('Проверьте порт провайдера.')
    if not master or master[0].get('disabled') or master[0].get('mode')!='ap-bridge' or ssid==master[0].get('ssid'):
        raise ValueError('Проверьте радиомодуль и SSID.')
    if net.on_air:
        for path,fields in ((SEC,{'wpa2-pre-shared-key':password}),(WIFI,{'ssid':ssid,'disabled':'no','disable-running-check':'yes'})):
            current=tagged(api,path,name)
            if len(current)!=1:raise ValueError('Не найден интерфейс.')
            invoke(api,path+'/set',**{'.id':current[0]['.id'],**fields})
    else:
        existing={p:{r['comment']:r for r in tagged(api,p,name)} for p in PATHS}
        occupied=[ipaddress.ip_network(r['dst-address'],strict=False) for r in rows(api,'/ip/route','dst-address')
                  if 'dst-address' in r and r['dst-address']!='0.0.0.0/0']
        own=None
        for r in rows(api,'/ip/address','address,comment'):
            addr=r.get('address','')
            if r.get('comment')==name+'/address':own=int(addr.split('.')[2])
            elif addr:occupied.append(ipaddress.ip_network(addr,strict=False))
        choice=own or next((x for x in range(1,255) if not any(ipaddress.ip_network(f'10.221.{x}.0/24').overlaps(subnet) for subnet in occupied)),None)
        if not choice:raise ValueError('Нет свободной подсети.')
        prefix=f'10.221.{choice}.'
        cidr=prefix+'0/24'
        gw=prefix+'1'
        def add(path,tag,**params):
            if name+'/'+tag in existing[path]:
                if path==SEC:invoke(api,path+'/set',**{'.id':existing[path][name+'/'+tag]['.id'],'wpa2-pre-shared-key':password})
                return
            invoke(api,path+'/add',comment=name+'/'+tag,**params)
        add(SEC,'key',name=name,mode='dynamic-keys',authentication_types='wpa2-psk',unicast_ciphers='aes-ccm',
            group_ciphers='aes-ccm',wpa2_pre_shared_key=password)
        add(WIFI,'ap',name=name,master_interface=site.radio_name,security_profile=name,ssid=ssid,mode='ap-bridge',
            disabled='yes',default_forwarding='no',wps_mode='disabled',disable_running_check='yes')
        # Insert all rules before pre-existing rules, in their declared order.
        first=next((r['.id'] for r in rows(api,V4,'.id,dynamic,comment') if not r.get('dynamic') and not r.get('comment','').startswith(name+'/')),None)
        if not first:raise ValueError('Нужен настроенный межсетевой экран.')
        def rule(tag,chain,action,**kw):
            add(V4,tag,chain=chain,action=action,place_before=first,**kw)
        rule('dhcp','input','accept',in_interface=name,protocol='udp',src_port='68',dst_port='67')
        rule('mgmt','input','drop',in_interface=name)
        rule('inbound','forward','drop',out_interface=name,connection_state='new,invalid,untracked')
        rule('spoof','forward','drop',in_interface=name,src_address='!'+cidr)
        for i,block in enumerate(('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','100.64.0.0/10','169.254.0.0/16','224.0.0.0/4','127.0.0.0/8')):
            rule('exclude'+str(i),'forward','drop',in_interface=name,dst_address=block)
        rule('internet','forward','accept',in_interface=name,out_interface=site.uplink)
        rule('other','forward','drop',in_interface=name)
        top=next((r['.id'] for r in rows(api,V6,'.id,dynamic') if not r.get('dynamic')),None)
        for chain in ('input','forward'):
            add(V6,chain,chain=chain,action='drop',in_interface=name,**({'place_before':top} if top else {}))
        add('/ip/firewall/nat','nat',chain='srcnat',src_address=cidr,out_interface=site.uplink,action='masquerade')
        add('/ip/address','address',address=gw+'/24',interface=name)
        add('/ip/pool','pool',name=name,ranges=prefix+'10-'+prefix+'240')
        add(DHCP+'/network','lease',address=cidr,gateway=gw,dns_server='1.1.1.1,8.8.8.8')
        add(DHCP,'server',name=name,interface=name,address_pool=name,lease_time='2h',disabled='no')
        w=tagged(api,WIFI,name)[0]
        invoke(api,WIFI+'/set',**{'.id':w['.id'],'disabled':'no','ssid':ssid,'disable-running-check':'yes'})
    verify_radio(api,master[0],name,ssid)

def apply_radio(job):
    net=Network.objects.filter(key=job.value,host=job.site,mode='private',syncing=True).first()
    if not net:return 'Настройка завершена'
    if job.site.role!='gateway' or job.site.network.company_id!=net.company_id:raise ValueError()
    with closing(connect(job.site,135)) as api:
        if net.removing:cleanup(api,marker(net))
        else:set_wifi(api,net)
    from .models import Site
    Site.objects.filter(pk=job.site_id).update(seen=timezone.now(),reachable=True)
    if net.removing:
        with transaction.atomic():
            net.points.filter(virtual=True).delete()
            net.delete()
        return 'Сеть удалена'
    Network.objects.filter(pk=net.pk).update(syncing=False,failed=False,on_air=True)
    return 'Сеть настроена'

def work_queue():
    import time
    from django.db import close_old_connections
    while True:
        try:
            close_old_connections()
            job=Task.objects.filter(action__in=['radio','wan','provision'],completed=None,due__lte=timezone.now()).order_by('due').first()
            if job:
                job.attempts+=1
                try:
                    if job.action=='radio':job.result=apply_radio(job)
                    elif job.action=='provision':
                        from .roles import provision
                        job.result=provision(job.site,job.pk)
                    else:
                        from .wan import apply_wan
                        job.result=apply_wan(job)
                    job.success=True
                except Exception as exc:
                    import traceback
                    trace=traceback.extract_tb(exc.__traceback__)
                    if job.action!='provision' or job.attempts in (1,5,20):
                        print('network',job.action,job.pk,type(exc).__name__,[f.lineno for f in trace if f.filename.endswith('shared.py')],flush=True)
                    if job.action=='provision':
                        from datetime import timedelta
                        from .roles import Waiting
                        job.result=str(exc) if isinstance(exc,Waiting) else 'Ожидание устройства. Проверьте питание и кабель.'
                        if 'мост' in job.result or 'VLAN' in job.result:job.result='Маршрутизатор не готов к расширению сети. Обратитесь в поддержку.'
                        job.due=timezone.now()+timedelta(seconds=min(120,10*job.attempts))
                        job.save(update_fields=['due','attempts','result'])
                        continue
                    if job.action=='radio' and job.attempts<4 and (isinstance(exc,OSError) or type(exc).__name__=='ConnectionClosed'):
                        from datetime import timedelta
                        job.due=timezone.now()+timedelta(seconds=30)
                        job.save(update_fields=['due','attempts'])
                        continue
                    if job.action=='radio':Network.objects.filter(key=job.value,host=job.site).update(syncing=False,failed=True)
                    job.result='Не удалось подтвердить применение. Проверьте подключение и повторите.'
                job.completed=timezone.now()
                job.save()
        except Exception as exc:print('settings queue',type(exc).__name__,flush=True)
        time.sleep(2)
