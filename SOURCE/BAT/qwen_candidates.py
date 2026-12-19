"""Reference audio and transcripts for the Qwen 1.7B ICL voices."""

DEFAULT_PROFILE = "1.7-designed-warm-icl"
REFERENCE_VARIANTS = {}
REFERENCE_LABELS = {}

REFERENCE_VARIANTS['1.7-designed-warm-icl'] = ('designed-warm', 'Привет. Я рада тебя видеть. Давай немного отдохнём, а потом вместе решим, куда идти дальше. Всё будет хорошо.')
REFERENCE_LABELS['1.7-designed-warm-icl'] = 'Qwen 1.7B — Мягкий и тёплый (ICL)'

REFERENCE_VARIANTS['1.7-designed-medium-low-icl'] = ('designed-medium-low', 'Привет. Я уже здесь. Давай спокойно разберёмся, что случилось, а потом решим, куда идти дальше. Я помогу тебе.')
REFERENCE_LABELS['1.7-designed-medium-low-icl'] = 'Qwen 1.7B — Умеренно низкий (ICL)'

ROLE_TRANSCRIPT = 'Привет. Я уже здесь. Давай спокойно разберёмся, что случилось, а потом решим, куда идти дальше. Я помогу тебе.'

REFERENCE_VARIANTS['1.7-warm-baritone-icl'] = ('warm-baritone', ROLE_TRANSCRIPT)
REFERENCE_LABELS['1.7-warm-baritone-icl'] = 'Qwen 1.7B — Тёплый баритон (ICL)'

REFERENCE_VARIANTS['1.7-soft-unhurried-icl'] = ('soft-unhurried', ROLE_TRANSCRIPT)
REFERENCE_LABELS['1.7-soft-unhurried-icl'] = 'Qwen 1.7B — Мягкий и неторопливый (ICL)'

REFERENCE_VARIANTS['1.7-confident-icl'] = ('confident', ROLE_TRANSCRIPT)
REFERENCE_LABELS['1.7-confident-icl'] = 'Qwen 1.7B — Уверенный (ICL)'

REFERENCE_VARIANTS['1.7-slightly-low-icl'] = ('slightly-low', ROLE_TRANSCRIPT)
REFERENCE_LABELS['1.7-slightly-low-icl'] = 'Qwen 1.7B — Слегка низкий (ICL)'

REFERENCE_VARIANTS['1.7-designed-medium-low-expressive-icl'] = ('01-calm', 'Эй, погоди. Ты это тоже слышал? Я думал, тут никого нет. Ладно, держись рядом. Видишь свет у ворот? Вот туда нам и нужно. Только тихо, хорошо?')
REFERENCE_LABELS['1.7-designed-medium-low-expressive-icl'] = 'Умеренно низкий — выразительный'

QWEN_ROLE_PROFILES = ('1.7-warm-baritone-icl', '1.7-soft-unhurried-icl', '1.7-confident-icl', '1.7-slightly-low-icl',
                      '1.7-designed-warm-icl', '1.7-designed-medium-low-icl',
                      '1.7-designed-medium-low-expressive-icl')
QWEN_ROLE_DEFAULTS = {'male': '1.7-soft-unhurried-icl', 'female': '1.7-slightly-low-icl'}

# Saved profile IDs from the builds that used character-based filenames.
LEGACY_QWEN_PROFILES = {
    '1.7-jason-baritone-icl': '1.7-warm-baritone-icl',
    '1.7-lucia-confident-icl': '1.7-confident-icl',
    '1.7-supporting-men-icl': '1.7-soft-unhurried-icl',
    '1.7-supporting-women-icl': '1.7-slightly-low-icl',
}

# Earlier builds persisted their two default assignments as ordinary settings.
# Remove these exact legacy entries when reading an older settings file.
LEGACY_QWEN_PRESETS = {
    ('джейсон', '1.7-jason-baritone-icl'),
    ('лусия', '1.7-lucia-confident-icl'),
}
