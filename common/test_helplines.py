import copy
import json
from unittest import mock

from django.test import SimpleTestCase, override_settings

from common import helplines
from common.email_parts import crisis_html, crisis_text


def snapshot():
    return json.loads(helplines.SNAPSHOT.read_text(encoding='utf-8'))


class FakeRedis:
    def __init__(self, store=None):
        self.store = store if store is not None else {}

    def get(self, key):
        return self.store.get(key)

    def set(self, key, value):
        self.store[key] = value.encode() if isinstance(value, str) else value


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class HelplinesTests(SimpleTestCase):
    def setUp(self):
        helplines._memory['help'] = None
        self.addCleanup(helplines._memory.update, {'help': None, 'at': 0.0})

    def test_bundled_copy_covers_every_language(self):
        lines = helplines.parse(snapshot())
        for lang, country in helplines.LANGUAGE_COUNTRY.items():
            self.assertIn(country, lines, lang)
        self.assertEqual(len(lines), 22)

    def test_emails_show_the_same_lines_as_before(self):
        # What the hand-kept copy said on 12 December 2026, for the
        # countries the six page languages fall back to.
        ph = helplines.help_for('PH', 'en')
        self.assertEqual(ph.name, 'NCMH Crisis Hotline')
        self.assertEqual(ph.numbers, (('1553', '1553'), ('0917 899 8727', '+639178998727')))
        self.assertEqual(ph.emergency, '911')
        kr = helplines.help_for('KR', 'ko')
        self.assertEqual(kr.numbers, (('109', '109'),))
        self.assertEqual(kr.second.name, '정신건강 위기상담전화')
        de = helplines.help_for('DE', 'de')
        self.assertEqual(de.numbers, (('0800 111 0 111', '+498001110111'), ('0800 111 0 222', '+498001110222')))
        gb = helplines.help_for('GB', 'en')
        self.assertEqual(gb.second.name, 'Samaritans')

    def test_falls_back_to_the_page_language_country(self):
        self.assertEqual(helplines.help_for('JP', 'ko').name, helplines.help_for('KR', 'ko').name)
        self.assertEqual(helplines.help_for(None, 'es').emergency, helplines.help_for('MX', 'es').emergency)
        self.assertIn('1553', crisis_text('en', 'JP'))
        self.assertIn('tel:1553', crisis_html('tl'))

    def test_broken_files_are_refused(self):
        data = snapshot()
        del data['countries']['PH']
        with self.assertRaises(ValueError):
            helplines.parse(data)
        broken = snapshot()
        del broken['countries']['FR']['lines'][0]['tel']
        with self.assertRaises(ValueError):
            helplines.parse(broken)
        with self.assertRaises(ValueError):
            helplines.parse({'countries': []})

    @override_settings(CELERY_BROKER_URL='redis://localhost:6379/0')
    def test_emails_use_the_copy_in_redis(self):
        data = snapshot()
        data['countries']['PH']['lines'][0]['name'] = 'NCMH Crisis Hotline (renamed on the site)'
        fake = FakeRedis({helplines.REDIS_KEY: json.dumps(data).encode()})
        with mock.patch.object(helplines, '_redis', return_value=fake):
            self.assertEqual(helplines.help_for('PH', 'en').name, 'NCMH Crisis Hotline (renamed on the site)')

    def test_redis_down_uses_the_bundled_copy(self):
        with mock.patch.object(helplines, '_redis', side_effect=ConnectionError('down')):
            with self.assertLogs('common.helplines', 'WARNING'):
                self.assertEqual(helplines.help_for('PH', 'en').name, 'NCMH Crisis Hotline')

    @override_settings(HELPLINES_URL='https://hopebegins.today/helplines.json')
    def test_refresh_keeps_the_sites_file_in_redis(self):
        data = snapshot()
        data['countries']['FR']['lines'][0]['name'] = '3114 (from the site)'
        fake = FakeRedis()
        with mock.patch.object(helplines, '_redis', return_value=fake), mock.patch.object(
            helplines.urllib.request, 'urlopen', return_value=FakeResponse(json.dumps(data).encode())
        ):
            helplines.refresh_helplines()
            self.assertEqual(helplines.help_for('FR', 'fr').name, '3114 (from the site)')

    @override_settings(HELPLINES_URL='https://hopebegins.today/helplines.json')
    def test_a_bad_file_from_the_site_keeps_the_last_good_copy(self):
        good = snapshot()
        fake = FakeRedis({helplines.REDIS_KEY: json.dumps(good).encode()})
        bad = copy.deepcopy(good)
        del bad['countries']['KR']
        with mock.patch.object(helplines, '_redis', return_value=fake), mock.patch.object(
            helplines.urllib.request, 'urlopen', return_value=FakeResponse(json.dumps(bad).encode())
        ):
            with self.assertLogs('common.helplines', 'WARNING'):
                helplines.refresh_helplines()
        self.assertIn('KR', json.loads(fake.store[helplines.REDIS_KEY])['countries'])

    @override_settings(HELPLINES_URL='')
    def test_refresh_is_off_without_an_address(self):
        with mock.patch.object(helplines.urllib.request, 'urlopen') as urlopen:
            helplines.refresh_helplines()
        urlopen.assert_not_called()
