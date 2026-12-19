"""Isolate Inworld playback and reuse Lyona's existing caption queue."""
import json
import subprocess
import time

from inworld_credentials import key_path
from qwen_audio import MAX_GAIN
from qwen_bridge import BASE, PREFIX, PYTHON, QwenBridge

WORKER = BASE / 'inworld_obs_worker.py'
VOICES = ('Svetlana', 'Rodion')


class InworldBridge(QwenBridge):
    def _event(self, message):
        self.events.put(('log', 'Inworld: ' + str(message)))

    def prepare(self, device: str, model: str = VOICES[0]):
        if not key_path().is_file():
            raise ValueError('Введи и сохрани API-ключ Inworld.')
        if not PYTHON.is_file():
            raise ValueError('Не найден встроенный Python. Распакуйте весь ZIP.')
        with self.lock:
            if not self._alive:
                return
            if self.proc is not None and self.proc.poll() is None:
                if self.device == device:
                    return
            self.device, self.model = device, model
            self._launch(PYTHON, WORKER, (device, model), stderr=subprocess.DEVNULL)

    def say(self, text: str, device: str, tempo: float = 1.25, gain: float = 1.0,
            pronunciation: bool = True, model: str = VOICES[0], normalize: bool = False,
            preview: bool = False):
        if not text.strip():
            return
        with self.lock:
            if not self._alive:
                return
            self.prepare(device, model)
            self.pending = (text, time.perf_counter(),
                            max(1.0, min(1.50, float(tempo))),
                            max(1.0, min(MAX_GAIN, float(gain))), bool(pronunciation), bool(normalize),
                            bool(preview), model)
            self._dispatch_locked()

    def _read_events(self, session, proc):
        try:
            for line in proc.stdout:
                if line.startswith(PREFIX):
                    self._handle_worker_event(session, json.loads(line[len(PREFIX):]))
        except (OSError, ValueError):
            if session == self.session:
                self._event('Не удалось прочитать состояние потока.')
        finally:
            proc.stdout.close()
            with self.lock:
                if session == self.session and self.proc is proc:
                    super()._stop_locked()
                    self._event('Процесс Inworld завершился.')

    def _handle_worker_event(self, session, event):
        if event.get('type') != 'ready':
            super()._handle_worker_event(session, event)
            return
        with self.lock:
            if session == self.session and self._alive:
                self.ready = True
                self._event('Потоковый проигрыватель готов.')
                self._dispatch_locked()

