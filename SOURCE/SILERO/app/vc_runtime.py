"""Check and install the Microsoft v14 x64 runtime on explicit approval."""
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.error import URLError
from urllib.request import urlopen
import winreg

from portable_layout import LOG_DIR, PORTABLE_ROOT, extended
from voice_protocol import emit

MINIMUM = (14, 42)
URL = 'https://aka.ms/vc14/vc_redist.x64.exe'
SYSTEM32 = Path(os.environ['SystemRoot']) / 'System32'
KEY = r'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64'
REQUIRED_DLLS = ('msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll')
WINDOW = subprocess.CREATE_NO_WINDOW


def dll_version(path):
    dll = C.WinDLL('version', use_last_error=True)
    dll.GetFileVersionInfoSizeW.argtypes = [W.LPCWSTR, C.POINTER(W.DWORD)]
    dll.GetFileVersionInfoSizeW.restype = W.DWORD
    dll.GetFileVersionInfoW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p]
    dll.VerQueryValueW.argtypes = [C.c_void_p, W.LPCWSTR, C.POINTER(C.c_void_p), C.POINTER(W.UINT)]
    filename = str(path)
    size = dll.GetFileVersionInfoSizeW(filename, None)
    if not size:
        return ()
    data = C.create_string_buffer(size)
    ptr, length = C.c_void_p(), W.UINT()
    if not dll.GetFileVersionInfoW(filename, 0, size, data) or not dll.VerQueryValueW(
        data, '\\', C.byref(ptr), C.byref(length)
    ) or length.value < 16:
        return ()
    value = C.cast(ptr, C.POINTER(W.DWORD))[2]
    return value >> 16, value & 0xffff


def runtime_status():
    versions = []
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, KEY, 0, winreg.KEY_READ | view) as key:
                if winreg.QueryValueEx(key, 'Installed')[0] == 1:
                    version = winreg.QueryValueEx(key, 'Version')[0]
                    if re.fullmatch(r'v?\d+(?:\.\d+){1,3}', version):
                        versions.append(tuple(map(int, version.lstrip('v').split('.'))))
        except FileNotFoundError:
            continue
    libraries = {name: dll_version(SYSTEM32 / name) for name in REQUIRED_DLLS}
    version = max(versions, default=())
    print(f'VC++ x64 registry={version}; system DLL versions={libraries}', file=sys.stderr)
    return version[:2] >= MINIMUM and all(v >= MINIMUM for v in libraries.values())


def verify_installer(installer):
    ps = SYSTEM32 / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
    script = r"""
$ErrorActionPreference = 'Stop'
$file = Get-Item -LiteralPath $env:LYONA_VC_INSTALLER
$s = Get-AuthenticodeSignature -LiteralPath $file.FullName
$v = $file.VersionInfo
$identity = $v.FileDescription + ' ' + $v.ProductName + ' ' + $v.OriginalFilename
if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch '(^|,\s*)CN=Microsoft Corporation(,|$)' -or
    $identity -notmatch '(Visual C\+\+.*(Redistributable|Runtime)|VC_redist\.x64\.exe)' -or
    $identity -notmatch '(x64|amd64)' -or $v.FileMajorPart -ne 14 -or $v.FileMinorPart -lt 42) {
    throw 'The installer is not a trusted Microsoft Visual C++ v14.42+ x64 package.'
}
Write-Output ("Verified Microsoft VC++ x64 " + $v.FileVersion)
"""
    result = subprocess.run([str(ps), '-NoProfile', '-NonInteractive', '-Command', script],
                            env=dict(os.environ, LYONA_VC_INSTALLER=str(installer)),
                            stdin=subprocess.DEVNULL, capture_output=True, creationflags=WINDOW, timeout=90)
    print(result.stdout.decode('utf-8', 'replace'), result.stderr.decode('utf-8', 'replace'), file=sys.stderr)
    if result.returncode:
        raise RuntimeError('Подпись, версия или тип установщика не прошли проверку. Используйте официальный vc_redist.x64.exe от Microsoft.')


class ShellExecuteInfo(C.Structure):
    _fields_ = [('size', W.DWORD), ('mask', W.ULONG), ('window', W.HWND),
                ('verb', W.LPCWSTR), ('file', W.LPCWSTR), ('parameters', W.LPCWSTR),
                ('directory', W.LPCWSTR), ('show', C.c_int), ('instance', W.HINSTANCE),
                ('id_list', C.c_void_p), ('class_name', W.LPCWSTR), ('class_key', W.HKEY),
                ('hotkey', W.DWORD), ('icon', W.HANDLE), ('process', W.HANDLE)]


def run_installer(installer, log):
    return run_elevated(installer, ['/install', '/passive', '/norestart', '/log', str(log)])


def run_elevated(executable, arguments):
    shell = C.WinDLL('shell32', use_last_error=True)
    kernel = C.WinDLL('kernel32', use_last_error=True)
    shell.ShellExecuteExW.argtypes = [C.POINTER(ShellExecuteInfo)]
    shell.ShellExecuteExW.restype = W.BOOL
    kernel.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
    kernel.WaitForSingleObject.restype = W.DWORD
    kernel.GetExitCodeProcess.argtypes = [W.HANDLE, C.POINTER(W.DWORD)]
    kernel.CloseHandle.argtypes = [W.HANDLE]
    args = subprocess.list2cmdline(arguments)
    info = ShellExecuteInfo(size=C.sizeof(ShellExecuteInfo), mask=0x40 | 0x100,
                            verb='runas', file=str(executable), parameters=args, show=1)
    if not shell.ShellExecuteExW(C.byref(info)):
        error = C.get_last_error()
        if error == 1223:
            return error
        raise C.WinError(error)
    try:
        if kernel.WaitForSingleObject(info.process, 0xffffffff) != 0:
            raise C.WinError(C.get_last_error())
        code = W.DWORD()
        if not kernel.GetExitCodeProcess(info.process, C.byref(code)):
            raise C.WinError(C.get_last_error())
        return code.value
    finally:
        kernel.CloseHandle(info.process)


def ensure_runtime():
    """Run in the voice worker so downloads and the UAC wait leave Tk responsive."""
    if runtime_status():
        return True
    candidates = (PORTABLE_ROOT / 'vc_redist.x64.exe', PORTABLE_ROOT / 'payload' / 'vc_redist.x64.exe')
    local = next((p for p in candidates if p.is_file()), None)
    emit('vc_runtime_required', local=local is not None)
    try:
        approve = json.loads(sys.stdin.readline()).get('cmd') == 'vc_runtime_install'
    except (ValueError, AttributeError):
        approve = False
    if not approve:
        emit('status', message='Установка Microsoft Visual C++ отменена. Silero пока недоступен.')
        return False
    if runtime_status():
        return True
    # Keep the elevated installer's path and its log short. Copy the file before
    # checking it so the file selected for execution is the one that was verified.
    temp = Path(os.environ['LOCALAPPDATA']) / 'Temp'
    temp.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='LyonaVC-', dir=temp) as directory:
        installer = Path(directory) / 'vc_redist.x64.exe'
        log = Path(directory) / 'vc_redist.log'
        if local is None:
            emit('status', message='Загружаю установщик Visual C++ с сайта Microsoft.')
            try:
                with urlopen(URL, timeout=30) as reply, installer.open('wb') as out:
                    final = reply.url.lower()
                    if not final.startswith(('https://download.visualstudio.microsoft.com/', 'https://download.microsoft.com/')):
                        raise RuntimeError('Неожиданный адрес загрузки установщика Microsoft.')
                    shutil.copyfileobj(reply, out, length=1024 * 1024)
            except (URLError, TimeoutError) as exc:
                raise RuntimeError('Не удалось загрузить Visual C++. Для установки без сети положите официальный vc_redist.x64.exe рядом с LyonaSubtitleReader.exe и повторите подготовку.') from exc
        else:
            shutil.copyfile(extended(local), installer)
        verify_installer(installer)
        if runtime_status():
            return True
        emit('status', message='Устанавливаю Microsoft Visual C++ x64. Windows может запросить разрешение администратора.')
        try:
            code = run_installer(installer, log)
        finally:
            if log.is_file():
                shutil.copyfile(log, extended(LOG_DIR / 'vc_redist.log'))
        print(f'VC++ installer exit code: {code} (0x{code:08X})', file=sys.stderr)
    if code == 1223:
        emit('status', message='Установка Visual C++ отменена в окне Windows.')
        return False
    if code not in (0, 3010, 1641, 1638, 0x80070666):
        raise RuntimeError(f'Установщик Microsoft вернул код {code}. Подробности в data/logs/vc_redist.log.')
    if not runtime_status():
        if code in (3010, 1641):
            raise RuntimeError('Для завершения установки Visual C++ перезагрузите компьютер вручную, затем снова подготовьте Silero.')
        raise RuntimeError('Windows не подтвердила установку Visual C++ x64 14.42 или новее.')
    if code in (3010, 1641):
        emit('status', message='Установщик просит перезагрузку. Сначала пробую подготовить Silero с установленными библиотеками.')
    return True


def diagnose_torch(packages):
    lib = packages / 'torch' / 'lib'
    print(f'PyTorch DLL probe: Python {sys.version}; CPU {os.environ.get("PROCESSOR_IDENTIFIER", "unknown")}; path length={len(str(lib))}', file=sys.stderr)
    runtime_status()
    with os.add_dll_directory(extended(lib)):
        for path in [*(SYSTEM32 / name for name in REQUIRED_DLLS),
                     *(lib / name for name in ('libiomp5md.dll', 'uv.dll', 'c10.dll', 'shm.dll', 'torch_cpu.dll', 'torch_python.dll'))]:
            try:
                C.WinDLL(extended(path))
                print(f'  {path.name}: loaded', file=sys.stderr)
            except OSError as exc:
                print(f'  {path.name}: exists={path.is_file()}, WinError={getattr(exc, "winerror", None)}, {exc}', file=sys.stderr)
