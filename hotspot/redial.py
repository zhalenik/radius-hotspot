"""One call, one device and one short-lived RADIUS ticket, even without browser cookies."""
import json
from datetime import datetime, timedelta, timezone as utc
from django.db import transaction
from django.shortcuts import redirect,render
from django.utils import timezone
from .access import current_policy, digest, issue, ticket_secret
from .channels import vault
from .models import Challenge,Site,Customer,Grant

def mode(site):
    return [site.only_clients,site.integration_id if site.only_clients else None]

def unpack(ch):
    return json.loads(vault().decrypt(bytes(ch.payload)))

@transaction.atomic
def cancel(key,scope):
    ch=Challenge.objects.select_for_update().filter(key=key,scope=scope,used=False,received=None).first()
    if ch:
        ch.used=True
        ch.payload=None
        ch.save(update_fields=['used','payload'])

def prepare(ch):
    if not ch.received or not ch.payload or ch.used or ch.expires+timedelta(seconds=90)<=timezone.now():return None
    if ch.ticket_id:return Grant.objects.get(pk=ch.ticket_id)
    _,pk,rest=ch.scope.split(':',2)
    device,ip=rest.rsplit(':',1)
    site=Site.objects.filter(pk=pk,active=True).first()
    number,doc,at,options=unpack(ch)[:4]
    policy=current_policy()
    if (not site or not site.calls_enabled or not policy or policy.pk!=doc or not site.lifetime() or options!=mode(site)
        or digest('number',number)!=ch.number_hash):return None
    customer,_=Customer.objects.get_or_create(site=site,phone=number)
    if customer.blocked or customer.pilot:return None
    customer.document=policy
    ticket,raw=issue(customer,device,ip,'call',accepted_at=datetime.fromtimestamp(at,utc.utc))
    ch.ticket=ticket
    ch.payload=vault().encrypt(json.dumps([number,doc,at,options,raw]).encode())
    ch.save(update_fields=['payload','ticket'])
    return ticket

@transaction.atomic
def resume(request,site,ch,scope):
    ch=Challenge.objects.select_for_update().get(pk=ch.pk,scope=scope)
    ticket=ch.ticket
    for name in ('pending','challenge','entry'):request.session.pop(name,None)
    if not ticket or not ch.payload or ch.expires+timedelta(seconds=90)<=timezone.now() or ticket.binding.revoked or ticket.binding.customer.blocked:
        return render(request,'note.html',{'message':'Откройте вход в Wi-Fi ещё раз.'})
    request.session['connected']=site.pk
    request.session['connected_token']=ticket.token
    request.session['after_login']=True
    if ticket.used:
        response=redirect('/welcome/')
    else:
        if ticket.expires<=timezone.now():
            ticket.expires=timezone.now()+timedelta(seconds=45)
            ticket.save(update_fields=['expires'])
        url='http://'+site.gateway+'/login#'+ticket.token+'.'+ticket_secret(ticket.token)
        response=render(request,'pass.html',{'url':url})
    if site.remember:
        response.set_cookie('hs_'+site.key,unpack(ch)[4],max_age=site.remember*86400,secure=True,httponly=True,samesite='Lax')
    return response
