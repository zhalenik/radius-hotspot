from django.contrib import admin
from django.urls import path, include
from django.contrib.auth.views import LogoutView
from . import integrations as i, business, subscriptions, fleet, provision, wifiqr
from .channels import callback
from . import views as v
from . import desk as d, reports, controls, dashboard
urlpatterns=[
    path('desk/',include('hotspot.shop.urls')),
    path('system/',admin.site.urls),path('',v.landing),path('health/',v.health),path('radius/',v.radius),
    path('a/<slug:key>/',v.arrive),path('join/',v.join),path('terms/',v.docs),path('welcome/',v.welcome),
    path('art/<slug:key>/',v.art),path('login/',business.signin),path('desk/profile/',business.profile),
    path('desk/integrations/',i.manage),path('desk/integrations/<slug:key>/',i.manage),
    path('desk/verification/',i.manage,{'section':'verification'}),path('desk/verification/<slug:key>/',i.manage,{'section':'verification'}),
    path('internal/peers/',provision.peers),
    path('desk/networks/<slug:key>/qr/',wifiqr.generate),
    path('desk/networks/',fleet.network_view),path('desk/networks/<slug:key>/',fleet.network_view),
    path('desk/devices/',fleet.devices),path('desk/devices/<slug:key>/',fleet.devices),
    path('desk/devices/<slug:key>/setup/',fleet.devices,{'setup':True}),
    path('desk/download/<slug:key>/',fleet.download),path('desk/factory/',fleet.factory),
    path('desk/notifications/',fleet.notifications),path('desk/notifications/<slug:key>/',fleet.notifications),
    path('desk/billing/',subscriptions.billing_page),
    path('desk/billing/payments/',subscriptions.old_payments),
    path('desk/billing/history/',subscriptions.billing_page,{'tab':'history'}),
    path('desk/tariffs/',subscriptions.billing_page,{'tab':'plans'}),
    path('desk/live/',dashboard.counters),
    path('desk/schedule/',controls.schedule),path('desk/schedule/<slug:key>/',controls.schedule),
    path('desk/guard/',controls.guard),path('desk/guard/<slug:key>/',controls.guard),
    path('desk/router/<slug:key>/',controls.router),path('desk/router/<slug:key>/status/',controls.status),
    path('desk/point/',controls.designer),path('welcome/content/',v.ad_content),
    path('callback/call/<slug:key>/',callback),path('art/<slug:key>/logo/',v.logo),
    path('logout/',LogoutView.as_view()),path('desk/',d.home),path('register/',d.register),
    path('desk/preview/<slug:key>/',d.preview),path('leave/',v.leave),
    path('desk/sessions/',reports.report,{'kind':'sessions'}),path('desk/clients/',reports.report,{'kind':'clients'}),
    path('desk/revoke/<int:pk>/',d.revoke),path('desk/point/<slug:key>/',d.design),path('desk/plan/<slug:key>/',d.plan)]
