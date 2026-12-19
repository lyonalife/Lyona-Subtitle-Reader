# -*- coding: utf-8 -*-
"""Shared Russian speech-text preparation for Qwen and Inworld."""
from __future__ import annotations

from collections.abc import Callable
import json
import re
from pathlib import Path
from tts_compounds import HYPHEN, fix_compound_hyphens

DICTIONARY_PATH = Path(__file__).resolve().with_name('pronunciation_dictionary.json')
# Keep original punctuation semantics; only fix obvious OCR spacing mistakes.
BAD_PUNCT_SPACING = re.compile(r'\s+([,.!?;:])')
MISSING_SPACE = re.compile(r'([,;:!?])(?=[А-Яа-яЁё])')
EXCESSIVE_QUESTION = re.compile(r'\?{3,}')
EXCESSIVE_EXCLAMATION = re.compile(r'!{3,}')
SPACES = re.compile(r'\s+')


INTERJECTION_SEPARATOR = r'[ \t\u00a0]*[-\u2010-\u2015][ \t\u00a0]*'
INTERJECTION = re.compile(
    r'(?<![\w\-‐‑])'
    rf'(?:(?P<sound>[аеиоуюяыэём])(?:{INTERJECTION_SEPARATOR}(?P=sound)){{1,}}'
    rf'|х(?:{INTERJECTION_SEPARATOR}м){{1,}}'
    r'|(?P<spaced>(?-i:О(?:[ \t\u00a0]+О)+)))'
    r'(?![\w\-‐‑])',
    re.IGNORECASE,
)
LETTER_BEFORE = re.compile(r'(?<!\w)[A-ZА-ЯЁ][ \t\u00a0]+\Z')
LETTER_AFTER = re.compile(r'[ \t\u00a0]+[A-ZА-ЯЁ](?!\w)')


def normalize_interjections(text: str) -> str:
    """Join isolated drawn-out sounds while leaving word fragments intact."""
    def join_sound(match: re.Match[str]) -> str:
        if match.group('spaced') and (
            LETTER_BEFORE.search(text[:match.start()]) or LETTER_AFTER.match(text, match.end())
        ):
            return match.group(0)
        letters = ''.join(char for char in match.group(0) if char.isalpha())
        if len(letters) == 2 and not match.group('spaced'):
            return letters[0] + letters[1].lower() * 2
        return letters[0] + letters[1:].lower()

    return INTERJECTION.sub(join_sound, text)


# Keep the words recognizable and remove punctuation that suggests a pause.
REPETITION = re.compile(
    rf'(?<![\w\-‐‑‒])(?P<word>нет|не|да|ну|так|стоп)'
    rf'(?:[ \t]*{HYPHEN}[ \t]*(?P=word))+(?![\w\-‐‑‒])',
    re.IGNORECASE,
)
REPETITION_SEPARATOR = re.compile(rf'[ \t]*{HYPHEN}[ \t]*')


def _join_repetition(match: re.Match[str]) -> str:
    # «нет нет нет» can still induce long pauses, so give it as one group.
    separator = '' if match['word'].casefold() == 'нет' else ' '
    return REPETITION_SEPARATOR.sub(separator, match[0])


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


def prepare_text(text: str, dictionary_path: Path | None = None, *, use_dictionary: bool = True,
                 adapt_replacement: Callable[[str], str] | None = None) -> str:
    """Apply speech spelling, with optional punctuation and user-dictionary corrections."""
    if not isinstance(text, str):
        raise ValueError('Нужен текст для озвучки')
    result = normalize_interjections(text)
    if use_dictionary:
        result = SPACES.sub(' ', result).strip()
        result = BAD_PUNCT_SPACING.sub(r'\1', result)
        result = MISSING_SPACE.sub(r'\1 ', result)
        result = EXCESSIVE_QUESTION.sub('?', result)
        result = EXCESSIVE_EXCLAMATION.sub('!', result)
        for pattern, replacement in _rules_from_json(dictionary_path or DICTIONARY_PATH):
            if adapt_replacement is not None:
                replacement = adapt_replacement(replacement)
            result = pattern.sub(lambda match: _case_like(match.group(0), replacement), result)
    result = REPETITION.sub(_join_repetition, result)
    return fix_compound_hyphens(result)
