from datetime import timedelta
from zoneinfo import ZoneInfo
from django.db import models as m
from django.utils import timezone
from django.contrib.auth.models import User
import secrets

def code():
    return secrets.token_hex(12)

class Plan(m.Model):
    title=m.CharField('Название',max_length=64,unique=True)
    monthly=m.PositiveIntegerField('Подписка, коп./месяц',default=0)
    sms=m.PositiveIntegerField('SMS, коп.',default=0)
    conditions=m.TextField('Условия',blank=True)
    def __str__(self):return self.title
    class Meta:verbose_name_plural='Тарифы'

class Policy(m.Model):
    archived=m.BooleanField(default=False,editable=False)
    name=m.CharField('Редакция',max_length=60,unique=True)
    published=m.BooleanField('Опубликовано',default=False)
    privacy=m.TextField('Политика обработки')
    consent=m.TextField('Согласие на обработку')
    owner_consent=m.TextField('Согласие администратора',blank=True)
    original=m.BinaryField(null=True,editable=False)
    offer=m.TextField('Оферта')
    created=m.DateTimeField(auto_now_add=True)
    class Meta:verbose_name_plural='Документы'
    def __str__(self):return self.name

class Retention(m.Model):
    sessions=m.PositiveIntegerField('Сессии, дней',default=30)
    clients=m.PositiveIntegerField('Неактивные клиенты, дней',default=30)
    events=m.PositiveIntegerField('Финансовые события, дней',default=90)
    bindings=m.PositiveIntegerField('Истёкшие привязки, дней',default=1)
    challenges=m.PositiveIntegerField('События отправки, дней',default=1)
    calls_ready=m.BooleanField(default=False,editable=False)
    pilot=m.BooleanField('Разрешить тестовую запись в домашнем контуре',default=False)
    class Meta:verbose_name_plural='Сроки хранения и пилот'
    def __str__(self):return 'Общие параметры'

class Site(m.Model):
    key=m.SlugField('Идентификатор точки',unique=True,default=code)
    label=m.CharField('Точка',max_length=80)
    owner=m.ForeignKey(User,null=True,blank=True,on_delete=m.PROTECT,verbose_name='Владелец')
    nas=m.CharField('NAS-Identifier',max_length=70,unique=True)
    source=m.GenericIPAddressField('Адрес клиента RADIUS',protocol='IPv4',unique=True)
    tunnel=m.GenericIPAddressField('Адрес в WireGuard',protocol='IPv4',unique=True,null=True,blank=True)
    gateway=m.GenericIPAddressField('Шлюз гостя',protocol='IPv4',default='10.5.50.1')
    claim_hash=m.CharField(max_length=64,blank=True,editable=False)
    active=m.BooleanField('Разрешён доступ',default=True)
    zone=m.CharField('Часовой пояс',max_length=64,default='Europe/Moscow')
    hours=m.JSONField('Недельное расписание',default=list,blank=True)
    remember=m.PositiveSmallIntegerField('Запоминать, дней',default=7)
    duration=m.PositiveIntegerField('Длительность, мин.',default=120)
    theme=m.JSONField('Оформление',default=dict,blank=True)
    image=m.BinaryField(null=True,editable=False)
    logo=m.BinaryField(null=True,editable=False)
    delivery=m.CharField(max_length=12,default='sms',choices=[('sms','SMS'),('service','Рассылка')])
    integration=m.ForeignKey('Integration',null=True,blank=True,on_delete=m.SET_NULL,related_name='+',editable=False)
    auto_confirm=m.BooleanField(default=False,editable=False)
    messages_enabled=m.BooleanField(default=True,editable=False)
    message_template=m.CharField(max_length=1024,default='Код для подключения к Wi-Fi {branch_name} — {code}. Действует 5 минут.',editable=False)
    plan=m.ForeignKey(Plan,on_delete=m.PROTECT,null=True,blank=True,verbose_name='Тариф')
    renew=m.BooleanField('Продление в деморежиме',default=False)
    until=m.DateField('Оплачено по (демо)',null=True,blank=True)
    def __str__(self):return self.label
    class Meta:verbose_name_plural='Точки'
    def lifetime(self,now=None):
        if not self.active:return 0
        now=now or timezone.now()
        if not self.hours:return self.duration*60
        local=now.astimezone(ZoneInfo(self.zone))
        minute=local.hour*60+local.minute
        day=local.weekday()
        ends=[]
        for i in (0,-1):
            slot=self.hours[(day+i)%7]
            if not slot:continue
            a,b=slot
            start=a+i*1440
            end=b+i*1440+(1440 if b<=a else 0)
            if start<=minute<end:ends.append(end)
        if not ends:return 0
        close=local.replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(minutes=max(ends))
        return max(0,min(self.duration*60,int(close.timestamp()-now.timestamp())))

class Integration(m.Model):
    site=m.ForeignKey(Site,on_delete=m.CASCADE,related_name='connections')
    provider=m.CharField(max_length=24,default='gatebot')
    branch=m.PositiveBigIntegerField()
    credential=m.BinaryField(editable=False)
    allows_calls=m.BooleanField(default=False)
    allows_lookup=m.BooleanField(default=False)
    allows_delivery=m.BooleanField(default=False)
    class Meta:
        constraints=[m.UniqueConstraint(fields=['site','provider','branch'],name='site_provider_branch')]

class Customer(m.Model):
    site=m.ForeignKey(Site,on_delete=m.CASCADE)
    phone=m.CharField('Телефон',max_length=16)
    pilot=m.BooleanField('Тестовая запись',default=False)
    last=m.DateTimeField(default=timezone.now)
    document=m.ForeignKey(Policy,null=True,on_delete=m.PROTECT,blank=True)
    class Meta:
        unique_together=('site','phone')
        verbose_name_plural='Клиенты'
    def __str__(self):return self.phone

class Binding(m.Model):
    customer=m.ForeignKey(Customer,on_delete=m.CASCADE)
    mac=m.CharField(max_length=17)
    digest=m.CharField(max_length=64,unique=True,editable=False)
    created=m.DateTimeField(default=timezone.now)
    until=m.DateTimeField()
    revoked=m.BooleanField(default=False)
    class Meta:verbose_name_plural='Привязки'

class Grant(m.Model):
    policy=m.ForeignKey(Policy,null=True,on_delete=m.PROTECT)
    accepted_at=m.DateTimeField(null=True)
    token=m.CharField(max_length=32,unique=True,default=code)
    binding=m.ForeignKey(Binding,on_delete=m.CASCADE)
    ip=m.GenericIPAddressField()
    method=m.CharField(max_length=16)
    expires=m.DateTimeField()
    used=m.DateTimeField(null=True)
    request_id=m.CharField(max_length=64,blank=True)
    class Meta:verbose_name_plural='Разрешения'

class Visit(m.Model):
    accepted_at=m.DateTimeField(null=True)
    policy=m.ForeignKey(Policy,on_delete=m.PROTECT,null=True,editable=False)
    site=m.ForeignKey(Site,on_delete=m.PROTECT)
    customer=m.ForeignKey(Customer,on_delete=m.SET_NULL,null=True)
    token=m.CharField(max_length=32)
    sid=m.CharField(max_length=128)
    mac=m.CharField(max_length=17)
    ip=m.GenericIPAddressField(null=True)
    method=m.CharField(max_length=20)
    start=m.DateTimeField()
    last=m.DateTimeField()
    end=m.DateTimeField(null=True,blank=True)
    estimated=m.BooleanField(default=False)
    started=m.BooleanField(default=False)
    updates=m.PositiveIntegerField(default=0)
    uptime=m.PositiveIntegerField(default=0)
    rx=m.PositiveBigIntegerField(default=0)
    tx=m.PositiveBigIntegerField(default=0)
    packets_in=m.PositiveBigIntegerField(default=0)
    packets_out=m.PositiveBigIntegerField(default=0)
    cause=m.CharField(max_length=90,blank=True)
    class Meta:
        unique_together=('site','token','sid')
        indexes=[m.Index(fields=['site','-start']),m.Index(fields=['end','last'])]
        verbose_name_plural='Сессии'

class Challenge(m.Model):
    kind=m.CharField(max_length=12,default='sms')
    external_id=m.CharField(max_length=128,null=True,unique=True)
    receiver=m.CharField(max_length=16,blank=True)
    expires=m.DateTimeField(null=True)
    received=m.DateTimeField(null=True)
    key=m.CharField(max_length=32,unique=True,default=code)
    scope=m.CharField(max_length=100)
    number_hash=m.CharField(max_length=64,db_index=True)
    source_hash=m.CharField(max_length=64,db_index=True)
    proof=m.CharField(max_length=64,blank=True)
    created=m.DateTimeField(default=timezone.now)
    attempts=m.PositiveSmallIntegerField(default=0)
    used=m.BooleanField(default=False)

class Charge(m.Model):
    site=m.ForeignKey(Site,on_delete=m.PROTECT)
    when=m.DateTimeField(default=timezone.now)
    kind=m.CharField(max_length=40)
    amount=m.PositiveIntegerField()
    reference=m.CharField(max_length=100,unique=True,default=code)
    class Meta:verbose_name_plural='Начисления (демо)'

class Acceptance(m.Model):
    user=m.ForeignKey(User,on_delete=m.PROTECT)
    policy=m.ForeignKey(Policy,on_delete=m.PROTECT)
    when=m.DateTimeField(default=timezone.now)
    action=m.CharField(max_length=50)
    class Meta:verbose_name_plural='Согласия владельцев'
