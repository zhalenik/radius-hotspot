from django.contrib import admin
from . import product_admin
from .models import *
admin.site.site_header='Эфир · Управление сетью'
admin.site.site_title='Эфир'
admin.site.index_title='Системная панель'
@admin.register(Site)
class Sites(admin.ModelAdmin):
    def formfield_for_dbfield(self,db_field,request,**kwargs):
        if db_field.name=='zone':
            from .controls import ZONES
            kwargs['widget']=forms.Select(choices=ZONES)
        return super().formfield_for_dbfield(db_field,request,**kwargs)
    def get_queryset(self,request):return super().get_queryset(request).filter(virtual=False)
    def has_add_permission(self,request):return False
    list_display=['label','nas','network','active','role']
    search_fields=['label','nas']
    list_filter=['active','role']
    def get_exclude(self,request,obj=None):
        return ('plan','renew','until','owner','network','role','wireless_link','wan','zone','hours','remember','duration')+(('source',) if obj and obj.tunnel else ())
    readonly_fields=['theme','hours','delivery','hardware','wifi_name','seen','internet']

@admin.register(Binding)
class Devices(admin.ModelAdmin):
    list_display=['customer','mac','created','until','revoked']
    search_fields=['customer__phone','mac']
    readonly_fields=['customer','mac','created','until']
    list_filter=['revoked','customer__site']
    def has_add_permission(self,request):return False

@admin.register(Retention)
class Retain(admin.ModelAdmin):
    def has_add_permission(self,request):return False
    def has_delete_permission(self,request,obj=None):return False

@admin.register(Policy)
class Docs(admin.ModelAdmin):
    list_display=['name','created','published']
    def get_queryset(self,request):
        return super().get_queryset(request).filter(archived=False)
    def get_readonly_fields(self,request,obj=None):
        return ['name','privacy','consent','owner_consent','offer'] if obj and (obj.published or obj.customer_set.exists() or obj.acceptance_set.exists() or obj.visit_set.exists() or obj.grant_set.exists()) else []
    def has_delete_permission(self,request,obj=None):return False

for model in (Charge,Visit,Customer,Acceptance):
    class Ledger(admin.ModelAdmin):
        list_display=[f.name for f in model._meta.fields if f.name not in ['token']]
        def has_add_permission(self,request):return False
        def has_change_permission(self,request,obj=None):return False
        def has_delete_permission(self,request,obj=None):return False
    admin.site.register(model,Ledger)
@admin.register(Plan)
class Plans(admin.ModelAdmin):
    list_display=['title','monthly','sms_limit','hotspots','protected','point_limit','mesh','promo','archived']
    exclude=['sms']
    list_filter=['archived','promo','mesh']
    def has_change_permission(self,request,obj=None):
        return not (obj and obj.trial) and super().has_change_permission(request,obj)
    def has_delete_permission(self,request,obj=None):
        return not (obj and obj.trial) and super().has_delete_permission(request,obj)
    def delete_queryset(self,request,queryset):
        super().delete_queryset(request,queryset.exclude(trial=True))
    def save_model(self,request,obj,form,change):
        super().save_model(request,obj,form,change)
        if obj.archived:
            from django.utils import timezone
            Company.objects.filter(plan=obj).update(renew=False)
            Purchase.objects.filter(plan=obj,paid=None,cancelled=None).update(cancelled=timezone.now())

@admin.register(Company)
class Companies(admin.ModelAdmin):
    list_display=['title','owner','plan','until']
    readonly_fields=['owner','admins','period']
    def has_add_permission(self,request):return False
    def has_delete_permission(self,request,obj=None):return False
    def get_form(self,request,obj=None,**kwargs):
        form=super().get_form(request,obj,**kwargs)
        if 'plan' in form.base_fields:
            from django.db.models import Q
            form.base_fields['plan'].queryset=Plan.objects.filter(Q(archived=False,trial=False)|Q(pk=obj.plan_id if obj else None))
        return form

@admin.register(Purchase)
class Purchases(admin.ModelAdmin):
    list_display=['pk','company','plan','amount','start','end','created','paid','cancelled']
    actions=['confirm_payment']
    readonly_fields=['company','plan','amount','start','end','created','paid','cancelled','deferred','activated','auto']
    def has_add_permission(self,request):return False
    def has_delete_permission(self,request,obj=None):return False
    def has_change_permission(self,request,obj=None):return request.user.is_superuser
    @admin.action(description='Подтвердить оплату выбранных тарифов')
    def confirm_payment(self,request,queryset):
        from .subscriptions import settle
        from django.contrib import messages
        if request.user.is_superuser:
            for pk in queryset.values_list('pk',flat=True):
                try:
                    if settle(pk):self.message_user(request,f'Покупка № {pk} подтверждена.')
                except ValueError as exc:self.message_user(request,str(exc),messages.ERROR)

@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display=['user','mobile']
    def has_module_permission(self,request):return request.user.is_superuser
    def has_view_permission(self,request,obj=None):return request.user.is_superuser
    def has_change_permission(self,request,obj=None):return request.user.is_superuser
    def has_add_permission(self,request):return request.user.is_superuser
    def has_delete_permission(self,request,obj=None):return request.user.is_superuser

from django import forms
from .channels import vault,post
class ServiceForm(forms.ModelForm):
    system_key=forms.CharField(label='Системный токен GateBot',required=False,widget=forms.PasswordInput(render_value=False,attrs={'autocomplete':'new-password'}),
        help_text='Единый ключ для SMS и приёма звонков. Нужны system_sms и call_verification. Оставьте пустым, чтобы сохранить текущий ключ.')
    mail_key=forms.CharField(label='Пароль SMTP',required=False,widget=forms.PasswordInput(render_value=False,attrs={'autocomplete':'new-password'}))
    def clean_system_key(self):
        value=self.cleaned_data.get('system_key','')
        if value:
            try:
                if not value.isascii() or not all(post(path,{},value,4).status_code==400 for path in ('codes/sms','calls/verify')):
                    raise ValueError()
            except ValueError:raise forms.ValidationError('Нужен действующий сервисный токен с правами SMS и звонков.')
        return value
    def clean(self):
        data=super().clean()
        if self.instance.pk and not data.get('mail_key') and self.instance.smtp_password:
            old=ServiceConfig.objects.get(pk=self.instance.pk)
            if old.smtp_host!=data.get('smtp_host') or old.smtp_login!=data.get('smtp_login'):
                raise forms.ValidationError('При смене сервера или логина введите новый пароль SMTP.')
        return data
    class Meta:
        model=ServiceConfig
        fields=['system_key','smtp_host','smtp_port','smtp_mode','smtp_login','mail_key','sender']

@admin.register(ServiceConfig)
class SettingsAdmin(admin.ModelAdmin):
    form=ServiceForm
    fieldsets=[('Эфир · GateBot',{'fields':['system_key','state']}),('Почтовые уведомления',{'description':'Если SMTP-сервер пуст, используется почта из окружения рабочего процесса при наличии конфигурации.','fields':['smtp_host','smtp_port','smtp_mode','smtp_login','mail_key','sender']})]
    readonly_fields=['state']
    @admin.display(description='Состояние')
    def state(self,obj):
        return 'Ключ сохранён · '+('звонки доступны' if Retention.objects.filter(pk=1,calls_ready=True).exists() else 'проверка звонков не пройдена') if obj and obj.token else 'Ключ из окружения'
    def has_module_permission(self,request):return request.user.is_superuser
    def has_view_permission(self,request,obj=None):return request.user.is_superuser
    def has_change_permission(self,request,obj=None):return request.user.is_superuser
    def has_add_permission(self,request):return request.user.is_superuser and not ServiceConfig.objects.exists()
    def has_delete_permission(self,request,obj=None):return False
    def save_model(self,request,obj,form,change):
        obj.pk=1
        if form.cleaned_data['system_key']:
            obj.token=vault().encrypt(form.cleaned_data['system_key'].encode())
            Retention.objects.filter(pk=1).update(calls_ready=True)
        if form.cleaned_data['mail_key']:obj.smtp_password=vault().encrypt(form.cleaned_data['mail_key'].encode())
        super().save_model(request,obj,form,change)
