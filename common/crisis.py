"""
Words about suicide or self-harm, in the six languages the site speaks, to
flag a prayer request as urgent so the team sees it at once.

A copy of the CRISIS list and its matching rules in the site's
src/lib/hopeGuide/understand.ts (Hope's chat): change both together. Words
from every language count on every request, since people mix them
(Taglish is English and Tagalog together). Kept broad: a request flagged
that didn't need it costs the team a look.

Words match at the start of a word, so "suicid" finds "suicidal". A word
ending in "$" matches only as a whole word ("ritzen$" finds "ritzen" but
not "ritzenartig"). Korean words match anywhere, since Korean adds endings
straight onto the word.
"""

import re
import unicodedata

CRISIS = (
    # English
    'suicid',
    'kill myself',
    'killing myself',
    'end my life',
    'end it all',
    'ending it all',
    'take my life',
    'take my own life',
    'want to die',
    'wanna die',
    'wish i was dead',
    'wish i were dead',
    'better off dead',
    "don't want to live",
    "don't want to be alive",
    'no reason to live',
    'not worth living',
    'self harm',
    'selfharm',
    'hurt myself',
    'hurting myself',
    'cut myself',
    'cutting myself',
    'overdose',
    'unalive',
    # Taglish
    'magpakamatay',
    'nagpapakamatay',
    'magpapakamatay',
    'gusto ko nang mamatay',
    'gusto kong mamatay',
    'sana mamatay',
    'mamatay na lang',
    'ayoko nang mabuhay',
    'ayoko ng mabuhay',
    'ayaw ko nang mabuhay',
    'tapusin ang buhay',
    'tapusin ko na ang buhay',
    'wakasan',
    'saktan ang sarili',
    'sasaktan ko ang sarili',
    'laslas',
    'maglaslas',
    'naglalaslas',
    'pagod na akong mabuhay',
    # French
    'me tuer',
    'mettre fin à mes jours',
    'mettre fin à ma vie',
    'en finir',
    'envie de mourir',
    'veux mourir',
    'plus envie de vivre',
    'me faire du mal',
    'scarifi',
    # German
    'selbstmord',
    'umbringen',
    'mich töten',
    'nicht mehr leben',
    'will sterben',
    'sterben will',
    'möchte sterben',
    'lebensmüde',
    'mir das leben nehmen',
    'mir etwas antun',
    'selbstverletz',
    'ritze mich',
    'ritzen$',
    # Spanish
    'quitarme la vida',
    'matarme',
    'quiero morir',
    'me quiero morir',
    'ganas de morir',
    'no quiero vivir',
    'no quiero seguir viviendo',
    'acabar con todo',
    'acabar con mi vida',
    'hacerme daño',
    'lastimarme',
    'autolesi',
    # Korean
    '자살',
    '죽고 싶',
    '죽고싶',
    '죽을래',
    '죽어버리',
    '살고 싶지 않',
    '살고싶지 않',
    '살고싶지않',
    '살기 싫',
    '살기싫',
    '자해',
    '사라지고 싶',
    '사라지고싶',
    '목숨을 끊',
    '생을 마감',
    '삶을 끝내',
    '인생을 끝내',
)

# Accents NFD splits off a letter (U+0300 to U+036F), as the site removes them.
COMBINING = re.compile('[\u0300-\u036f]')
# French elision: "d'en finir" is "d en finir", so "en finir" still starts
# a word. Other apostrophes go: "don't" is "dont".
ELISION = re.compile(r"(^|[\W\d_])(qu|[cdjlmnst])['’‘`´]")
APOSTROPHES = re.compile(r"['’‘`´]")
# Anything that is not a letter or a number.
NOT_A_WORD = re.compile(r'[\W_]+')
HANGUL = re.compile('[가-힣]')


def clean(text):
    """Lower case, accents and apostrophes gone, punctuation as spaces."""
    text = unicodedata.normalize('NFD', (text or '').lower())
    text = unicodedata.normalize('NFC', COMBINING.sub('', text))
    text = ELISION.sub(r'\1\2 ', text)
    text = APOSTROPHES.sub('', text)
    return NOT_A_WORD.sub(' ', text).strip()


def _keys(words):
    """Each word cleaned the same way as the text, with how it matches."""
    keys = []
    for word in words:
        whole = word.endswith('$')
        key = clean(word[:-1] if whole else word)
        if key:
            keys.append((key, whole, bool(HANGUL.search(key))))
    return tuple(keys)


CRISIS_KEYS = _keys(CRISIS)


def mentions_crisis(*texts):
    """True when any of the texts has words about suicide or self-harm."""
    for text in texts:
        cleaned = clean(text)
        if not cleaned:
            continue
        padded = f' {cleaned} '
        for key, whole, hangul in CRISIS_KEYS:
            if hangul:
                if key in cleaned:
                    return True
            elif (f' {key} ' if whole else f' {key}') in padded:
                return True
    return False
