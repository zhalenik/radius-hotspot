from django.urls import path
from . import views as v, pwa

urlpatterns = [
    path('devices/supported/',v.catalog,{'supported':True}),
    path('store/',v.catalog),
    path('store/photo/<int:pk>/',v.photo),
    path('store/checkout/',v.checkout),
    *[path('store/'+op+'/',v.api,{'op':op}) for op in ('cart','offices','quote')],
    path('orders/',v.orders),
    path('orders/<int:pk>/',v.orders),
    path('fulfillment/',v.orders,{'staff':True}),
    path('fulfillment/<int:pk>/',v.orders,{'staff':True}),
    path('fulfillment/team/',v.team),
    path('fulfillment/settings/',v.preferences),
    path('fulfillment/push/',v.push_subscription),
    path('fulfillment/app.webmanifest',pwa.manifest),
    path('fulfillment/icon/<int:size>.png',pwa.icon),
    path('fulfillment/sw.js',pwa.worker),
]
