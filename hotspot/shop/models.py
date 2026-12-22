from django.db import models as m
from django.conf import settings
from django.utils import timezone
import uuid

USER = settings.AUTH_USER_MODEL


class Basket(m.Model):
    user = m.ForeignKey(USER, on_delete=m.CASCADE)
    company = m.ForeignKey('hotspot.Company', on_delete=m.CASCADE)
    items = m.JSONField(default=dict)
    class Meta:
        constraints = [m.UniqueConstraint(fields=('company','user'),name='unique_shopping_basket')]


class Order(m.Model):
    class Stage(m.TextChoices):
        NEW = 'new','Оформлен'
        APPROVED = 'approved','Подтверждён'
        SHIPPED = 'shipped','Отправлен'
        TRANSIT = 'transit','В пути'
        PICKUP = 'pickup','Готов к выдаче'
        DELIVERED = 'delivered','Выдан покупателю'
        CANCEL = 'cancel','Запрошена отмена'
        CANCELLED = 'cancelled','Отменён'

    user = m.ForeignKey(USER,on_delete=m.PROTECT)
    company = m.ForeignKey('hotspot.Company',on_delete=m.PROTECT)
    payment = m.UUIDField(default=uuid.uuid4, unique=True,editable=False)
    simulated = m.BooleanField(default=True)
    created = m.DateTimeField(default=timezone.now)
    updated = m.DateTimeField(auto_now=True)
    stage = m.CharField(max_length=16,choices=Stage.choices,default=Stage.NEW,db_index=True)
    previous = m.CharField(max_length=16,blank=True)
    items = m.JSONField()
    subtotal = m.PositiveBigIntegerField()
    discount = m.PositiveBigIntegerField()
    shipping = m.PositiveIntegerField()
    total = m.PositiveBigIntegerField()
    recipient = m.CharField(max_length=130)
    phone = m.CharField(max_length=16)
    email = m.EmailField()
    carrier = m.CharField(max_length=16)
    provider = m.CharField(max_length=80)
    kind = m.CharField(max_length=12)
    city = m.CharField(max_length=120)
    address = m.CharField(max_length=380)
    office = m.CharField(max_length=150,blank=True)
    demo_delivery = m.BooleanField(default=False)
    days_min = m.PositiveIntegerField()
    days_max = m.PositiveIntegerField()
    tracking = m.CharField(max_length=90,blank=True)
    next_check = m.DateTimeField(null=True,db_index=True)
    tracked = m.DateTimeField(null=True)
    track_issue = m.BooleanField(default=False)

    @property
    def number(self):
        return f'{self.pk:06d}'

    @property
    def cancellable(self):
        return self.stage in (self.Stage.NEW,self.Stage.APPROVED)

    @property
    def sent(self):
        return self.stage in (self.Stage.SHIPPED,self.Stage.TRANSIT,self.Stage.PICKUP,self.Stage.DELIVERED)

    class Meta:
        ordering = ['-pk']
        constraints = [m.CheckConstraint(condition=m.Q(total=m.F('subtotal')-m.F('discount')+m.F('shipping')),name='order_totals_match')]


class StockHold(m.Model):
    order = m.ForeignKey(Order,on_delete=m.CASCADE,related_name='holds')
    product = m.ForeignKey('hotspot.Product',on_delete=m.PROTECT)
    qty = m.PositiveIntegerField()


class PushKey(m.Model):
    private = m.BinaryField()


class OrderEvent(m.Model):
    order = m.ForeignKey(Order, on_delete=m.CASCADE,related_name='events')
    actor = m.ForeignKey(USER,null=True,on_delete=m.SET_NULL)
    created = m.DateTimeField(default=timezone.now)
    stage = m.CharField(max_length=16,choices=Order.Stage.choices,blank=True)
    title = m.CharField(max_length=140)
    text = m.TextField(blank=True)
    staff = m.BooleanField(default=False)
    class Meta:
        ordering = ['pk']


class ManagerInvite(m.Model):
    mobile = m.CharField(max_length=16,unique=True)
    inviter = m.ForeignKey(USER,on_delete=m.PROTECT)
    created = m.DateTimeField(default=timezone.now)
    expires = m.DateTimeField()
    accepted = m.DateTimeField(null=True)


class OrderManager(m.Model):
    user = m.OneToOneField(USER,on_delete=m.CASCADE,related_name='order_role')
    enabled = m.BooleanField(default=False)
    email = m.BooleanField(default=False)
    sms = m.BooleanField(default=False)
    push = m.BooleanField(default=False)
    created = m.DateTimeField(default=timezone.now)


class PushDevice(m.Model):
    manager = m.ForeignKey(OrderManager,on_delete=m.CASCADE,related_name='devices')
    endpoint = m.URLField(max_length=1600,unique=True)
    keys = m.JSONField()
    created = m.DateTimeField(default=timezone.now)


class OrderNotice(m.Model):
    event = m.ForeignKey(OrderEvent,on_delete=m.CASCADE)
    manager = m.ForeignKey(OrderManager,on_delete=m.CASCADE)
    channel = m.CharField(max_length=10)
    due = m.DateTimeField(default=timezone.now,null=True,db_index=True)
    attempts = m.PositiveSmallIntegerField(default=0)
    delivered = m.DateTimeField(null=True)
    class Meta:
        constraints = [m.UniqueConstraint(fields=('event','manager','channel'),name='unique_order_alert')]
