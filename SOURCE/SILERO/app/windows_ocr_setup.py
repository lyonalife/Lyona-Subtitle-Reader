"""Check WinRT OCR and install the single Russian optional feature on request."""
import os
from pathlib import Path
import subprocess

from portable_layout import LOG_DIR
from vc_runtime import run_elevated
from windows_ocr import POWERSHELL, WORKER


CAPABILITY = 'Language.OCR~~~ru-RU~0.0.1.0'
DISM = Path(os.environ['SystemRoot']) / 'System32' / 'dism.exe'


def russian_ocr_available():
    result = subprocess.run(
        [str(POWERSHELL), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
         '-File', str(WORKER), '-CheckRussian'],
        stdin=subprocess.DEVNULL, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=15,
    )
    if result.returncode in (0, 3):
        return result.returncode == 0
    print(result.stderr.decode('utf-8', 'replace'), flush=True)
    raise RuntimeError(f'Проверка Windows OCR завершилась с кодом {result.returncode}.')


def install_russian_ocr():
    if russian_ocr_available():
        return 'ready'
    code = run_elevated(DISM, ['/Online', '/Add-Capability', f'/CapabilityName:{CAPABILITY}',
                               '/NoRestart', f'/LogPath:{LOG_DIR / "windows-ocr-install.log"}'])
    print(f'Windows OCR DISM exit code 0x{code:08X}', flush=True)
    if code == 1223:
        return 'canceled'
    if code not in (0, 3010) and not russian_ocr_available():
        raise RuntimeError(f'Windows не установила русский OCR (0x{code:08X}). '
                           'Проверьте интернет и доступ к Центру обновления Windows. '
                           'Подробности в data/logs/windows-ocr-install.log.')
    if russian_ocr_available():
        return 'ready'
    if code == 3010:
        return 'restart'
    raise RuntimeError('Windows завершила установку, но русский OCR ещё недоступен. '
                       'Проверьте состояние компонента в параметрах Windows.')
