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
    hotspots=m.PositiveIntegerField('Сетей с порталом',default=1)
    protected=m.PositiveIntegerField('Защищённых сетей',default=2)
    point_limit=m.PositiveIntegerField('Всего точек',default=5)
    mesh=m.BooleanField('Поддержка Mesh',default=True)
    sms_limit=m.PositiveIntegerField('Пакет SMS за период (0 — без лимита)',default=0)
    archived=m.BooleanField('Архивный',default=False)
    promo=m.BooleanField('Промотариф',default=False)
    trial=m.BooleanField('Пробный период',default=False,editable=False)
    def __str__(self):return self.title
    class Meta:
        verbose_name_plural='Тарифы'
        constraints=[
            m.UniqueConstraint(fields=['trial'],condition=m.Q(trial=True),name='one_trial_plan'),
            m.CheckConstraint(condition=m.Q(trial=False)|m.Q(promo=True,monthly=0),name='trial_is_free_and_hidden'),
        ]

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
    sessions=m.PositiveIntegerField('Сессии, дней (0 — без ограничения)',default=30)
    clients=m.PositiveIntegerField('Неактивные клиенты, дней',default=30)
    events=m.PositiveIntegerField('Финансовые события, дней',default=90)
    bindings=m.PositiveIntegerField('Истёкшие привязки, дней',default=1)
    challenges=m.PositiveIntegerField('События отправки, дней',default=1)
    calls_ready=m.BooleanField(default=False,editable=False)
    pilot=m.BooleanField('Разрешить тестовую запись в домашнем контуре',default=False)
    class Meta:verbose_name_plural='Сроки хранения и пилот'
    def __str__(self):return 'Общие параметры'

class Company(m.Model):
    title=m.CharField('Название компании',max_length=100)
    owner=m.OneToOneField(User,on_delete=m.PROTECT,related_name='owned_business')
    admins=m.ManyToManyField(User,related_name='companies')
    plan=m.ForeignKey(Plan,on_delete=m.PROTECT,null=True,blank=True,verbose_name='Тариф')
    until=m.DateField('Оплачено по',null=True,blank=True)
    renew=m.BooleanField('Автопродление',default=False)
    period=m.DateField('Начало периода',default=timezone.localdate)
    quota_reset=m.DateTimeField(null=True,editable=False)
    ending=m.BooleanField(default=False,editable=False)
    def __str__(self):return self.title
    class Meta:verbose_name_plural='Компании'

class Account(m.Model):
    user=m.OneToOneField(User,on_delete=m.CASCADE,related_name='account')
    mobile=m.CharField('Телефон',max_length=16,unique=True)
    class Meta:verbose_name_plural='Номера администраторов'
    def __str__(self):return str(self.user)

class Invitation(m.Model):
    company=m.ForeignKey(Company,on_delete=m.CASCADE)
    inviter=m.ForeignKey(User,on_delete=m.PROTECT)
    mobile=m.CharField(max_length=16)
    expires=m.DateTimeField()
    accepted=m.DateTimeField(null=True)
    created=m.DateTimeField(default=timezone.now)

class Network(m.Model):
    company=m.ForeignKey(Company,on_delete=m.PROTECT,related_name='networks')
    key=m.SlugField(unique=True,default=code)
    label=m.CharField('Сеть',max_length=80)
    ssid=m.CharField('SSID',max_length=32)
    mode=m.CharField('Тип',max_length=10,choices=[('hotspot','Гостевая'),('private','Защищённая')],default='hotspot')
    passphrase=m.BinaryField(null=True)
    host=m.ForeignKey('Site',null=True,blank=True,on_delete=m.PROTECT,related_name='extra_networks')
    removing=m.BooleanField(default=False)
    qr_style=m.JSONField(default=dict,blank=True)
    on_air=m.BooleanField(default=False)
    syncing=m.BooleanField(default=False)
    failed=m.BooleanField(default=False)
    events=m.JSONField(default=list,blank=True)
    @property
    def profile(self):return self.points.filter(role='gateway').first()
    @property
    def devices(self):
        if self.host_id:return Site.objects.filter(pk=self.host_id)
        return self.points.filter(virtual=False)
    def __str__(self):return self.label
    class Meta:verbose_name_plural='Сети'

class Site(m.Model):
    network=m.ForeignKey(Network,null=True,blank=True,on_delete=m.PROTECT,related_name='points')
    role=m.CharField(max_length=12,choices=[('gateway','Маршрутизатор'),('ap','Точка доступа')],default='gateway')
    virtual=m.BooleanField(default=False,editable=False)
    material=m.BinaryField(null=True)
    mac_secret=m.BinaryField(null=True)
    setup_ready=m.BooleanField(default=False,editable=False)
    applied=m.CharField(max_length=64,blank=True,editable=False)
    wan=m.JSONField(default=dict,editable=False)
    wireless_link=m.BooleanField(default=False,editable=False)
    uplink=m.CharField(max_length=18,default='ether1',editable=False)
    radio_name=m.CharField(max_length=18,default='wlan1',editable=False)
    @property
    def profile(self):
        return self.network.profile if self.network_id and self.role=='ap' else self

    key=m.SlugField('Идентификатор точки',unique=True,default=code)
    label=m.CharField('Точка',max_length=80)
    owner=m.ForeignKey(User,null=True,blank=True,on_delete=m.PROTECT,verbose_name='Владелец')
    nas=m.CharField('NAS-Identifier',max_length=70,unique=True)
    source=m.GenericIPAddressField('Прямой RADIUS без VPN (необязательно)',protocol='IPv4',unique=True,null=True,blank=True,help_text='Для точки WireGuard оставьте пустым. Адрес локальной сети точки не требуется.')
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
    calls_enabled=m.BooleanField(default=True,editable=False)
    role_ready=m.BooleanField(default=False,editable=False)
    universal=m.BooleanField(default=False,editable=False)
    messages_enabled=m.BooleanField(default=True,editable=False)
    message_template=m.CharField(max_length=1024,default='Код для подключения к Wi-Fi {branch_name} — {code}. Действует 5 минут.',editable=False)
    plan=m.ForeignKey(Plan,on_delete=m.PROTECT,null=True,blank=True,verbose_name='Тариф')
    renew=m.BooleanField('Продление в деморежиме',default=False)
    until=m.DateField('Оплачено по (демо)',null=True,blank=True)
    only_clients=m.BooleanField(default=False,editable=False)
    landing_mode=m.CharField(max_length=12,default='standard',editable=False)
    landing_url=m.URLField(max_length=1000,blank=True,editable=False)
    landing_html=m.TextField(blank=True,editable=False)
    wifi_name=m.CharField(max_length=64,blank=True,editable=False)
    hardware=m.CharField('Модель',max_length=192,blank=True,editable=False)
    cable_attached=m.BooleanField(default=False,editable=False)
    hardware_checked=m.DateTimeField(null=True,editable=False)
    seen=m.DateTimeField(null=True,editable=False)
    reachable=m.BooleanField(default=False,editable=False)
    internet=m.BooleanField(default=False,editable=False)
    wifi_ready=m.BooleanField(default=False,editable=False)
    guard=m.CharField(default='off',max_length=8,editable=False)
    threshold=m.PositiveIntegerField(default=15,editable=False)
    notify_email=m.EmailField(blank=True,editable=False)
    @property
    def connected(self):
        return bool(self.tunnel and self.reachable and self.seen and self.seen>timezone.now()-timedelta(seconds=150))
    @property
    def online(self):
        return self.connected and self.internet and self.wifi_ready
    @property
    def open_now(self):
        return self.online and self.lifetime()>0
    @property
    def branch_name(self):
        return self.network.label if self.network_id else self.label
    def __str__(self):return self.label
    class Meta:
        verbose_name_plural='Точки'
        constraints=[m.UniqueConstraint(fields=['network'],condition=m.Q(role='gateway'),name='one_router_per_network')]
    def lifetime(self,now=None):
        if not self.active or self.virtual or (self.material and not self.network_id):return 0
        now=now or timezone.now()
        ttl=self.duration*60
        if self.network_id:
            from .billing import allowed
            company=self.network.company
            if not allowed(company,timezone.localdate(now)):return 0
            if company.plan.trial:
                from datetime import datetime,time
                cutoff=datetime.combine(company.until+timedelta(days=1),time.min,timezone.get_current_timezone())
                ttl=min(ttl,max(0,int(cutoff.timestamp()-now.timestamp())))
            if self.role=='ap':
                master=self.network.profile
                return master.lifetime(now) if master and master.online else 0
            if self.network.mode=='private':return ttl
        if not self.hours:return ttl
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
        return max(0,min(ttl,int(close.timestamp()-now.timestamp())))

class Integration(m.Model):
    network=m.ForeignKey(Network,null=True,on_delete=m.CASCADE,related_name='integrations')
    site=m.ForeignKey(Site,on_delete=m.CASCADE,related_name='connections')
    provider=m.CharField(max_length=24,default='gatebot')
    branch=m.PositiveBigIntegerField(null=True,editable=False)
    title=m.CharField(max_length=70,default='GateBot')
    fingerprint=m.CharField(max_length=64,blank=True,editable=False)
    credential=m.BinaryField(editable=False)
    allows_lookup=m.BooleanField(default=False)
    allows_delivery=m.BooleanField(default=False)
    class Meta:
        constraints=[m.UniqueConstraint(fields=['site','provider','fingerprint'],name='site_provider_key')]

class Customer(m.Model):
    site=m.ForeignKey(Site,on_delete=m.CASCADE)
    blocked=m.BooleanField(default=False)
    alerted_at=m.DateTimeField(null=True)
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
    router_sid=m.CharField(max_length=128,blank=True,db_index=True)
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
    payload=m.BinaryField(null=True)
    ticket=m.OneToOneField(Grant,null=True,on_delete=m.SET_NULL)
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

class Purchase(m.Model):
    company=m.ForeignKey(Company,on_delete=m.PROTECT,verbose_name='Компания')
    plan=m.ForeignKey(Plan,on_delete=m.PROTECT,verbose_name='Тариф')
    amount=m.PositiveBigIntegerField('Стоимость, коп.')
    start=m.DateField('Начало')
    end=m.DateField('Окончание')
    created=m.DateTimeField('Создан',default=timezone.now)
    paid=m.DateTimeField('Оплачен',null=True)
    deferred=m.BooleanField('После текущего периода',default=False)
    auto=m.BooleanField('Автопродление',default=False)
    activated=m.DateTimeField('Подключён',null=True,editable=False)
    cancelled=m.DateTimeField('Отменён',null=True)
    class Meta:
        verbose_name_plural='Покупки тарифов'
        constraints=[m.UniqueConstraint(fields=['company'],condition=m.Q(paid=None,cancelled=None),name='one_pending_tariff')]
    def __str__(self):return f'№ {self.pk} · {self.company} · {self.plan}'

class Charge(m.Model):
    company=m.ForeignKey(Company,null=True,on_delete=m.PROTECT)
    site=m.ForeignKey(Site,on_delete=m.PROTECT,null=True)
    when=m.DateTimeField(default=timezone.now)
    kind=m.CharField(max_length=40)
    amount=m.PositiveIntegerField()
    reference=m.CharField(max_length=100,unique=True,default=code)
    class Meta:verbose_name_plural='Операции'

class Acceptance(m.Model):
    user=m.ForeignKey(User,on_delete=m.PROTECT)
    policy=m.ForeignKey(Policy,on_delete=m.PROTECT)
    when=m.DateTimeField(default=timezone.now)
    action=m.CharField(max_length=50)
    class Meta:verbose_name_plural='Согласия владельцев'

class ServiceConfig(m.Model):
    token=m.BinaryField(null=True)
    smtp_host=m.CharField('SMTP-сервер',max_length=253,blank=True)
    smtp_port=m.PositiveIntegerField('Порт',default=465)
    smtp_mode=m.CharField('Защита',max_length=12,choices=[('ssl','TLS'),('tls','STARTTLS')],default='ssl')
    smtp_login=m.CharField('Логин',max_length=254,blank=True)
    smtp_password=m.BinaryField(null=True)
    sender=m.EmailField('Отправитель',blank=True)
    def __str__(self):return 'GateBot и SMTP'
    class Meta:
        verbose_name_plural='Настройки сервиса'
        verbose_name='Настройки сервиса'

class Task(m.Model):
    site=m.ForeignKey(Site,on_delete=m.CASCADE)
    action=m.CharField(max_length=15)
    value=m.CharField(max_length=160,blank=True)
    created=m.DateTimeField(default=timezone.now)
    completed=m.DateTimeField(null=True)
    result=m.CharField(max_length=255,blank=True)
    success=m.BooleanField(default=False)
    attempts=m.IntegerField(default=0)
    due=m.DateTimeField(default=timezone.now,db_index=True)
    class Meta:indexes=[m.Index(fields=['completed','due'])]

class Traffic(m.Model):
    visit=m.ForeignKey(Visit,on_delete=m.CASCADE)
    hour=m.DateTimeField(db_index=True)
    down=m.PositiveBigIntegerField(default=0)
    up=m.PositiveBigIntegerField(default=0)
    class Meta:unique_together=('visit','hour')


from .products import Product,ProductSpec
from .shop.models import Basket,Order,OrderEvent,OrderManager,ManagerInvite,PushDevice,OrderNotice,StockHold,PushKey
from .shipping_sync import OfficeCache

