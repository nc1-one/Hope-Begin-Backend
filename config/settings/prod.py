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
