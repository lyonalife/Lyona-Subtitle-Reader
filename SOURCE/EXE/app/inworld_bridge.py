"""Isolate Inworld playback and reuse Lyona's existing caption queue."""
import ctypes as C
from ctypes import wintypes as W
import json
import subprocess
import threading
import time

from app_paths import VOICE_FLAGS
from inworld_credentials import key_path
from qwen_audio import MAX_GAIN
from qwen_bridge import BASE, PREFIX, PYTHON, QwenBridge

WORKER = BASE / 'inworld_obs_worker.py'
VOICES = ('Svetlana', 'Rodion')


class ProcessEntry(C.Structure):
    _fields_ = [('size', W.DWORD), ('usage', W.DWORD), ('pid', W.DWORD),
                ('heap', C.c_size_t), ('module', W.DWORD), ('threads', W.DWORD),
                ('parent', W.DWORD), ('priority', W.LONG), ('flags', W.DWORD),
                ('name', W.WCHAR * 260)]


def stop_process_tree(proc):
    if proc is None or proc.poll() is not None:
        return
    api = C.WinDLL('kernel32', use_last_error=True)
    for name, result, args in (
        ('CreateToolhelp32Snapshot', W.HANDLE, (W.DWORD, W.DWORD)),
        ('Process32FirstW', W.BOOL, (W.HANDLE, C.POINTER(ProcessEntry))),
        ('Process32NextW', W.BOOL, (W.HANDLE, C.POINTER(ProcessEntry))),
        ('OpenProcess', W.HANDLE, (W.DWORD, W.BOOL, W.DWORD)),
        ('TerminateProcess', W.BOOL, (W.HANDLE, W.UINT)),
        ('WaitForSingleObject', W.DWORD, (W.HANDLE, W.DWORD)),
        ('CloseHandle', W.BOOL, (W.HANDLE,)),
    ):
        fn = getattr(api, name)
        fn.restype = result
        fn.argtypes = args

    def children():
        snapshot = api.CreateToolhelp32Snapshot(2, 0)
        if snapshot == C.c_void_p(-1).value:
            raise C.WinError(C.get_last_error())
        try:
            pids = set()
            entry = ProcessEntry()
            entry.size = C.sizeof(entry)
            exists = api.Process32FirstW(snapshot, C.byref(entry))
            while exists:
                if entry.parent == proc.pid and entry.name.casefold() == 'python.exe':
                    pids.add(entry.pid)
                exists = api.Process32NextW(snapshot, C.byref(entry))
            if C.get_last_error() != 18:  # ERROR_NO_MORE_FILES
                raise C.WinError(C.get_last_error())
            return pids
        finally:
            api.CloseHandle(snapshot)

    def open_child(pid):
        return api.OpenProcess(0x00100001, False, pid)  # SYNCHRONIZE | TERMINATE

    # Keep handles before stopping the launcher. Enumerate again to catch an
    # interpreter that the launcher started between the first snapshot and exit.
    handles = {}
    try:
        for pid in children():
            handle = open_child(pid)
            if handle:
                handles[pid] = handle
        proc.terminate()
        proc.wait(timeout=3)
        for pid in children() - handles.keys():
            child = open_child(pid)
            if child:
                handles[pid] = child
            else:
                error = C.get_last_error()
                if error not in (5, 87, 1168):
                    raise C.WinError(error)
                # A child exiting with the launcher can still appear in the snapshot.
                time.sleep(0.05)
                if pid in children():
                    child = open_child(pid)
                    if not child:
                        raise C.WinError(C.get_last_error())
                    handles[pid] = child
        for child in handles.values():
            if api.WaitForSingleObject(child, 0) != 0:
                if not api.TerminateProcess(child, 0):
                    error = C.get_last_error()
                    if api.WaitForSingleObject(child, 100) != 0:
                        raise C.WinError(error)
                if api.WaitForSingleObject(child, 3000) != 0:
                    raise RuntimeError('Не удалось выгрузить голосовой процесс.')
    finally:
        for child in handles.values():
            api.CloseHandle(child)


class InworldBridge(QwenBridge):
    def _event(self, message):
        self.events.put(('log', 'Inworld: ' + str(message)))

    def prepare(self, device: str, model: str = VOICES[0]):
        if not key_path().is_file():
            raise ValueError('Введи и сохрани API-ключ Inworld.')
        if not PYTHON.is_file():
            raise ValueError('Не найдена аудиосреда Lyona. Распакуй все файлы ZIP в одну папку.')
        with self.lock:
            if not self._alive:
                return
            if self.proc is not None and self.proc.poll() is None:
                if self.device == device:
                    return
            if self.proc is not None:
                self._stop_locked()
            self.session += 1
            tag = self.session
            self.device, self.model = device, model
            self.proc = subprocess.Popen(
                [str(PYTHON), *VOICE_FLAGS, str(WORKER), device, model],
                cwd=str(BASE), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, encoding='utf-8', errors='replace',
                bufsize=1, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            threading.Thread(target=self._read_events, args=(tag, self.proc), daemon=True).start()

    def say(self, text: str, device: str, tempo: float = 1.25, gain: float = 1.0,
            pronunciation: bool = True, model: str = VOICES[0], normalize: bool = False,
            preview: bool = False):
        if not text.strip():
            return
        with self.lock:
            if not self._alive:
                return
            self.prepare(device, model)
            self.pending = (text, time.monotonic(),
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

    def _stop_locked(self):
        stop_process_tree(self.proc)
        super()._stop_locked()
