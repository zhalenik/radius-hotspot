#!/usr/local/bin/python
"""Fixed executable, no templated command line, no request logging."""
import json,os,sys,urllib.request
from pathlib import Path
fields=dict(user='USER_NAME',mac='CALLING_STATION_ID',ip='FRAMED_IP_ADDRESS',nas='NAS_IDENTIFIER',
    sid='ACCT_SESSION_ID',status='ACCT_STATUS_TYPE',seconds='ACCT_SESSION_TIME',delay='ACCT_DELAY_TIME',
    rx='ACCT_INPUT_OCTETS',tx='ACCT_OUTPUT_OCTETS',rx_hi='ACCT_INPUT_GIGAWORDS',tx_hi='ACCT_OUTPUT_GIGAWORDS',
    pin='ACCT_INPUT_PACKETS',pout='ACCT_OUTPUT_PACKETS',cause='ACCT_TERMINATE_CAUSE',source='TMP_STRING_0')
try:
    env={k.upper().replace('-','_'):v.strip('"') for k,v in os.environ.items()}
    d={k:env.get(v,'') for k,v in fields.items()}
    d['pass']=env.get('USER_PASSWORD','')
    key=Path('/run/bridge.key').read_text().strip()
    # Accounting-On/Off has no user. FreeRADIUS already verified the NAS.
    if d['status'] in ('Accounting-On','Accounting-Off'):
        sys.exit(0)
    req=urllib.request.Request('http://web:8000/radius/',data=json.dumps(d).encode(),
        headers={'Host':'web','X-Bridge':key,'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=3) as r:ttl=json.load(r)['ttl']
    if not d['status']:
        if not 0<ttl<=604800:sys.exit(1)
        print('Session-Timeout := %d, Acct-Interim-Interval := 60'%ttl)
except Exception as error:
    # No identifiers, packet data, credentials or URLs in errors.
    absent=','.join(k for k in ('nas','source','user','mac','sid','status') if not d.get(k))
    print('Reply-Message := "backend %s %s absent=%s"'%(type(error).__name__,getattr(error,'code',0),absent))
    sys.exit(1)
