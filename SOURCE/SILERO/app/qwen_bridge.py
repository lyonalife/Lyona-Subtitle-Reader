"""Crash-isolated bridge from the OCR app to its Qwen Native environment.
Only the newest pending live caption is queued. No subprocess runs concurrently.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from queue import Queue
from qwen_candidates import DEFAULT_PROFILE
from qwen_profiles import voice_profile
from qwen_audio import MAX_GAIN
from voice_protocol import PREFIX
from voice_volume import VOLUME_ENV
from windows_job import WindowsJob
from portable_layout import APP_DIR as BASE, LOG_DIR, RUNTIME_PYTHON as PYTHON

WORKER = BASE / 'portable_engine.py'
LOGFILE = LOG_DIR / 'qwen.log'
MAX_PENDING_AGE = 6.0


class QwenBridge:
    log_file = LOGFILE

    def __init__(self, events: Queue):
        self.events = events
        self.lock = threading.RLock()
        self.proc = None
        self.job = None
        self.volume_name = None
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
            raise ValueError('Не найден встроенный Python. Распакуйте весь ZIP.')
        with self.lock:
            voice_profile(model, self.models_folder)
            if not self._alive:
                return
            if self.proc is not None and self.proc.poll() is None:
                if self.device == device:
                    return
                self._stop_locked()
            self.device, self.model = device, model
            self._launch(PYTHON, WORKER, ('qwen', device, model, self.models_folder))
        self._event('Загружаю модель. Первый запуск может быть заметно дольше следующих.')

    def _launch(self, executable, script, args=(), *, env=None, stderr=subprocess.STDOUT):
        if self.proc is not None:
            self._stop_locked()
        self.session += 1
        if self.volume_name:
            env = dict(os.environ if env is None else env, **{VOLUME_ENV: self.volume_name})
        proc = subprocess.Popen(
            [str(executable), '-B', '-X', 'utf8', '-u', str(script), *args, '--wait'],
            cwd=BASE, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=stderr, encoding='utf-8', errors='replace', bufsize=1,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            self.job = WindowsJob(proc.pid)
            proc.stdin.write('start\n')
            proc.stdin.flush()
        except Exception:
            if self.job is not None:
                self.job.close()
                self.job = None
            try:
                proc.stdin.close()
                proc.wait(timeout=3)
            finally:
                proc.stdout.close()
            raise
        self.proc = proc
        threading.Thread(target=self._read_events, args=(self.session, proc), daemon=True).start()

    def say(self, text: str, device: str, tempo: float = 1.0, gain: float = 1.0,
            pronunciation: bool = True, model: str = DEFAULT_PROFILE, normalize: bool = False,
            preview: bool = False):
        if not text.strip():
            return
        with self.lock:
            if not self._alive:
                return
            self.prepare(device, model)
            self.pending = (text, time.perf_counter(),
                            max(1.0, min(1.35, float(tempo))),
                            max(1.0, min(MAX_GAIN, float(gain))), bool(pronunciation), bool(normalize),
                            bool(preview), model)
            self._dispatch_locked()

    def _dispatch_locked(self):
        if not self.ready or self.busy or self.pending is None:
            return
        text, added, tempo, gain, pronunciation, normalize, preview, model = self.pending
        self.pending = None
        if not preview and time.perf_counter() - added > MAX_PENDING_AGE:
            self._event('Пропущена устаревшая реплика (не накапливаю задержку).')
            return
        self.request_id += 1
        self.busy = True
        try:
            self._send_locked({'cmd': 'generate', 'id': self.request_id, 'text': text,
                               'tempo': tempo, 'gain': gain, 'pronunciation': pronunciation,
                               'normalize': normalize, 'queued_at': added, 'model': model,
                               **self._generation_options()})
        except Exception as exc:
            self.busy = False
            self._event('Не удалось отправить реплику: ' + str(exc))

    def _generation_options(self):
        return {}

    def _send_locked(self, command):
        self.proc.stdin.write(json.dumps(command, ensure_ascii=True) + '\n')
        self.proc.stdin.flush()

    def _read_events(self, session: int, proc):
        # Keep logs bounded so long streaming sessions do not fill the disk.
        log = self.log_file
        try:
            if log.exists() and log.stat().st_size > 2_000_000:
                archive = log.with_name(f'{log.stem}.{time.time_ns()}{log.suffix}')
                log.rename(archive)
        except OSError:
            pass
        try:
            with log.open('a', encoding='utf-8') as logfile:
                logfile.write('\n=== Worker started ' + time.strftime('%Y-%m-%d %H:%M:%S') + ' ===\n')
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
            proc.stdout.close()
            with self.lock:
                if session == self.session and self.proc is proc:
                    code = proc.poll()
                    try:
                        self._stop_locked()
                    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                        self.ready = False
                        self._event(f'Не удалось завершить голосовой процесс: {exc}')
                    self._event(f'Голосовой процесс завершился ({code}). Подробности в {log.name}.')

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
            elif kind == 'setup_error':
                self._setup_error(ev)
            elif kind == 'error':
                self._event(str(ev.get('message', 'Ошибка голоса'))[:300])
                self.busy = False
                self._dispatch_locked()
            elif kind == 'status':
                self._event(str(ev.get('message', ''))[:200])

    def _setup_error(self, event):
        message = str(event.get('message', 'Ошибка установки голосового движка.'))
        self._event(message)
        self.events.put(('speech_setup_error', (self, message)))

    def _stop_locked(self):
        proc = self.proc
        if proc is not None:
            if self.job is not None:
                self.job.stop()
                self.job = None
            proc.wait(timeout=3)
        self.session += 1
        self.proc = None
        self.ready = False
        self.busy = False
        self.pending = None
        if proc is not None and proc.stdin:
            try:
                proc.stdin.close()
            except OSError:
                pass

    def stop(self):
        with self.lock:
            self._stop_locked()

    def shutdown(self):
        with self.lock:
            self._stop_locked()
            self._alive = False
