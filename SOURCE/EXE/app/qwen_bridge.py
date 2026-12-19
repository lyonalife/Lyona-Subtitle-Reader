"""Crash-isolated bridge from the OCR app to its Qwen Native environment.
Only the newest pending live caption is queued. No subprocess runs concurrently.
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import threading
import time
from queue import Queue
from app_paths import DATA_DIR, VOICE_FLAGS, VOICE_PYTHON
from qwen_candidates import DEFAULT_PROFILE
from qwen_profiles import voice_profile
from qwen_audio import MAX_GAIN

PREFIX = 'LYONA_EVENT::'
BASE = Path(__file__).resolve().parent
WORKER = BASE / 'qwen_obs_worker.py'
PYTHON = VOICE_PYTHON
LOGFILE = DATA_DIR / 'qwen_obs_log.txt'
MAX_PENDING_AGE = 6.0


class QwenBridge:
    def __init__(self, events: Queue):
        self.events = events
        self.lock = threading.RLock()
        self.proc = None
        self.session = 0
        self.ready = False
        self.busy = False
        self.pending = None
        self.request_id = 0
        self.device = ''
        self.models_folder = ''
        self.model = DEFAULT_PROFILE
        self._alive = True

    def _event(self, message: str):
        self.events.put(('log', 'Qwen: ' + str(message)))

    def prepare(self, device: str, model: str = DEFAULT_PROFILE):
        """Launch process with model preloading. Called from UI or scan thread."""
        if not PYTHON.is_file():
            raise ValueError('Не найдена среда Qwen. Распакуй все файлы ZIP в одну папку.')
        with self.lock:
            voice_profile(model, self.models_folder)
            if not self._alive:
                return
            if self.proc is not None and self.proc.poll() is None:
                if self.device == device:
                    return
                self._stop_locked()
            self.session += 1
            tag = self.session
            self.device, self.model = device, model
            self.ready = False
            self.busy = False
            self.pending = None
            flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            try:
                self.proc = subprocess.Popen(
                    [str(PYTHON), *VOICE_FLAGS, str(WORKER), device, model, self.models_folder],
                    cwd=str(BASE), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, encoding='utf-8', errors='replace',
                    bufsize=1, creationflags=flags,
                )
            except Exception:
                self.proc = None
                raise
            thread = threading.Thread(target=self._read_events, args=(tag, self.proc), daemon=True)
            thread.start()
        self._event('Загружаю модель. Первый запуск может быть заметно дольше следующих.')

    def say(self, text: str, device: str, tempo: float = 1.0, gain: float = 1.0,
            pronunciation: bool = True, model: str = DEFAULT_PROFILE, normalize: bool = False,
            preview: bool = False):
        if not text.strip():
            return
        with self.lock:
            if not self._alive:
                return
            self.prepare(device, model)
            self.pending = (text, time.monotonic(),
                            max(1.0, min(1.35, float(tempo))),
                            max(1.0, min(MAX_GAIN, float(gain))), bool(pronunciation), bool(normalize),
                            bool(preview), model)
            self._dispatch_locked()

    def _dispatch_locked(self):
        if not self.ready or self.busy or self.pending is None:
            return
        text, added, tempo, gain, pronunciation, normalize, preview, model = self.pending
        self.pending = None
        if not preview and time.monotonic() - added > MAX_PENDING_AGE:
            self._event('Пропущена устаревшая реплика (не накапливаю задержку).')
            return
        self.request_id += 1
        self.busy = True
        try:
            cmd = json.dumps({'cmd': 'generate', 'id': self.request_id, 'text': text, 'tempo': tempo, 'gain': gain,
                              'pronunciation': pronunciation, 'normalize': normalize,
                              'queued_at': added, 'model': model}, ensure_ascii=True)
            self.proc.stdin.write(cmd + '\n')
            self.proc.stdin.flush()
        except Exception as exc:
            self.busy = False
            self._event('Не удалось отправить реплику: ' + str(exc))

    def _read_events(self, session: int, proc):
        # Keep logs bounded so long streaming sessions do not fill the disk.
        try:
            if LOGFILE.exists() and LOGFILE.stat().st_size > 2_000_000:
                archive = LOGFILE.with_name('qwen_obs_log.' + str(time.time_ns()) + '.txt')
                LOGFILE.rename(archive)
        except OSError:
            pass
        try:
            with LOGFILE.open('a', encoding='utf-8') as logfile:
                logfile.write('\n=== Qwen worker started ' + time.strftime('%Y-%m-%d %H:%M:%S') + ' ===\n')
                for line in proc.stdout:
                    if PREFIX in line:
                        try:
                            ev = json.loads(line.split(PREFIX, 1)[1].strip())
                            self._handle_worker_event(session, ev)
                        except (ValueError, TypeError) as exc:
                            logfile.write('Bad event: ' + str(exc) + '\n')
                    else:
                        logfile.write(line)
                    logfile.flush()
        except Exception as exc:
            self._event('Ошибка чтения ответов голосового движка: ' + str(exc))
        finally:
            with self.lock:
                if session == self.session and self.proc is proc and self._alive:
                    code = proc.poll()
                    self.ready = False
                    self.busy = False
                    self.pending = None
                    self.proc = None
                    self._event(f'Голосовой процесс завершился ({code}). Подробности: qwen_obs_log.txt')

    def _handle_worker_event(self, session: int, ev: dict):
        with self.lock:
            if session != self.session or not self._alive:
                return
            kind = ev.get('type')
            if kind == 'ready':
                self.ready = True
                self._event('Модель загружена. Голос готов к субтитрам!')
                self._dispatch_locked()
            elif kind == 'first_generated':
                self._event(f'Первый готовый блок Qwen через {float(ev.get("seconds", 0)):.2f} сек.')
            elif kind == 'first_chunk':
                self._event(f'Первый звуковой блок через {float(ev.get("seconds", 0)):.2f} сек. '
                            f'(подготовка текста {float(ev.get("text_prep", 0)):.3f} с; '
                            f'ожидание модели/очереди {float(ev.get("queue_wait", 0)):.3f} с).')
            elif kind == 'done':
                self.busy = False
                self._dispatch_locked()
            elif kind == 'error':
                self._event(str(ev.get('message', 'Ошибка голоса'))[:300])
                self.busy = False
                self._dispatch_locked()
            elif kind == 'status':
                self._event(str(ev.get('message', ''))[:200])

    def _stop_locked(self):
        self.session += 1
        proc = self.proc
        self.proc = None
        self.ready = False
        self.busy = False
        self.pending = None
        if proc is not None:
            try:
                if proc.poll() is None:
                    # Never call Qwen's native stop() across threads.
                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=3)
            except (OSError, subprocess.SubprocessError):
                pass
            try:
                if proc.stdin:
                    proc.stdin.close()
            except OSError:
                pass

    def stop(self):
        with self.lock:
            self._stop_locked()

    def shutdown(self):
        with self.lock:
            self._alive = False
            self._stop_locked()
