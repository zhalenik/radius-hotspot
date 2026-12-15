from django.contrib import admin
from .models import *
admin.site.site_header='Эфир · Управление сетью'
admin.site.site_title='Эфир'
admin.site.index_title='Системная панель'
@admin.register(Site)
class Sites(admin.ModelAdmin):
    list_display=['label','nas','owner','active','remember','plan']
    search_fields=['label','nas']
    list_filter=['active','plan']
    readonly_fields=['theme','hours']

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
    def get_readonly_fields(self,request,obj=None):return ['name','privacy','consent','offer'] if obj and obj.published else []

for model in (Charge,Visit,Customer,Acceptance):
    class Ledger(admin.ModelAdmin):
        list_display=[f.name for f in model._meta.fields if f.name not in ['token']]
        def has_add_permission(self,request):return False
        def has_change_permission(self,request,obj=None):return False
        def has_delete_permission(self,request,obj=None):return False
    admin.site.register(model,Ledger)
admin.site.register(Plan)
