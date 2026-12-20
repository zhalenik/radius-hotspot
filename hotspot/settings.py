import os
from pathlib import Path
BASE_DIR=Path(__file__).resolve().parent.parent
TESTING=os.getenv('TESTING')=='1'
def env(name,default=''):
    return os.getenv(name,default)
SECRET_KEY=env('SECRET_KEY','unit-tests-only' if TESTING else '')
if not SECRET_KEY: raise RuntimeError('No application secret')
PUBLIC_HOST=env('PUBLIC_HOST','wifi.example.org')
ALLOWED_HOSTS=[PUBLIC_HOST,'web','localhost','127.0.0.1']+(['testserver'] if TESTING else [])
ROOT_URLCONF='hotspot.urls'
INSTALLED_APPS=['django.contrib.'+s for s in ('admin','auth','contenttypes','sessions','messages','staticfiles')]+['hotspot']
MIDDLEWARE=['django.middleware.security.SecurityMiddleware','whitenoise.middleware.WhiteNoiseMiddleware',
'django.contrib.sessions.middleware.SessionMiddleware','django.middleware.common.CommonMiddleware',
'django.middleware.csrf.CsrfViewMiddleware','django.contrib.auth.middleware.AuthenticationMiddleware',
'hotspot.business.CurrentCompany','django.contrib.messages.middleware.MessageMiddleware','django.middleware.clickjacking.XFrameOptionsMiddleware']
TEMPLATES=[{'BACKEND':'django.template.backends.django.DjangoTemplates','DIRS':[BASE_DIR/'templates'],'APP_DIRS':True,
'OPTIONS':{'context_processors':['django.template.context_processors.request','django.contrib.auth.context_processors.auth','django.contrib.messages.context_processors.messages','hotspot.settings.assets']}}]
def assets(request):
    return {'ASSET_VERSION':env('ASSET_VERSION','dev')}
DATABASES={'default': {'ENGINE':'django.db.backends.sqlite3','NAME':BASE_DIR/'test.sqlite3'} if TESTING else {
'ENGINE':'django.db.backends.postgresql','NAME':'hotspot','USER':'hotspot','HOST':'db','PASSWORD':os.environ['POSTGRES_PASSWORD'],'CONN_MAX_AGE':30,'CONN_HEALTH_CHECKS':True}}
LANGUAGE_CODE='ru'
TIME_ZONE='Europe/Moscow'
USE_TZ=True
STATIC_URL='/static/'
STATIC_ROOT=BASE_DIR/'staticfiles'
STATICFILES_DIRS=[BASE_DIR/'static']
DEFAULT_AUTO_FIELD='django.db.models.BigAutoField'
SECURE_PROXY_SSL_HEADER=('HTTP_X_FORWARDED_PROTO','https')
SESSION_COOKIE_SECURE=CSRF_COOKIE_SECURE=not TESTING
SESSION_COOKIE_HTTPONLY=True
SESSION_COOKIE_AGE=43200
SESSION_COOKIE_NAME='hs_session'
CSRF_COOKIE_NAME='hs_csrf'
SECURE_REFERRER_POLICY='same-origin'
SECURE_HSTS_SECONDS=3600 if not TESTING else 0
SECURE_SSL_REDIRECT=not TESTING
SECURE_REDIRECT_EXEMPT=[r'^health/$',r'^radius/$',r'^internal/peers/$']
LOGIN_URL='/login/'
LOGIN_REDIRECT_URL='/desk/'
LOGOUT_REDIRECT_URL='/login/'
AUTH_PASSWORD_VALIDATORS=[{'NAME':'django.contrib.auth.password_validation.'+x} for x in ('UserAttributeSimilarityValidator','MinimumLengthValidator','CommonPasswordValidator','NumericPasswordValidator')]
PILOT=env('PILOT')=='1'
PILOT_KEY=env('PILOT_KEY')
PILOT_NAS=env('PILOT_NAS')
NAS_SOURCE=env('NAS_SOURCE')
BRIDGE_KEY=env('BRIDGE_KEY')
SMS=env('SMS')=='1'
GATEBOT_URL=env('GATEBOT_URL')
GATEBOT_TOKEN=env('GATEBOT_TOKEN')
CAPTCHA=env('SMARTCAPTCHA_SITE_KEY')
CAPTCHA_SECRET=env('SMARTCAPTCHA_SECRET_KEY')
CALLS=env('CALLS')=='1'
