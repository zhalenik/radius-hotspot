"""Apply per-device public keys. Keep the primary and management peers untouched."""
import subprocess,json,time,urllib.request,base64,ipaddress
from pathlib import Path
secret=Path('/run/tunnel/bridge.key').read_text().strip()
def wg(*args):
    return subprocess.check_output(['wg',*args],text=True,timeout=5).strip()
def managed(ip):
    addr=ipaddress.IPv4Address(ip)
    return addr in ipaddress.ip_network('10.245.91.0/24') and 3<=addr.packed[-1]<=253
def sync():
    req=urllib.request.Request('http://web:8000/internal/peers/',headers={'Host':'web','X-Bridge':secret})
    with urllib.request.urlopen(req,timeout=5) as res:desired=json.load(res)
    for ip,key in desired.items():
        if not managed(ip) or len(base64.b64decode(key,validate=True))!=32:raise ValueError()
    current={}
    for line in wg('show','efir0','allowed-ips').splitlines():
        key,cidr=line.split()
        ip=cidr.split('/')[0]
        if managed(ip):current[ip]=key
        elif key in desired.values():raise ValueError()
    for ip,key in current.items():
        if desired.get(ip)!=key:wg('set','efir0','peer',key,'remove')
    for ip,key in desired.items():
        if current.get(ip)!=key:wg('set','efir0','peer',key,'allowed-ips',ip+'/32')
while True:
    try:sync()
    except Exception as exc:print('peer sync',type(exc).__name__,flush=True)
    time.sleep(20)
