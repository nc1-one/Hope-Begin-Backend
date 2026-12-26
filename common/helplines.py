"""
The crisis line for each country the site covers, for emails.

The site keeps the lines, in src/lib/helplines.ts, and publishes them at
https://hopebegins.today/helplines.json. Each country leads with the
national crisis line its government or health service names, and each
number is checked against the ministry's or the service's own page. This
module never keeps its own list:

- Every 6 hours a Celery task (refresh_helplines) reads the site's file,
  checks its shape, and keeps it in Redis as the last good copy.
- Emails use that copy. If Redis has none (a fresh server, or Redis is
  down), they use common/helplines.json, a copy of the site's file that
  `python manage.py refresh_helplines --snapshot` rewrites. Never edit it by
  hand; change the site's helplines.ts.

An email shows each country's first line and, if there is one, its second,
each with its own number and, where the site lists one, its first other
number (the Philippines' 0917 number, for example).

As on the site, a visitor in a country without lines here gets Find A
Helpline: another country's number is no use there. Only when their phone
didn't say where it is do they get the line of their page language's usual
country (LANGUAGE_COUNTRY).
"""

import json
import logging
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from celery import shared_task
from django.conf import settings

logger = logging.getLogger(__name__)

FIND_A_HELPLINE = 'https://findahelpline.com'
SNAPSHOT = Path(__file__).with_name('helplines.json')
REDIS_KEY = 'hopebegins:helplines'
# How long a process keeps what it read before asking Redis again.
MEMORY_SECONDS = 10 * 60

# What the site sends for a phone in a country it has no lines for (ELSEWHERE
# in its src/lib/detectLocale.ts).
ELSEWHERE = 'ZZ'

# For the team's emails, when there is no country code to show.
NO_COUNTRY = {'': 'not known', ELSEWHERE: 'not on our crisis line list'}

# Whose line to show when the visitor's phone didn't say where it is.
LANGUAGE_COUNTRY = {
    'en': 'PH',
    'tl': 'PH',
    'fr': 'FR',
    'de': 'DE',
    'es': 'MX',
    'ko': 'KR',
}


@dataclass(frozen=True)
class Line:
    name: str
    # (as written, for tel: links)
    numbers: tuple
    all_day: bool


@dataclass(frozen=True)
class CountryHelp:
    emergency: str
    # The line's own name, as the service writes it.
    name: str
    # (as written, for tel: links); a second number is another way to call
    # the same line.
    numbers: tuple
    all_day: bool
    # The country's other line, such as a mental health line.
    second: Line | None = None


def _numbers(line):
    others = line.get('also') or []
    return ((line['number'], line['tel']),) + tuple((o['number'], o['tel']) for o in others[:1])


def parse(data):
    """
    The site's /helplines.json as {country code: CountryHelp}. Raises
    ValueError if anything an email needs is missing, so a broken file is
    never used.
    """
    try:
        help_by_country = {}
        for code, country in data['countries'].items():
            first, *rest = country['lines']
            second = None
            if rest:
                other = rest[0]
                second = Line(str(other['name']), _numbers(other), bool(other['allDay']))
            help_by_country[code.upper()] = CountryHelp(
                emergency=str(country['emergency']),
                name=str(first['name']),
                numbers=_numbers(first),
                all_day=bool(first['allDay']),
                second=second,
            )
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise ValueError(f'helplines.json is not in the expected shape: {error!r}') from error
    missing = set(LANGUAGE_COUNTRY.values()) - set(help_by_country)
    if missing:
        raise ValueError(f'helplines.json has no line for {sorted(missing)}')
    return help_by_country


def _redis():
    url = getattr(settings, 'CELERY_BROKER_URL', '') or ''
    if not url.startswith(('redis://', 'rediss://')):
        return None
    import redis

    return redis.Redis.from_url(url, socket_timeout=1, socket_connect_timeout=1)


def _from_redis():
    try:
        client = _redis()
        raw = client.get(REDIS_KEY) if client else None
        return parse(json.loads(raw)) if raw else None
    except Exception:  # Redis down or a bad copy: fall back, never fail an email.
        logger.warning('Could not read the crisis lines from Redis; using the bundled copy.', exc_info=True)
        return None


def _from_snapshot():
    return parse(json.loads(SNAPSHOT.read_text(encoding='utf-8')))


_memory = {'help': None, 'at': 0.0}


def country_help():
    """The crisis lines by country: the site's, as last read, or the bundled copy."""
    now = time.monotonic()
    if _memory['help'] is None or now - _memory['at'] > MEMORY_SECONDS:
        _memory['help'] = _from_redis() or _from_snapshot()
        _memory['at'] = now
    return _memory['help']


def help_for(country, lang):
    """
    The line for where the visitor is, by the country code from their phone.
    A Korean reader in Manila gets the Philippines' line, an English reader
    in Seoul gets Korea's.

    None when that country has no lines here (the site sends "ZZ" for
    those): the email then points to Find A Helpline. Without a code, the
    line of the page language's usual country.
    """
    lines = country_help()
    if country:
        return lines.get(country.upper())
    return lines[LANGUAGE_COUNTRY.get(lang, 'PH')]


def fetch_from_site():
    """The site's /helplines.json, read and checked. Raises if it can't be used."""
    request = urllib.request.Request(settings.HELPLINES_URL, headers={'User-Agent': 'HopeBegins-backend'})
    with urllib.request.urlopen(request, timeout=15) as response:
        raw = response.read()
    data = json.loads(raw)
    parse(data)
    return data


@shared_task(ignore_result=True)
def refresh_helplines():
    """Keep the site's crisis lines in Redis for every process's emails."""
    if not settings.HELPLINES_URL:
        return
    try:
        data = fetch_from_site()
    except Exception:
        # The last good copy stays in Redis; the next run tries again.
        logger.warning('Could not read the crisis lines from %s.', settings.HELPLINES_URL, exc_info=True)
        return
    client = _redis()
    if client:
        client.set(REDIS_KEY, json.dumps(data, ensure_ascii=False))
    _memory['help'] = None
