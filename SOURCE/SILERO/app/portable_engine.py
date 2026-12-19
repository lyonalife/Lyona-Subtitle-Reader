"""Prepare the selected engine with the bundled interpreter and start its worker."""
from __future__ import annotations

from contextlib import contextmanager
from portable_layout import enable_long_import_paths

enable_long_import_paths()

from ctypes import WinDLL
import hashlib
import io
import msvcrt
import os
from pathlib import Path, PurePosixPath
import runpy
import shutil
import subprocess
import sys
import traceback
from urllib.request import urlopen
import zipfile

from lyona_paths import configure_runtime
from portable_layout import APP_DIR, ENGINES, PORTABLE_ROOT, RUNTIME_PYTHON
from voice_protocol import await_worker_start, emit
from vc_runtime import diagnose_torch, ensure_runtime, extended

SILERO_HOME = ENGINES / 'silero-v5_6'
QWEN_HOME = ENGINES / 'qwen-0.8.10'
SILERO_ARCHIVE = PORTABLE_ROOT / 'payload' / 'silero-win64.zip'
SILERO_DIGEST = SILERO_ARCHIVE.with_suffix('.sha256')
MODEL_DIGEST = '04cc9b1d08ce38bcaa9d02c488d80d3e6806d17f7eaa7c95982f36a3cbf50b2e'
TOKENIZER_URL = 'https://raw.githubusercontent.com/nltk/nltk_data/gh-pages/packages/tokenizers/punkt_tab.zip'
TOKENIZER_DIGEST = 'e57f64187974277726a3417ca6f181ec5403676c717672eef6a748a7b20e0106'
TOKENIZER_FILES = ('abbrev_types.txt', 'collocations.tab', 'ortho_context.tab', 'sent_starters.txt')


@contextmanager
def install_at(home):
    home.parent.mkdir(parents=True, exist_ok=True)
    with home.with_suffix('.lock').open('a+b') as lock:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError('Подготовка этого движка уже выполняется в другом окне Lyona.') from exc
        staging = home.with_name(home.name + '.part')
        try:
            yield staging
        finally:
            if staging.exists():
                shutil.rmtree(staging)


def verify_digest(path, expected):
    with path.open('rb') as file:
        if hashlib.file_digest(file, 'sha256').hexdigest() != expected:
            raise ValueError(f'Контрольная сумма {path.name} не совпала. Проверьте копию ZIP.')


def install_silero():
    packages = SILERO_HOME / 'packages'
    model = SILERO_HOME / 'v5_6_ru.pt'
    if (SILERO_HOME / 'ready').is_file() and (packages / 'torch' / 'lib' / 'torch_cpu.dll').is_file() and model.is_file():
        return packages
    with install_at(SILERO_HOME) as staging:
        if (SILERO_HOME / 'ready').is_file() and (packages / 'torch' / 'lib' / 'torch_cpu.dll').is_file() and model.is_file():
            return packages
        if not SILERO_ARCHIVE.is_file() or not SILERO_DIGEST.is_file():
            raise FileNotFoundError('Пакет Silero отсутствует. Распакуйте весь исходный ZIP и повторите запуск.')
        emit('status', message='Распаковываю Silero CPU и модель v5_6_ru из локального пакета.')
        verify_digest(SILERO_ARCHIVE, SILERO_DIGEST.read_text(encoding='ascii').strip())
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir()
        with zipfile.ZipFile(SILERO_ARCHIVE) as archive:
            for info in archive.infolist():
                name = PurePosixPath(info.filename)
                if (name.is_absolute() or '..' in name.parts or ':' in info.filename or '\\' in info.filename
                        or (name.parts[0] != 'packages' and name.as_posix() != 'v5_6_ru.pt')):
                    raise ValueError('Недопустимый путь внутри пакета Silero.')
            archive.extractall(extended(staging))
        verify_digest(staging / model.name, MODEL_DIGEST)
        (staging / 'ready').write_text('v5_6_ru · torch 2.10.0+cpu\n', encoding='utf-8')
        if SILERO_HOME.exists():
            shutil.rmtree(SILERO_HOME)
        staging.rename(SILERO_HOME)
    return packages


def install_tokenizer(home):
    with urlopen(TOKENIZER_URL, timeout=30) as response:
        payload = response.read(4_319_077)
    if hashlib.sha256(payload).hexdigest() != TOKENIZER_DIGEST:
        raise ValueError('Контрольная сумма данных NLTK для Qwen не совпала.')
    target = home / 'nltk_data' / 'tokenizers' / 'punkt_tab' / 'english'
    target.mkdir(parents=True)
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        for name in TOKENIZER_FILES:
            (target / name).write_bytes(archive.read('punkt_tab/english/' + name))


def install_qwen():
    packages = QWEN_HOME / 'packages'
    if not (QWEN_HOME / 'ready').is_file():
        with install_at(QWEN_HOME) as staging:
            if not (QWEN_HOME / 'ready').is_file():
                if staging.exists():
                    shutil.rmtree(staging)
                staging.mkdir()
                emit('status', message='Устанавливаю Qwen и CUDA в эту копию Lyona. Для первой установки нужен интернет.')
                result = subprocess.run(
                    [str(RUNTIME_PYTHON), '-B', '-X', 'utf8', '-m', 'pip', '--isolated',
                     '--disable-pip-version-check', '--no-cache-dir', 'install',
                     '--index-url', 'https://pypi.org/simple', '--timeout', '30', '--retries', '2',
                     '--progress-bar', 'off', '--only-binary=:all:', '--ignore-installed',
                     '--target', str(staging / 'packages'), '-r', str(APP_DIR / 'requirements-qwen.txt')],
                    stdin=subprocess.DEVNULL, stdout=sys.stderr,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                if result.returncode:
                    raise RuntimeError('Не удалось скачать или установить Qwen/CUDA. Проверьте интернет и журнал qwen.log.')
                emit('status', message='Получаю данные токенизатора для Qwen.')
                install_tokenizer(staging)
                (staging / 'ready').write_text('Qwen 0.8.10\n', encoding='ascii')
                if QWEN_HOME.exists():
                    shutil.rmtree(QWEN_HOME)
                staging.rename(QWEN_HOME)
    os.environ['NLTK_DATA'] = str(QWEN_HOME / 'nltk_data')
    return packages



def load_portaudio(packages):
    binaries = packages / '_sounddevice_data' / 'portaudio-binaries'
    asio = binaries / 'libportaudio64bit-asio.dll'
    if 'SD_ENABLE_ASIO' in os.environ:
        if os.path.isfile(extended(asio)):
            return WinDLL(extended(asio))
        os.environ.pop('SD_ENABLE_ASIO')
    return WinDLL(extended(binaries / 'libportaudio64bit.dll'))


def main():
    await_worker_start()
    engine = sys.argv[1]
    sys.argv.pop(1)
    configure_runtime()
    try:
        if engine == 'silero':
            if not ensure_runtime():
                return 0
            packages = install_silero()
            sys.path.insert(0, extended(packages))
            portaudio = load_portaudio(packages)
            import sounddevice
            try:
                import torch
            except (OSError, ImportError) as exc:
                try:
                    diagnose_torch(packages)
                except OSError:
                    traceback.print_exc(file=sys.stderr)
                raise RuntimeError(f'{exc}\nДиагностика загрузки DLL PyTorch записана в data/logs/silero.log.') from exc
            if torch.version.cuda is not None or torch.version.hip is not None:
                raise RuntimeError('Пакет Silero должен содержать CPU-версию PyTorch.')
            worker = 'silero_obs_worker.py'
        else:
            sys.path.insert(0, str(install_qwen()))
            worker = 'qwen_obs_worker.py'
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        details = f'Не удалось подготовить {engine.capitalize()}: {exc}'
        if isinstance(exc, (ImportError, OSError)) and engine == 'silero' and getattr(exc, 'winerror', None) in (126, 127, 1114):
            details += ' Проверьте Microsoft Visual C++ Redistributable x64 по ссылке в README.'
        emit('setup_error', message=details)
        return 1
    runpy.run_path(str(APP_DIR / worker), run_name='__main__')
    return 0


if __name__ == '__main__':
    sys.exit(main())
