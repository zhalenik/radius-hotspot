"""Provision the radio link while the new AP is still managed over its cable."""
import ipaddress
import time
from .access import digest
from .operations import rows
from .provision import material
from .roles import Waiting,one,update,WIFI,PORT,ADDRESS,VLAN,FILTER,NAT
from .shared import SEC,V6,invoke

EOIP='/interface/eoip'
ROUTE='/ip/route'
NO_SIGNAL='Поставьте точку ближе к маршрутизатору и оставьте кабель подключённым. Эфир повторит настройку.'
UNSUPPORTED='Не удалось соединить устройства по Wi-Fi. Подключите точку по кабелю.'
CONFLICT='Эти настройки уже заняты. Обратитесь в поддержку.'

def slot(site):
    return int(ipaddress.IPv4Address(site.tunnel))%256

def linked(api,site):
    group=slot(site)
    for path,name in [(WIFI,site.radio_name),(EOIP,f'efir-eoip-{group}')]:
        found=rows(api,path,'running,disabled',name=name)
        if len(found)!=1 or not found[0].get('running') or found[0].get('disabled'):return False
    return True

class Side:
    def __init__(self,api,site,main,network):
        self.api=api
        self.slot=slot(site)
        self.name=f'efir-link-{self.slot}'
        self.tag=f'{self.name}/{site.key[:10]}/'
        self.tunnel=f'efir-eoip-{self.slot}'
        self.wifi=main.radio_name if main else site.radio_name
        self.iface=self.name if main else self.wifi
        self.local=str(network[1 if main else 2])
        self.peer=str(network[2 if main else 1])
        self.master=one(api,WIFI,'.id,mode,disabled,wireless-protocol,band',name=self.wifi)
        if main and (self.master.get('disabled') or self.master.get('mode')!='ap-bridge' or
                     self.master.get('wireless-protocol') not in ('802.11','any')):raise Waiting(UNSUPPORTED)
        self.existing={}
        for path in (SEC,WIFI,ADDRESS,EOIP,PORT,ROUTE,FILTER,NAT,V6):
            for row in rows(api,path,'.id,comment,dynamic,name,interface,address,dst-address,tunnel-id,disabled'):
                if row.get('dynamic'):continue
                label=row.get('comment','')
                if label.startswith(self.tag):
                    self.existing[path,label]=row
                    continue
                if path in (SEC,WIFI,EOIP) and row.get('name') in (self.name,self.tunnel,'efir-ap' if not main else self.name):
                    raise Waiting(CONFLICT)
                if path==EOIP and str(row.get('tunnel-id'))==str(1800+self.slot):raise Waiting(CONFLICT)
                if path==ADDRESS and row.get('address') and network.overlaps(ipaddress.ip_network(row['address'],strict=False)):
                    raise Waiting(CONFLICT)
                if path==ROUTE and row.get('dst-address') not in (None,'0.0.0.0/0') and network.overlaps(ipaddress.ip_network(row['dst-address'],strict=False)):
                    raise Waiting(CONFLICT)

    def add(self,path,suffix,**args):
        label=self.tag+suffix
        item=self.existing.get((path,label))
        if item:
            if args.get('name') and args['name']!=item.get('name'):raise Waiting(CONFLICT)
            if path==SEC:invoke(self.api,path+'/set',**{'.id':item['.id'],'wpa2-pre-shared-key':args['wpa2_pre_shared_key']})
            return
        invoke(self.api,path+'/add',comment=label,**args)

    def protect(self,main,endpoint):
        for path in (FILTER,V6):
            first=next((r['.id'] for r in rows(self.api,path,'.id,dynamic,comment')
                        if not r.get('dynamic') and not r.get('comment','').startswith(self.tag)),None)
            if not first and path==FILTER:raise Waiting(UNSUPPORTED)
            anchor={'place_before':first} if first else {}
            def rule(tag,chain,action='drop',**args):
                self.add(path,tag,chain=chain,action=action,**anchor,**args)
            if path==FILTER:
                rule('tunnel','input','accept',protocol='gre',src_address=self.peer,dst_address=self.local,in_interface=self.iface)
                if main:
                    rule('control','forward','accept',src_address=self.peer,dst_address=endpoint,
                         protocol='udp',dst_port=51821,out_interface=main.uplink,in_interface=self.iface)
                else:
                    rule('reply','input','accept',in_interface=self.iface,protocol='udp',src_address=endpoint,
                         src_port=51821,connection_state='established,related')
            for chain in ('input','forward'):rule(chain,chain,in_interface=self.iface)
            rule('isolate','forward',out_interface=self.iface,connection_state='new,invalid,untracked')
        if main:
            self.add(NAT,'nat',chain='srcnat',src_address=self.peer,dst_address=endpoint,out_interface=main.uplink,action='masquerade')
        else:
            # DHCP on the cable remains the preferred recovery path while plugged in.
            self.add(ROUTE,'backup',dst_address='0.0.0.0/0',gateway=self.peer,distance=10)
        self.add(ADDRESS,'addr',interface=self.iface,address=self.local+'/30')
        self.add(EOIP,'eoip',name=self.tunnel,local_address=self.local,remote_address=self.peer,
                 tunnel_id=1800+self.slot,mtu=1500,keepalive='5s,3',allow_fast_path='no')
        self.add(PORT,'port',bridge='efir-lan',interface=self.tunnel,horizon=184)

def prepare(api,root,site):
    main=site.network.profile
    if not site.wireless_link or site.role!='ap' or main.pk==site.pk or not site.universal:raise Waiting(UNSUPPORTED)
    if not one(api,VLAN,'disabled',name='efir-vlan').get('disabled'):raise Waiting(UNSUPPORTED)
    peer=one(api,'/interface/wireguard/peers','endpoint-address,endpoint-port',interface='efir-wg')
    if str(peer.get('endpoint-port'))!='51821':raise Waiting(UNSUPPORTED)
    endpoint=str(ipaddress.IPv4Address(peer['endpoint-address']))
    network=ipaddress.ip_network(f'10.222.{slot(site)}.0/30')
    gateway=Side(root,site,main,network)
    satellite=Side(api,site,None,network)
    bands=[side.master.get('band','')[:1] for side in (gateway,satellite)]
    if all(bands) and bands[0]!=bands[1]:raise Waiting(UNSUPPORTED)
    password=digest('wireless',site.key,material(site)['control'])[:40]
    for side in (gateway,satellite):
        side.add(SEC,'key',name=side.name,mode='dynamic-keys',authentication_types='wpa2-psk',
                 unicast_ciphers='aes-ccm',group_ciphers='aes-ccm',wpa2_pre_shared_key=password)
    gateway.add(WIFI,'ap',name=gateway.name,master_interface=gateway.wifi,mode='ap-bridge',ssid=gateway.name,
                security_profile=gateway.name,default_forwarding='no',wps_mode='disabled',disabled='yes',hide_ssid='yes')
    gateway.protect(main,endpoint)
    upstream=one(root,WIFI,'.id,disabled',name=gateway.name)
    if upstream.get('disabled'):update(root,WIFI,upstream,disabled='no')
    for port in rows(api,PORT,'.id,bridge',interface=satellite.wifi):
        if port.get('bridge')!='efir-lan':raise Waiting(CONFLICT)
        list(api(PORT+'/remove',**{'.id':port['.id']}))
    satellite.protect(None,endpoint)
    update(api,WIFI,satellite.master,mode='station',ssid=satellite.name,frequency='auto',disabled='no',
           **{'wireless-protocol':'802.11','wps-mode':'disabled','security-profile':satellite.name})
    for i in range(18):
        if linked(api,site) and one(root,EOIP,'running',name=gateway.tunnel).get('running'):break
        time.sleep(2)
    else:raise Waiting(NO_SIGNAL)
    satellite.add(WIFI,'ap',name='efir-ap',master_interface=satellite.wifi,mode='ap-bridge',disabled='yes',
                  ssid=site.network.ssid,default_forwarding='no',wps_mode='disabled',security_profile='efir-open')
    satellite.add(PORT,'clients',bridge='efir-lan',interface='efir-ap')
    if not linked(api,site):raise Waiting(NO_SIGNAL)
