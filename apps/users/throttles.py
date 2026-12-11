"""
Limits on signing in: one general per-address rate for the sign-in endpoints,
and a tight cap on wrong passwords and wrong codes, per account and per address.
"""
import hashlib

from django.core.cache import cache
from rest_framework.throttling import SimpleRateThrottle

# Wrong tries allowed in one window, per account and per address.
FAILURE_LIMIT = 10
FAILURE_WINDOW_SECONDS = 15 * 60

TOO_MANY_TRIES = "Too many tries. Please wait 15 minutes, then try again."


def client_ip(request):
    """
    The visitor's address. nginx adds the address it saw to the end of
    X-Forwarded-For, so the last entry is the one a visitor can't make up.
    Without the header (no proxy, as in local runs) it is REMOTE_ADDR.
    """
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if forwarded:
        last = forwarded.split(',')[-1].strip()
        if last:
            return last
    return request.META.get('REMOTE_ADDR', '') or ''


class LoginRateThrottle(SimpleRateThrottle):
    """Every sign-in request, right or wrong, per address (rate 'login')."""
    scope = 'login'

    def get_cache_key(self, request, view):
        return self.cache_format % {'scope': self.scope, 'ident': client_ip(request)}


def _failure_key(scope, ident):
    # Hashed so emails never sit in the cache as they are.
    digest = hashlib.sha256(str(ident).strip().lower().encode()).hexdigest()
    return f'auth-failures:{scope}:{digest}'


def too_many_failures(scope, ident):
    if not ident:
        return False
    return (cache.get(_failure_key(scope, ident)) or 0) >= FAILURE_LIMIT


def note_failure(scope, ident):
    """Count one wrong try. The window starts at the first one."""
    if not ident:
        return
    key = _failure_key(scope, ident)
    if cache.add(key, 1, FAILURE_WINDOW_SECONDS):
        return
    try:
        cache.incr(key)
    except ValueError:
        # It expired between add() and incr().
        cache.set(key, 1, FAILURE_WINDOW_SECONDS)


def forget_failures(scope, ident):
    if ident:
        cache.delete(_failure_key(scope, ident))
