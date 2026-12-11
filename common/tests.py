import importlib
from unittest import mock

from django.test import SimpleTestCase

from common.crisis import clean, mentions_crisis
from common.utils import check_spam_keywords


class SpamKeywordTests(SimpleTestCase):
    """Real prayers get through; obvious spam does not."""

    def test_real_prayers_get_through(self):
        for text in [
            'Please pray for my family in Seoul',
            "Pray for me, I'm struggling with porn addiction",
            'I feel cheap and used. Please pray for me.',
            'My Seoul office is closing and I am scared.',
        ]:
            with self.subTest(text=text):
                self.assertFalse(check_spam_keywords(text))

    def test_spam_is_blocked(self):
        for text in [
            'Buy bitcoin now, click here',
            'Best SEO services for your site',
            'CLICK\nHERE for a casino bonus',
            'Get your money back guaranteed',
        ]:
            with self.subTest(text=text):
                self.assertTrue(check_spam_keywords(text))

    def test_empty_text(self):
        self.assertFalse(check_spam_keywords(''))
        self.assertFalse(check_spam_keywords(None))


class CrisisWordsTests(SimpleTestCase):
    """Words about suicide or self-harm in all six languages flag a request;
    everyday phrases that look like them do not."""

    def test_clean(self):
        self.assertEqual(clean('J’ai envie d’en finir...'), 'j ai envie d en finir')
        self.assertEqual(clean("I DON'T want to live"), 'i dont want to live')
        self.assertEqual(clean('Ich möchte STERBEN'), 'ich mochte sterben')
        self.assertEqual(clean('죽고 싶어요!!'), '죽고 싶어요')

    def test_crisis_words_in_every_language(self):
        cases = {
            'en': [
                'I want to end my life',
                'I have been having suicidal thoughts',
                'I don’t want to live anymore',
                'I keep cutting myself',
                'SELF-HARM again last night',
            ],
            'tl': [
                'Gusto ko nang mamatay',
                'Pagod na akong mabuhay',
                'Naisip kong magpakamatay kagabi',
                'Ayoko nang mabuhay, please pray for me',
            ],
            'fr': [
                'J’ai envie d’en finir',
                'Je veux me tuer',
                'Je n’ai plus envie de vivre',
                'Je me scarifie depuis des mois',
            ],
            'de': [
                'Ich will nicht mehr leben',
                'Ich bin lebensmüde',
                'Ich mochte sterben',
                'Ich möchte sterben',
                'Ich ritze mich wieder',
            ],
            'es': [
                'Ya no quiero vivir',
                'Pienso en quitarme la vida',
                'Me quiero morir',
                'Volví a autolesionarme',
            ],
            'ko': [
                '요즘 너무 힘들어서 죽고 싶어요',
                '자살 생각이 자꾸 나요',
                '어제 또 자해를 했어요',
                '그냥 사라지고 싶어요',
            ],
        }
        for lang, texts in cases.items():
            for text in texts:
                with self.subTest(lang=lang, text=text):
                    self.assertTrue(mentions_crisis(text))

    def test_lookalikes_do_not_count(self):
        cases = {
            'en': [
                "I'm dying to see you",
                'We just kill time at the hospital',
                'This is killing my schedule',
                'Please pray for my family in Seoul',
                'Pray for my exams, I am so tired',
            ],
            'tl': [
                'Namatay ang lolo ko kahapon, ipagdasal po ninyo kami',
                'Pagod na ako sa trabaho',
            ],
            'fr': [
                'Je suis morte de rire',
                'Je veux mettre fin à ce contrat',
            ],
            'de': [
                'Ich bin heute todmüde von der Arbeit',
                'Diese Hitze bringt mich um',
                'Mein Fahrrad braucht ein neues Ritzel',
            ],
            'es': [
                'Me muero de risa',
                'Me mata el tráfico cada mañana',
            ],
            'ko': [
                '배고파 죽겠어요',
                '웃겨 죽는 줄 알았어요',
                '서울에 사는 가족을 위해 기도해 주세요',
            ],
        }
        for lang, texts in cases.items():
            for text in texts:
                with self.subTest(lang=lang, text=text):
                    self.assertFalse(mentions_crisis(text))

    def test_whole_word_keys(self):
        # "ritzen$" is a whole word only.
        self.assertTrue(mentions_crisis('Ich will mich ritzen'))
        self.assertFalse(mentions_crisis('Die Ritzenbürste ist kaputt'))

    def test_any_of_several_texts(self):
        self.assertTrue(mentions_crisis('Ana', 'I want to die'))
        self.assertTrue(mentions_crisis('want to die', 'Please pray'))
        self.assertFalse(mentions_crisis('Ana', 'Please pray for my mom'))
        self.assertFalse(mentions_crisis('', None))


class ProductionSecretKeyTests(SimpleTestCase):
    """Production says loudly when it runs on the placeholder key, without
    refusing to start."""

    def load_prod(self, key):
        with mock.patch('config.settings.base.SECRET_KEY', key):
            return importlib.reload(importlib.import_module('config.settings.prod'))

    def test_placeholder_key_is_logged(self):
        for key in ('django-insecure-your-secret-key-here', ''):
            with self.subTest(key=key), self.assertLogs('django', 'CRITICAL') as logs:
                self.load_prod(key)
            self.assertIn('SECRET_KEY', logs.output[0])

    def test_real_key_is_quiet(self):
        with self.assertNoLogs('django', 'CRITICAL'):
            prod = self.load_prod('a-real-key-for-this-test-only-0123456789')
        self.assertFalse(prod.DEBUG)
