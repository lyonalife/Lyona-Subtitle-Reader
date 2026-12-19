"""Silero v5.6 voices, CPU settings and local runtime paths."""
from hashlib import blake2s

from portable_layout import ENGINES

GROUP_VOICES = {
    'male': ('aidar', 'eugene'),
    'female': ('baya', 'kseniya', 'xenia'),
}
VOICES = GROUP_VOICES['male'] + GROUP_VOICES['female']
DEFAULT_VOICE = 'eugene'
DEFAULT_SPEED = 120
DEFAULT_THREADS = 2
THREADS = (1, 2, 4)
TEMPOS = {f'{speed}%': speed / 100 for speed in range(70, 151, 5)}
SAMPLE_RATE = 24_000
MODEL = ENGINES / 'silero-v5_6' / 'v5_6_ru.pt'


def group_voice(name: str, gender: str) -> str:
    voices = GROUP_VOICES[gender]
    # The dictionary provides a case-folded name. A stable hash keeps its voice across restarts.
    digest = blake2s(name.encode('utf-8'), digest_size=2).digest()
    return voices[int.from_bytes(digest, 'big') % len(voices)]
