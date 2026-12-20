"""One private wireless upstream per satellite; carry client Ethernet to the gateway."""
import ipaddress,re
from .provision import q,material
from .access import digest

def link(s):
    if s.role!='ap' or not s.network_id or not s.wireless_link:raise ValueError('Нужна точка доступа в сети.')
    slot=int(ipaddress.ip_address(s.tunnel))%256
    name='efir-link-'+str(slot)
    secret=digest('wireless',s.key,material(s)['control'])[:40]
    return name,secret,slot,'10.222.'+str(slot)+'.'

def profile(name,password):
    return f'/interface wireless security-profiles add name={name} mode=dynamic-keys authentication-types=wpa2-psk unicast-ciphers=aes-ccm group-ciphers=aes-ccm wpa2-pre-shared-key={q(password)}'

def tunnel(slot,local,remote):
    return f"""/interface eoip add name=efir-eoip-{slot} local-address={local} remote-address={remote} tunnel-id={1800+slot} mtu=1500 allow-fast-path=no
/interface bridge port add bridge=efir-lan interface=efir-eoip-{slot} horizon=184"""

def router_link(s,endpoint):
    gateway=s.network.profile
    name,password,slot,base=link(s)
    if not gateway or gateway.virtual or not re.fullmatch('wlan[12]',gateway.radio_name) or not re.fullmatch('ether[1-9][0-9]?',gateway.uplink):raise ValueError('Проверьте маршрутизатор.')
    endpoint=str(ipaddress.IPv4Address(endpoint))
    return f"""# Install only on the gateway, once. Check that {base}0/30 is unused.
:if ([/system identity get name] != {q(gateway.nas)}) do={{ :error "Wrong router" }}
:if ([:len [/interface bridge find name=efir-lan]] != 1) do={{ :error "Gateway bridge required" }}
:if ([:len [/interface find name={name}]] > 0) do={{ :error "Already installed" }}
{profile(name,password)}
/interface wireless add name={name} master-interface={gateway.radio_name} ssid={name} mode=ap-bridge security-profile={name} wps-mode=disabled default-forwarding=no disabled=yes
/ip address add address={base}1/30 interface={name}
/ip firewall filter add chain=input in-interface={name} action=drop place-before=0
/ip firewall filter add chain=input in-interface={name} protocol=gre src-address={base}2 dst-address={base}1 action=accept place-before=0
/ip firewall filter add chain=forward in-interface={name} action=drop place-before=0
/ip firewall filter add chain=forward in-interface={name} src-address={base}2 dst-address={endpoint} protocol=udp dst-port=51821 out-interface={gateway.uplink} action=accept place-before=0
/ip firewall filter add chain=forward out-interface={name} connection-state=new,invalid,untracked action=drop place-before=0
/ip firewall nat add chain=srcnat src-address={base}2 dst-address={endpoint} out-interface={gateway.uplink} action=masquerade
/ipv6 firewall filter add chain=input in-interface={name} action=drop
/ipv6 firewall filter add chain=forward in-interface={name} action=drop
{tunnel(slot,base+'1',base+'2')}
/interface wireless enable [find name={name}]
""".replace('\n','\r\n')

def satellite(s,config):
    name,password,slot,base=link(s)
    radio=s.radio_name
    # Keep a local LAN for WinBox, replace the tagged wired uplink and client radio only.
    lines=[line for line in config.splitlines() if not line.startswith(('/interface vlan add','/interface bridge port add',':if ([:len [/ip dhcp-client'))]
    public=lines.pop().replace(f'/interface wireless set {radio}',f'/interface wireless add name=efir-ap master-interface={radio}').replace(' frequency=auto','')
    lines.extend([profile(name,password),f"""/ip dhcp-client disable [find interface={s.uplink}]
/interface wireless set {radio} mode=station ssid={name} security-profile={name} wireless-protocol=802.11 frequency=auto wps-mode=disabled disabled=no
/ip address add address={base}2/30 interface={radio}
/ip route add dst-address=0.0.0.0/0 gateway={base}1
/ip firewall filter add chain=input in-interface={radio} action=drop place-before=0
/ip firewall filter add chain=input in-interface={radio} protocol=gre src-address={base}1 dst-address={base}2 action=accept place-before=0
/ip firewall filter add chain=input in-interface={radio} protocol=udp connection-state=established,related action=accept place-before=0
/ip firewall filter add chain=forward in-interface={radio} action=drop place-before=0
{tunnel(slot,base+'2',base+'1')}
{public}
/interface bridge port add bridge=efir-lan interface=efir-ap"""])
    return '\r\n'.join('\n'.join(lines).splitlines())+'\r\n'
