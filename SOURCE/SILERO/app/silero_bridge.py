"""Use Lyona's newest-caption queue with the separate Silero CPU worker."""
from __future__ import annotations

import os
import time

from qwen_bridge import QwenBridge
from silero_config import DEFAULT_THREADS, DEFAULT_VOICE
from portable_layout import APP_DIR, LOG_DIR, RUNTIME_PYTHON

BOOTSTRAP = APP_DIR / 'portable_engine.py'


class SileroBridge(QwenBridge):
    log_file = LOG_DIR / 'silero.log'

    def __init__(self, events):
        super().__init__(events)
        self.threads = DEFAULT_THREADS

    def _event(self, message):
        self.events.put(('log', 'Silero: ' + str(message)))

    def prepare(self, device, model=DEFAULT_VOICE):
        with self.lock:
            self.device = device
            if not self._alive or (self.proc is not None and self.proc.poll() is None):
                return
            env = dict(os.environ, CUDA_VISIBLE_DEVICES='-1', OMP_NUM_THREADS=str(DEFAULT_THREADS),
                       MKL_NUM_THREADS=str(DEFAULT_THREADS), OPENBLAS_NUM_THREADS='1')
            self._launch(RUNTIME_PYTHON, BOOTSTRAP, ('silero',), env=env)
            self._event('Подготавливаю модель v5_6_ru для CPU.')

    def say(self, text, device, tempo=1.2, gain=1.0, pronunciation=True,
            model=DEFAULT_VOICE, normalize=False, preview=False):
        if not text.strip():
            return
        with self.lock:
            if not self._alive:
                return
            self.prepare(device, model)
            self.pending = (text, time.perf_counter(), max(0.70, min(1.50, float(tempo))),
                            1.0, bool(pronunciation), False, bool(preview), model)
            self._dispatch_locked()

    def _generation_options(self):
        return {'device': self.device, 'threads': self.threads}

    def _handle_worker_event(self, session, event):
        with self.lock:
            if session != self.session or not self._alive:
                return
            kind = event.get('type')
            if kind == 'ready':
                self.ready = True
                self._event('Модель v5_6_ru загружена. Голоса готовы.')
                self._dispatch_locked()
            elif kind == 'first_generated':
                self._event(f'{event["voice"]} · синтез {event["seconds"]:.3f} с · '
                            f'речь {event["duration"]:.2f} с.')
            elif kind == 'vc_runtime_required':
                self.events.put(('vc_runtime_required', (self, session, event['local'])))
            elif kind == 'setup_error':
                self._setup_error(event)
            elif kind in ('status', 'error'):
                self._event(event.get('message', 'Ошибка Silero'))
            elif kind == 'done' and event.get('id') == self.request_id:
                self.busy = False
                self._dispatch_locked()
            elif kind == 'first_chunk':
                self._event(f'Первый звуковой блок через {event["seconds"]:.3f} с '
                            f'(подготовка {event["text_prep"]:.3f} с, ожидание {event["queue_wait"]:.3f} с).')

    def answer_runtime_prompt(self, session, approved):
        with self.lock:
            if self.session == session and self.proc is not None and self.proc.poll() is None:
                command = 'vc_runtime_install' if approved else 'vc_runtime_cancel'
                try:
                    self._send_locked({'cmd': command})
                except (OSError, ValueError) as exc:
                    self._event(f'Не удалось ответить установщику: {exc}')

    def stop(self):
        """Cancel speech and keep the loaded model available for the next start."""
        with self.lock:
            self.pending = None
            if self.busy:
                try:
                    self._send_locked({'cmd': 'cancel', 'id': self.request_id})
                except (OSError, ValueError):
                    self._stop_locked()

    def release(self):
        with self.lock:
            self._stop_locked()

