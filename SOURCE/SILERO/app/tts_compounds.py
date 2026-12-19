"""Join Russian compounds in speech text while retaining sentence dashes."""
import re


# An en dash often separates clauses, so it is deliberately excluded here.
HYPHEN = r'[-‐‑‒]'
PREFIXES = 'что|кто|где|когда|куда|откуда|зачем|почему|как|какой|чей|сколько|кое'
SUFFIXES = 'то|нибудь|либо'
SUFFIXED = re.compile(
    rf'(?<!\w)({PREFIXES})\s*{HYPHEN}\s*({SUFFIXES})(?!\w)', re.IGNORECASE
)
SPECIFIC = re.compile(
    rf'(?<!\w)(по)\s*{HYPHEN}\s*'
    r'(моему|твоему|нашему|вашему|своему|прежнему)(?!\w)', re.IGNORECASE
)
TAKI = re.compile(rf'(?<!\w)(всё|все)\s*{HYPHEN}\s*(таки)(?!\w)', re.IGNORECASE)
KOE = re.compile(
    rf'(?<!\w)(кое)\s*{HYPHEN}\s*(что|кто|где|как|куда|откуда|когда|какой|чей|сколько)(?!\w)', re.IGNORECASE
)
PREPOSITIONS = re.compile(
    rf'(?<!\w)(из)\s*{HYPHEN}\s*(за|под)(?!\w)', re.IGNORECASE
)


COMPOUND = re.compile(rf'(?<![\w\-‐‑‒])[А-Яа-яЁё]{{2,}}(?:{HYPHEN}[А-Яа-яЁё]{{2,}})+(?![\w\-‐‑‒])')
COMPOUND_SEPARATOR = re.compile(HYPHEN)


def _join_compound(match: re.Match[str]) -> str:
    parts = COMPOUND_SEPARATOR.split(match[0])
    # Preserve abbreviations and repeated word starts such as «за-за-зачем».
    if any(part.isupper() for part in parts) or any(
        right.casefold().startswith(left.casefold()) for left, right in zip(parts, parts[1:])
    ):
        return match[0]
    return ''.join(parts)


def fix_compound_hyphens(text: str) -> str:
    for pattern in (SUFFIXED, SPECIFIC, TAKI, KOE, PREPOSITIONS):
        text = pattern.sub(lambda match: match.group(1) + match.group(2), text)
    return COMPOUND.sub(_join_compound, text)
