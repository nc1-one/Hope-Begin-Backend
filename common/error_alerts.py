"""
Server errors, emailed to the admin team.

config/settings/prod.py hangs AdminTeamEmailHandler on two loggers: an
unhandled error in a request (django.request) and a Celery task that failed
(celery.app.trace). The team lives in the database, so each email goes to
whoever can sign in to the admin panel right now (apps/users/permissions.py
ADMIN_ROLES), not to a fixed ADMINS list. It goes through the site's usual
email backend.

For privacy the email holds only the error type, the first line of its
message with email addresses taken out, the method and path (no query
string), the time and a short traceback of file names and code lines. Never
the request body, POST data, cookies, headers, task arguments or local
variables.

So one fault can't flood the team's inboxes, the same error (its type and
where in the code it happened) is emailed at most once an hour, and at most
MOST_PER_DAY alerts go out a day. Both are counted in the Django cache.

Sending never raises and never logs back into itself: if the email can't go,
a warning goes to the server log and that's all.
"""

import hashlib
import linecache
import logging
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

# The same error is emailed at most once in this many seconds.
REPEAT_SECONDS = 60 * 60
# The most error emails a day (each goes to every admin).
MOST_PER_DAY = 20
# How many of the innermost traceback lines the email shows.
TRACEBACK_FRAMES = 8
# The longest error message the email shows.
MESSAGE_LIMIT = 300

CACHE_PREFIX = 'error-alerts'
EMAIL_ADDRESS = re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+')

_local = threading.local()


class AdminTeamEmailHandler(logging.Handler):
    """Emails an ERROR record to the active admin team. See the module docstring."""

    def __init__(self, level=logging.ERROR):
        super().__init__(level)

    def emit(self, record):
        # Sending an email can log; never let that come back here.
        if getattr(_local, 'busy', False):
            return
        _local.busy = True
        try:
            alert = describe(record)
            if claim(alert['key']):
                send(alert)
        except Exception as exc:
            try:
                logger.warning(
                    "Could not email the admin team about a server error (%s)",
                    type(exc).__name__,
                )
            except Exception:
                pass
        finally:
            _local.busy = False


def describe(record):
    """What the email says about a record, and the key that spots repeats."""
    exc_type, exc_value, tb = record.exc_info or (None, None, None)
    frames = _frames(tb)
    request = getattr(record, 'request', None)
    method = path = task = None
    if request is not None:
        method = _clean(getattr(request, 'method', '') or '', 20)
        path = _clean(getattr(request, 'path', '') or '', 200)
    data = getattr(record, 'data', None)
    if isinstance(data, dict) and data.get('name'):
        # Celery puts the task's name here, next to its arguments; only the
        # name is used.
        task = _clean(str(data['name']), 200)

    if exc_type is not None:
        error = _type_name(exc_type)
        message = _first_line(_safe_str(exc_value))
        where = _location(frames) or f'{record.pathname}:{record.lineno}'
    else:
        status = getattr(record, 'status_code', None)
        error = f'HTTP {status}' if status else 'Error logged'
        message = _first_line(_safe_str(record.getMessage()))
        where = path or task or f'{record.pathname}:{record.lineno}'

    key = hashlib.sha256(f'{error}|{where}'.encode()).hexdigest()[:32]
    return {
        'key': key,
        'error': error,
        'message': message,
        'method': method,
        'path': path,
        'task': task,
        'when': datetime.fromtimestamp(record.created, tz=timezone.utc),
        'frames': frames[-TRACEBACK_FRAMES:],
    }


def claim(key):
    """
    True if this error may be emailed now: not emailed in the last hour, and
    today's limit not reached. Counts it either way.
    """
    from django.core.cache import cache

    if not cache.add(f'{CACHE_PREFIX}:seen:{key}', 1, REPEAT_SECONDS):
        return False
    today = f'{CACHE_PREFIX}:day:{datetime.now(timezone.utc):%Y-%m-%d}'
    cache.add(today, 0, 2 * 24 * 60 * 60)
    try:
        count = cache.incr(today)
    except ValueError:
        # Gone between add and incr.
        cache.set(today, 1, 2 * 24 * 60 * 60)
        count = 1
    if count == MOST_PER_DAY + 1:
        logger.warning(
            "%s server error emails went out today, the most for a day; "
            "later errors today are only in the logs",
            MOST_PER_DAY,
        )
    return count <= MOST_PER_DAY


def admin_team_emails():
    """Everyone who can sign in to the admin panel (see is_admin_team)."""
    from django.contrib.auth import get_user_model

    from apps.users.permissions import ADMIN_ROLES

    return list(
        get_user_model().objects.filter(role__in=ADMIN_ROLES, is_staff=True, is_active=True)
        .exclude(email='')
        .values_list('email', flat=True)
    )


def send(alert):
    from django.conf import settings
    from django.core.mail import EmailMessage

    recipients = admin_team_emails()
    if not recipients:
        logger.warning("A server error happened, but there is no active admin to email")
        return 0
    subject, body = compose(alert)
    sent = 0
    # One email each, so no admin's address is shown to the others.
    for email in recipients:
        try:
            EmailMessage(subject, body, settings.DEFAULT_FROM_EMAIL, [email]).send(fail_silently=False)
            sent += 1
        except Exception as exc:
            logger.warning(
                "Could not email an admin about a server error (%s)", type(exc).__name__
            )
    return sent


def compose(alert):
    utc = alert['when']
    manila = utc.astimezone(ZoneInfo('Asia/Manila'))
    if alert['path']:
        place = f" at {alert['path']}"
    elif alert['task']:
        place = f" in {alert['task'].rsplit('.', 1)[-1]}"
    else:
        place = ''
    subject = _clean(f"HopeBegins server error: {alert['error']}{place}", 180)

    lines = [
        "Hi,",
        "",
        "The HopeBegins server hit an error.",
        "",
        f"Error: {alert['error']}",
        f"Message: {alert['message'] or '(none)'}",
    ]
    if alert['method']:
        lines.append(f"Method: {alert['method']}")
    if alert['path']:
        lines.append(f"Path: {alert['path']}")
    if alert['task']:
        lines.append(f"Celery task: {alert['task']}")
    lines.append(f"Time: {utc:%d %b %Y, %H:%M:%S} UTC ({manila:%H:%M} in Manila)")
    if alert['frames']:
        lines += ["", "Where in the code (innermost last):"]
        for filename, lineno, name, code in alert['frames']:
            lines.append(f'  File "{filename}", line {lineno}, in {name}')
            if code:
                lines.append(f"    {code}")
    lines += [
        "",
        f"The same error is emailed at most once an hour, and no more than "
        f"{MOST_PER_DAY} error emails go out a day. The full details are in "
        "the server logs.",
        "",
        "For privacy, this email leaves out what was sent to the server and "
        "who sent it.",
    ]
    return subject, "\n".join(lines)


def _frames(tb):
    """(file, line, function, code) for each level of a traceback, outermost first.

    Works for real tracebacks and for the copies Celery keeps. Only names
    and code lines: never local variables.
    """
    frames = []
    seen = 0
    while tb is not None and seen < 200:
        seen += 1
        try:
            code = tb.tb_frame.f_code
            filename, name, lineno = code.co_filename, code.co_name, tb.tb_lineno
            line = linecache.getline(filename, lineno).strip() if lineno and lineno > 0 else ''
            frames.append((_short_path(filename), lineno, name, _clean(line, 200)))
        except Exception:
            pass
        tb = getattr(tb, 'tb_next', None)
    return frames


def _location(frames):
    """Where it happened: the innermost line in our own code, else the innermost line."""
    for filename, lineno, name, _ in reversed(frames):
        if not filename.startswith(('/', '<', '...')) and 'site-packages' not in filename:
            return f'{filename}:{lineno}'
    if frames:
        filename, lineno, name, _ = frames[-1]
        return f'{filename}:{lineno}'
    return None


def _short_path(filename):
    """A path inside the project, relative to it; a library's path from its package."""
    try:
        from django.conf import settings

        base = Path(settings.BASE_DIR).resolve()
        path = Path(filename).resolve()
        if 'site-packages' not in path.parts and path.is_relative_to(base):
            return str(path.relative_to(base))
    except Exception:
        pass
    if 'site-packages' in filename:
        return 'site-packages' + filename.split('site-packages', 1)[1]
    return filename


def _type_name(exc_type):
    module = getattr(exc_type, '__module__', '') or ''
    name = getattr(exc_type, '__qualname__', None) or getattr(exc_type, '__name__', 'Error')
    return name if module in ('builtins', '') else f'{module}.{name}'


def _safe_str(value):
    try:
        return str(value)
    except Exception:
        return ''


def _first_line(text):
    """The first line only (database errors put the row's values on the next ones), without email addresses."""
    first = next((line for line in text.splitlines() if line.strip()), '')
    return _clean(first, MESSAGE_LIMIT)


def _clean(text, limit):
    text = EMAIL_ADDRESS.sub('[email]', ' '.join(str(text).split()))
    return text if len(text) <= limit else text[: limit - 3] + '...'
