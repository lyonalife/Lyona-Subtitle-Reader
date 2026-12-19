"""Normalize OCR hyphens only in recognizable Russian compounds."""
import re


HYPHEN = r'[-‐‑‒]'  # Existing spelling rules for other speech engines.
OCR_HYPHEN = r'[-\u00ad\u2010-\u2015\u2043\u2212\u2e3a\u2e3b\ufe31\ufe32\ufe58\ufe63\uff0d]'
OCR_HYPHEN_JOIN = rf'[ \t\u00a0]*{OCR_HYPHEN}[ \t\u00a0]*'

PRONOUN = (
    r'что|чего|чему|чем|чём|кто|кого|кому|кем|ком|где|когда|куда|откуда|'
    r'зачем|почему|как|како(?:й|го|му|м|ю|е)|каки(?:е|х|м|ми)|'
    r'какая|какую|чей|чь(?:я|ё|е|ю|и|их|им|ими)|сколько|скольких|скольким|сколькими'
)
ADVERB = r'[а-яё]{2,}(?:ому|ему|ски|цки|ьи)'
COMPOUND_PARTS = re.compile(
    rf'(?<!\w)(?:'
    rf'(?:{PRONOUN}){OCR_HYPHEN_JOIN}(?:то|нибудь|либо)'
    rf'|кое{OCR_HYPHEN_JOIN}(?:{PRONOUN})'
    rf'|по{OCR_HYPHEN_JOIN}(?:{ADVERB})'
    rf'|из{OCR_HYPHEN_JOIN}(?:за|под)'
    rf'|(?:всё|все|опять|так|прямо|довольно){OCR_HYPHEN_JOIN}таки'
    rf'|(?P<repeat>чуть|еле|едва|тихо|давно|крепко|сильно){OCR_HYPHEN_JOIN}(?P=repeat)'
    rf'|в(?:о)?{OCR_HYPHEN_JOIN}(?:первых|вторых|третьих|четв[её]ртых|пятых|шестых|седьмых|восьмых|девятых|десятых)'
    rf'|давным{OCR_HYPHEN_JOIN}давно'
    rf'|мало{OCR_HYPHEN_JOIN}помалу'
    rf'|точь{OCR_HYPHEN_JOIN}в{OCR_HYPHEN_JOIN}точь'
    rf')(?!\w)',
    re.IGNORECASE,
)
COMPOUND_SEPARATOR = re.compile(OCR_HYPHEN_JOIN)

# These forms were checked separately with the seven local Qwen references.
QWEN_JOINED_FORMS = ('из-за', 'из-под', 'кто-то')
QWEN_JOINED_PATTERN = re.compile(
    r'(?<![\w-])(?:' + '|'.join(QWEN_JOINED_FORMS) + r')(?![\w-])', re.IGNORECASE
)


def normalize_qwen_compounds(text: str) -> str:
    def normalize(match: re.Match[str]) -> str:
        word = match[0]
        parts = COMPOUND_SEPARATOR.split(word)
        if any(part[:1].isupper() for part in parts[1:]) and not word.isupper():
            return word
        return '-'.join(parts)

    return COMPOUND_PARTS.sub(normalize, text)

def join_qwen_compounds(text: str) -> str:
    return QWEN_JOINED_PATTERN.sub(lambda match: match[0].replace('-', ''), text)
