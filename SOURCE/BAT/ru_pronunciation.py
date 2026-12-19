# -*- coding: utf-8 -*-
"""Shared Russian speech-text preparation for Qwen and Inworld."""
from __future__ import annotations

import json
import re
from pathlib import Path
from tts_compounds import (HYPHEN, OCR_HYPHEN, OCR_HYPHEN_JOIN, join_qwen_compounds,
                           normalize_qwen_compounds)

DICTIONARY_PATH = Path(__file__).resolve().with_name('pronunciation_dictionary.json')
# Keep original punctuation semantics; only fix obvious OCR spacing mistakes.
BAD_PUNCT_SPACING = re.compile(r'\s+([,.!?;:])')
MISSING_SPACE = re.compile(r'([,;:!?])(?=[А-Яа-яЁё])')
EXCESSIVE_QUESTION = re.compile(r'\?{3,}')
EXCESSIVE_EXCLAMATION = re.compile(r'!{3,}')
SPACES = re.compile(r'\s+')




def _interjection_pattern(hyphen, sound_join, interjection_separator):
    boundary = rf'[{hyphen[1:-1]}\w]'
    return re.compile(
        rf'(?<!{boundary})'
        rf'(?:(?P<stretch>да+(?:{sound_join}а+)+|ну+(?:{sound_join}у+)+'
        rf'|не+(?:{sound_join}е+)+(?:(?:{sound_join})?т)?)'
        rf'|(?P<laugh>х[аеи])(?:{sound_join}(?P=laugh))+'
        rf'|(?P<breath>[аеиоуюяыэё])(?P=breath)*(?:{sound_join}(?P=breath)+)+(?:{sound_join})?х'
        rf'|(?P<sound>[аеиоуюяыэём])(?P=sound)*(?:{interjection_separator}(?P=sound)+)+'
        rf'|х(?:{interjection_separator}м)+'
        r'|(?P<spaced>(?-i:О(?:[ \t\u00a0]+О)+)))'
        rf'(?!{boundary})',
        re.IGNORECASE,
    )


INTERJECTION = _interjection_pattern(HYPHEN, rf'[ \t\u00a0]*{HYPHEN}[ \t\u00a0]*',
                                    r'[ \t\u00a0]*[-\u2010-\u2015][ \t\u00a0]*')
QWEN_INTERJECTION = _interjection_pattern(OCR_HYPHEN, OCR_HYPHEN_JOIN, OCR_HYPHEN_JOIN)
QWEN_ZERO_GREETING = re.compile(
    r'^(?P<lead>[ \t\u00a0]*(?:[-–—][ \t\u00a0]+)?[«„“"]?)'
    r'0(?=[ \t\u00a0]*[,!?…][ \t\u00a0]*(?:привет|здравствуй(?:те)?|боже|господи)\b)',
    re.IGNORECASE,
)
LETTER_BEFORE = re.compile(r'(?<!\w)[A-ZА-ЯЁ][ \t\u00a0]+\Z')
LETTER_AFTER = re.compile(r'[ \t\u00a0]+[A-ZА-ЯЁ](?!\w)')


def normalize_interjections(text: str, *, qwen: bool = False) -> str:
    """Join isolated drawn-out sounds while leaving word fragments intact."""
    def join_sound(match: re.Match[str]) -> str:
        if match.group('spaced') and (
            LETTER_BEFORE.search(text[:match.start()]) or LETTER_AFTER.match(text, match.end())
        ):
            return match.group(0)
        letters = ''.join(char for char in match.group(0) if char.isalpha())
        if match.group('stretch'):
            ending = letters[-1:].lower() if letters[-1:].lower() == 'т' else ''
            count = max(3, len(letters) - 1 - len(ending))
            return _case_like(letters, letters[0].lower() + letters[1].lower() * count + ending)
        if match.group('breath'):
            count = max(3, len(letters) - 1)
            joined = letters[0] + letters[0].lower() * (count - 1) + 'х'
            return joined.upper() if letters.isupper() else joined
        if match.group('laugh'):
            return letters if letters.isupper() else letters[0] + letters[1:].lower()
        if len(letters) == 2 and not match.group('spaced'):
            letters += letters[1]
        if match.group('sound') and letters.isupper():
            return letters
        return letters[0] + letters[1:].lower()

    pattern = QWEN_INTERJECTION if qwen else INTERJECTION
    return pattern.sub(join_sound, text)


# A comma between identical words is a speech pause we can safely remove.
# Hyphenated reduplications also form ordinary words, such as «чуть-чуть».
def _repetition_patterns(hyphen):
    separator = re.compile(rf'[ \t\u00a0]*(?P<mark>,|{hyphen})[ \t\u00a0]*')
    boundary = rf'[{hyphen[1:-1]}\w]'
    repetition = re.compile(
        rf'(?<!{boundary})(?P<word>[а-яё]+(?:{hyphen}[а-яё]+)*?)'
        rf'(?:{separator.pattern}(?P=word))+(?!{boundary})',
        re.IGNORECASE,
    )
    return separator, repetition


REPETITION_SEPARATOR, REPETITION = _repetition_patterns(HYPHEN)
QWEN_REPETITION_SEPARATOR, QWEN_REPETITION = _repetition_patterns(OCR_HYPHEN)
FAST_HYPHEN_REPEATS = frozenset(
    'нет не да ну так стоп давай беги бегом иди стой подожди скорее быстрее'.split()
)


def _join_repetition(match: re.Match[str], separator_pattern: re.Pattern[str]) -> str:
    word = match['word'].casefold()
    if len(set(word)) == 1:
        return match[0]  # Preserve punctuation between separate drawn-out sounds.
    separator = '' if word == 'нет' else ' '

    def replace_mark(mark: re.Match[str]) -> str:
        if mark['mark'] == ',' or word in FAST_HYPHEN_REPEATS:
            return separator
        return mark[0]

    return separator_pattern.sub(replace_mark, match[0])


def _case_like(match_text: str, replacement: str) -> str:
    if match_text.isupper():
        return replacement.upper()
    if match_text[:1].isupper() and match_text[1:].islower():
        return replacement[:1].upper() + replacement[1:]
    return replacement


def _rules_from_json(path: Path) -> list[tuple[re.Pattern[str], str]]:
    if not path.exists():
        raise ValueError('Нет pronunciation_dictionary.json рядом с программой')
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except json.JSONDecodeError as exc:
        raise ValueError('Ошибка JSON в словаре, строка ' + str(exc.lineno)) from exc
    if not isinstance(data, dict):
        raise ValueError('В словаре нужен объект JSON')
    rules = []
    for group in ('фразы', 'слова'):
        items = data.get(group, {})
        if not isinstance(items, dict):
            raise ValueError('Раздел «' + group + '» должен содержать пары слов')
        for before, after in items.items():
            if not isinstance(before, str) or not isinstance(after, str):
                raise ValueError('Обе стороны словарной записи должны быть текстом')
            if not before.strip() or not after.strip() or any(c in after for c in '\n\r\0'):
                raise ValueError('Пустое или недопустимое значение в словаре')
            before = before.strip()
            after = after.strip()
            if group == 'слова' and (' ' in before or '\t' in before):
                raise ValueError('Запись с пробелом помещай в раздел «фразы»: ' + before)
            pattern = re.compile(r'(?<!\w)' + re.escape(before) + r'(?!\w)', re.IGNORECASE | re.UNICODE)
            rules.append((pattern, after))
    # Longer forms first, so «все еще» is transformed before the individual words.
    return sorted(rules, key=lambda item: -len(item[0].pattern))


def prepare_text(text: str, dictionary_path: Path | None = None, *,
                 use_dictionary: bool = True, qwen: bool = False) -> str:
    """Apply speech spelling, with optional punctuation and user-dictionary corrections."""
    if not isinstance(text, str):
        raise ValueError('Нужен текст для озвучки')
    if qwen:
        text = QWEN_ZERO_GREETING.sub(r'\g<lead>О', text)
    result = normalize_interjections(text, qwen=qwen)
    if qwen:
        result = normalize_qwen_compounds(result)
    if use_dictionary:
        result = SPACES.sub(' ', result).strip()
        result = BAD_PUNCT_SPACING.sub(r'\1', result)
        result = MISSING_SPACE.sub(r'\1 ', result)
        result = EXCESSIVE_QUESTION.sub('?', result)
        result = EXCESSIVE_EXCLAMATION.sub('!', result)
        for pattern, replacement in _rules_from_json(dictionary_path or DICTIONARY_PATH):
            result = pattern.sub(lambda match: _case_like(match.group(0), replacement), result)
    separator, repetition = ((QWEN_REPETITION_SEPARATOR, QWEN_REPETITION) if qwen
                             else (REPETITION_SEPARATOR, REPETITION))
    result = repetition.sub(lambda match: _join_repetition(match, separator), result)
    return join_qwen_compounds(result) if qwen else result
