import importlib
import logging
import sys
import time
from unittest import mock

from celery import shared_task
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import path

from common import error_alerts
from common.error_alerts import MOST_PER_DAY, AdminTeamEmailHandler

User = get_user_model()


# The kind of message a database error can carry: an address on the first
# line, the row's values on the next.
ROW_VALUES = 'DETAIL: Key (content)=({})'


def broken_view(request):
    message = f"No match for {request.POST.get('email')}\n" + ROW_VALUES.format(request.POST.get('content'))
    raise RuntimeError(message)


urlpatterns = [path('broken/', broken_view)]


@shared_task
def broken_task(email, prayer):
    raise ValueError(f'Could not send to {email}')


def make_admin(email, role='admin', **extra):
    return User.objects.create_user(
        username=email, email=email, password='not-a-real-password-1',
        role=role, is_staff=True, **extra,
    )


def error_record(exc_type=ValueError, message='boom'):
    """A record for an error raised at one place in this file."""
    try:
        raise exc_type(message)
    except Exception:
        return logging.LogRecord(
            'celery.app.trace', logging.ERROR, __file__, 1, 'failed', (), sys.exc_info()
        )


class HandlerTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        make_admin('lead@hopebegins.today')
        make_admin('helper@hopebegins.today', role='staff')
        make_admin('gone@hopebegins.today', is_active=False)
        User.objects.create_user(
            username='carrier@example.com', email='carrier@example.com',
            password='not-a-real-password-1', role='carrier',
        )
        self.handler = AdminTeamEmailHandler()


@override_settings(ROOT_URLCONF='common.test_error_alerts')
class RequestErrorTests(HandlerTestCase):
    def setUp(self):
        super().setUp()
        request_logger = logging.getLogger('django.request')
        request_logger.addHandler(self.handler)
        self.addCleanup(request_logger.removeHandler, self.handler)
        self.client.raise_request_exception = False

    def test_emails_each_active_admin_without_the_request_data(self):
        self.client.cookies['sessionid'] = 'secret-session-cookie'
        response = self.client.post(
            '/broken/?email=ben@example.com&token=secret-query',
            {'content': 'please pray for my son', 'email': 'ben@example.com'},
            HTTP_AUTHORIZATION='Bearer secret-auth-token',
            HTTP_X_FORWARDED_FOR='203.0.113.9',
        )
        self.assertEqual(response.status_code, 500)

        self.assertEqual(
            sorted(m.to[0] for m in mail.outbox),
            ['helper@hopebegins.today', 'lead@hopebegins.today'],
        )
        for message in mail.outbox:
            self.assertEqual(len(message.to), 1)
        email = mail.outbox[0]
        self.assertIn('RuntimeError', email.subject)
        self.assertIn('/broken/', email.subject)
        self.assertIn('Error: RuntimeError', email.body)
        self.assertIn('Message: No match for [email]', email.body)
        self.assertIn('Method: POST', email.body)
        self.assertIn('Path: /broken/', email.body)
        self.assertIn('UTC', email.body)
        self.assertIn('common/test_error_alerts.py', email.body)
        self.assertIn('in broken_view', email.body)
        everything = email.subject + email.body
        for private in (
            'ana@example.com', 'ben@example.com', 'please pray', 'DETAIL',
            'secret-session-cookie', 'secret-query', 'secret-auth-token', '203.0.113.9',
            'sessionid', 'Bearer',
        ):
            self.assertNotIn(private, everything)

    def test_the_same_error_goes_once_an_hour(self):
        for _ in range(3):
            self.client.get('/broken/')
        self.assertEqual(len(mail.outbox), 2)  # one alert, to each of the two admins

        with mock.patch('time.time', return_value=time.time() + 60 * 60 + 1):
            self.client.get('/broken/')
        self.assertEqual(len(mail.outbox), 4)


class RepeatAndDailyLimitTests(HandlerTestCase):
    def test_a_different_error_still_goes(self):
        self.handler.emit(error_record(ValueError))
        self.handler.emit(error_record(ValueError, 'other words, same place'))
        self.handler.emit(error_record(KeyError))
        self.assertEqual(len(mail.outbox), 4)  # ValueError and KeyError, two admins each

    def test_at_most_twenty_a_day(self):
        errors = [type(f'Error{n}', (Exception,), {}) for n in range(MOST_PER_DAY + 5)]
        with self.assertLogs('common.error_alerts', 'WARNING') as logs:
            for exc_type in errors:
                self.handler.emit(error_record(exc_type))
        self.assertEqual(len(mail.outbox), MOST_PER_DAY * 2)
        self.assertEqual(len(logs.records), 1)
        self.assertIn('the most for a day', logs.output[0])


class CeleryTaskErrorTests(HandlerTestCase):
    def test_a_failed_task_names_the_task_not_its_arguments(self):
        trace_logger = logging.getLogger('celery.app.trace')
        trace_logger.addHandler(self.handler)
        self.addCleanup(trace_logger.removeHandler, self.handler)

        result = broken_task.apply(args=['ana@example.com', 'please pray for my son'], throw=False)

        self.assertEqual(result.state, 'FAILURE')
        self.assertEqual(len(mail.outbox), 2)
        email = mail.outbox[0]
        self.assertIn('Error: ValueError', email.body)
        self.assertIn('Message: Could not send to [email]', email.body)
        self.assertIn('Celery task: common.test_error_alerts.broken_task', email.body)
        self.assertIn('in broken_task', email.body)
        self.assertNotIn('ana@example.com', email.subject + email.body)
        self.assertNotIn('please pray', email.subject + email.body)


class NeverRaisesTests(HandlerTestCase):
    def test_a_failed_send_is_only_logged(self):
        with mock.patch('django.core.mail.EmailMessage.send', side_effect=OSError('SMTP down')), \
                self.assertLogs('common.error_alerts', 'WARNING') as logs:
            self.handler.emit(error_record())
        self.assertEqual(len(mail.outbox), 0)
        self.assertIn('OSError', logs.output[0])

    def test_a_database_outage_is_only_logged(self):
        with mock.patch.object(error_alerts, 'admin_team_emails', side_effect=RuntimeError('db down')), \
                self.assertLogs('common.error_alerts', 'WARNING'):
            self.handler.emit(error_record())
        self.assertEqual(len(mail.outbox), 0)

    def test_an_error_while_sending_does_not_loop(self):
        root = logging.getLogger()
        root.addHandler(self.handler)
        self.addCleanup(root.removeHandler, self.handler)

        def send_and_log(*args, **kwargs):
            logging.getLogger('somewhere.else').error('failed while sending', exc_info=True)
            return 1

        with mock.patch('django.core.mail.EmailMessage.send', side_effect=send_and_log) as send:
            self.handler.emit(error_record())
        self.assertEqual(send.call_count, 2)

    def test_no_admins(self):
        User.objects.filter(is_staff=True).delete()
        with self.assertLogs('common.error_alerts', 'WARNING'):
            self.handler.emit(error_record())
        self.assertEqual(len(mail.outbox), 0)


class ProductionSettingsTests(TestCase):
    def test_request_and_task_errors_go_to_the_team(self):
        with mock.patch.object(logging.getLogger('django'), 'critical'):
            prod = importlib.import_module('config.settings.prod')
        handler = prod.LOGGING['handlers']['admin_team_email']
        self.assertEqual(handler['class'], 'common.error_alerts.AdminTeamEmailHandler')
        self.assertEqual(handler['level'], 'ERROR')
        for name in ('django.request', 'celery.app.trace'):
            self.assertEqual(prod.LOGGING['loggers'][name]['handlers'], ['admin_team_email'])
            self.assertNotIn('level', prod.LOGGING['loggers'][name])
        self.assertFalse(prod.LOGGING['disable_existing_loggers'])
