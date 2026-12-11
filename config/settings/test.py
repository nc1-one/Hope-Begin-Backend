"""Settings for the test suite, locally and in CI.

Nothing here needs Postgres, Redis, SMTP, S3 or Stripe, so the tests run
on a bare machine:

    python manage.py test apps common apps.site_settings.tests \
        --settings=config.settings.test

(apps/site_settings has no __init__.py, so test discovery skips it unless
it is named.)

Every value here is test-only. A real .env in the checkout is still read by
base.py, so anything that could reach a real service is overridden below
rather than left to .env.
"""

from .base import *  # noqa: F401,F403

DEBUG = False

# Test-only key. Never use it anywhere else.
SECRET_KEY = 'test-only-insecure-key-for-the-test-suite-not-for-any-server'
SIMPLE_JWT = {**SIMPLE_JWT, 'SIGNING_KEY': SECRET_KEY}

ALLOWED_HOSTS = ['testserver', 'localhost', '127.0.0.1']

# The email tests check links against the live site's address.
FRONTEND_URL = 'https://hopebegins.today'
API_URL = 'https://api.hopebegins.today'

# SQLite in memory instead of Postgres.
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': ':memory:',
    }
}

CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
    }
}

# Tasks run in-process, straight away; no Redis broker or result store.
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
CELERY_BROKER_URL = 'memory://'
CELERY_RESULT_BACKEND = 'cache+memory://'

# Emails go to django.core.mail.outbox; nothing is sent.
EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
EMAIL_HOST = ''
EMAIL_HOST_USER = ''
EMAIL_HOST_PASSWORD = ''

# Files stay in memory; nothing goes to S3 or the media folder.
AWS_ACCESS_KEY_ID = ''
AWS_SECRET_ACCESS_KEY = ''
AWS_STORAGE_BUCKET_NAME = ''
AWS_S3_CUSTOM_DOMAIN = ''
STORAGES = {
    'default': {
        'BACKEND': 'django.core.files.storage.InMemoryStorage',
    },
    'staticfiles': {
        'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage',
    },
}

# No real Stripe keys in tests.
STRIPE_PUBLIC_KEY = ''
STRIPE_SECRET_KEY = ''
STRIPE_WEBHOOK_SECRET = ''

# Fast password hashing; the tests create many users.
PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']
