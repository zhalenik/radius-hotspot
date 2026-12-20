#!/bin/sh
set -eu
cd /etc/freeradius/3.0
umask 027
if [ "$1" = check ]; then
  printf 'client pilot {\n ipaddr = 192.0.2.1\n secret = %s\n}\n' "$(python -c 'import secrets;print(secrets.token_hex(32))')" > clients.conf
  printf 'build-only' > /run/bridge.key
else
  cp /run/private/clients.conf clients.conf
  if [ -f /run/private/peers.seed ]; then
    python - <<'PY' >> clients.conf
from pathlib import Path
import hmac
key=Path('/run/private/peers.seed').read_text().strip().encode()
assert len(key)>=32
for i in range(3,254):
    addr='10.245.91.'+str(i)
    print('client point_'+str(i)+' {')
    print(' ipaddr = '+addr)
    print(' secret = '+hmac.digest(key,addr.encode(),'sha256').hex())
    print(' require_message_authenticator = yes')
    print('}')
PY
  fi
  cp /run/private/bridge.key /run/bridge.key
fi
chown root:freerad clients.conf /run/bridge.key
chmod 640 clients.conf /run/bridge.key
rm -f sites-enabled/default sites-enabled/inner-tunnel mods-enabled/eap
cp /app/deploy/site.conf sites-enabled/default
cat > mods-enabled/hotspot <<'EOF'
exec hotspot {
  wait = yes
  program = "/app/deploy/radius_bridge.py"
  input_pairs = request
  output_pairs = reply
  shell_escape = no
  timeout = 5
}
EOF
chown root:freerad sites-enabled/default mods-enabled/hotspot
chmod 640 sites-enabled/default mods-enabled/hotspot
sed -i 's/^[[:space:]]*auth = yes/  auth = no/; s/^[[:space:]]*auth_badpass = yes/  auth_badpass = no/; s/^[[:space:]]*auth_goodpass = yes/  auth_goodpass = no/' radiusd.conf
freeradius -C -l stdout
if [ "$1" != check ]; then exec freeradius -f -l stdout; fi
