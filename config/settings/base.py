import os
from pathlib import Path
from datetime import timedelta
import environ

# Initialize environment variables
env = environ.Env(
    DEBUG=(bool, False),
    SECRET_KEY=(str, 'django-insecure-your-secret-key-here'),
    DB_NAME=(str, 'postgres'),
    DB_USER=(str, ''),
    DB_PASSWORD=(str, ''),
    DB_HOST=(str, ''),
    DB_PORT=(str, '6543'),
    CORS_ALLOWED_ORIGINS=(list, ['http://localhost:3000']),
    ALLOWED_HOSTS=(list, ['localhost', '127.0.0.1']),
    AWS_ACCESS_KEY_ID=(str, ''),
    AWS_SECRET_ACCESS_KEY=(str, ''),
    AWS_STORAGE_BUCKET_NAME=(str, ''),
    AWS_S3_REGION_NAME=(str, 'us-east-1'),
    CELERY_BROKER_URL=(str, 'redis://localhost:6379/0'),
    CELERY_RESULT_BACKEND=(str, 'redis://localhost:6379/0'),
    FRONTEND_URL=(str, 'http://localhost:3000'),
    STRIPE_PUBLIC_KEY=(str, ''),
    STRIPE_SECRET_KEY=(str, ''),
    STRIPE_WEBHOOK_SECRET=(str, ''),
)

# Build paths inside the project like this: BASE_DIR / 'subdir'.
# settings/settings/config/backend -> 3 levels up
BASE_DIR = Path(__file__).resolve().parent.parent.parent

# Read .env file
environ.Env.read_env(os.path.join(BASE_DIR, '.env'))

SECRET_KEY = env('SECRET_KEY')
DEBUG = env('DEBUG')
FRONTEND_URL = env('FRONTEND_URL')
# This API's own address, for links in emails that come back to it.
API_URL = env('API_URL', default='https://api.hopebegins.today')

ALLOWED_HOSTS = env('ALLOWED_HOSTS')

# Application definition

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    
    # Third-party apps
    'rest_framework',
    'rest_framework_simplejwt',
    'rest_framework_simplejwt.token_blacklist',
    'corsheaders',
    'django_filters',
    'storages',
    
    # Local apps (will be added as they are created)
    'apps.users.apps.UsersConfig',
    'apps.prayers.apps.PrayersConfig',
    'apps.hopecasts.apps.HopecastsConfig',
    'apps.donations.apps.DonationsConfig',
    'apps.hope_ai.apps.HopeAiConfig',
    'apps.daily_hope.apps.DailyHopeConfig',
    'apps.analytics.apps.AnalyticsConfig',
    'apps.hope_stories.apps.HopeStoriesConfig',
    'apps.site_settings.apps.SiteSettingsConfig',
    'apps.action_plans.apps.ActionPlansConfig',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

# Database
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': env('DB_NAME'),
        'USER': env('DB_USER'),
        'PASSWORD': env('DB_PASSWORD'),
        'HOST': env('DB_HOST'),
        'PORT': env('DB_PORT'),
        'OPTIONS': {
            'sslmode': 'require',
        },
    }
}

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

# Internationalization
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

# Email configuration
EMAIL_BACKEND = env('EMAIL_BACKEND', default='django.core.mail.backends.console.EmailBackend')
EMAIL_HOST = env('EMAIL_HOST', default='')
EMAIL_PORT = env('EMAIL_PORT', cast=int, default=2525)
EMAIL_USE_TLS = env('EMAIL_USE_TLS', cast=bool, default=True)
EMAIL_HOST_USER = env('EMAIL_HOST_USER', default='')
EMAIL_HOST_PASSWORD = env('EMAIL_HOST_PASSWORD', default='')
DEFAULT_FROM_EMAIL = env('DEFAULT_FROM_EMAIL', default='HopeBegins <connect@hopebegins.today>')

# Static files (CSS, JavaScript, Images)
STATIC_URL = 'static/'
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')
MEDIA_URL = '/media/'
MEDIA_ROOT = os.path.join(BASE_DIR, 'media')

# Default primary key field type
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

AUTH_USER_MODEL = 'users.User'

# REST Framework configuration
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'rest_framework_simplejwt.authentication.JWTAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
    'DEFAULT_FILTER_BACKENDS': (
        'django_filters.rest_framework.DjangoFilterBackend',
    ),
    'DEFAULT_RENDERER_CLASSES': (
        'common.renderers.BaseJSONRenderer',
        'rest_framework.renderers.BrowsableAPIRenderer',
    ),
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.AnonRateThrottle',
        'rest_framework.throttling.UserRateThrottle'
    ],
    'DEFAULT_THROTTLE_RATES': {
        'anon': '1000/hour',
        'user': '5000/hour',
        'public_form': '100/hour',
        # Receipts for gifts, per address (apps/donations/proofs.py).
        'gift_proof': '60/hour',
        'gift_proof_day': '150/day',
        'action_plan_email': '30/hour',
        'analytics_click': '300/hour',
        # Every sign-in request (password or two-step code), per address.
        # Wrong tries have a tighter cap of their own: 10 per 15 minutes,
        # per account and per address (apps/users/throttles.py).
        'login': '60/hour',
    }
}

# Two-step sign-in (an authenticator app code after the password) for the
# admin team. Anyone on the team can turn it on for themselves. When this is
# True, an admin without it can sign in only to set it up, and Django admin
# refuses them too. Hope Carriers are never asked. Off by default, so a deploy
# can't lock anyone out: set ADMIN_TWO_STEP_REQUIRED=True in .env once the
# team has set it up.
ADMIN_TWO_STEP_REQUIRED = env.bool('ADMIN_TWO_STEP_REQUIRED', default=False)

# Simple JWT configuration
SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=60),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=1),
    'ROTATE_REFRESH_TOKENS': False,
    'BLACKLIST_AFTER_ROTATION': False,
    # Record sign-ins, so the admin team page can show who last signed in.
    'UPDATE_LAST_LOGIN': True,
    'ALGORITHM': 'HS256',
    'SIGNING_KEY': SECRET_KEY,
    'AUTH_HEADER_TYPES': ('Bearer',),
    'AUTH_TOKEN_CLASSES': ('rest_framework_simplejwt.tokens.AccessToken',),
}

# CORS configuration
CORS_ALLOWED_ORIGINS = env('CORS_ALLOWED_ORIGINS')

# AWS S3 configuration
AWS_ACCESS_KEY_ID = env('AWS_ACCESS_KEY_ID')
AWS_SECRET_ACCESS_KEY = env('AWS_SECRET_ACCESS_KEY')
AWS_STORAGE_BUCKET_NAME = env('AWS_STORAGE_BUCKET_NAME')
AWS_S3_REGION_NAME = env('AWS_S3_REGION_NAME')
AWS_S3_CUSTOM_DOMAIN = f'{AWS_STORAGE_BUCKET_NAME}.s3.amazonaws.com' if AWS_STORAGE_BUCKET_NAME else ''
AWS_DEFAULT_ACL = None

if AWS_STORAGE_BUCKET_NAME:
    DEFAULT_FILE_STORAGE = 'storages.backends.s3boto3.S3Boto3Storage'
    STATICFILES_STORAGE = 'storages.backends.s3boto3.S3StaticStorage'

# Celery Configuration
CELERY_BROKER_URL = env('CELERY_BROKER_URL')
CELERY_RESULT_BACKEND = env('CELERY_RESULT_BACKEND')
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = TIME_ZONE

# How soon we tell people who ask for prayer that a Hope Carrier will pray
# for them, in hours. The email that answers a request says it; its carrier
# is reminded at half of it, and the admin team is told when it has passed
# (apps/prayers/tasks.py).
PRAYER_PROMISE_HOURS = 24

# Stripe Configuration
STRIPE_PUBLIC_KEY = env('STRIPE_PUBLIC_KEY')
STRIPE_SECRET_KEY = env('STRIPE_SECRET_KEY')
STRIPE_WEBHOOK_SECRET = env('STRIPE_WEBHOOK_SECRET')

# How long we keep prayer requests after they are prayed for (or after they
# came in, if never prayed for) and Daily Hope addresses after someone
# unsubscribes, in months. The privacy page says so; common/retention.py
# deletes them once a day.
DATA_RETENTION_MONTHS = 12

# Task modules outside the apps, which autodiscover_tasks doesn't find.
CELERY_IMPORTS = ('common.retention', 'common.helplines')

# The site's crisis lines, read for emails (common/helplines.py). Empty
# turns the reading off; emails then use the bundled copy.
HELPLINES_URL = env('HELPLINES_URL', default='https://hopebegins.today/helplines.json')

from celery.schedules import crontab

CELERY_BEAT_SCHEDULE = {
    'send-daily-hope-emails-8am': {
        'task': 'apps.daily_hope.tasks.send_daily_hope_emails',
        # Set to 00:00 UTC, which equals 8:00 AM local time for +08:00 timezone
        'schedule': crontab(hour=0, minute=0),
    },
    'delete-old-data-daily': {
        'task': 'common.retention.delete_old_data',
        # 02:30 UTC, 10:30 AM in Manila, clear of the morning emails.
        'schedule': crontab(hour=2, minute=30),
    },
    'send-plan-check-ins-8am': {
        'task': 'apps.action_plans.tasks.send_due_check_ins',
        # 00:05 UTC is 8:05 AM in Manila.
        'schedule': crontab(hour=0, minute=5),
    },
    'refresh-crisis-lines': {
        'task': 'common.helplines.refresh_helplines',
        # Every 6 hours, at 10 past, so a change on the site reaches the
        # emails the same day.
        'schedule': crontab(hour='*/6', minute=10),
    },
    'remind-about-waiting-prayers': {
        'task': 'apps.prayers.tasks.remind_about_waiting_prayers',
        # Every 15 minutes, so a reminder goes out soon after it is due.
        'schedule': crontab(minute='*/15'),
    },
}
