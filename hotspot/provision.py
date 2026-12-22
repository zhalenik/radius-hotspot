"""Per-device keys, signed-in downloads and an internal list of tunnel public keys."""
import os,io,json,re,hmac,secrets,base64,zipfile,ipaddress
from django.conf import settings
from django.http import HttpResponseForbidden,JsonResponse
from django.views.decorators.cache import never_cache
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from .models import Site
from .channels import vault

def generate():
    key=X25519PrivateKey.generate()
    return vault().encrypt(json.dumps(dict(private=base64.b64encode(key.private_bytes_raw()).decode(),
        public=base64.b64encode(key.public_key().public_bytes_raw()).decode(),control=secrets.token_hex(18))).encode())

def material(site):
    return json.loads(vault().decrypt(bytes(site.material)))

@never_cache
def peers(request):
    if request.get_host()!='web' or not settings.BRIDGE_KEY or not hmac.compare_digest(request.headers.get('X-Bridge',''),settings.BRIDGE_KEY):
        return HttpResponseForbidden()
    result={}
    for s in Site.objects.filter(material__isnull=False,setup_ready=True,tunnel__isnull=False,active=True):
        result[s.tunnel]=material(s)['public']
    return JsonResponse(result)

def q(value):
    return '"'+''.join('\\%02X'%b for b in value.encode())+'"'

def wifi_update(s):
    from .operations import validate_ssid
    wifi='efir-ap' if s.wireless_link else s.radio_name
    if not re.fullmatch('wlan[12]|efir-ap',wifi):raise ValueError('Проверьте радиомодуль.')
    net=s.network
    lines=[f':if ([/system identity get name] != {q(s.nas)}) do={{ :error "Wrong device" }}',
           f':if ([:len [/interface wireless find name={wifi}]] != 1) do={{ :error "Check radio" }}']
    if net.mode=='private':
        key=vault().decrypt(bytes(net.passphrase)).decode()
        lines.append(':if ([:len [/interface wireless security-profiles find name=efir-private]] != 1) do={ :error "Check security" }')
        lines.append('/interface wireless security-profiles set [find name=efir-private] wpa2-pre-shared-key='+q(key))
    lines.append(f'/interface wireless set [find name={wifi}] ssid={q(validate_ssid(net.ssid))}')
    return '\r\n'.join(lines)+'\r\n'

def portal_files(s):
    html=(settings.BASE_DIR/'deploy/login.html').read_text(encoding='utf-8').replace('__HOST__',settings.PUBLIC_HOST).replace('__SITE__',s.key)
    redirect='<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0;url=$(link-login)"><a href="$(link-login)">Wi-Fi</a>'
    pages={'login':html,**dict.fromkeys(('redirect','rlogin','error','logout'),redirect),
           **dict.fromkeys(('alogin','status'),redirect.replace('$(link-login)','https://'+settings.PUBLIC_HOST+'/welcome/'))}
    lines=['{',':local folder "efir"',':if ([:len [/file find name="flash"]] > 0) do={ :set folder "flash/efir" }',
           ':if ([:len [/file find name=$folder]] > 0) do={ :error "Efir files already installed" }',
           '/file add name=$folder type=directory']
    for name,value in pages.items():
        lines.append(':local page'+name+' ""')
        for i in range(0,len(value),400):
            lines.append(f':set page{name} ($page{name} . {q(value[i:i+400])})')
        lines.append(f'/file add name=($folder . "/{name}.html") type=file contents=$page{name}')
    return '\n'.join(lines+['}',''])

def config(s):
    k=material(s)
    host=settings.PUBLIC_HOST
    server=os.getenv('EFIR_WG_PUBLIC','')
    seed=os.getenv('EFIR_RADIUS_SEED','')
    if not seed or not server:raise ValueError('Администратор должен включить автоматическую настройку.')
    # The captive DNS override for the portal must not affect tunnel bootstrap.
    try:endpoint=str(ipaddress.IPv4Address(os.environ.get('EFIR_WG_ENDPOINT','')))
    except ValueError:raise ValueError('Администратор должен задать внешний IPv4 сервера WireGuard.')
    addr=str(ipaddress.IPv4Address(s.tunnel))
    if not re.fullmatch('10[.]245[.]91[.][0-9]+',addr) or not 3<=int(addr.split('.')[-1])<=253:raise ValueError('Не выделен адрес точки.')
    rad=hmac.digest(seed.encode(),addr.encode(),'sha256').hex()
    auth=vault().decrypt(bytes(s.mac_secret)).decode()
    wan=s.uplink
    wifi=s.radio_name
    if not re.fullmatch('ether[1-9][0-9]?',wan) or not re.fullmatch('wlan[12]',wifi):raise ValueError('Проверьте интерфейсы.')
    standard=s.universal
    is_ap=s.role=='ap' and not standard
    private=bool(not standard and s.network_id and s.network.mode=='private')
    target=s.network.ssid if s.network_id and not standard else 'Efir-'+s.nas[-3:]
    off='yes' if standard else 'no'
    pending=' disabled=yes' if standard else ''
    key=vault().decrypt(bytes(s.network.passphrase)).decode() if private else None
    preflight=''
    if standard:
        preflight=""":if ([:len [/ip dhcp-server find interface=bridge]] != 1) do={ :error "Default LAN DHCP required" }
:if ([:len [/ip address find interface=bridge address="192.168.88.1/24"]] != 1) do={ :error "Default LAN address required" }
"""
    lines=[f"""# MikroTik RouterOS 7.16+ (wireless), factory default home router. Never import twice.
:if ([:len [/interface find name=efir-wg]] > 0) do={{ :error "Already configured" }}
:if ([:len [/interface wireless find name={wifi}]] != 1) do={{ :error "Wireless package required" }}
:if ([:len [/ip dhcp-client find interface={wan}]] != 1) do={{ :error "Configure WAN DHCP on {wan} first" }}
:if ([:len [/interface bridge port find interface={wan}]] != 0) do={{ :error "Uplink must be outside LAN" }}
:if ([:len [/ip firewall filter find]] = 0) do={{ :error "Default firewall required" }}
:if ([:len [/ip hotspot find]] > 0) do={{ :error "Use a clean router" }}
:if ([:len [/interface bridge find name=bridge]] != 1) do={{ :error "Default LAN bridge required" }}
{preflight}{portal_files(s) if standard or not private and not is_ap else ''}/interface wireless disable {wifi}
/interface bridge port remove [find interface={wifi}]
/system identity set name={q(s.nas)}
/interface wireguard add name=efir-wg mtu=1380 private-key="{k['private']}"
/ip address add address={addr}/24 interface=efir-wg
/interface wireguard peers add interface=efir-wg public-key="{server}" allowed-address=10.245.91.1/32 endpoint-address={endpoint} endpoint-port=51821 persistent-keepalive=25s
/user group add name=efir-control policy=read,write,test,api
/user add group=efir-control name=efir-control address=10.245.91.1/32 password="{k['control']}"
/ip firewall filter add chain=input in-interface=efir-wg action=drop place-before=0 comment="efir wg input"
/ip firewall filter add chain=input action=accept in-interface=efir-wg src-address=10.245.91.1 dst-address={addr} protocol=tcp dst-port=8728 comment="efir API" place-before=0
/ip firewall filter add chain=input in-interface=efir-wg connection-state=established,related action=accept place-before=0
/ip firewall filter add chain=forward in-interface=efir-wg action=drop place-before=0 comment="efir wg forward"
/ip service set api address=10.245.91.1/32 disabled=no
/interface bridge add name=efir-lan protocol-mode=rstp
/interface vlan add name=efir-vlan interface={wan if is_ap else 'bridge'} vlan-id=184{pending}
/interface bridge port add bridge=efir-lan interface=efir-vlan horizon=184
/interface bridge port add bridge=efir-lan interface={wifi}
/ipv6 settings set disable-ipv6=yes
/ip neighbor discovery-settings set discover-interface-list=LAN
/tool mac-server set allowed-interface-list=LAN
/tool mac-server mac-winbox set allowed-interface-list=LAN
/ip firewall filter add chain=input in-interface=efir-lan action=drop place-before=0 comment="efir local guard"
/interface wireless security-profiles add name=efir-open mode=none"""]
    if private:lines.append(f'/interface wireless security-profiles add name=efir-private mode=dynamic-keys authentication-types=wpa2-psk unicast-ciphers=aes-ccm group-ciphers=aes-ccm wpa2-pre-shared-key={q(key)}')
    if not is_ap:
        lines.append(f"""/ip address add address=10.5.50.1/24 interface=efir-lan{pending}
/ip pool add name=efir-pool ranges=10.5.50.10-10.5.50.240
/ip dhcp-server network add address=10.5.50.0/24 gateway=10.5.50.1 dns-server=10.5.50.1
/ip dhcp-server add name=efir-dhcp interface=efir-lan address-pool=efir-pool lease-time=2h disabled={off}
/ip dns set allow-remote-requests=yes
/ip firewall filter disable [find action=fasttrack-connection]
/ip firewall filter add chain=input in-interface=efir-lan protocol=udp dst-port=53,67 action=accept place-before=0
/ip firewall filter add chain=input in-interface=efir-lan protocol=tcp dst-port=53 action=accept place-before=0
/ip firewall filter add chain=forward out-interface=efir-lan connection-state=new action=drop place-before=0
/ip firewall filter add chain=forward in-interface=efir-lan action=jump jump-target=efir-guest place-before=0
/ip firewall filter add chain=efir-guest src-address=!10.5.50.0/24 action=drop
/ip firewall nat add chain=srcnat out-interface={wan} src-address=10.5.50.0/24 action=masquerade""")
        if not private:
            lines.append(f"""/ip dns static add name={host} address=192.0.2.10 ttl=2m{pending}
/ip firewall filter add chain=forward in-interface=efir-wg out-interface=efir-lan connection-state=established src-address=10.245.91.1 protocol=tcp src-port=443 action=accept place-before=0
/ip firewall filter add chain=efir-guest dst-address=10.245.91.1 protocol=tcp dst-port=443 connection-nat-state=dstnat action=accept
/ip firewall nat add chain=pre-hotspot in-interface=efir-lan dst-address=192.0.2.10 protocol=tcp dst-port=443 action=dst-nat to-addresses=10.245.91.1 to-ports=443
/ip firewall nat add chain=srcnat out-interface=efir-wg src-address=10.5.50.0/24 action=masquerade
/ip hotspot walled-garden ip add dst-address=10.245.91.1 protocol=tcp dst-port=443 action=accept
/ip hotspot profile add name=efir hotspot-address=10.5.50.1 html-directory=efir login-by=http-pap,mac mac-auth-mode=mac-as-username mac-auth-password="{auth}" use-radius=yes radius-accounting=yes radius-interim-update=1m
:if ([:len [/file find name="flash"]] > 0) do={{ /ip hotspot profile set [find name=efir] html-directory=flash/efir }}
/ip hotspot add name=efir profile=efir address-pool=none interface=efir-lan disabled={off}
/radius add service=hotspot address=10.245.91.1 src-address={addr} secret="{rad}" require-message-auth=yes-for-request-resp timeout=3500ms comment=efir{pending}""")
        for cidr in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','100.64.0.0/10','169.254.0.0/16'):
            lines.append('/ip firewall filter add chain=efir-guest dst-address='+cidr+' action=drop')
        if standard:lines.append(f'/ip firewall filter add chain=efir-guest out-interface={wan} action=accept disabled=yes comment="efir private"')
        lines.extend(['/ip firewall filter add chain=efir-guest out-interface='+wan+('' if private else ' hotspot=auth')+' action=accept','/ip firewall filter add chain=efir-guest action=drop'])
    lines.append(f'/interface wireless set {wifi} mode=ap-bridge ssid={q(target)} security-profile={"efir-private" if private else "efir-open"} default-forwarding=no frequency=auto wps-mode=disabled disabled={"no" if s.network_id and not standard else "yes"}')
    script='\r\n'.join(lines)+'\r\n'
    if standard:
        slot=addr.split('.')[-1]
        script+=f"""/ip pool add name=efir-mgmt ranges=10.223.{slot}.10-10.223.{slot}.240\r
/ip dhcp-server network add address=10.223.{slot}.0/24 gateway=10.223.{slot}.1 dns-server=10.223.{slot}.1\r
/ip dhcp-server set [find interface=bridge] disabled=yes name=efir-mgmt address-pool=efir-mgmt\r
/ip address add address=10.223.{slot}.1/24 interface=bridge comment="efir management"\r
/ip address disable [find interface=bridge address="192.168.88.1/24"]\r
/interface vlan set [find name=efir-vlan] comment="efir prepared"\r
"""
    return script

def instructions(s):
    if not s.network_id:
        connect='Передайте точку с её наклейкой. После подключения кабеля откройте нужную сеть в Эфире, нажмите «Привязать» и отсканируйте наклейку.'
    elif s.role=='gateway':
        connect=f'Маршрутизатор уже привязан. Подключите кабель интернета к порту {s.uplink}.'
    else:
        connect=f'Точка уже привязана. Соедините порт {s.uplink} точки со свободным LAN-портом маршрутизатора {s.network.profile.nas}.'
        if s.wireless_link:
            connect+=' Когда в карточке появится «Можно отключить кабель», выньте его. Оставьте точку в зоне уверенного приёма. Связь по Wi-Fi снижает скорость.'
    return f"""# Эфир · {s.nas}
Скачайте WinBox с https://mikrotik.com/download/winbox
{INSTALL}
{connect}
Статус устройства — https://{settings.PUBLIC_HOST}/desk/devices/{s.key}/
"""

INSTALL="""1. Включите новый MikroTik с заводскими настройками. Соедините компьютер кабелем с портом 2. Нужен RouterOS 7.16+ с пакетом wireless.
2. В WinBox откройте Neighbors, выберите устройство по MAC-адресу и нажмите Connect. Установите свой пароль. Сохраните резервную копию в Files → Backup.
3. Перенесите efir.rsc в Files. Откройте New Terminal, вставьте /import file-name=efir.rsc и нажмите Enter. Дождитесь окончания установки. При ошибке остановитесь и обратитесь в поддержку.
4. Удалите efir.rsc из Files. Файл содержит ключи доступа. Не пересылайте его и не устанавливайте повторно."""

def package(s,raw=False):
    script=config(s)
    if raw:return script.encode('utf-8')
    output=io.BytesIO()
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('efir.rsc',script)
        z.writestr('README.md',instructions(s))
    return output.getvalue()
