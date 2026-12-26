"""
Reminders while a prayer request waits. The email that answers a request
promises a Hope Carrier will pray within settings.PRAYER_PROMISE_HOURS. At
half that time its carrier is reminded, once; when the whole time has
passed, the admin team is told, once. Celery beat runs this every 15
minutes (CELERY_BEAT_SCHEDULE).

For privacy the emails never hold the request, the name or the email of the
person who asked.
"""

import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from apps.users.tasks import URGENT_LANGUAGE_NAMES, admin_team_emails
from common.helplines import NO_COUNTRY
from common.utils import send_notification_email

from .models import Prayer

logger = logging.getLogger(__name__)

# Not prayed for yet.
WAITING = ('NEW', 'ASSIGNED', 'ON_PROGRESS')

# A carrier given a request late is not reminded within an hour of the email
# that gave it to them.
CARRIER_GRACE = timedelta(hours=1)

# The most requests the team's email lists one by one.
MOST_LISTED = 20


def hours(n):
    return f"{n} hour" if n == 1 else f"{n} hours"


def hours_waiting(prayer, now):
    return int((now - prayer.created_at).total_seconds() // 3600)


@shared_task
def remind_about_waiting_prayers():
    now = timezone.now()
    promise = timedelta(hours=settings.PRAYER_PROMISE_HOURS)
    carriers = remind_carriers(now, promise / 2)
    requests = tell_the_team(now, promise)
    return f"Reminded {carriers} carriers; told the team about {requests} requests"


def claim(prayers, field, now):
    """
    The requests not reminded yet, marked as reminded now. Marked before the
    email goes, so two runs at once can't both send it.
    """
    return [
        prayer for prayer in prayers
        if Prayer.objects.filter(pk=prayer.pk, **{f'{field}__isnull': True}).update(**{field: now})
    ]


def unclaim(prayers, field, now):
    """The email didn't go: the next run tries again."""
    Prayer.objects.filter(pk__in=[p.pk for p in prayers], **{field: now}).update(**{field: None})


def remind_carriers(now, half):
    """One email to each carrier with requests waiting half the promise."""
    due = (
        Prayer.objects.filter(
            status__in=('ASSIGNED', 'ON_PROGRESS'),
            assigned_to__is_active=True,
            carrier_reminded_at__isnull=True,
            created_at__lte=now - half,
        )
        .exclude(assigned_to__email='')
        .filter(Q(assigned_at__isnull=True) | Q(assigned_at__lte=now - CARRIER_GRACE))
        .select_related('assigned_to')
        .order_by('created_at')
    )
    by_carrier = {}
    for prayer in claim(due, 'carrier_reminded_at', now):
        by_carrier.setdefault(prayer.assigned_to.email, []).append(prayer)

    sent = 0
    for email, prayers in by_carrier.items():
        subject, message = carrier_reminder(prayers, now)
        try:
            send_notification_email(subject, message, [email], path="/login/carrier")
            sent += 1
        except Exception:
            logger.exception("Could not send a waiting-prayer reminder to a carrier")
            unclaim(prayers, 'carrier_reminded_at', now)
    return sent


def carrier_reminder(prayers, now):
    promise = hours(settings.PRAYER_PROMISE_HOURS)
    oldest = hours(max(hours_waiting(p, now) for p in prayers))
    if len(prayers) == 1:
        subject = "A prayer request is waiting for you"
        waiting = f"A prayer request assigned to you has waited {oldest}."
        pray = "Please log in to your dashboard to pray for it:"
    else:
        subject = f"{len(prayers)} prayer requests are waiting for you"
        waiting = (
            f"{len(prayers)} prayer requests assigned to you are still waiting. "
            f"The oldest has waited {oldest}."
        )
        pray = "Please log in to your dashboard to pray for them:"
    message = (
        "Hi,\n\n"
        f"{waiting} We tell everyone who asks for prayer that a Hope Carrier "
        f"will pray for them within {promise}.\n\n"
        f"{pray}\n"
        f"{settings.FRONTEND_URL}/login/carrier\n\n"
        "Thank you for praying."
    )
    return subject, message


def tell_the_team(now, promise):
    """One email to each admin listing the requests just past the promise."""
    due = (
        Prayer.objects.filter(
            status__in=WAITING,
            team_reminded_at__isnull=True,
            created_at__lte=now - promise,
        )
        .select_related('assigned_to')
        .order_by('created_at')
    )
    prayers = claim(due, 'team_reminded_at', now)
    if not prayers:
        return 0
    recipients = admin_team_emails()
    if not recipients:
        logger.warning("Prayer requests waited past the promise, but there is no active admin to tell")
        return 0

    subject, message = team_reminder(prayers, now)
    sent = 0
    # One email each, so no admin's address is shown to the others.
    for email in recipients:
        try:
            send_notification_email(
                subject,
                message,
                [email],
                path="/admin/manage-prayers",
                button_label="Open prayer requests",
            )
            sent += 1
        except Exception:
            logger.exception("Could not send the waiting-prayers email to an admin")
    if not sent:
        unclaim(prayers, 'team_reminded_at', now)
        return 0
    return len(prayers)


def team_reminder(prayers, now):
    promise = hours(settings.PRAYER_PROMISE_HOURS)
    if len(prayers) == 1:
        subject = f"A prayer request has waited longer than {promise}"
        intro = f"A prayer request has waited longer than the {promise} we promise:"
    else:
        subject = f"{len(prayers)} prayer requests have waited longer than {promise}"
        intro = f"{len(prayers)} prayer requests have waited longer than the {promise} we promise:"
    # Newest first: the ones that just passed the promise.
    newest = sorted(prayers, key=lambda p: p.created_at, reverse=True)
    lines = "\n".join(f"- {waiting_line(prayer, now)}" for prayer in newest[:MOST_LISTED])
    if len(newest) > MOST_LISTED:
        lines += f"\n- And {len(newest) - MOST_LISTED} more, waiting longer"
    message = (
        "Hi,\n\n"
        f"{intro}\n\n"
        f"{lines}\n\n"
        "Please open the prayer requests in the admin panel to assign them or "
        "check in with their Hope Carrier.\n\n"
        "For their privacy, this email leaves out the requests and who sent them."
    )
    return subject, message


def waiting_line(prayer, now):
    """How long, its language and country, and where it is: never the request."""
    carrier = prayer.assigned_to.email if prayer.assigned_to else None
    if prayer.status == 'NEW' or not carrier:
        where = "not assigned yet"
    elif prayer.status == 'ON_PROGRESS':
        where = f"{carrier} started praying"
    else:
        where = f"assigned to {carrier}, not started"
    country = prayer.country
    parts = [
        f"Waited {hours(hours_waiting(prayer, now))}",
        URGENT_LANGUAGE_NAMES.get(prayer.lang, prayer.lang),
        f"country {NO_COUNTRY[country]}" if country in NO_COUNTRY else country,
        where,
    ]
    if prayer.is_urgent:
        parts.append("urgent")
    return ", ".join(parts)
