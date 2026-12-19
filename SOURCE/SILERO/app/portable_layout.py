"""Files shipped with the portable EXE and data created by that copy."""
import os
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
PORTABLE_ROOT = APP_DIR.parent
RUNTIME_PYTHON = PORTABLE_ROOT / 'runtime' / 'python.exe'
DATA_DIR = PORTABLE_ROOT / 'data'
LOG_DIR = DATA_DIR / 'logs'
ENGINES = DATA_DIR / 'engines'

def extended(path):
    value = os.path.abspath(path)
    if value.startswith('\\\\?\\'):
        return value
    return '\\\\?\\UNC\\' + value[2:] if value.startswith('\\\\') else '\\\\?\\' + value


def enable_long_import_paths():
    # The Windows DLL loader used for .pyd files still consumes these paths.
    if len(str(PORTABLE_ROOT)) >= 185:
        sys.path[:] = [extended(path) if path else path for path in sys.path]
