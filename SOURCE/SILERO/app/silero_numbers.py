"""Read numerals before the Russian Silero model filters unsupported symbols."""
from __future__ import annotations

import re

DIGITS = ('ноль', 'один', 'два', 'три', 'четыре', 'пять', 'шесть', 'семь', 'восемь', 'девять')
TEENS = ('десять', 'одиннадцать', 'двенадцать', 'тринадцать', 'четырнадцать',
         'пятнадцать', 'шестнадцать', 'семнадцать', 'восемнадцать', 'девятнадцать')
TENS = ('', '', 'двадцать', 'тридцать', 'сорок', 'пятьдесят',
        'шестьдесят', 'семьдесят', 'восемьдесят', 'девяносто')
HUNDREDS = ('', 'сто', 'двести', 'триста', 'четыреста', 'пятьсот',
            'шестьсот', 'семьсот', 'восемьсот', 'девятьсот')
SCALES = (
    ('тысяча', 'тысячи', 'тысяч'),
    ('миллион', 'миллиона', 'миллионов'),
    ('миллиард', 'миллиарда', 'миллиардов'),
    ('триллион', 'триллиона', 'триллионов'),
    ('квадриллион', 'квадриллиона', 'квадриллионов'),
)
FRACTIONS = ('десят', 'сот', 'тысячн', 'десятитысячн', 'стотысячн', 'миллионн')
PERCENT = ('процент', 'процента', 'процентов')

CURRENCY = {
    'rub': (('рубль', 'рубля', 'рублей'), ('копейка', 'копейки', 'копеек')),
    'usd': (('доллар', 'доллара', 'долларов'), ('цент', 'цента', 'центов')),
    'buck': (('бакс', 'бакса', 'баксов'), ('цент', 'цента', 'центов')),
    'eur': (('евро', 'евро', 'евро'), ('цент', 'цента', 'центов')),
    'gbp': (('фунт', 'фунта', 'фунтов'), ('пенни', 'пенса', 'пенсов')),
}
CURRENCY_NAMES = dict.fromkeys(('₽', 'rub', 'рубль', 'рубля', 'рублей', 'руб', 'р.'), 'rub')
CURRENCY_NAMES.update(dict.fromkeys(('$', 'usd', 'доллар', 'доллара', 'долларов'), 'usd'))
CURRENCY_NAMES.update(dict.fromkeys(('бакс', 'бакса', 'баксов'), 'buck'))
CURRENCY_NAMES.update(dict.fromkeys(('€', 'eur', 'евро'), 'eur'))
CURRENCY_NAMES.update(dict.fromkeys(('£', 'gbp', 'фунт', 'фунта', 'фунтов'), 'gbp'))

# Common counted nouns for which one and two differ from the masculine default.
FEMININE = re.compile(
    r'^\s+(?:машин(?:а|у|ы)?|минут(?:а|у|ы)?|секунд(?:а|у|ы)?|недел(?:я|ю|и|ь)|'
    r'двер(?:ь|и|ей)|карт(?:а|у|ы)?|комнат(?:а|у|ы)?|штук(?:а|у|и)?|книг(?:а|у|и)?|'
    r'попыт(?:ка|ки|ок)|жизн(?:ь|и|ей)|тысяч(?:а|и)?|копе(?:йка|йки|ек)|'
    r'монет(?:а|ы)?|пул(?:я|и|ь)|ракет(?:а|ы)?|гранат(?:а|ы)?)(?!\w)', re.IGNORECASE,
)
NEUTER = re.compile(r'^\s+(?:окн(?:о|а)|мест(?:о|а)?|слов(?:о|а)?|задан(?:ие|ия|ий))(?!\w)', re.IGNORECASE)
DIRECT_OBJECT = re.compile(
    r'\b(?:получ(?:и|ите|ить|ил|ила|или)|возьм(?:и|ите|ёшь|ет)|'
    r'потрать(?:те)?|заплат(?:и(?:те|ть)?|ил[аи]?)|купи(?:те|ть|л|ла|ли)?|'
    r'заработай(?:те)?|дай(?:те)?|добавь(?:те)?|собери(?:те)?|'
    r'наш[её]л|нашла|нашли)(?:\s+\S+){0,2}\s*$|\b(?:через|спустя|за)\s+$', re.IGNORECASE,
)

SPACE = r'[ \u00a0\u202f\u2009]'
DIGIT_GROUPS = rf'(?:[0-9]{{1,3}}(?:{SPACE}[0-9]{{3}})+|[0-9]+)'
DECIMAL = rf'{DIGIT_GROUPS}(?:[.,][0-9]+)?'
# Alternating separators are unambiguous in imported prices such as $1,250.50.
PRICE = rf'(?:[0-9]{{1,3}}(?:,[0-9]{{3}})+\.[0-9]+|[0-9]{{1,3}}(?:\.[0-9]{{3}})+,[0-9]+|{DECIMAL})'
CURRENCY_TOKEN = '|'.join(re.escape(token) for token in sorted(CURRENCY_NAMES, key=len, reverse=True))
TOKENS = re.compile(
    rf'(?<!\w)(?P<label>пин{SPACE}*[-‑–]?{SPACE}*код|pin{SPACE}*[-‑–]?{SPACE}*код|код|пин|pin|пароль|артикул)'
    rf'(?P<gap>{SPACE}*(?:[:№#]{SPACE}*)?)(?P<code>[0-9]+(?:(?:[‑–-]|{SPACE}+)[0-9]+)*)(?!\w)'
    rf'|(?<!\w)(?P<sign_before>[-−+]?)(?P<prefix>[$€£₽]){SPACE}*(?P<price>{PRICE})(?![0-9])'
    rf'|(?<!\w)(?P<sign>[-−+]?)(?P<number>{PRICE})(?![0-9])'
    rf'(?:(?P<percent>{SPACE}*%)|{SPACE}*(?P<currency>{CURRENCY_TOKEN})(?!\w))?',
    re.IGNORECASE,
)
HAS_DIGITS = re.compile(r'[0-9]')
REMOVE_SPACES = re.compile(SPACE)


def form(value: int, forms: tuple[str, str, str]) -> str:
    end = value % 10
    if 11 <= value % 100 <= 14:
        return forms[2]
    return forms[0] if end == 1 else forms[1] if 2 <= end <= 4 else forms[2]


def spell_digits(digits: str) -> str:
    return ' '.join(DIGITS[int(char)] for char in digits if '0' <= char <= '9')


def triplet(value: int, gender: str, accusative: bool) -> list[str]:
    hundreds, rest = divmod(value, 100)
    words = [HUNDREDS[hundreds]] if hundreds else []
    if 10 <= rest < 20:
        return words + [TEENS[rest - 10]]
    tens, units = divmod(rest, 10)
    if tens:
        words.append(TENS[tens])
    if units:
        word = DIGITS[units]
        if gender == 'female' and units <= 2:
            word = ('одну' if accusative else 'одна') if units == 1 else 'две'
        elif gender == 'neuter' and units == 1:
            word = 'одно'
        words.append(word)
    return words


def cardinal(value: int, gender: str = 'male', accusative: bool = False) -> str:
    if value == 0:
        return DIGITS[0]
    groups = []
    rank = 0
    while value:
        value, group = divmod(value, 1000)
        if group:
            group_gender = 'female' if rank == 1 else 'male' if rank else gender
            words = [] if rank == group == 1 else triplet(group, group_gender, accusative)
            if rank:
                forms = SCALES[rank - 1]
                if rank == 1 and accusative:
                    forms = ('тысячу', *forms[1:])
                words.append(form(group, forms))
            groups.append(' '.join(words))
        rank += 1
    return ' '.join(reversed(groups))


def split_number(text: str) -> tuple[str, str]:
    text = REMOVE_SPACES.sub('', text)
    last = max(text.rfind('.'), text.rfind(','))
    if last < 0:
        return text, ''
    return text[:last].replace('.', '').replace(',', ''), text[last + 1:]


def decimal_words(integer: int, fraction: str, accusative: bool) -> str:
    whole = cardinal(integer, 'female', accusative)
    if len(fraction) > len(FRACTIONS):
        return f'{cardinal(integer)} запятая {spell_digits(fraction)}'
    numerator = int(fraction)
    stem = FRACTIONS[len(fraction) - 1]
    singular = numerator % 10 == 1 and numerator % 100 != 11
    whole_word = form(integer, ('целую' if accusative else 'целая', 'целых', 'целых'))
    fraction_end = 'ую' if accusative else 'ая'
    return f'{whole} {whole_word} {cardinal(numerator, "female", accusative)} {stem + (fraction_end if singular else "ых")}'


def money(integer: int, fraction: str, currency: str, accusative: bool) -> str:
    main, minor = CURRENCY[currency]
    if len(fraction) > 2:
        return f'{decimal_words(integer, fraction, accusative)} {main[1]}'
    major = f'{cardinal(integer, accusative=accusative)} {form(integer, main)}'
    cents = int(fraction.ljust(2, '0'))
    if not cents:
        return major
    small = cardinal(cents, 'female' if currency == 'rub' else 'male', accusative)
    return f'{major} и {small} {form(cents, minor)}'


def expand_numbers(text: str) -> str:
    if not HAS_DIGITS.search(text):
        return text

    def replace(token: re.Match[str]) -> str:
        code = token['code']
        if code:
            label = re.sub(r'pin', 'пин', token['label'], flags=re.IGNORECASE)
            return f'{label}{token["gap"].rstrip()} {spell_digits(code)}'

        previous = text[max(0, token.start() - 70):token.start()].rsplit('.', 1)[-1]
        accusative = bool(DIRECT_OBJECT.search(previous))
        following = text[token.end():token.end() + 40]
        sign = token['sign'] or token['sign_before']
        lead = 'плюс ' if sign == '+' else 'минус ' if sign else ''
        integer, fraction = split_number(token['number'] or token['price'])
        currency = token['currency'] or token['prefix']
        if len(integer) > 3 * (len(SCALES) + 1) or (not fraction and not currency and
                not token['percent'] and len(integer) > 1 and integer.startswith('0')):
            words = spell_digits(integer)
            if fraction:
                words += f' запятая {spell_digits(fraction)}'
            unit = CURRENCY[CURRENCY_NAMES[currency.casefold()]][0][2] if currency else ''
            if token['percent']:
                unit = PERCENT[2]
            return f'{lead}{words} {unit}'.rstrip()

        value = int(integer)
        if currency:
            return lead + money(value, fraction, CURRENCY_NAMES[currency.casefold()], accusative)
        if fraction:
            words = decimal_words(value, fraction, accusative)
        else:
            gender = 'female' if FEMININE.match(following) else 'neuter' if NEUTER.match(following) else 'male'
            words = cardinal(value, gender, accusative)
        if token['percent']:
            words += ' ' + (PERCENT[1] if fraction else form(value, PERCENT))
        return lead + words

    return TOKENS.sub(replace, text)
