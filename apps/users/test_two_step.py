from datetime import datetime, timedelta, timezone as dt_timezone
from unittest import mock

import pyotp
from django.contrib.auth import get_user_model
from django.core import signing
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from . import two_step
from .models import TwoStepDevice, TwoStepRecoveryCode

User = get_user_model()

PASSWORD = 'not-a-real-password-1'
# A fixed moment in the middle of a 30-second step, so tests never straddle one.
NOW = datetime(2026, 12, 1, 12, 0, 15, tzinfo=dt_timezone.utc)


def make_user(email, role, **extra):
    defaults = {
        'username': email,
        'email': email,
        'password': PASSWORD,
        'role': role,
        'is_approved': True,
        'is_staff': role in ('admin', 'staff'),
    }
    defaults.update(extra)
    return User.objects.create_user(**defaults)


def code_at(secret, moment):
    return pyotp.TOTP(secret).at(moment)


class TwoStepTestCase(APITestCase):
    login_url = reverse('token_obtain_pair')
    code_url = reverse('two_step_login')
    status_url = reverse('two_step_status')
    setup_url = reverse('two_step_setup')
    confirm_url = reverse('two_step_confirm')
    disable_url = reverse('two_step_disable')

    def setUp(self):
        cache.clear()
        self.now = NOW
        patcher = mock.patch('apps.users.two_step._now', side_effect=lambda: self.now)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.admin = make_user('owner@example.com', 'admin')
        self.staff = make_user('staff@example.com', 'staff')
        self.carrier = make_user('carrier@example.com', 'carrier', is_staff=False)

    def sign_in(self, user):
        token = RefreshToken.for_user(user).access_token
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')

    def turn_on(self, user):
        """Set up two-step through the API; returns (secret, recovery codes)."""
        self.sign_in(user)
        secret = self.client.post(self.setup_url).data['secret']
        response = self.client.post(self.confirm_url, {'code': code_at(secret, self.now)}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.client.credentials()
        # The next code must be a later one: each code works once.
        self.now += timedelta(seconds=30)
        return secret, response.data['recovery_codes']

    def password_step(self, email='staff@example.com', password=PASSWORD, **extra):
        return self.client.post(self.login_url, {'email': email, 'password': password}, format='json', **extra)

    def code_step(self, ticket, code, **extra):
        return self.client.post(self.code_url, {'ticket': ticket, 'code': code}, format='json', **extra)


class SetupTests(TwoStepTestCase):
    def test_admin_sets_up_with_a_first_code_and_gets_recovery_codes(self):
        self.sign_in(self.staff)
        self.assertFalse(self.client.get(self.status_url).data['enabled'])

        response = self.client.post(self.setup_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        secret = response.data['secret']
        self.assertTrue(response.data['otpauth_url'].startswith('otpauth://totp/'))
        self.assertIn('issuer=HopeBegins', response.data['otpauth_url'])
        self.assertIn(secret, response.data['otpauth_url'])

        # Not on until the first code is confirmed.
        self.assertFalse(self.client.get(self.status_url).data['enabled'])
        wrong = self.client.post(self.confirm_url, {'code': '000000'}, format='json')
        self.assertEqual(wrong.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(TwoStepDevice.objects.get(user=self.staff).is_on)

        response = self.client.post(self.confirm_url, {'code': code_at(secret, self.now)}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        codes = response.data['recovery_codes']
        self.assertEqual(len(codes), 8)
        self.assertEqual(len(set(codes)), 8)
        self.assertNotIn('access', response.data)

        status_data = self.client.get(self.status_url).data
        self.assertTrue(status_data['enabled'])
        self.assertEqual(status_data['recovery_codes_left'], 8)
        self.assertNotIn('secret', status_data)

    def test_recovery_codes_are_stored_hashed(self):
        _, codes = self.turn_on(self.staff)
        stored = set(TwoStepRecoveryCode.objects.values_list('code_hash', flat=True))
        self.assertEqual(len(stored), 8)
        for code in codes:
            self.assertNotIn(code, stored)
            self.assertNotIn(code.replace('-', ''), stored)

    def test_secret_is_never_returned_after_setup(self):
        secret, _ = self.turn_on(self.staff)
        self.sign_in(self.staff)
        again = self.client.post(self.setup_url)
        self.assertEqual(again.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertNotIn(secret, str(again.data))
        self.assertNotIn(secret, str(self.client.get(self.status_url).data))
        self.client.credentials()
        ticket = self.password_step().data['ticket']
        self.assertNotIn(secret, str(self.code_step(ticket, code_at(secret, self.now)).data))

    def test_starting_again_replaces_the_secret(self):
        self.sign_in(self.staff)
        first = self.client.post(self.setup_url).data['secret']
        second = self.client.post(self.setup_url).data['secret']
        self.assertNotEqual(first, second)
        self.assertEqual(
            self.client.post(self.confirm_url, {'code': code_at(first, self.now)}, format='json').status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_carriers_and_members_cannot_set_it_up(self):
        member = make_user('member@example.com', 'user', is_staff=False)
        for person in (self.carrier, member):
            self.sign_in(person)
            self.assertEqual(self.client.post(self.setup_url).status_code, status.HTTP_403_FORBIDDEN)
            self.assertEqual(self.client.get(self.status_url).status_code, status.HTTP_403_FORBIDDEN)
        self.client.credentials()
        self.assertEqual(self.client.post(self.setup_url).status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(TwoStepDevice.objects.exists())


class LoginTests(TwoStepTestCase):
    def test_without_two_step_the_password_still_signs_in(self):
        response = self.password_step()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('access', response.data)
        self.assertEqual(response.data['user']['role'], 'staff')

    def test_password_alone_gets_a_ticket_not_tokens(self):
        secret, _ = self.turn_on(self.staff)
        response = self.password_step()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['two_step_required'])
        self.assertNotIn('access', response.data)
        self.assertNotIn('refresh', response.data)
        self.staff.refresh_from_db()
        self.assertIsNone(self.staff.last_login)

        # The ticket is not a sign-in token.
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['ticket']}")
        self.assertEqual(self.client.get(self.status_url).status_code, status.HTTP_401_UNAUTHORIZED)
        self.client.credentials()

        signed_in = self.code_step(response.data['ticket'], code_at(secret, self.now))
        self.assertEqual(signed_in.status_code, status.HTTP_200_OK)
        self.assertIn('access', signed_in.data)
        self.assertIn('refresh', signed_in.data)
        self.assertEqual(signed_in.data['user']['email'], 'staff@example.com')
        self.staff.refresh_from_db()
        self.assertIsNotNone(self.staff.last_login)

    def test_wrong_code_is_refused(self):
        secret, _ = self.turn_on(self.staff)
        ticket = self.password_step().data['ticket']
        right = code_at(secret, self.now)
        wrong = '000000' if right != '000000' else '111111'
        response = self.code_step(ticket, wrong)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertNotIn('access', response.data)
        self.assertEqual(self.code_step(ticket, 'abcdef').status_code, status.HTTP_400_BAD_REQUEST)

    def test_wrong_password_gets_no_ticket(self):
        self.turn_on(self.staff)
        response = self.password_step(password='wrong-password')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertNotIn('ticket', response.data)

    def test_codes_up_to_30_seconds_off_work(self):
        secret, _ = self.turn_on(self.staff)
        self.now += timedelta(minutes=5)
        for offset in (-30, 30):
            ticket = self.password_step().data['ticket']
            response = self.code_step(ticket, code_at(secret, self.now + timedelta(seconds=offset)))
            self.assertEqual(response.status_code, status.HTTP_200_OK, offset)
            self.now += timedelta(minutes=5)

    def test_codes_further_off_are_refused(self):
        secret, _ = self.turn_on(self.staff)
        self.now += timedelta(minutes=5)
        ticket = self.password_step().data['ticket']
        for offset in (-90, -60, 60, 90):
            response = self.code_step(ticket, code_at(secret, self.now + timedelta(seconds=offset)))
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, offset)

    def test_a_code_works_only_once(self):
        secret, _ = self.turn_on(self.staff)
        code = code_at(secret, self.now)
        ticket = self.password_step().data['ticket']
        self.assertEqual(self.code_step(ticket, code).status_code, status.HTTP_200_OK)
        ticket = self.password_step().data['ticket']
        self.assertEqual(self.code_step(ticket, code).status_code, status.HTTP_400_BAD_REQUEST)

    def test_recovery_code_works_once(self):
        _, codes = self.turn_on(self.staff)
        ticket = self.password_step().data['ticket']
        response = self.code_step(ticket, codes[0].upper())
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('access', response.data)
        self.assertEqual(response.data['recovery_codes_left'], 7)

        ticket = self.password_step().data['ticket']
        self.assertEqual(self.code_step(ticket, codes[0]).status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(self.code_step(ticket, codes[1].replace('-', '')).status_code, status.HTTP_200_OK)

    def test_old_or_wrong_tickets_are_refused(self):
        secret, _ = self.turn_on(self.staff)
        ticket = self.password_step().data['ticket']
        code = code_at(secret, self.now)

        self.assertEqual(self.code_step('made-up', code).status_code, status.HTTP_401_UNAUTHORIZED)
        setup_ticket = two_step.make_ticket(self.staff, two_step.SETUP)
        self.assertEqual(self.code_step(setup_ticket, code).status_code, status.HTTP_401_UNAUTHORIZED)

        later = signing.time.time() + two_step.CODE_TICKET_MAX_AGE + 5
        with mock.patch('django.core.signing.time.time', return_value=later):
            self.assertEqual(self.code_step(ticket, code).status_code, status.HTTP_401_UNAUTHORIZED)

        # A new password ends tickets the old one got.
        self.staff.set_password('another-not-real-password')
        self.staff.save()
        self.assertEqual(self.code_step(ticket, code).status_code, status.HTTP_401_UNAUTHORIZED)


class ThrottleTests(TwoStepTestCase):
    def test_ten_wrong_codes_lock_the_account_for_15_minutes(self):
        secret, _ = self.turn_on(self.staff)
        ticket = self.password_step().data['ticket']
        right = code_at(secret, self.now)
        wrong = '000000' if right != '000000' else '111111'
        for attempt in range(10):
            # From different addresses: the account limit holds anyway.
            response = self.code_step(ticket, wrong, REMOTE_ADDR=f'10.0.0.{attempt}')
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        response = self.code_step(ticket, right, REMOTE_ADDR='10.0.1.1')
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertNotIn('access', response.data)

        self.now += timedelta(minutes=15, seconds=1)
        ticket = self.password_step(REMOTE_ADDR='10.0.1.1').data['ticket']
        response = self.code_step(ticket, code_at(secret, self.now), REMOTE_ADDR='10.0.1.1')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_wrong_codes_from_one_address_are_capped(self):
        secret, _ = self.turn_on(self.staff)
        other_secret, _ = self.turn_on(self.admin)
        ticket = self.password_step().data['ticket']
        for _ in range(10):
            self.code_step(ticket, 'abcdef', HTTP_X_FORWARDED_FOR='203.0.113.9')
        other_ticket = self.password_step('owner@example.com', REMOTE_ADDR='10.9.9.9').data['ticket']
        response = self.code_step(
            other_ticket, code_at(other_secret, self.now), HTTP_X_FORWARDED_FOR='198.51.100.1, 203.0.113.9',
        )
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_wrong_passwords_are_capped_per_account(self):
        for attempt in range(10):
            response = self.password_step(password='wrong', REMOTE_ADDR=f'10.0.0.{attempt}')
            self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        response = self.password_step(REMOTE_ADDR='10.0.1.1')
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        # Other accounts are not held up.
        self.assertEqual(self.password_step('owner@example.com', REMOTE_ADDR='10.0.1.1').status_code, 200)

    def test_wrong_passwords_are_capped_per_address(self):
        for attempt in range(10):
            self.password_step(f'nobody{attempt}@example.com', REMOTE_ADDR='10.0.0.7')
        self.assertEqual(
            self.password_step(REMOTE_ADDR='10.0.0.7').status_code, status.HTTP_429_TOO_MANY_REQUESTS,
        )
        self.assertEqual(self.password_step(REMOTE_ADDR='10.0.0.8').status_code, status.HTTP_200_OK)

    def test_made_up_forwarded_addresses_dont_dodge_the_cap(self):
        for attempt in range(10):
            self.password_step(
                f'nobody{attempt}@example.com', password='wrong',
                HTTP_X_FORWARDED_FOR=f'1.2.3.{attempt}, 203.0.113.5',
            )
        response = self.password_step(HTTP_X_FORWARDED_FOR='9.9.9.9, 203.0.113.5')
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_general_sign_in_rate_is_well_below_1000_an_hour(self):
        from django.conf import settings
        from .throttles import LoginRateThrottle

        num, seconds = LoginRateThrottle().parse_rate(settings.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']['login'])
        self.assertLessEqual(num * 3600 / seconds, 100)

    def test_general_sign_in_rate_counts_every_request(self):
        from .throttles import LoginRateThrottle

        with mock.patch.object(LoginRateThrottle, 'THROTTLE_RATES', {'login': '3/hour'}):
            for _ in range(3):
                self.assertEqual(self.password_step().status_code, status.HTTP_200_OK)
            self.assertEqual(self.password_step().status_code, status.HTTP_429_TOO_MANY_REQUESTS)


class EnforcementTests(TwoStepTestCase):
    @override_settings(ADMIN_TWO_STEP_REQUIRED=True)
    def test_when_required_an_admin_without_it_can_only_set_it_up(self):
        response = self.password_step()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['two_step_setup_required'])
        self.assertNotIn('access', response.data)
        ticket = response.data['ticket']

        # The setup ticket is not a sign-in and not a second step.
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {ticket}')
        self.assertEqual(self.client.get(reverse('admin_team')).status_code, status.HTTP_401_UNAUTHORIZED)
        self.client.credentials()
        self.assertEqual(self.code_step(ticket, '123456').status_code, status.HTTP_401_UNAUTHORIZED)

        setup = self.client.post(self.setup_url, {'ticket': ticket}, format='json')
        self.assertEqual(setup.status_code, status.HTTP_200_OK)
        done = self.client.post(
            self.confirm_url, {'ticket': ticket, 'code': code_at(setup.data['secret'], self.now)}, format='json',
        )
        self.assertEqual(done.status_code, status.HTTP_200_OK)
        self.assertEqual(len(done.data['recovery_codes']), 8)
        self.assertIn('access', done.data)
        self.assertEqual(done.data['user']['email'], 'staff@example.com')

        # From now on the password gets a code ticket.
        self.assertTrue(self.password_step().data['two_step_required'])

    @override_settings(ADMIN_TWO_STEP_REQUIRED=True)
    def test_a_code_ticket_cannot_restart_setup(self):
        self.turn_on(self.staff)
        ticket = self.password_step().data['ticket']
        response = self.client.post(self.setup_url, {'ticket': ticket}, format='json')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_off_by_default(self):
        from django.conf import settings
        self.assertFalse(settings.ADMIN_TWO_STEP_REQUIRED)
        self.assertIn('access', self.password_step().data)

    @override_settings(ADMIN_TWO_STEP_REQUIRED=True)
    def test_carriers_are_not_affected(self):
        response = self.password_step('carrier@example.com')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('access', response.data)
        self.assertNotIn('two_step_setup_required', response.data)
        self.assertEqual(response.data['user']['role'], 'carrier')

    @override_settings(ADMIN_TWO_STEP_REQUIRED=True)
    def test_status_says_it_is_required(self):
        self.sign_in(self.staff)
        self.assertTrue(self.client.get(self.status_url).data['required'])


class TurningItOffTests(TwoStepTestCase):
    def test_admin_turns_it_off_with_a_current_code(self):
        secret, _ = self.turn_on(self.staff)
        self.sign_in(self.staff)
        self.assertEqual(
            self.client.post(self.disable_url, {'code': '12'}, format='json').status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertTrue(two_step.has_two_step(self.staff))

        response = self.client.post(self.disable_url, {'code': code_at(secret, self.now)}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data['enabled'])
        self.assertFalse(TwoStepDevice.objects.filter(user=self.staff).exists())
        self.assertFalse(TwoStepRecoveryCode.objects.exists())
        self.client.credentials()
        self.assertIn('access', self.password_step().data)

    def test_a_recovery_code_also_turns_it_off(self):
        _, codes = self.turn_on(self.staff)
        self.sign_in(self.staff)
        response = self.client.post(self.disable_url, {'code': codes[3]}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_disable_needs_a_sign_in(self):
        self.turn_on(self.staff)
        self.assertEqual(
            self.client.post(self.disable_url, {'code': '123456'}, format='json').status_code,
            status.HTTP_401_UNAUTHORIZED,
        )


class DjangoAdminTests(TestCase):
    """Django admin at /admin/ asks for the same second step."""

    def setUp(self):
        cache.clear()
        self.now = NOW
        patcher = mock.patch('apps.users.two_step._now', side_effect=lambda: self.now)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = make_user('root@example.com', 'admin', is_superuser=True)
        self.staff = make_user('staff@example.com', 'staff')

    def add_two_step(self, user):
        secret, _ = two_step.start_setup(user)
        two_step.confirm_setup(user, code_at(secret, self.now))
        self.now += timedelta(seconds=30)
        return secret

    def admin_login(self, email, code='', password=PASSWORD, **extra):
        return self.client.post('/admin/login/', {
            'username': email, 'password': password, 'code': code, 'next': '/admin/',
        }, **extra)

    def signed_in(self):
        return '_auth_user_id' in self.client.session

    def test_page_asks_for_the_code(self):
        response = self.client.get('/admin/login/')
        self.assertContains(response, 'name="code"')

    def test_password_alone_is_not_enough_with_two_step_on(self):
        secret = self.add_two_step(self.root)
        self.admin_login('root@example.com')
        self.assertFalse(self.signed_in())
        self.admin_login('root@example.com', code='000000' if code_at(secret, self.now) != '000000' else '111111')
        self.assertFalse(self.signed_in())

        response = self.admin_login('root@example.com', code=code_at(secret, self.now))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.signed_in())

    def test_without_two_step_and_not_required_password_still_works(self):
        self.admin_login('root@example.com')
        self.assertTrue(self.signed_in())

    @override_settings(ADMIN_TWO_STEP_REQUIRED=True)
    def test_when_required_staff_without_two_step_are_refused(self):
        response = self.admin_login('root@example.com')
        self.assertFalse(self.signed_in())
        self.assertContains(response, 'Two-step sign-in is required')

    def test_wrong_tries_are_capped(self):
        for _ in range(10):
            self.admin_login('root@example.com', password='wrong')
        response = self.admin_login('root@example.com')
        self.assertFalse(self.signed_in())
        self.assertContains(response, 'Too many tries')

    def test_superuser_resets_someone_elses_two_step(self):
        root_secret = self.add_two_step(self.root)
        self.add_two_step(self.staff)
        self.admin_login('root@example.com', code=code_at(root_secret, self.now))
        self.assertTrue(self.signed_in())

        device = TwoStepDevice.objects.get(user=self.staff)
        changelist = '/admin/users/twostepdevice/'
        page = self.client.get(changelist)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, device.secret)
        detail = self.client.get(f'{changelist}{device.pk}/change/')
        self.assertNotContains(detail, device.secret)

        response = self.client.post(changelist, {
            'action': 'reset_two_step', '_selected_action': [device.pk],
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(two_step.has_two_step(self.staff))
        self.assertTrue(two_step.has_two_step(self.root))

    def test_staff_who_are_not_superusers_cannot_reset(self):
        self.add_two_step(self.root)
        device = TwoStepDevice.objects.get(user=self.root)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get('/admin/users/twostepdevice/').status_code, 403)
        self.client.post('/admin/users/twostepdevice/', {
            'action': 'reset_two_step', '_selected_action': [device.pk],
        })
        self.assertTrue(two_step.has_two_step(self.root))
