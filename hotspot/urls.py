from django.contrib import admin
from django.urls import path
from django.contrib.auth.views import LoginView,LogoutView
from . import views as v
from . import desk as d, reports
urlpatterns=[
    path('system/',admin.site.urls),path('',v.landing),path('health/',v.health),path('radius/',v.radius),
    path('a/<slug:key>/',v.arrive),path('join/',v.join),path('terms/',v.docs),path('welcome/',v.welcome),
    path('art/<slug:key>/',v.art),path('login/',LoginView.as_view(template_name='login.html')),
    path('logout/',LogoutView.as_view()),path('desk/',d.home),path('register/',d.register),
    path('desk/preview/<slug:key>/',d.preview),path('leave/',v.leave),
    path('desk/sessions/',reports.report,{'kind':'sessions'}),path('desk/clients/',reports.report,{'kind':'clients'}),
    path('desk/revoke/<int:pk>/',d.revoke),path('desk/point/<slug:key>/',d.design),path('desk/plan/<slug:key>/',d.plan)]
