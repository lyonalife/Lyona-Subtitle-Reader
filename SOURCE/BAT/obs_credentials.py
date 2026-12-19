"""User-scoped Windows DPAPI storage for the local OBS WebSocket password."""
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from inworld_credentials import _dpapi


def _password_path():
    return Path(os.environ['LOCALAPPDATA']) / 'LyonaSubtitleReaderBAT1226' / 'obs_password.dpapi'


def load_password():
    try:
        protected = _password_path().read_bytes()
    except FileNotFoundError:
        return ''
    return _dpapi(protected, False).decode('utf-8')


def save_password(password):
    path = _password_path()
    if not password:
        path.unlink(missing_ok=True)
        return
    protected = _dpapi(password.encode('utf-8'), True)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            file.write(protected)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
