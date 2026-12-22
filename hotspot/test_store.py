from unittest.mock import patch
from datetime import timedelta
import os

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.utils import timezone

from . import shipping
from .models import Company, Account, Product
from .shop import access, core
from .shop.models import Order, OrderManager, ManagerInvite, OrderNotice


@patch.dict(os.environ, {'EFIR_DELIVERY_DEMO':'1','CDEK_CLIENT_ID':'',
                         'CDEK_CLIENT_SECRET':'','CDEK_FROM_CITY_CODE':''})
class StoreTests(TestCase):
    def setUp(self):
        self.buyer = User.objects.create(username='buyer',email='shop@example.org')
        self.org = Company.objects.create(owner=self.buyer,title='Studio')
        self.org.admins.add(self.buyer)
        self.other = User.objects.create(username='colleague')
        self.org.admins.add(self.other)
        self.staff = User.objects.create(username='manager')
        self.role = OrderManager.objects.create(user=self.staff,enabled=True,push=True,sms=True)
        self.product = Product.objects.create(model='SKU1',title='Точка',stock=1,price=4000,
                  discount=25,grams=500,length_cm=23,width_cm=12,height_cm=8)
        self.key = str(self.product.pk)
        self.cart = core.basket(self.buyer,self.org)
        self.client.force_login(self.buyer)

    def stock(self):
        self.product.refresh_from_db()
        return self.product.stock

    def params(self, cart):
        cart.refresh_from_db()
        return dict(snapshot=core.snapshot(cart,core.summary(cart)),carrier='cdek',city='Тула',
                    kind='pickup',destination=shipping.offices('cdek','Тула')[0]['code'])

    def ready(self, cart=None):
        cart = cart or self.cart
        core.change(cart,'add',self.key)
        quote = core.quote(cart,self.params(cart))
        return dict(token=quote['token'],recipient='Имя Фамилия',phone='+79990000001',
                    email='example@example.org',payment='simulate',price=1,shipping=1)

    def act(self, order, op, staff=True, **extra):
        user = self.staff if staff else self.buyer
        return core.act(order.pk,user,self.org,staff,dict(action=op,**extra))

    def test_select_unselect_remove_clear(self):
        other = Product.objects.exclude(pk=self.product.pk).first()
        self.assertTrue(other)
        core.change(self.cart,'add',str(other.pk))
        core.change(self.cart,'select',str(other.pk),'0')
        data = self.ready()
        order = core.checkout(self.cart,data)
        self.assertEqual(len(order.items),1)
        self.cart.refresh_from_db()
        self.assertEqual(set(self.cart.items),{str(other.pk)})
        self.assertFalse(core.summary(self.cart)['valid'])
        self.assertEqual(core.change(self.cart,'remove',str(other.pk))['count'],0)
        core.change(self.cart,'add',str(other.pk))
        self.assertFalse(core.change(self.cart,'clear')['rows'])

    def test_remove_selected_uses_locked_basket_even_for_unavailable_items(self):
        sold, hidden, retained = [str(Product.objects.create(
            model=sku,title=sku,price=100,stock=1).pk) for sku in ('Sold','Hidden','Retained')]
        for key in (self.key, sold, hidden, retained):
            core.change(self.cart,'add',key)
        self.cart.refresh_from_db()
        core.change(self.cart,'select',retained,'0')
        Product.objects.filter(pk=sold).update(stock=0)
        Product.objects.filter(pk=hidden).update(active=False)
        # A stale client can neither specify other keys nor clear another basket.
        other = core.basket(self.other,self.org)
        core.change(other,'add',self.key)
        path = '/desk/store/cart/'
        data = dict(action='remove_selected',cart=self.cart.pk,id=retained)
        self.assertEqual(self.client.post(path,dict(data,cart=other.pk)).status_code,400)
        response = self.client.post(path,data)
        self.assertEqual(response.status_code,200)
        result = response.json()
        self.assertEqual([row['id'] for row in result['rows']],[int(retained)])
        self.assertEqual((result['count'],result['selected'],result['total']),(1,[],0))
        self.cart.refresh_from_db()
        self.assertEqual(self.cart.items,{retained:dict(qty=1,selected=False)})
        self.assertEqual(core.change(self.cart,'remove_selected'),result)
        other.refresh_from_db()
        self.assertEqual(other.items,{self.key:dict(qty=1,selected=True)})

    def test_stock_notice_on_add_and_quantity(self):
        path = '/desk/store/cart/'
        data = dict(cart=self.cart.pk,id=self.key)
        core.change(self.cart,'add',self.key)
        for stock,noun in ((0,'товаров'),(1,'товар'),(2,'товара'),(4,'товара'),(5,'товаров'),
                           (11,'товаров'),(12,'товаров'),(14,'товаров'),(21,'товар'),
                           (22,'товара'),(101,'товар'),(111,'товаров'),(114,'товаров')):
            Product.objects.filter(pk=self.key).update(stock=stock)
            if stock:
                core.change(self.cart,'quantity',self.key,str(stock))
            for action in ('add','quantity'):
                with self.subTest(stock=stock,action=action):
                    response=self.client.post(path,dict(data,action=action,value=stock+1))
                    self.assertEqual(response.status_code,400)
                    result=response.json()
                    self.assertEqual(result['error'],f'В наличии на складе только {stock} {noun}')
                    self.assertEqual(result['cart']['count'],stock or 1)
                    self.assertEqual(result['cart']['rows'][0]['stock'],stock)
        Product.objects.filter(pk=self.key).update(stock=3)
        self.assertEqual(core.change(self.cart,'quantity',self.key,'3')['count'],3)
        with self.assertRaisesMessage(ValueError,'В наличии на складе только 3 товара'):
            core.change(self.cart,'quantity',self.key,'9'*100)
        with self.assertRaisesMessage(ValueError,'Проверьте количество.'):
            core.change(self.cart,'quantity',self.key,'0')

    def test_one_left_and_repeated_payment(self):
        second = core.basket(self.other,self.org)
        data,other = self.ready(),self.ready(second)
        self.assertEqual(self.stock(),1)
        with self.assertRaises(ValueError):
            core.change(self.cart,'quantity',self.key,'2')
        with self.assertRaises(PermissionDenied):
            core.checkout(second,data)
        with self.assertRaises(ValueError):
            core.checkout(self.cart,dict(data,token=data['token']+'x'))
        with self.assertRaises(ValueError):
            core.checkout(self.cart,dict(data,payment=''))
        self.assertFalse(Order.objects.exists())
        order = core.checkout(self.cart,data)
        self.assertEqual((order.subtotal,order.discount,order.shipping,order.total),(4000,1000,250,3250))
        self.assertEqual(core.checkout(self.cart,data),order)
        with self.assertRaises(ValueError):
            core.checkout(second,other)
        self.assertEqual(self.stock(),0)
        self.assertEqual(Order.objects.count(),1)
        self.assertEqual(OrderNotice.objects.count(),2)
        with self.assertRaises(ProtectedError):
            self.product.delete()

    def test_stale_price_and_signed_cart(self):
        data = self.ready()
        old = self.params(self.cart)
        self.product.price += 100
        self.product.save()
        with self.assertRaises(ValueError):
            core.quote(self.cart,old)
        with self.assertRaises(ValueError):
            core.checkout(self.cart,data)
        self.assertEqual(self.stock(),1)
        self.assertFalse(Order.objects.exists())

    def test_cancel_request_locks_shipping_and_restock_once(self):
        order = core.checkout(self.cart,self.ready())
        self.act(order,'approve')
        updated = self.act(order,'cancel',False)
        self.assertEqual(updated.stage,'cancel')
        with self.assertRaises(ValueError):
            self.act(order,'ship',tracking='abc')
        self.assertEqual(self.stock(),0)
        self.act(order,'cancel')
        self.assertEqual(self.stock(),1)
        with self.assertRaises(ValueError):
            self.act(order,'cancel')
        self.assertEqual(self.stock(),1)
        self.product.delete()
        order.refresh_from_db()
        self.assertEqual(order.items[0]['title'],'Точка')

    def test_shipping_tracking_returns_and_abuse_limits(self):
        order = core.checkout(self.cart,self.ready())
        self.act(order,'approve')
        self.act(order,'ship',tracking='abc')
        with self.assertRaises(ValueError):
            self.act(order,'cancel',False)
        self.act(order,'retrack',tracking='def')
        self.assertFalse(core.track_update(order.pk,'abc','transit'))
        self.assertTrue(core.track_update(order.pk,'def','pickup'))
        self.assertFalse(core.track_update(order.pk,'def','transit'))
        self.assertTrue(core.track_update(order.pk,'def','delivered'))
        for _ in range(10):
            self.act(order,'message',False,reason='return',body='Обмен')
        with self.assertRaises(ValueError):
            self.act(order,'message',False,body='Ещё')
        self.assertEqual(OrderNotice.objects.filter(channel='sms',event__stage='').count(),1)
        self.assertTrue(order.events.filter(title='Возврат товара').exists())
        self.act(order,'message',body='Принято')
        self.assertFalse(order.holds.exists())
        self.assertEqual(self.stock(),0)

    def test_permissions_even_for_same_company(self):
        order = core.checkout(self.cart,self.ready())
        self.assertContains(self.client.get('/desk/orders/%d/'%order.pk),order.recipient)
        self.client.force_login(self.other)
        for url in ('/desk/fulfillment/','/desk/fulfillment/settings/','/desk/fulfillment/team/'):
            self.assertEqual(self.client.get(url).status_code,403)
        self.assertEqual(self.client.post('/desk/orders/%d/'%order.pk,{'action':'cancel'}).status_code,404)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get('/desk/fulfillment/team/').status_code,403)
        self.assertContains(self.client.get('/desk/fulfillment/%d/'%order.pk),order.recipient)
        self.role.enabled=False
        self.role.save()
        self.assertEqual(self.client.get('/desk/fulfillment/').status_code,403)

    def test_catalog_separation_and_office(self):
        public = self.client.get('/desk/devices/supported/')
        self.assertContains(public,self.product.model)
        for label in ('₽','В корзину','cart-data','Нет в наличии','Акция'):
            self.assertNotContains(public,label)
        self.assertContains(self.client.get('/desk/store/'),'В корзину')
        self.assertEqual(self.client.post('/desk/store/cart/',dict(action='add',id=self.key,cart=self.cart.pk)).status_code,200)
        fields = self.params(self.cart)
        self.assertEqual(self.client.post('/desk/store/quote/',fields).status_code,200)
        self.assertEqual(self.client.post('/desk/store/quote/',dict(fields,destination='invalid')).status_code,400)
        self.assertEqual(self.client.post('/desk/store/quote/',dict(fields,kind='courier',destination='Садовая 1')).status_code,200)

    @patch('hotspot.shop.access.request_code',return_value='invite-only')
    def test_invite_user_and_revoke(self,request_code):
        admin=User.objects.create(username='system',is_superuser=True)
        number='+79990000002'
        with self.assertRaises(PermissionDenied):
            access.team_action(self.staff,dict(action='invite',mobile=number))
        access.team_action(admin,dict(action='invite',mobile=number))
        self.assertTrue(request_code.call_args.args[1].startswith('invite:'))
        self.assertFalse(access.accept_manager(self.other))
        Account.objects.create(user=self.other,mobile=number)
        self.assertTrue(access.accept_manager(self.other))
        self.assertTrue(access.manager(self.other))
        self.assertFalse(self.other.is_staff)
        access.team_action(admin,dict(action='revoke',id=self.other.order_role.pk))
        self.assertFalse(access.manager(self.other))
        self.assertFalse(access.accept_manager(self.other))
        ManagerInvite.objects.update(accepted=None,expires=timezone.now()-timedelta(days=1))
        self.assertFalse(access.accept_manager(self.other))
