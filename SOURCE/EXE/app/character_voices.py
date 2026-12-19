"""Speaker labels used only for text sent to speech synthesis."""
from colorsys import rgb_to_hsv
from itertools import groupby
import re
from statistics import median

from subtitle_logic import ZERO_INTERJECTION, tidy

DEFAULT_CHARACTERS = {
    'male': ('Джейсон', 'Кэл', 'Коп'),
    'female': ('Лусия', 'Стефани'),
}


def character_dictionary(groups):
    """Validate both lists, retaining display spelling and rejecting ambiguous names."""
    names = {}
    lookup = {}
    for gender in DEFAULT_CHARACTERS:
        values = groups[gender]
        if not isinstance(values, (list, tuple)):
            raise ValueError('Укажи по одному имени на строку.')
        names[gender] = []
        for value in values:
            if not isinstance(value, str) or ':' in value or '\n' in value or '\r' in value:
                raise ValueError('Имя должно занимать одну строку и не содержать двоеточие.')
            name = value.strip()
            if not name:
                continue
            key = name.casefold()
            if key in lookup:
                if lookup[key] != gender:
                    raise ValueError(f'«{name}» есть в обоих списках.')
                continue
            names[gender].append(name)
            lookup[key] = gender
    return names, lookup


BRACKETED = re.compile(r'[\[［][^\[\]［］]*[\]］]')
OPEN_ANNOTATION = re.compile(r'[\[［][^\]］]*\Z')
KNOWN_CUE_END = re.compile(
    r'(?<![\w-])(?:по[-‐‑–— ]испански|сме[её]тся|вздыхает)[ \t]*[\]］]',
    re.IGNORECASE,
)
COLON_SIGNS = ':：﹕∶꞉︓'
CLOSE_ANNOTATION = re.compile(rf'(^|[\n{COLON_SIGNS}.!?…])([^\n{COLON_SIGNS}.!?…\[\]［］]+[\]］])')
MASKED_ANNOTATION = re.compile(r'[^\n]')
BRACKET = re.compile(r'[\[\]［］]')
FRAGMENT_BOUNDARY = re.compile(r'(\n|[.!?…;]+(?=[ \t\r\n]|$)|[ \t]+[–—][ \t]+|\|)')
LETTER_WORD = re.compile(r'[^\W\d_]+')
SPEAKER_COLON = re.compile(f'[{COLON_SIGNS}]')
_NUMBER_BEFORE_ZERO = re.compile(
    r'(?:\d[\s.,:/\-‐‑–—−]*|[№$€₽£¥+−]\s*|-'
    r'|\b(?:год|дата|время|сумма|цена|стоимость|баланс|сч[её]т|код|номер|телефон|индекс|версия|координаты|числа|значения|итого)\s*[:=]?\s*)\Z',
    re.IGNORECASE,
)
_NUMBER_AFTER_ZERO = re.compile(
    r'\s*(?:(?:[.,:/\-‐‑–—−]\s*)?\d|[%‰$€₽£¥]'
    r'|(?:руб(?:ль|ля|лей)?|коп(?:ейка|ейки|еек)?|евро|доллар(?:а|ов)?|usd|eur|rub|тыс|млн|млрд|р'
    r'|кг|км|мм|час(?:а|ов)?|минут(?:а|ы)?|секунд(?:а|ы)?)(?!\w))',
    re.IGNORECASE,
)
OCR_SPEAKER = re.compile(
    r'^[ \t\r\n\0]*(?P<dash>[-–—][ \t]+)?'
    r"(?P<label>[^\W\d_]+(?:[ '\u2019\u2010\u2011-]+[^\W\d_]+){0,4})[ \t]*"
    r'(?P<separator>[;；﹔·]|,|\.{1,2})(?!\.)'
)


def _mask_span(text):
    return MASKED_ANNOTATION.sub('\0', text)


def _mask_annotations(text):
    # Keep offsets aligned with the OCR text, including across line breaks.
    while BRACKETED.search(text):
        text = BRACKETED.sub(lambda match: _mask_span(match[0]), text)
    # A cropped or still appearing subtitle can reach OCR with only one bracket.
    text = OPEN_ANNOTATION.sub(lambda match: _mask_span(match[0]), text)
    text = KNOWN_CUE_END.sub(lambda match: _mask_span(match[0]), text)
    return CLOSE_ANNOTATION.sub(lambda match: match[1] + _mask_span(match[2]), text)


def _normalize_zero_interjections(caption):
    def replace(match):
        if (_NUMBER_BEFORE_ZERO.search(caption[:match.start()])
                or _NUMBER_AFTER_ZERO.match(caption, match.end())):
            return match[0]
        # Keep the OCR offsets and leave punctuation cleanup to character_speech.
        return 'Ооо' + '\0' * (len(match[0]) - 3)

    return ZERO_INTERJECTION.sub(replace, caption)


def _restore_line_breaks(source, masked, source_lines):
    if len(source_lines) < 2:
        return masked
    layout = '\n'.join(' '.join(line.split()) for line in source_lines)
    flat_layout = layout.replace('\n', ' ')
    # The tracker still uses OCR's flattened text. Project only when aligned.
    if tidy(flat_layout) != source:
        return masked
    start = flat_layout.find(source)
    return ''.join('\n' if original == '\n' else char
                   for original, char in zip(layout[start:start + len(source)], masked))


def _looks_uppercase(fragment):
    letters = [char for char in fragment if char.isupper() or char.islower()]
    capitals = sum(char.isupper() for char in letters)
    if capitals == len(letters):
        return capitals > 1
    if capitals < 7 or capitals * 5 < len(letters) * 3:
        return False

    # Windows OCR can lower-case parts of a caption drawn entirely in capitals.
    # Require evidence beyond an ordinary initial capital or a short acronym.
    words = LETTER_WORD.findall(fragment)
    if len(words) < 2:
        return capitals >= 8 and fragment.strip()[:2].isupper() and len(letters) - capitals <= 2
    mixed_word = any(2 <= sum(char.isupper() for char in word) < len(word) for word in words)
    if mixed_word and any(word.isupper() and len(word) >= 5 for word in words):
        return True
    if capitals * 3 < len(letters) * 2:
        return False
    if sum(word.isupper() and len(word) >= 3 for word in words) >= 2 or mixed_word:
        return True
    return (len(words) == 2 and words[0].isupper() and len(words[0]) >= 7
            and words[1].islower() and len(words[1]) <= 4
            and not any(quote in fragment for quote in '"«»“”'))


def _mask_uppercase(text, *, keep_last=False):
    parts = FRAGMENT_BOUNDARY.split(text)
    uppercase = [_looks_uppercase(part) for part in parts[::2]]
    if keep_last:
        uppercase[-1] = False
    for index, skip in enumerate(uppercase):
        if skip:
            parts[2 * index] = _mask_span(parts[2 * index])
        if index + 1 < len(uppercase):
            boundary = parts[2 * index + 1]
            if skip or (uppercase[index + 1] and boundary.strip() in ('–', '—', '|')):
                parts[2 * index + 1] = _mask_span(boundary)
    return ''.join(parts)


def _spoken_fragment(text, source, speech):
    flat_source = source.replace('\n', ' ')
    start = flat_source.rfind(text)
    if start >= 0:
        return speech[start:start + len(text)]

    # When some OCR lines repeat, the tracker joins only the changed lines.
    remaining = text
    parts = []
    offset = 0
    for line in source.split('\n'):
        if remaining == line or remaining.startswith(line + ' '):
            parts.append(speech[offset:offset + len(line)])
            remaining = remaining[len(line):].lstrip()
            if not remaining:
                return ' '.join(parts)
        offset += len(line) + 1
    return None


def _speaker_key(prefix):
    prefix = prefix.replace('\0', ' ').strip()
    return ' '.join(prefix.lstrip('-–—').split()).casefold()


def _speaker_colon(text, known_names, qwen):
    colon = SPEAKER_COLON.search(text)
    if qwen and colon:
        left = text[:colon.start()].rstrip(' \t')
        right = text[colon.end():].lstrip(' \t')
        if (right[:1].isdigit() and _speaker_key(left) not in known_names
                and (left[-1:].isdigit() or _NUMBER_BEFORE_ZERO.search(left))):
            return None
    return colon


def _speaker_boundary(text, known_names, qwen=False):
    colon = _speaker_colon(text, known_names, qwen)
    limit = colon.start() if colon else len(text)
    if colon:
        name = _speaker_key(text[:limit])
        if name in known_names:
            return name, colon.end()
    alternate = OCR_SPEAKER.match(text)
    if (qwen and alternate and alternate['separator'] == ','
            and alternate['label'].casefold() in ('а', 'о', 'э', 'у')
            and _speaker_key(alternate['label']) not in known_names):
        alternate = None
    if alternate and alternate.start('separator') < limit:
        label = alternate['label']
        name = _speaker_key(label)
        marker = alternate['separator']
        tail = text[alternate.end():]
        following = tail.lstrip(' \t\r\n\0')
        words = label.split()
        body_starts_sentence = following[:1].isupper()
        local_colon = colon is not None and '\n' not in tail[:limit - alternate.end()]
        reply_word = LETTER_WORD.match(following)
        if (marker in ('；', '﹔', '·', '..') or alternate['dash']
                or (marker == ';' and (not following or body_starts_sentence or name in known_names))
                or (marker == '.' and name in known_names)
                or (marker == ',' and name in known_names and body_starts_sentence
                    and _speaker_key(following.split(maxsplit=1)[0]) not in known_names)
                or (marker == '.' and len(words) > 1 and label[0].isupper()
                    and tail.lstrip(' \t\0')[:1].isupper()
                    and not _looks_uppercase(label)
                    and (all(word[0].isupper() for word in words)
                         or (local_colon and len(words) == 2 and reply_word and len(reply_word[0]) > 1)))):
            return name, alternate.end()

    # Keep looking past an exact short name: another dictionary entry may
    # include the surname. An already supported boundary can extend to that
    # exact match even if OCR lowercased the beginning of the reply.
    if known_names:
        leading = text.lstrip(' \t\r\n\0-–—')
        start = len(text) - len(leading)
        longest = None
        for whitespace in re.finditer(r'[ \t\r\n]+', leading[:limit - start]):
            name = _speaker_key(leading[:whitespace.start()])
            body_start = start + whitespace.end()
            if name not in known_names or not leading[:1].isupper():
                continue
            if colon is not None and _speaker_key(text[body_start:limit]) in known_names:
                continue
            reply = text[body_start:]
            extends = longest is not None and name.startswith(longest[0] + ' ')
            if reply[:1].isupper() or (extends and LETTER_WORD.match(reply)):
                longest = name, body_start
        if longest is not None:
            return longest
    if colon:
        prefix = _mask_uppercase(text[:colon.start()], keep_last=True)
        return _speaker_key(prefix), colon.end()
    return None, 0


def _mask_following_labels(body, first_name, known_names, qwen=False):
    lines = body.split('\n')
    for index in range(1, len(lines)):
        line = lines[index]
        name, end = _speaker_boundary(line, known_names, qwen)
        if end and (name in known_names or name == first_name
                    or line.lstrip(' \t\0')[:1] in ('-', '–', '—')):
            lines[index] = ' ' * end + line[end:]
    return '\n'.join(lines)


def _speaker_and_body(masked, known_names, qwen=False):
    first_line, newline, remaining = masked.partition('\n')
    colon = _speaker_colon(first_line, known_names, qwen)
    if colon and _speaker_key(first_line[:colon.start()]) not in known_names and _looks_uppercase(first_line):
        # OCR can put the number on a separate line in a heading like «ГЛАВА: 2026».
        end = len(first_line)
        after_label = first_line[colon.end():]
        if newline and not after_label.strip('\0 \t'):
            after_label = remaining.partition('\n')[0]
            end += 1 + len(after_label)
        if after_label.strip('\0 \t') and not LETTER_WORD.search(after_label):
            masked = _mask_span(masked[:end]) + masked[end:]
    name, end = _speaker_boundary(masked, known_names, qwen)
    body = _mask_following_labels(masked[end:], name, known_names, qwen)
    return name, ' ' * end + _mask_uppercase(body)


# The glyph projection is used only after the tracker has accepted a caption.
_GLYPH_LEVELS = [0] * 150 + [255] * 106
_VISUAL_LABEL = re.compile(r"[^\W\d_]+(?:[-’' ][^\W\d_]+)*\Z")


def _ink_spans(projection, gap=1):
    spans = []
    for value, group in groupby(enumerate(projection), lambda pair: bool(pair[1])):
        if not value:
            continue
        indexes = [index for index, _ in group]
        start, end = indexes[0], indexes[-1] + 1
        if spans and start - spans[-1][1] < gap:
            spans[-1] = spans[-1][0], end
        else:
            spans.append((start, end))
    return spans


def _glyph_rows(image):
    width, height = image.size
    mask = image.convert('L').point(_GLYPH_LEVELS)
    center = mask.crop((width * 2 // 5, 0, width * 3 // 5, height))
    rows = []
    for top, bottom in _ink_spans(center.getprojection()[1], gap=3):
        size = bottom - top
        if not 7 <= size <= height * 0.53:
            continue
        projection = mask.crop((0, top, width, bottom)).getprojection()[0]
        phrases = _ink_spans(projection, gap=max(16, round(size * 2.2)))
        central = [(left, right) for left, right in phrases
                   if width * 0.30 <= (left + right) / 2 <= width * 0.70
                   and left > 1 and right < width - 1]
        if len(central) != 1:
            continue
        left, right = central[0]
        if right - left < 2 * size:
            continue
        rows.append((top, bottom, left, projection[left:right]))
    return rows


def _ink_color(pixels, box):
    left, top, right, bottom = box
    stride = 2 if (right - left) * (bottom - top) >= 450 else 1
    bright = [(r + 2*g + b, r, g, b)
              for y in range(top, bottom, stride)
              for x in range(left, right, stride)
              for r, g, b in (pixels[x, y],) if r + 2*g + b >= 620]
    if len(bright) < 6:
        return None
    bright.sort(reverse=True)
    core = bright[:max(6, len(bright) // 3)]
    rgb = tuple(median([pixel[channel] for pixel in core]) for channel in (1, 2, 3))
    hue, saturation, _ = rgb_to_hsv(*rgb)
    return hue, saturation


def _canonical_name(label, known_names):
    if label in known_names:
        return label
    if sum(char.isalpha() for char in label) < 5:
        return None

    def one_edit(a, b):
        if len(a) > len(b):
            a, b = b, a
        if len(b) - len(a) > 1:
            return False
        for index, char in enumerate(a):
            if char != b[index]:
                return a[index + (len(a) == len(b)):] == b[index + 1:]
        return len(a) != len(b)

    candidates = [name for name in known_names if sum(c.isalpha() for c in name) >= 5
                  and one_edit(label, name)]
    return candidates[0] if len(candidates) == 1 else None


def _visual_prefix(source, first_line, image, known_names, line_count, qwen=False):
    tokens = list(re.finditer(r'\S+', first_line))
    if len(tokens) < 2 or not source.startswith(first_line):
        return None
    colon = _speaker_colon(first_line, known_names, qwen)
    if qwen and colon is None and SPEAKER_COLON.search(first_line):
        return None  # Numeric labels must not trigger the color-based fallback.
    if colon and _speaker_key(first_line[:colon.start()]) in known_names:
        return None  # The existing parser already knows the voice and boundary.
    rgb = image if image.mode == 'RGB' else image.convert('RGB')
    rows = _glyph_rows(rgb)
    if len(rows) != line_count:
        return None
    top, bottom, left, projection = rows[0]
    height = bottom - top
    variants = (_ink_spans(projection, gap=max(4, round(height * gap)))
                for gap in (0.25, 0.31, 0.37))
    calibrated = [spans for spans in variants if len(spans) == len(tokens)]
    if not calibrated or any(spans != calibrated[0] for spans in calibrated):
        return None
    spans = calibrated[0]
    sizes = [sum(char.isalnum() for char in token[0]) for token in tokens]
    for (a, b), size in zip(spans, sizes):
        # Agreement with OCR word lengths guards against aligning a different
        # row or an unrelated set of bright shapes to the recognized text.
        if size and not height * max(0.13, size * 0.19) <= b - a <= height * (size * 0.95 + 0.5):
            return None
    pixels = rgb.load()
    colors = [_ink_color(pixels, (left + a, top, left + b, bottom)) for a, b in spans[:7]]
    if not colors[0] or colors[0][1] < 0.052:
        return None
    for index in range(1, min(6, len(colors))):
        color = colors[index]
        if color is None:
            return None
        hue_distance = abs(colors[0][0] - color[0])
        if color[1] >= 0.055 and min(hue_distance, 1 - hue_distance) <= 0.10:
            continue
        if color[1] > 0.042 or colors[0][1] - color[1] < 0.034:
            return None
        following = colors[index + 1:index + 3]
        if following and not any(value and value[1] <= 0.048 for value in following):
            return None
        end = tokens[index].start()
        prefix = first_line[:end].strip()
        label = prefix.rstrip(COLON_SIGNS + ';；﹔·,.').strip()
        if not _VISUAL_LABEL.fullmatch(label):
            return None
        name = _speaker_key(label)
        canonical = _canonical_name(name, known_names)
        if colon and (colon.start() < len(label) or colon.start() >= end):
            return None
        if not canonical and not prefix.endswith(tuple(COLON_SIGNS)):
            if not (colors[0][1] >= 0.095 and label[0].isupper() and tokens[index][0][0].isupper()):
                return None
        return canonical or name, end
    return None


def character_speech(text, source_caption=None, source_lines=(), *, known_names=(),
                     source_image=None, qwen=False):
    """Prepare only the spoken text and retain the original speaker for lookup."""
    fragment = None
    has_zero_interjection = ZERO_INTERJECTION.search(text) is not None
    if source_caption is not None:
        source = tidy(source_caption)
        masked = tidy(source_caption, mask=_mask_annotations) if BRACKET.search(source_caption) else source
        masked = _restore_line_breaks(source, masked, source_lines)
        if has_zero_interjection:
            masked = _normalize_zero_interjections(masked)
        name, speech = _speaker_and_body(masked, known_names, qwen)
        fragment = _spoken_fragment(text, source, speech.replace('\n', ' '))
        if source_image is not None and source_lines:
            first = tidy(source_lines[0])
            aligned = masked.partition('\n')[0]
            if len(first) == len(aligned) and first and '\n' not in first:
                try:
                    hint = _visual_prefix(source, first, source_image, known_names,
                                          sum(bool(tidy(line)) for line in source_lines), qwen)
                except Exception:
                    hint = None
                if hint:
                    visual_name, end = hint
                    # Only mask the verified prefix; retain the existing speech cleanup.
                    patched = ' ' * end + speech[end:]
                    result = _spoken_fragment(text, source, patched.replace('\n', ' '))
                    if result is not None and result.strip(' \t\r\n\0') and any(c.isalnum() for c in result):
                        fragment, name = result, visual_name
    if fragment is None:
        masked = _mask_annotations(text)
        if has_zero_interjection:
            masked = _normalize_zero_interjections(masked)
        name, fragment = _speaker_and_body(masked, known_names, qwen)
    fragment = re.sub(r' *\0[ \0]*(?=[,.;:!?…])', '', fragment)
    return ' '.join(fragment.replace('\0', ' ').split()), name
