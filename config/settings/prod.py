import logging

from .base import *

DEBUG = False

ALLOWED_HOSTS = env('ALLOWED_HOSTS', default=[])

# base.py falls back to a placeholder key when .env has none, and sign-in
# tokens are signed with it. Say so loudly in the logs at startup; this is
# not yet an error that stops the server, so a missing key can't take the
# site down. Once the server's .env is known to have a real key, raise
# ImproperlyConfigured here instead.
if not SECRET_KEY or SECRET_KEY.startswith('django-insecure'):
    logging.getLogger('django').critical(
        "SECRET_KEY is missing or is the insecure placeholder. Set a real "
        "SECRET_KEY in the server's .env."
    )

# Server errors are emailed to the admin team: an unhandled error in a
# request, or a Celery task that failed. The team is read from the database
# each time, so there is no ADMINS list to keep up to date. The handler
# leaves out request data, limits repeats and never raises; see
# common/error_alerts.py. Only the handler's level is set, so these loggers
# keep logging what they did before.
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {
        'admin_team_email': {
            'level': 'ERROR',
            'class': 'common.error_alerts.AdminTeamEmailHandler',
        },
    },
    'loggers': {
        'django.request': {
            'handlers': ['admin_team_email'],
        },
        'celery.app.trace': {
            'handlers': ['admin_team_email'],
        },
    },
}
