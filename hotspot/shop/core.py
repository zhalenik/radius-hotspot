"""Inventory, checkout and fulfillment. Amounts are integer roubles."""
from datetime import timedelta
from uuid import uuid4

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from .. import shipping
from ..access import phone, digest
from ..products import Product
from .access import manager
from .models import Basket, Order, OrderEvent, OrderManager, OrderNotice, StockHold

Stage = Order.Stage
ROUTE = [Stage.SHIPPED, Stage.TRANSIT, Stage.PICKUP, Stage.DELIVERED]
SALT = 'shop.checkout.v1'
DIMENSIONS = ('grams','length_cm','width_cm','height_cm')


def basket(user, company):
    if not company or not user.companies.filter(pk=company.pk).exists():
        raise PermissionDenied
    return Basket.objects.get_or_create(user=user, company=company)[0]


def products(items, lock=False):
    query = Product.objects.filter(pk__in=items, active=True).order_by('pk').defer('photo')
    if lock:
        query = query.select_for_update()
    return {str(p.pk): p for p in query}


def summary(cart, paying=False, lock=False):
    available = products(cart.items, lock)
    rows, selected = [], []
    for key, entry in cart.items.items():
        qty = entry['qty']
        p = available.get(key)
        ok = bool(p and 0 < qty <= p.stock)
        row = dict(id=int(key), title=p.title if p else 'Снят с продажи', model=p.model if p else '',
                   price=p.current_price if p else 0, base=p.price if p else 0, qty=qty,
                   selected=entry['selected'], stock=p.stock if p else 0, valid=ok)
        row['total'] = row['price'] * qty
        rows.append(row)
        if entry['selected']:
            if not ok and paying:
                raise ValueError('Остатки изменились. Проверьте количество в корзине.')
            if ok:
                selected.append(dict(id=p.pk,title=p.title,model=p.model,qty=qty,price=row['price'],
                                     base=row['base'],total=row['total'],
                                     parcel={k:getattr(p,k) for k in DIMENSIONS}))
    if paying and not selected:
        raise ValueError('Выберите товары в корзине.')
    subtotal = sum(r['base']*r['qty'] for r in selected)
    total = sum(r['total'] for r in selected)
    return dict(rows=rows, selected=selected, count=sum(r['qty'] for r in rows),
                valid=bool(selected) and all(r['valid'] or not r['selected'] for r in rows),
                subtotal=subtotal, discount=subtotal-total, total=total)


def stock_notice(stock):
    last = stock % 10
    if 11 <= stock % 100 <= 14:
        noun = 'товаров'
    elif last == 1:
        noun = 'товар'
    elif 2 <= last <= 4:
        noun = 'товара'
    else:
        noun = 'товаров'
    return f'В наличии на складе только {stock} {noun}'


@transaction.atomic
def change(cart, action, key='', value=''):
    cart = Basket.objects.select_for_update().get(pk=cart.pk)
    items = cart.items
    if action == 'clear':
        items.clear()
    elif action == 'remove_selected':
        cart.items = {k: entry for k, entry in items.items() if not entry['selected']}
    elif action == 'remove':
        items.pop(key,None)
    elif action == 'select' and key in items:
        items[key]['selected'] = value == '1'
    elif action in ('add','quantity'):
        if not key.isascii() or not key.isdigit() or len(key)>12 or key != str(int(key)):
            raise ValueError('Проверьте товар.')
        p = products([key],True).get(key)
        stock = p.stock if p else 0
        if action == 'add':
            qty = items.get(key,{}).get('qty',0)+1
        else:
            if key not in items or not value.isascii() or not value.isdigit():
                raise ValueError('Проверьте количество.')
            value = value.lstrip('0')
            if not value:
                raise ValueError('Проверьте количество.')
            if len(value)>len(str(stock)):
                raise ValueError(stock_notice(stock))
            qty = int(value)
        if qty > stock:
            raise ValueError(stock_notice(stock))
        items[key] = dict(qty=qty, selected=action=='add' or items[key]['selected'])
    else:
        raise ValueError('Обновите корзину.')
    cart.save(update_fields=['items'])
    return summary(cart)


def snapshot(cart, state):
    return digest('checkout-v1',cart.user_id,cart.company_id,cart.pk,state['selected'])


def quote(cart, data):
    cart_data = summary(cart, paying=True)
    if data.get('snapshot') != snapshot(cart,cart_data):
        raise ValueError('Корзина изменилась. Обновите страницу.')
    code = data.get('carrier')
    service = next((x for x in shipping.methods() if x['code']==code),None)
    if not service:
        raise ValueError('Выберите службу доставки.')
    contact = ''
    if service.get('needs_phone'):
        if data.get('allow_phone')!='1':
            raise ValueError('Подтвердите передачу телефона для расчёта.')
        contact = phone(data.get('phone',''))
    city = ' '.join(data.get('city','').split())
    kind, destination = data.get('kind'), data.get('destination','').strip()
    rows = cart_data['selected']
    if sum(r['qty'] for r in rows)>200:
        raise ValueError('Разделите покупку на заказы до 200 устройств.')
    parcels = [dict(r['parcel'],price=r['price']) for r in rows for _ in range(r['qty'])]
    result = shipping.quote(code,city,kind,destination,parcels,phone=contact)
    if len(result['destination'])>380:
        raise ValueError('Уточните адрес получения.')
    shipment = dict(carrier=code,provider=service['title'],kind=kind,city=city,
                    address=result['destination'],office=destination if kind=='pickup' else '',
                    shipping=result['price'],demo_delivery=result['demo'],
                    days_min=result['days_min'],days_max=result['days_max'])
    payload = dict(cart=cart.pk,user=cart.user_id,company=cart.company_id,nonce=str(uuid4()),
                   rows=rows,shipment=shipment,phone=digest('shipping',contact) if contact else '')
    return dict(result,token=signing.dumps(payload,salt=SALT,compress=True),
                total=cart_data['total']+result['price'], goods=cart_data['total'])


def event(order, user, title, *, text='', staff=False, transition=True, notify=True):
    e = OrderEvent.objects.create(order=order,actor=user,title=title,text=text,
                                  stage=order.stage if transition else '',staff=staff)
    if notify:
        roles = OrderManager.objects.filter(enabled=True,user__is_active=True)
        channels = ['email','push','sms']
        if not transition and OrderNotice.objects.filter(event__order=order,event__stage='',channel='sms',
                    event__created__gte=timezone.now()-timedelta(minutes=10)).exists():
            channels.remove('sms')
        OrderNotice.objects.bulk_create([OrderNotice(event=e,manager=m,channel=c)
            for m in roles for c in channels if getattr(m,c)])


@transaction.atomic
def checkout(cart, data):
    try:
        payload = signing.loads(data.get('token',''),salt=SALT,max_age=900)
    except signing.BadSignature:
        raise ValueError('Обновите расчёт доставки.') from None
    if (cart.pk,cart.user_id,cart.company_id)!=(payload['cart'],payload['user'],payload['company']):
        raise PermissionDenied
    cart = Basket.objects.select_for_update().get(pk=cart.pk)
    existing = Order.objects.filter(payment=payload['nonce'],user=cart.user,company=cart.company).first()
    if existing:
        return existing
    if data.get('payment')!='simulate':
        raise ValueError('Подтвердите оплату.')
    name = ' '.join(data.get('recipient','').split())
    mobile = phone(data.get('phone',''))
    if payload['phone'] and payload['phone']!=digest('shipping',mobile):
        raise ValueError('Обновите расчёт для нового номера.')
    email = data.get('email','').strip()
    if not 3<=len(name)<=130 or len(name.split())<2 or not name.isprintable():
        raise ValueError('Укажите имя и фамилию получателя.')
    try:
        validate_email(email)
        if len(email)>254:
            raise ValidationError('email')
    except ValidationError:
        raise ValueError('Проверьте адрес электронной почты.') from None
    state = summary(cart,paying=True,lock=True)
    if payload['rows'] != state['selected']:
        raise ValueError('Товары или цены изменились. Проверьте корзину и повторите расчёт.')
    delivery = payload['shipment']
    order = Order.objects.create(user=cart.user,company=cart.company,payment=payload['nonce'],
              items=state['selected'],subtotal=state['subtotal'],discount=state['discount'],
              total=state['total']+delivery['shipping'],recipient=name,phone=mobile,email=email,**delivery)
    for row in order.items:
        qty = row['qty']
        if not Product.objects.filter(pk=row['id'],stock__gte=qty).update(stock=F('stock')-qty):
            raise ValueError('Товар закончился. Проверьте корзину.')
        StockHold.objects.create(order=order,product_id=row['id'],qty=qty)
        del cart.items[str(row['id'])]
    cart.save(update_fields=['items'])
    event(order,cart.user,'Заказ оформлен')
    return order


def advance(order, stage, user=None, title=''):
    order.stage = stage
    if stage in (Stage.CANCELLED,Stage.DELIVERED):
        order.next_check = None
        order.track_issue = False
        if stage==Stage.CANCELLED:
            for hold in order.holds.order_by('product_id'):
                Product.objects.filter(pk=hold.product_id).update(stock=F('stock')+hold.qty)
        order.holds.all().delete()
    order.save()
    event(order,user,title or order.get_stage_display(),staff=True,notify=user is None)


@transaction.atomic
def track_update(order_id, tracking, stage):
    order = Order.objects.select_for_update().get(pk=order_id)
    if (order.tracking!=tracking or order.stage not in ROUTE or stage not in ROUTE or
            ROUTE.index(stage)<=ROUTE.index(order.stage)):
        return False
    if order.kind=='courier' and stage==Stage.PICKUP:
        return False
    advance(order,stage)
    return True


@transaction.atomic
def act(order_id,user,company,staff,data):
    if staff and not manager(user):
        raise PermissionDenied
    qs = Order.objects.select_for_update()
    if not staff:
        qs = qs.filter(user=user,company=company)
    order = qs.filter(pk=order_id).first()
    if not order:
        raise PermissionDenied
    stage, action = order.stage, data.get('action')
    if not staff and action=='cancel' and order.cancellable:
        order.previous,order.stage = stage, Stage.CANCEL
        order.save()
        event(order,user,'Запрошена отмена')
    elif staff and action=='approve' and stage==Stage.NEW:
        advance(order, Stage.APPROVED,user)
    elif staff and action=='cancel' and stage==Stage.CANCEL:
        advance(order, Stage.CANCELLED,user,'Отмена подтверждена')
    elif staff and ((action=='ship' and stage==Stage.APPROVED) or
                    (action=='retrack' and stage in ROUTE[:-1])):
        tracking = data.get('tracking','').strip()
        if not 3<=len(tracking)<=90 or not tracking.isprintable():
            raise ValueError('Укажите трек-номер отправления.')
        order.tracking = tracking
        order.track_issue = False
        order.tracked = None
        if not order.demo_delivery:
            order.next_check = timezone.now()
        if action=='ship':
            advance(order,Stage.SHIPPED,user)
        else:
            order.save()
            event(order,user,'Трек-номер обновлён',text=tracking,staff=True,transition=False,notify=False)
    elif staff and action in ROUTE[1:] and stage in ROUTE and ROUTE.index(action)>ROUTE.index(stage):
        if order.kind=='courier' and action==Stage.PICKUP:
            raise ValueError('Заказ доставляется курьером.')
        advance(order,action,user)
    elif action=='message' and (staff or order.sent or order.events.filter(staff=True,stage='').exists()):
        if order.events.filter(actor=user,stage='',created__gte=timezone.now()-timedelta(minutes=5)).count()>=10:
            raise ValueError('Повторите отправку сообщения через несколько минут.')
        body = data.get('body','').strip()
        if not 1<=len(body)<=2000:
            raise ValueError('Введите сообщение до 2000 символов.')
        title = 'Сообщение менеджера' if staff else {'return':'Возврат товара','delivery':'Вопрос о доставке'}.get(data.get('reason'),'Сообщение покупателя')
        event(order,user,title,text=body,staff=staff,transition=False,notify=not staff)
        order.save(update_fields=['updated'])
    else:
        raise ValueError('Статус заказа изменился. Обновите страницу.')
    return order
