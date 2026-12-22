"""Public manager app resources. No account or order data is cached."""
from functools import lru_cache
from io import BytesIO
from math import sqrt

from django.http import Http404, HttpResponse, JsonResponse
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_safe
from PIL import Image, ImageDraw

SCOPE = '/desk/fulfillment/'
SIZES = (192, 512)


@require_safe
@cache_control(public=True, max_age=3600)
def manifest(request):
    return JsonResponse({
        'id': SCOPE,
        'start_url': SCOPE,
        'scope': SCOPE,
        'name': 'Эфир · Управление заказами',
        'short_name': 'Эфир Заказы',
        'description': 'Заказы, доставка и обращения покупателей',
        'lang': 'ru',
        'display': 'standalone',
        'theme_color': '#103C31',
        'background_color': '#F3F5F0',
        'icons': [
            {'src': f'{SCOPE}icon/{size}.png', 'sizes': f'{size}x{size}',
             'type': 'image/png', 'purpose': 'any maskable'}
            for size in SIZES
        ],
    }, content_type='application/manifest+json')


@lru_cache(maxsize=len(SIZES))
def _png(size):
    # Geometry from static/mark.svg on an opaque background for OS masking.
    scale = size * 3 / 48
    image = Image.new('RGB', (size * 3, size * 3), '#C5F580')
    draw = ImageDraw.Draw(image)

    def dot(x, y, radius):
        draw.ellipse(((x-radius)*scale, (y-radius)*scale, (x+radius)*scale, (y+radius)*scale),
                     fill='#103C31')

    for extent, y, radius in ((15, 19, 22), (9.6, 24.7, 14), (4.4, 30.2, 6.6)):
        cy = y + sqrt(radius**2 - extent**2)
        offsets = [extent * (i / 80 - 1) for i in range(161)]
        points = [((24+x)*scale, (cy-sqrt(radius**2-x**2))*scale) for x in offsets]
        draw.line(points, fill='#103C31', width=round(3.8*scale), joint='curve')
        for side in (-1, 1):
            dot(24 + side*extent, y, 1.9)
    dot(24, 36, 2.35)
    buffer = BytesIO()
    image.resize((size, size), Image.Resampling.LANCZOS).save(buffer, format='PNG')
    return buffer.getvalue()


@require_safe
@cache_control(public=True, max_age=86400)
def icon(request, size):
    if size not in SIZES:
        raise Http404
    return HttpResponse(_png(size), content_type='image/png')


WORKER = r"""
'use strict';
const base = self.registration.scope;
const offline = `<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Эфир · Нет связи</title>
<style>body{font:16px/1.5 system-ui;background:#f3f5f0;color:#103c31;padding:10vh 6%}
main{max-width:28em;margin:auto}a{display:inline-block;background:#103c31;color:white;
padding:.7em 1.2em;border-radius:12px;text-decoration:none}</style>
<main><h1>Нет подключения</h1><p>Проверьте интернет, чтобы увидеть актуальные заказы.</p>
<a href="/desk/fulfillment/">Повторить попытку</a></main></html>`;

self.addEventListener('install', event => event.waitUntil(self.skipWaiting()));
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));

self.addEventListener('fetch', event => {
  const request = event.request;
  if (request.mode !== 'navigate' || request.method !== 'GET' || !request.url.startsWith(base)) return;
  event.respondWith(fetch(request, {cache:'no-store'}).catch(() => new Response(offline, {
    headers:{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store'}
  })));
});

self.addEventListener('push', event => {
  let payload = {};
  try { payload = event.data.json() || {}; } catch {}
  const id = /^[1-9][0-9]{0,18}$/.test(String(payload.id)) ? String(payload.id) : '';
  event.waitUntil(self.registration.showNotification(
    typeof payload.title === 'string' && payload.title || 'Эфир · Заказы', {
      body: typeof payload.body === 'string' ? payload.body : 'Обновлён список заказов',
      data:{id}, lang:'ru', icon:base+'icon/192.png',
      ...(id ? {tag:'order-'+id} : {})
    }
  ));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const id = String(event.notification.data?.id);
  const target = /^[1-9][0-9]{0,18}$/.test(id) ? base+'?open='+id : base;
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({type:'window'});
    const app = windows.find(client => client.url === target || client.url === base);
    if (app) {
      try {
        const view = await app.navigate(target);
        if (view) return await view.focus();
      } catch {}
    }
    return self.clients.openWindow(target);
  })());
});
"""


@require_safe
@cache_control(no_cache=True)
def worker(request):
    return HttpResponse(WORKER, content_type='text/javascript; charset=utf-8')
