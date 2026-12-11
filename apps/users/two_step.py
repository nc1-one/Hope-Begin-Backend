"""
Two-step sign-in for the admin team: a 6-digit code from an authenticator app
(TOTP) after the password, or a one-time recovery code.

Who it is for: everyone on the admin team (see permissions.ADMIN_ROLES) and
anyone else who can open Django admin. Hope Carriers are never asked.
Setting ADMIN_TWO_STEP_REQUIRED turns it from optional into required.
"""
import hashlib
import hmac
import re
import secrets
from datetime import timedelta

import pyotp
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from .models import TwoStepDevice, TwoStepRecoveryCode
from .permissions import ADMIN_ROLES
from .throttles import FAILURE_LIMIT, FAILURE_WINDOW_SECONDS

ISSUER = 'HopeBegins'
RECOVERY_CODE_COUNT = 8
# No 0/o, 1/l/i, so a code copied by hand reads back the same.
RECOVERY_ALPHABET = 'abcdefghjkmnpqrstuvwxyz23456789'
RECOVERY_CODE_LENGTH = 12
# One 30-second step either side: a phone clock up to 30 seconds off still works.
DRIFT_STEPS = 1

TICKET_SALT = 'apps.users.two_step.ticket'
CODE_TICKET_MAX_AGE = 5 * 60
# Long enough to install an authenticator app and add the account.
SETUP_TICKET_MAX_AGE = 15 * 60

CODE = 'code'
SETUP = 'setup'


class TwoStepLocked(Exception):
    """Too many wrong codes for this account; wait for the window to pass."""


class TwoStepAlreadyOn(Exception):
    pass


def _now():
    return timezone.now()


# ── Who it applies to ──

def two_step_applies(user):
    """The admin team and anyone who can reach Django admin. Never carriers."""
    if not (user and user.is_authenticated and user.is_active):
        return False
    role = getattr(user, 'role', None)
    if role == 'carrier':
        return False
    return role in ADMIN_ROLES or user.is_staff or user.is_superuser


def is_required():
    return bool(getattr(settings, 'ADMIN_TWO_STEP_REQUIRED', False))


def confirmed_device(user):
    return TwoStepDevice.objects.filter(user=user, confirmed_at__isnull=False).first()


def has_two_step(user):
    return TwoStepDevice.objects.filter(user=user, confirmed_at__isnull=False).exists()


def setup_required(user):
    return is_required() and two_step_applies(user) and not has_two_step(user)


def recovery_codes_left(device):
    return device.recovery_codes.filter(used_at__isnull=True).count()


# ── The short-lived ticket between the password and the code ──

def _password_fingerprint(user):
    # Changes with the password, so a ticket dies with the password it proved.
    return salted_hmac('apps.users.two_step.fingerprint', user.password).hexdigest()[:24]


def make_ticket(user, purpose):
    """
    A signed note that this person just typed the right password. It is not a
    sign-in token: no API accepts it except the second step or the setup.
    """
    return signing.dumps(
        {'u': str(user.pk), 'p': purpose, 'f': _password_fingerprint(user)},
        salt=TICKET_SALT,
    )


def read_ticket(value, purpose):
    """The user the ticket is for, or None if it is wrong, old or for another step."""
    if not value or not isinstance(value, str):
        return None
    max_age = CODE_TICKET_MAX_AGE if purpose == CODE else SETUP_TICKET_MAX_AGE
    try:
        data = signing.loads(value, salt=TICKET_SALT, max_age=max_age)
    except signing.BadSignature:
        return None
    if not isinstance(data, dict) or data.get('p') != purpose:
        return None
    user = get_user_model().objects.filter(pk=data.get('u'), is_active=True).first()
    if user is None or not constant_time_compare(str(data.get('f', '')), _password_fingerprint(user)):
        return None
    return user


def ticket_max_age(purpose):
    return CODE_TICKET_MAX_AGE if purpose == CODE else SETUP_TICKET_MAX_AGE


# ── Setting it up ──

def start_setup(user):
    """
    Make a new secret and return it with its otpauth:// link. This is the only
    time the secret leaves the server. Starting again replaces it.
    """
    secret = pyotp.random_base32()
    with transaction.atomic():
        device, created = TwoStepDevice.objects.select_for_update().get_or_create(
            user=user, defaults={'secret': secret},
        )
        if device.is_on:
            raise TwoStepAlreadyOn()
        if not created:
            device.secret = secret
            device.last_used_step = None
            device.save(update_fields=['secret', 'last_used_step'])
        device.recovery_codes.all().delete()
    uri = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name=ISSUER)
    return secret, uri


def confirm_setup(user, code):
    """
    Turn two-step on once the first code from the app matches. Returns the new
    recovery codes, or None if the code didn't match or setup wasn't started.
    Raises TwoStepLocked after too many wrong codes.
    """
    device = TwoStepDevice.objects.filter(user=user, confirmed_at__isnull=True).first()
    if device is None:
        return None
    if _check(device.pk, code, allow_recovery=False) is None:
        return None
    TwoStepDevice.objects.filter(pk=device.pk).update(confirmed_at=_now())
    return _new_recovery_codes(device)


def turn_off(user):
    """Remove two-step for this person, recovery codes included."""
    TwoStepDevice.objects.filter(user=user).delete()


# ── Checking a code ──

def verify(user, code):
    """
    Check a 6-digit code or a recovery code for someone who has two-step on.
    Returns 'totp' or 'recovery' on success, None on a wrong code.
    Raises TwoStepLocked after too many wrong codes in the window.
    """
    device = confirmed_device(user)
    if device is None:
        return None
    return _check(device.pk, code, allow_recovery=True)


def _check(device_pk, code, allow_recovery):
    code = _normalize(code)
    now = _now()
    with transaction.atomic():
        device = TwoStepDevice.objects.select_for_update().get(pk=device_pk)
        window_open = (
            device.failed_window_start is not None
            and now < device.failed_window_start + timedelta(seconds=FAILURE_WINDOW_SECONDS)
        )
        if window_open and device.failed_attempts >= FAILURE_LIMIT:
            raise TwoStepLocked()
        if not code:
            # Nothing typed yet: not a wrong try.
            return None

        method = None
        step = _match_totp(device, code, now)
        if step is not None:
            device.last_used_step = step
            method = 'totp'
        elif allow_recovery and _use_recovery_code(device, code, now):
            method = 'recovery'

        if method:
            device.failed_attempts = 0
            device.failed_window_start = None
        elif window_open:
            device.failed_attempts += 1
        else:
            device.failed_attempts = 1
            device.failed_window_start = now
        device.save(update_fields=['last_used_step', 'failed_attempts', 'failed_window_start'])
        return method


def _normalize(code):
    return re.sub(r'[\s-]', '', str(code or '')).lower()[:64]


def _match_totp(device, code, now):
    """The time step the code belongs to, if it is current and not used before."""
    if not re.fullmatch(r'\d{6}', code):
        return None
    totp = pyotp.TOTP(device.secret)
    current = totp.timecode(now)
    for offset in range(-DRIFT_STEPS, DRIFT_STEPS + 1):
        if hmac.compare_digest(totp.at(now, counter_offset=offset), code):
            step = current + offset
            if device.last_used_step is not None and step <= device.last_used_step:
                return None
            return step
    return None


# ── Recovery codes ──

def _hash_recovery_code(code):
    return hashlib.sha256(_normalize(code).encode()).hexdigest()


def _new_recovery_codes(device):
    codes = []
    for _ in range(RECOVERY_CODE_COUNT):
        raw = ''.join(secrets.choice(RECOVERY_ALPHABET) for _ in range(RECOVERY_CODE_LENGTH))
        codes.append('-'.join(raw[i:i + 4] for i in range(0, RECOVERY_CODE_LENGTH, 4)))
    device.recovery_codes.all().delete()
    TwoStepRecoveryCode.objects.bulk_create(
        TwoStepRecoveryCode(device=device, code_hash=_hash_recovery_code(code)) for code in codes
    )
    return codes


def _use_recovery_code(device, code, now):
    if len(code) != RECOVERY_CODE_LENGTH:
        return False
    # The update only matches an unused code, so two requests can't both use it.
    return TwoStepRecoveryCode.objects.filter(
        device=device, code_hash=_hash_recovery_code(code), used_at__isnull=True,
    ).update(used_at=now) == 1
