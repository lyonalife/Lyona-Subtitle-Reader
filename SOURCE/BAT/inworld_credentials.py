"""Encrypt the Inworld API key for the current Windows user with DPAPI."""
import ctypes as C
from ctypes import wintypes as W
import os
from pathlib import Path
import tempfile


class Blob(C.Structure):
    _fields_ = [('size', W.DWORD), ('data', C.POINTER(C.c_ubyte))]


def key_path():
    return Path(os.environ['LOCALAPPDATA']) / 'LyonaSubtitleReaderBAT1226' / 'inworld_key.dpapi'


def _dpapi(data, protect):
    crypt = C.WinDLL('crypt32', use_last_error=True)
    release = C.WinDLL('kernel32').LocalFree
    release.argtypes = [C.c_void_p]
    release.restype = C.c_void_p
    convert = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    convert.argtypes = [C.POINTER(Blob), C.c_void_p, C.c_void_p, C.c_void_p,
                        C.c_void_p, W.DWORD, C.POINTER(Blob)]
    convert.restype = W.BOOL
    buffer = C.create_string_buffer(data)
    source = Blob(len(data), C.cast(buffer, C.POINTER(C.c_ubyte)))
    target = Blob()
    try:
        # CRYPTPROTECT_UI_FORBIDDEN with DPAPI's default user scope.
        if not convert(C.byref(source), None, None, None, None, 1, C.byref(target)):
            raise OSError('Windows не удалось обработать ключ Inworld через DPAPI.')
        return C.string_at(target.data, target.size)
    finally:
        C.memset(buffer, 0, C.sizeof(buffer))
        if target.data:
            C.memset(target.data, 0, target.size)
            release(target.data)


def save_key(value):
    key = value.strip()
    if not key or len(key) > 2048 or any(not 33 <= ord(ch) <= 126 for ch in key):
        raise ValueError('Вставь API-ключ Inworld без префикса Basic и пробелов.')
    encrypted = _dpapi(key.encode('ascii'), True)
    path = key_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            file.write(encrypted)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load_key():
    try:
        return _dpapi(key_path().read_bytes(), False).decode('ascii')
    except FileNotFoundError:
        raise ValueError('Введи и сохрани API-ключ Inworld.') from None
    except (OSError, UnicodeError):
        raise OSError('Не удалось прочитать защищённый ключ Inworld. Сохрани ключ заново.') from None
