"""Public pages only use published plans, product attributes and synthetic screenshots."""
from django.db.models import Case, When, Value, IntegerField
from django.shortcuts import render
from .models import Plan, Product


def offers():
    return Plan.objects.filter(archived=False,promo=False,trial=False,hotspots__gt=0,monthly__gt=0).order_by('monthly','pk')


def pricing():
    plans=list(offers())
    return dict(plans=plans, subscription=plans[0] if plans else None,
                trial_available=Plan.objects.filter(trial=True,archived=False).exists())


def start_context(request):
    from .billing import allowed
    org=request.company
    active=allowed(org)
    return dict(pricing(), can_create=active and org.plan.hotspots>0,
                trial_until=org.until if org.plan and org.plan.trial else None,
                active=active)


def landing_page(request):
    products=(Product.objects.filter(active=True).defer('photo')
              .annotate(sold_out=Case(When(stock=0,then=Value(1)),default=Value(0),output_field=IntegerField()))
              .order_by('sold_out','price','pk').prefetch_related('specs')[:3])
    for p in products:
        p.highlights=[s for s in p.specs.all() if s.key][:3]
    screens=[dict(id='dashboard',title='Обзор гостевой сети'),dict(id='sessions',title='Таблица сессий')]
    phones=[dict(id='guest',title='Вход в Wi-Fi'),dict(id='promo',title='После подключения')]
    return render(request,'landing.html',dict(pricing(),products=products,screens=screens,phones=phones))


def remember_product(request):
    # Keep a numeric product reference through OTP retries. Never accept a redirect URL.
    key=request.GET.get('product','')
    if request.method=='GET' and ('product' in request.GET or 'next' in request.GET):
        request.session.pop('return_product',None)
        if key.isascii() and key.isdigit() and len(key)<=12 and Product.objects.filter(pk=int(key),active=True).exists():
            request.session['return_product']=int(key)
