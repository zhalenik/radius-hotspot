"""Wi-Fi credentials remain in an authenticated, non-cacheable PNG response."""
from io import BytesIO
import re
import qrcode
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse,HttpResponseBadRequest
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from .reports import networks
from .channels import vault

def escape(value):
    return ''.join(('\\' if c in '\\;,:"' else '')+c for c in value)

def payload(net):
    ssid=escape(net.ssid)
    if net.mode=='private':
        password=vault().decrypt(bytes(net.passphrase)).decode()
        return f'WIFI:T:WPA;S:{ssid};P:{escape(password)};;'
    return f'WIFI:T:nopass;S:{ssid};;'

@login_required
@never_cache
@require_POST
def generate(request,key):
    net=get_object_or_404(networks(request),key=key)
    if request.POST.get('save'):
        mode=request.POST.get('caption')
        title=request.POST.get('custom','').strip()
        if mode not in ('none','wifi','ssid','custom') or (mode=='custom' and not title) or len(title)>70 or re.search(r'[\x00-\x1f\x7f]',title):
            return HttpResponseBadRequest('Проверьте подпись.')
        net.qr_style={'caption':mode,'custom':title}
        net.save(update_fields=['qr_style'])
        return HttpResponse(status=204)
    qr=qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M,box_size=18,border=4)
    qr.add_data(payload(net).encode('utf-8'),optimize=0)
    qr.make(fit=True)
    file=BytesIO()
    qr.make_image(fill_color='black',back_color='white').save(file,format='PNG')
    return HttpResponse(file.getvalue(),content_type='image/png',headers={
        'Cross-Origin-Resource-Policy':'same-origin','X-Content-Type-Options':'nosniff'})
