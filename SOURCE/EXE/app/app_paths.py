"""Application-local resources and per-user data for the EXE distribution."""
import os
from pathlib import Path


APP_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ["LOCALAPPDATA"]) / "LyonaSubtitleReaderEXE1226"
VOICE_PYTHON = APP_DIR.parent / "voice" / "python.exe"
VOICE_FLAGS = ("-X", "utf8", "-X", f"pycache_prefix={DATA_DIR / 'python-bytecode'}", "-u")
DEFAULT_SETTINGS = APP_DIR / "settings.json"
DICTIONARY_PATH = DATA_DIR / "pronunciation_dictionary.json"
