import importlib
import time
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest import mock, skipUnless

from celery.schedules import crontab
from django.apps import apps as django_apps
from django.conf import settings
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.daily_hope.models import HopeJourney
from apps.prayers.models import Prayer, PrayerResponse
from common.retention import delete_old_data, has_field, months_before

# Frozen "now" for every test here: 11 December 2026, 02:30 UTC, when the
# daily job runs. Twelve months back is 11 December 2025, 02:30 UTC.
NOW = datetime(2026, 12, 11, 2, 30, tzinfo=dt_timezone.utc)
CUTOFF = datetime(2025, 12, 11, 2, 30, tzinfo=dt_timezone.utc)
MINUTE = timedelta(minutes=1)


class MonthsBeforeTests(SimpleTestCase):
    def test_calendar_months(self):
        self.assertEqual(months_before(NOW, 12), CUTOFF)
        self.assertEqual(months_before(NOW, 13), datetime(2025, 11, 11, 2, 30, tzinfo=dt_timezone.utc))
        self.assertEqual(months_before(NOW, 0), NOW)

    def test_short_months(self):
        march_31 = datetime(2026, 3, 31, 12, 0, tzinfo=dt_timezone.utc)
        self.assertEqual(months_before(march_31, 1), datetime(2026, 2, 28, 12, 0, tzinfo=dt_timezone.utc))
        # Into a leap year's February.
        self.assertEqual(
            months_before(datetime(2025, 3, 31, tzinfo=dt_timezone.utc), 13),
            datetime(2024, 2, 29, tzinfo=dt_timezone.utc),
        )


class FrozenTimeTestCase(TestCase):
    def setUp(self):
        patcher = mock.patch('django.utils.timezone.now', return_value=NOW)
        patcher.start()
        self.addCleanup(patcher.stop)
        # The "a Hope Carrier prayed for you" email that goes when a request
        # is created as COMPLETED.
        emails = mock.patch('apps.prayers.signals.send_prayer_encouragement_email')
        emails.start()
        self.addCleanup(emails.stop)


def make_prayer(status, came_in, prayed_for=None, notes=0):
    """A request that came in at came_in and, if COMPLETED, was prayed for at prayed_for."""
    prayer = Prayer.objects.create(
        title='Ana', email='ana@example.com', content='Please pray for my mom.', status=status,
    )
    for _ in range(notes):
        PrayerResponse.objects.create(prayer=prayer, content='Praying for you.')
    # update() leaves the auto dates alone. Before completed_at exists, the
    # last change stands for when it was prayed for; after, both are set.
    dates = {'created_at': came_in, 'updated_at': prayed_for or came_in}
    if has_field(Prayer, 'completed_at'):
        dates['completed_at'] = prayed_for if status == 'COMPLETED' else None
    Prayer.objects.filter(pk=prayer.pk).update(**dates)
    return prayer.pk


def make_subscriber(email, *, active=False, stopped=None, finished=None, changed):
    subscriber = HopeJourney.objects.create(first_name='Jun', email=email)
    HopeJourney.objects.filter(pk=subscriber.pk).update(
        is_active=active, unsubscribed_at=stopped, finished_at=finished,
        created_at=changed - timedelta(days=30), updated_at=changed,
    )
    return subscriber.pk


class PrayerRetentionTests(FrozenTimeTestCase):
    def test_prayed_for_more_than_twelve_months_ago(self):
        old = make_prayer('COMPLETED', came_in=CUTOFF - timedelta(days=40), prayed_for=CUTOFF - MINUTE, notes=2)
        recent = make_prayer('COMPLETED', came_in=CUTOFF - timedelta(days=400), prayed_for=CUTOFF + MINUTE, notes=1)

        counts = delete_old_data()

        self.assertEqual(counts['prayers'], 1)
        self.assertEqual(counts['notes'], 2)
        self.assertFalse(Prayer.objects.filter(pk=old).exists())
        self.assertFalse(PrayerResponse.objects.filter(prayer_id=old).exists())
        # Came in long ago but prayed for within the year: kept, with its note.
        self.assertTrue(Prayer.objects.filter(pk=recent).exists())
        self.assertEqual(PrayerResponse.objects.filter(prayer_id=recent).count(), 1)

    def test_never_prayed_for_counts_from_when_it_came_in(self):
        old = [make_prayer(status, came_in=CUTOFF - MINUTE) for status in ('NEW', 'ASSIGNED', 'ON_PROGRESS')]
        recent = make_prayer('NEW', came_in=CUTOFF + MINUTE)

        self.assertEqual(delete_old_data()['prayers'], 3)
        self.assertFalse(Prayer.objects.filter(pk__in=old).exists())
        self.assertTrue(Prayer.objects.filter(pk=recent).exists())

    def test_the_period_is_one_setting(self):
        pk = make_prayer('NEW', came_in=NOW - timedelta(days=100))
        with self.settings(DATA_RETENTION_MONTHS=3):
            delete_old_data()
        self.assertFalse(Prayer.objects.filter(pk=pk).exists())

    @skipUnless(has_field(Prayer, 'completed_at'), 'Prayer.completed_at comes with the prayer follow-through PR')
    def test_completed_at_is_used_once_it_exists(self):
        # Prayed for within the year, edited since: kept.
        recent = make_prayer('COMPLETED', came_in=CUTOFF - timedelta(days=40), prayed_for=CUTOFF + MINUTE)
        # Prayed for long ago, edited within the year: deleted.
        old = make_prayer('COMPLETED', came_in=CUTOFF - timedelta(days=40), prayed_for=CUTOFF - MINUTE)
        Prayer.objects.filter(pk=old).update(updated_at=NOW - timedelta(days=2))
        # Completed before completed_at existed: falls back to updated_at.
        before_field = make_prayer('COMPLETED', came_in=CUTOFF - timedelta(days=40), prayed_for=CUTOFF - MINUTE)
        Prayer.objects.filter(pk=before_field).update(completed_at=None)

        delete_old_data()

        self.assertTrue(Prayer.objects.filter(pk=recent).exists())
        self.assertFalse(Prayer.objects.filter(pk__in=[old, before_field]).exists())


class DailyHopeRetentionTests(FrozenTimeTestCase):
    def test_unsubscribed_more_than_twelve_months_ago(self):
        old = make_subscriber('old@example.com', stopped=CUTOFF - MINUTE, changed=CUTOFF - MINUTE)
        # The row changed long ago, but they stopped within the year.
        recent = make_subscriber('recent@example.com', stopped=CUTOFF + MINUTE, changed=CUTOFF - timedelta(days=90))
        # Stopped before unsubscribed_at was kept: counts from the last change.
        undated = make_subscriber('undated@example.com', changed=CUTOFF - MINUTE)
        # Received all 21 days: not an unsubscribe.
        finished = make_subscriber('finished@example.com', finished=CUTOFF - timedelta(days=90), changed=CUTOFF - timedelta(days=90))
        active = make_subscriber('active@example.com', active=True, changed=CUTOFF - timedelta(days=90))

        self.assertEqual(delete_old_data()['subscribers'], 2)

        self.assertEqual(
            set(HopeJourney.objects.values_list('pk', flat=True)), {recent, finished, active}
        )
        self.assertFalse(HopeJourney.objects.filter(pk__in=[old, undated]).exists())

    def test_logs_counts_only(self):
        make_prayer('NEW', came_in=CUTOFF - MINUTE)
        make_subscriber('old@example.com', stopped=CUTOFF - MINUTE, changed=CUTOFF - MINUTE)

        with self.assertLogs('common.retention', 'INFO') as logs:
            delete_old_data()

        self.assertEqual(len(logs.output), 1)
        self.assertIn('1 prayer requests, 0 carrier notes, 1 Daily Hope subscribers', logs.output[0])
        for private in ('example.com', 'Ana', 'Jun', 'pray for my mom'):
            self.assertNotIn(private, logs.output[0])


class UnsubscribedAtTests(FrozenTimeTestCase):
    def test_the_stop_link_dates_the_unsubscribe(self):
        subscriber = HopeJourney.objects.create(first_name='Ana', email='ana@example.com', lang='es')
        self.client.post(reverse('daily-hope-stop', args=[subscriber.id]))
        subscriber.refresh_from_db()
        self.assertFalse(subscriber.is_active)
        self.assertEqual(subscriber.unsubscribed_at, NOW)

    @mock.patch('apps.daily_hope.tasks.send_welcome_and_day_one.delay')
    def test_signing_up_again_clears_it(self, delay):
        HopeJourney.objects.create(
            first_name='Ana', email='ana@example.com', current_day=9, is_active=False,
            unsubscribed_at=NOW - timedelta(days=200),
        )
        response = self.client.post(
            reverse('hope-journey-list'),
            {'first_name': 'Ana', 'email': 'ana@example.com', 'lang': 'fr',
             'start_time': int((time.time() - 10) * 1000)},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 201, response.content)
        subscriber = HopeJourney.objects.get()
        self.assertTrue(subscriber.is_active)
        self.assertIsNone(subscriber.unsubscribed_at)

    def test_migration_dates_earlier_stops_from_their_last_change(self):
        migration = importlib.import_module('apps.daily_hope.migrations.0008_hopejourney_unsubscribed_at')
        last_change = NOW - timedelta(days=50)
        stopped = make_subscriber('stopped@example.com', changed=last_change)
        finished = make_subscriber('finished@example.com', finished=last_change, changed=last_change)
        active = make_subscriber('active@example.com', active=True, changed=last_change)

        migration.date_earlier_stops(django_apps, None)

        dates = dict(HopeJourney.objects.values_list('pk', 'unsubscribed_at'))
        self.assertEqual(dates, {stopped: last_change, finished: None, active: None})
        # updated_at is left as it was.
        self.assertEqual(HopeJourney.objects.get(pk=stopped).updated_at, last_change)


class ScheduleTests(SimpleTestCase):
    def test_runs_daily_in_the_worker(self):
        entry = next(
            e for e in settings.CELERY_BEAT_SCHEDULE.values() if e['task'] == delete_old_data.name
        )
        self.assertEqual(delete_old_data.name, 'common.retention.delete_old_data')
        self.assertIsInstance(entry['schedule'], crontab)
        self.assertEqual(entry['schedule'].hour, {2})
        self.assertEqual(entry['schedule'].minute, {30})
        self.assertIn('common.retention', settings.CELERY_IMPORTS)
        self.assertEqual(settings.DATA_RETENTION_MONTHS, 12)
