from django import forms
from django.conf import settings as cfg
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.views import LoginView
from django.db import transaction
from django.shortcuts import render,redirect,get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from .access import current_policy
from .models import Acceptance,Integration
from .reports import sites
from .channels import permissions,template,vault,call_token

class ConsentLogin(AuthenticationForm):
    privacy=forms.BooleanField()
    version=forms.CharField()
    def clean(self):
        self.document=current_policy()
        if not self.document or self.cleaned_data.get('version')!=str(self.document.pk) or not self.cleaned_data.get('privacy'):
            raise forms.ValidationError('Подтвердите согласие.')
        return super().clean()

class OwnerLogin(LoginView):
    authentication_form=ConsentLogin
    template_name='login.html'
    def get_context_data(self,**kwargs):
        return super().get_context_data(policy=current_policy(),**kwargs)
    def form_valid(self,form):
        Acceptance.objects.create(user=form.get_user(),policy=form.document,action='login_consent')
        return super().form_valid(form)

def as_number(value):
    if not value.isascii() or not value.isdigit() or not 1<=len(value)<=18 or int(value)<1:
        raise ValueError('Укажите числовой ID филиала.')
    return int(value)

def save(user,point,p):
    action=p.get('action')
    if action=='connect':
        branch=as_number(p.get('branch',''))
        token=p.get('secret','').strip()
        lookup,delivery,calls=permissions(branch,token)
    with transaction.atomic():
        site=get_object_or_404(sites(user).select_for_update(),pk=point.pk)
        if action=='connect':
            link,_=Integration.objects.update_or_create(site=site,branch=branch,provider='gatebot',
                defaults=dict(credential=vault().encrypt(token.encode()),allows_lookup=lookup,allows_delivery=delivery,allows_calls=calls))
            if not site.integration_id:site.integration=link
            if site.integration_id==link.pk:
                if not lookup:site.auto_confirm=False
                if not delivery and site.delivery=='service':site.delivery='sms';site.messages_enabled=False
            notice='GateBot подключён. Права токена проверены. Проверьте ID филиала перед включением.'
        elif action=='remove':
            link=get_object_or_404(site.connections,pk=as_number(p.get('remove','')))
            if site.integration_id==link.pk:
                site.integration=None
                site.auto_confirm=False
                if site.delivery=='service':
                    site.delivery='sms'
                    site.messages_enabled=False
            link.delete()
            notice='Подключение удалено.'
        elif action=='settings':
            link=get_object_or_404(site.connections,pk=as_number(p['connection'])) if p.get('connection') else None
            service=p.get('delivery')=='service'
            auto=bool(p.get('auto_confirm'))
            if service and not (link and link.allows_delivery):raise ValueError('Выберите филиал с правом рассылки.')
            if auto and not (link and link.allows_lookup):raise ValueError('Выберите филиал с правом поиска клиентов.')
            site.integration=link
            site.delivery='service' if service else 'sms'
            site.auto_confirm=auto
            site.messages_enabled=bool(p.get('messages_enabled'))
            site.message_template=p.get('template','').strip()
            template(site.message_template,site.label)
            notice='Изменения сохранены.'
        else:raise ValueError('Неизвестная операция.')
        if not site.messages_enabled and not call_token(site):
            raise ValueError('Сначала включите звонки на сервере, чтобы гости не потеряли доступ. Для отключения интеграции сначала выберите SMS.')
        site.save(update_fields=['integration','delivery','auto_confirm','messages_enabled','message_template'])
        return notice

@sensitive_post_parameters('secret')
@login_required
@never_cache
def manage(request,key=None):
    points=sites(request.user).order_by('label')
    site=get_object_or_404(points,key=key) if key else points.first()
    if not key and site:return redirect('/desk/integrations/'+site.key+'/')
    if site and request.method=='POST':
        try:
            messages.success(request,save(request.user,site,request.POST))
            return redirect(request.path)
        except ValueError as exc:messages.error(request,str(exc))
    return render(request,'integrations.html',dict(site=site,points=points,calls=bool(site and call_token(site))))
