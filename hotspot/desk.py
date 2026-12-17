import base64,io,re,secrets
from zoneinfo import ZoneInfo,ZoneInfoNotFoundError
from datetime import datetime
import qrcode,requests
from PIL import Image,ImageOps
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.conf import settings as cfg
from django.contrib.auth import login
from django.core.exceptions import ValidationError,PermissionDenied
from django.db import IntegrityError,transaction
from django.db.models import Count,Sum,Q
from django.http import HttpResponseBadRequest
from django.shortcuts import render,redirect,get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.decorators.cache import never_cache
from .models import Acceptance,Binding,Charge,Site,User,Visit
from .access import phone,confirm,digest,request_code,current_policy
from .billing import billing
from .reports import sites

def claim_key(text):
    return digest('claim',text.strip())

@transaction.atomic
def claim(user,text):
    s=Site.objects.select_for_update().filter(owner=None,claim_hash=claim_key(text)).first()
    if not s:raise ValueError('Код недействителен или точка уже привязана.')
    s.owner=user
    s.claim_hash=''
    s.save(update_fields=['owner','claim_hash'])
    return s

@never_cache
@login_required
def home(request):
    points=sites(request.user).select_related('plan','owner')
    from .dashboard import overview
    info=overview(request,points)
    if request.method=='POST':
        try:
            if request.POST.get('issue'):
                if not request.user.is_superuser:raise PermissionDenied
                site=get_object_or_404(points,owner=None,key=request.POST['issue'])
                key=secrets.token_urlsafe(21)
                if not Site.objects.filter(pk=site.pk,owner=None).update(claim_hash=claim_key(key)):
                    raise ValueError('Точка уже привязана.')
                out=io.BytesIO()
                qrcode.make('https://'+cfg.PUBLIC_HOST+'/desk/#'+key).save(out,format='PNG')
                info.update(qr=base64.b64encode(out.getvalue()).decode(),key=key,point=site)
            else:
                claim(request.user,request.POST.get('code',''))
                messages.success(request,'Точка добавлена')
                return redirect('/desk/')
        except ValueError as exc:messages.error(request,str(exc))
    return render(request,'home.html',info)

@login_required
@require_POST
def revoke(request,pk):
    b=get_object_or_404(Binding,pk=pk,customer__site__in=sites(request.user))
    b.revoked=True
    b.save(update_fields=['revoked'])
    messages.success(request,'Привязка отозвана. Следующий вход потребует проверки. Текущий сеанс действует до завершения.')
    return redirect('/desk/clients/')

def captcha(token):
    try:
        r=requests.post('https://smartcaptcha.cloud.yandex.ru/validate',
            data={'secret':cfg.CAPTCHA_SECRET,'token':token},timeout=(3,5),allow_redirects=False)
        out=r.json()
        return r.status_code==200 and out.get('status')=='ok' and out.get('host')==cfg.PUBLIC_HOST
    except (requests.RequestException,ValueError,AttributeError):return False

@never_cache
def register(request):
    policy=current_policy()
    ready=bool(cfg.CAPTCHA and cfg.CAPTCHA_SECRET and cfg.SMS and policy)
    pending=request.session.get('owner_signup')
    if request.method=='POST' and request.POST.get('reset'):
        request.session.pop('owner_signup',None)
        return redirect('/register/')
    if ready and request.method=='POST':
        p=request.POST
        try:
            if not pending:
                if not p.get('privacy') or p.get('version')!=str(policy.pk):
                    raise ValueError('Подтвердите согласие с актуальной редакцией.')
                name=p.get('name','').strip()[:100]
                number=phone(p.get('phone',''))
                if not name or not captcha(p.get('smart-token','')):raise ValueError('Проверьте имя и пройдите проверку.')
                if User.objects.filter(username=number).exists():
                    raise ValueError('Проверьте номер или войдите в существующий кабинет.')
                ch=request_code(number,'signup',request.META.get('HTTP_X_REAL_IP',request.META.get('REMOTE_ADDR','')))
                request.session['owner_signup']=[ch,number,name,None,policy.pk]
                return redirect('/register/')
            ch,number,name,h,version=pending
            raw=p.get('password','')
            user=User(username=number,first_name=name)
            validate_password(raw,user)
            if version!=policy.pk or not confirm(ch,'signup',number,p.get('otp','')):raise ValueError('Код неверный или истёк. Проверьте редакцию документов.')
            with transaction.atomic():
                user.set_password(raw)
                user.save()
                Acceptance.objects.create(user=user,policy=policy,action='registration_consent')
            request.session.pop('owner_signup',None)
            login(request,user)
            return redirect('/desk/')
        except (ValueError,ValidationError,IntegrityError) as exc:
            messages.error(request,'Этот номер уже зарегистрирован.' if isinstance(exc,IntegrityError) else ' '.join(exc.messages) if isinstance(exc,ValidationError) else str(exc))
    return render(request,'register.html',dict(ready=ready,key=cfg.CAPTCHA,policy=policy,pending=pending))

@login_required
def plan(request,key):
    s=get_object_or_404(sites(request.user),key=key)
    if request.method=='POST':
        try:
            billing(s,request.user,request.POST.get('action'),request.POST.get('version') if request.POST.get('offer') else None)
            messages.success(request,'Параметры подписки обновлены. Реальных списаний нет.')
        except ValueError as e:messages.error(request,str(e))
        return redirect(request.path)
    events=Charge.objects.filter(site=s).order_by('-when')
    totals=events.filter(when__date__gte=timezone.localdate().replace(day=1)).aggregate(total=Sum('amount'),sms=Count('pk',filter=Q(kind='SMS')))
    return render(request,'plan.html',dict(site=s,events=events[:100],totals=totals,policy=current_policy()))

def photo(upload):
    try:
        if upload.size>4*1024*1024:raise ValueError()
        with Image.open(upload,formats=['PNG','JPEG','WEBP']) as source:
            if source.width*source.height>14000000:raise ValueError()
            im=ImageOps.exif_transpose(source).convert('RGB')
            im.thumbnail((1400,850))
            out=io.BytesIO()
            im.save(out,'WEBP',quality=84)
            return out.getvalue()
    except (OSError,ValueError,Image.DecompressionBombError):raise ValueError('Выберите PNG, JPEG или WebP до 4 МБ и 14 Мп.') from None

def minute(t):
    x=datetime.strptime(t,'%H:%M')
    return x.hour*60+x.minute
def fmt(m):return '%02d:%02d'%divmod(m,60)

@login_required
def design(request,key):
    site=get_object_or_404(sites(request.user),key=key)
    attrs=[('brand','Бренд',28,site.label[:28]),('kicker','Подпись акции',24,'ДЛЯ ГОСТЕЙ'),('promo','Заголовок баннера',48,'Время на связь'),
        ('heading','Заголовок',35,'Гостевой Wi-Fi'),('copy','Описание',116,'Укажите номер телефона, чтобы выйти в интернет.'),
        ('button','Кнопка',28,'Подключиться'),('footer','Подвал',80,'Приятного дня!'),('detail','Подробности акции',430,'')]
    pages=[
        ('entry','Вход',attrs),
        ('choice','Способ подтверждения',[('choice','Заголовок',55,'Подтвердите номер'),('choice_text','Подсказка',160,'Выберите удобный способ.')]),
        ('sms','Код из сообщения',[('sms','Заголовок',55,'Введите код'),('sms_text','Подсказка',160,'Мы отправили шесть цифр. Код действует пять минут.')]),
        ('call','Звонок',[('call_title','Заголовок',55,'Позвоните нам'),('call_text','Подсказка',180,'Позвоните с указанного номера. Подключение произойдёт автоматически. Если потребуется, откройте вход в Wi-Fi ещё раз.')]),
        ('closed','Вне расписания',[('closed_title','Заголовок',55,'Сейчас закрыто'),('closed_text','Пояснение',180,'Интернет доступен в рабочие часы.')]),
        ('denied','Только для клиентов',[('denied_title','Заголовок',55,'Эта сеть для клиентов'),('denied_text','Пояснение',250,'Мы не нашли ваш номер в списке клиентов. Проверьте номер или обратитесь к администратору.')]),
        ('blocked','Блокировка',[('blocked_title','Заголовок',55,'Доступ приостановлен'),('blocked_text','Пояснение',250,'Чтобы восстановить доступ, обратитесь к администратору.')]),
        ('success','После входа',[('success','Заголовок',70,'Вы подключены'),('success_text','Описание',350,'Можно пользоваться интернетом.'),('ad_button','Кнопка акции',45,'Узнать больше')])]
    attrs=[a for _,_,fields in pages for a in fields]
    palette=[('paper','Фон','#f6f5eb'),('ink','Текст','#143d34'),('accent','Акцент','#d5fa79')]
    p=request.POST
    if request.method=='POST':
        try:
            t={k:p.get(k,'').strip()[:limit] for k,_,limit,_ in attrs}
            for k,_,default in palette:
                t[k]=p.get(k,default)
                if not re.fullmatch('#[0-9a-fA-F]{6}',t[k]):raise ValueError()
            for k,items in {'layout':['classic','center','compact','studio'],'font':['sans','serif','mono'],'align':['left','center','right']}.items():
                t[k]=p.get(k,items[0])
                if t[k] not in items:raise ValueError()
            t.update(radius=max(0,min(40,int(p['radius']))),hide_banner='hide_banner' in p,rev=secrets.token_hex(5))
            from django.core.validators import URLValidator
            mode=p.get('landing_mode',site.landing_mode)
            url=p.get('landing_url',site.landing_url).strip()
            if mode not in ('standard','ad','html','url') or len(url)>1000:raise ValueError()
            if url or mode=='url':
                from urllib.parse import urlsplit
                URLValidator(schemes=['https'])(url)
                if urlsplit(url).username is not None:raise ValueError()
            values=dict(theme=t,landing_mode=mode,landing_url=url)
            upload=request.FILES.get('landing_html')
            if upload:
                if upload.size>524288 or not upload.name.lower().endswith(('.htm','.html')):raise ValueError('Выберите HTML до 512 КБ.')
                content=upload.read().decode('utf-8-sig')
                if '\x00' in content or '<' not in content:raise ValueError('Выберите HTML в UTF-8.')
                values['landing_html']=content
            elif p.get('remove_html'):values['landing_html']=''
            if mode=='html' and not values.get('landing_html',site.landing_html):raise ValueError('Выберите HTML для показа после входа.')
            if request.FILES.get('photo'):values['image']=photo(request.FILES['photo'])
            elif p.get('remove'):values['image']=None
            if not sites(request.user).filter(pk=site.pk).update(**values):raise PermissionDenied
            messages.success(request,'Портал опубликован. Изменения действуют для новых входов.')
            return redirect(request.path)
        except (ValueError,KeyError,ValidationError) as e:
            messages.error(request,str(e) if str(e).startswith('Выберите') else 'Проверьте настройки, формат UTF-8 и HTTPS-адрес.')
    return render(request,'design.html',dict(site=site,style={'radius':22,**site.theme},section='point',points=sites(request.user),
        presets=[('Лайм','#f6f5eb #143d34 #d5fa79'),('Море','#eff4ff #143164 #99d8ff'),('Закат','#fff3e7 #492931 #ffac88'),('Пудра','#fff7fa #48194d #ebc0ff')],
        pages=[(key,label,[(k,l,n,site.theme.get(k,default)) for k,l,n,default in fields]) for key,label,fields in pages],colors=[(k,l,site.theme.get(k,c)) for k,l,c in palette]))

from django.views.decorators.clickjacking import xframe_options_sameorigin
@login_required
@xframe_options_sameorigin
def preview(request,key):
    s=get_object_or_404(sites(request.user),key=key)
    from .views import schedule
    page=request.GET.get('page','entry')
    if page=='success':return render(request,'note.html',dict(site=s,style=s.theme,preview=True))
    return render(request,'join.html',dict(site=s,style=s.theme,preview=True,closed=page=='closed',schedule=schedule(s),
        denied=page in ('blocked','denied'),blocked=page=='blocked',pending=page in ('choice','call','sms'),
        challenge=page if page in ('call','sms') else None,number='' if page=='entry' else '+7 ••• ••• 00 00',
        calls=True,messages_on=s.messages_enabled,receiver='+7 (000) 000-00-00',left=120))
