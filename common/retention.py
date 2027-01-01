"""
Deletes what the privacy page promises we keep no longer than
settings.DATA_RETENTION_MONTHS (12):

- a prayer request, with its Hope Carrier's notes, that many months after it
  was prayed for (status COMPLETED); one never prayed for, that many months
  after it came in;
- a Daily Hope subscriber that many months after they unsubscribed (the stop
  link). Someone who received all 21 days is not an unsubscribe and is kept;
- the receipt picture a giver uploaded, that many months after it came in.
  The gift stays in the donations.

Celery beat runs it once a day (CELERY_BEAT_SCHEDULE); CELERY_IMPORTS loads
this module in the worker. It logs only how many it deleted.

When a request was prayed for: Prayer.completed_at if the model has it,
else updated_at, the last change to the request (marking it prayed for is
normally the last one). completed_at is looked up at run time, so this works
before and after that field is added, and a request completed before it
existed (completed_at blank) falls back to updated_at.
"""

import calendar
import logging

from celery import shared_task
from django.conf import settings
from django.core.exceptions import FieldDoesNotExist
from django.db.models import Q
from django.utils import timezone

from apps.daily_hope.models import HopeJourney
from apps.donations.models import GiftProof
from apps.prayers.models import Prayer, PrayerResponse

logger = logging.getLogger(__name__)


def months_before(moment, months):
    """The same time `months` calendar months earlier (31 March less one month is 28 or 29 February)."""
    year, month = divmod(moment.year * 12 + moment.month - 1 - months, 12)
    month += 1
    day = min(moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


def has_field(model, name):
    try:
        model._meta.get_field(name)
    except FieldDoesNotExist:
        return False
    return True


def old_prayers(cutoff):
    """Requests prayed for before the cutoff, and ones never prayed for that came in before it."""
    if has_field(Prayer, 'completed_at'):
        prayed_before = Q(completed_at__lt=cutoff) | Q(completed_at__isnull=True, updated_at__lt=cutoff)
    else:
        prayed_before = Q(updated_at__lt=cutoff)
    completed = Q(status='COMPLETED')
    return Prayer.objects.filter((completed & prayed_before) | (~completed & Q(created_at__lt=cutoff)))


def old_subscribers(cutoff):
    """
    Daily Hope subscribers who unsubscribed before the cutoff. A stop with
    no date (made some other way) counts from the row's last change.
    """
    return HopeJourney.objects.filter(is_active=False, finished_at__isnull=True).filter(
        Q(unsubscribed_at__lt=cutoff) | Q(unsubscribed_at__isnull=True, updated_at__lt=cutoff)
    )


@shared_task
def delete_old_data():
    months = settings.DATA_RETENTION_MONTHS
    cutoff = months_before(timezone.now(), months)

    _, prayers = old_prayers(cutoff).delete()
    _, subscribers = old_subscribers(cutoff).delete()
    receipts, _ = GiftProof.objects.filter(created_at__lt=cutoff).delete()
    counts = {
        'prayers': prayers.get(Prayer._meta.label, 0),
        'notes': prayers.get(PrayerResponse._meta.label, 0),
        'subscribers': subscribers.get(HopeJourney._meta.label, 0),
        'receipts': receipts,
    }
    logger.info(
        "Deleted data older than %s months: %s prayer requests, %s carrier notes, "
        "%s Daily Hope subscribers, %s gift receipts",
        months, counts['prayers'], counts['notes'], counts['subscribers'], counts['receipts'],
    )
    return counts
