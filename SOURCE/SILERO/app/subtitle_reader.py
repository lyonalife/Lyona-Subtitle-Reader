"""Lyona · Субтитры OBS и озвучка через выбранный движок."""
from __future__ import annotations

import base64
from contextlib import ExitStack
import csv
import ctypes
from io import BytesIO
import json
import logging
from math import log10
import subprocess
from pathlib import Path
from queue import Empty, Full, Queue
import sys
from tempfile import NamedTemporaryFile
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import webbrowser

from PIL import Image, ImageTk
import pygame
import obsws_python

from subtitle_logic import SubtitleTracker
from character_voices import DEFAULT_CHARACTERS, character_dictionary, character_speech
from windows_ocr import WindowsOCR
from windows_ocr_setup import install_russian_ocr, russian_ocr_available
import video_capture
import window_placement
import windows_capture
from qwen_bridge import QwenBridge
from qwen_profiles import (MODEL_DOWNLOAD_BASE, MODEL_FILENAMES, MissingQwenModels,
                           qwen_model_files, qwen_models_directory)
from inworld_bridge import InworldBridge, VOICES as INWORLD_VOICES
from inworld_credentials import save_key as save_inworld_key
from obs_credentials import load_password as load_obs_password, save_password as save_obs_password
from qwen_candidates import (DEFAULT_PROFILE, LEGACY_QWEN_PRESETS, LEGACY_QWEN_PROFILES, REFERENCE_LABELS,
                             QWEN_ROLE_DEFAULTS, QWEN_ROLE_PROFILES)
from qwen_audio import MAX_GAIN, MAX_GAIN_DB
from lyona_paths import APP_DIR, configure_runtime
from portable_layout import DATA_DIR, LOG_DIR
from silero_bridge import SileroBridge
from voice_volume import SpeechVolume
from silero_config import (DEFAULT_SPEED as SILERO_DEFAULT_SPEED, DEFAULT_THREADS as SILERO_DEFAULT_THREADS,
                           DEFAULT_VOICE as SILERO_DEFAULT_VOICE, TEMPOS as SILERO_TEMPOS,
                           THREADS as SILERO_THREADS, VOICES as SILERO_VOICES,
                           group_voice as silero_group_voice)


# obsws-python logs the supplied OBS password at INFO in its connection message.
logging.getLogger('obsws_python.baseclient.ObsClient').setLevel(logging.WARNING)

WINDOWS_OCR = 'Windows OCR'
OBS_CAPTURE = 'OBS WebSocket'
CAPTURE_MODES = (OBS_CAPTURE, windows_capture.SCREEN, video_capture.MODE)
AUTO_MONITOR = 'auto-primary'
CONFIG_FILE = DATA_DIR / "settings.json"
OCR_TIMING_FILE = LOG_DIR / "ocr_timing.csv"
COLORS = {
    "bg": "#10191b", "panel": "#172629", "panel2": "#203135",
    "fg": "#f5f7f2", "muted": "#adbdba", "green": "#a8ee7f", "orange": "#f6a766",
    "border": "#344749", "black": "#0c1112", "danger": "#ffc2b7",
}
VOICE_OPTIONS = {label: model for model, label in REFERENCE_LABELS.items()}
DEFAULT_VOICE = REFERENCE_LABELS[DEFAULT_PROFILE]
TEMPO_LABELS = {"Обычный (1.00×)": 1.0,
                "Чуть быстрее (+5%)": 1.05,
                "Побыстрее (+8%)": 1.08,
                "Быстро (+10%)": 1.10,
                "Ещё быстрее (+12%)": 1.12,
                "Быстрее (1.15×)": 1.15,
                "Быстро (1.25×)": 1.25,
                "Максимум (1.35×)": 1.35}
TEMPO_DEFAULT = "Чуть быстрее (+5%)"
QWEN_ENGINE = 'Qwen 1.7B'
INWORLD_ENGINE = 'Inworld TTS-2 Flash'
SILERO_ENGINE = 'Silero TTS (CPU / Light)'
SPEECH_ENGINES = (QWEN_ENGINE, INWORLD_ENGINE, SILERO_ENGINE)
INWORLD_CHARACTER_VOICES = {'male': 'Rodion', 'female': 'Svetlana'}
QWEN_ROLE_OPTIONS = {REFERENCE_LABELS[profile]: profile for profile in QWEN_ROLE_PROFILES}
INWORLD_TEMPOS = {f'{percent}%': percent / 100 for percent in range(100, 151, 5)}
SCAN_PROFILES = {
    'Обычный': (0.55, 2, 'png', 0.0),
    'Быстрый': (0.25, 2, 'jpg', 0.30),
    'Максимально быстрый': (0.15, 2, 'jpg', 0.25),
}
CUSTOM_SCAN_PROFILE = 'Настроено вручную'


class CaptureChanged(Exception):
    '''A frame request queued for a previous source.'''


def enable_dpi_awareness():
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (OSError, AttributeError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def load_settings() -> dict:
    try:
        path = CONFIG_FILE if CONFIG_FILE.is_file() else APP_DIR / 'first_run.json'
        obj = json.loads(path.read_text(encoding='utf-8'))
        return obj if isinstance(obj, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def playback_devices() -> list[str]:
    try:
        # SDL2 enumerates devices only after the audio subsystem is running.
        if not pygame.mixer.get_init():
            pygame.mixer.init()
        from pygame._sdl2.audio import get_audio_device_names
        names = list(get_audio_device_names(False))
        return ["По умолчанию"] + [str(n) for n in names]
    except Exception:
        return ["По умолчанию"]


# OBS-WebSocket v5 is bundled with OBS Studio 28+.
# The source screenshot is requested *from OBS*, never from the Elgato device.
# It remains available while the OBS window is minimized (source active in OBS).
CAPTURE_WIDTH = 1280
CAPTURE_HEIGHT = 720


def decode_obs_frame(data: str) -> Image.Image:
    """Read obs-websocket's base64 data-URI (jpeg/png) to a PIL image."""
    raw = base64.b64decode(data.split(',', 1)[-1], validate=True)
    with Image.open(BytesIO(raw)) as im:
        return im.convert('RGB')


def append_ocr_timing(row: dict):
    """Keep timing data locally without recording captured text or frames."""
    try:
        if OCR_TIMING_FILE.exists() and OCR_TIMING_FILE.stat().st_size > 2_000_000:
            OCR_TIMING_FILE.rename(OCR_TIMING_FILE.with_name(
                f'ocr_timing.{time.time_ns()}.csv'))
        new_file = not OCR_TIMING_FILE.exists()
        with OCR_TIMING_FILE.open('a', encoding='utf-8', newline='') as output:
            writer = csv.DictWriter(output, fieldnames=list(row))
            if new_file:
                writer.writeheader()
            writer.writerow(row)
    except OSError:
        # Diagnostics must never prevent speech.
        pass


def crop_fractional(frame: Image.Image, region: dict) -> Image.Image:
    """Crop to the selected *source-relative* subtitle location, regardless of preview size."""
    x1 = int(max(0.0, min(1.0, region['x'])) * frame.width)
    y1 = int(max(0.0, min(1.0, region['y'])) * frame.height)
    x2 = int(max(0.0, min(1.0, region['x'] + region['w'])) * frame.width)
    y2 = int(max(0.0, min(1.0, region['y'] + region['h'])) * frame.height)
    if x2 - x1 < 10 or y2 - y1 < 10:
        raise ValueError('Область слишком маленькая. Выбери субтитры заново.')
    return frame.crop((x1, y1, x2, y2))


class SubtitleSelector:
    """Show live frames while selecting the subtitle region."""
    def __init__(self, app: 'SubtitleApp', selection, resume: bool):
        self.app = app
        self.selection = selection
        self.resume = resume
        self.engine = app.speech_engine
        self.visibility = ExitStack()
        self.window_samples = ()
        self.stop_preview = threading.Event()
        self.frames: Queue = Queue(maxsize=1)
        self.refresh_id = None
        self.handoff_id = None
        self.win = None
        self.worker = None
        self.start = None
        self.rect_id = None
        self.photo = None
        self.limits = window_placement.preview_limits(app.root, 1040, 630)
        try:
            self.interval = max(0.125, float(app.interval_var.get()))
        except ValueError:
            self.interval = 0.15

    def open(self):
        self.handoff_id = None
        if self.selection != self.app.capture_selection() or self.engine != self.app.speech_engine:
            self.close()
            return
        scan = self.app.scan_thread
        if scan is not None and scan.is_alive():
            self.handoff_id = self.app.root.after(25, self.open)
            return
        screen = self.selection[1] == windows_capture.SCREEN
        try:
            if screen:
                self.window_samples = window_placement.screen_window_samples(
                    self.app.root, self.selection[2], lambda: self.app.capture_frame(self.selection),
                )
                self.visibility.enter_context(window_placement.hidden_for_capture(self.app.root))
            self.create_window(screen)
            self.worker = threading.Thread(target=self.capture_preview, daemon=True)
            self.worker.start()
            self.refresh_id = self.win.after(30, self.refresh_preview)
        except Exception as exc:
            self.preview_failed(exc)

    def create_window(self, screen):
        app = self.app
        self.win = window_placement.popup(app.root, transient=not screen)
        mode = self.selection[1]
        origin = 'источник из OBS' if mode == OBS_CAPTURE else mode.lower()
        self.win.title(f'Выдели область субтитров — {origin}')
        self.win.configure(bg=COLORS['bg'])
        self.hint = tk.Label(self.win, text='Получаю кадр…',
                             bg=COLORS['bg'], fg=COLORS['green'], font=('Segoe UI', 12, 'bold'),
                             pady=10)
        self.hint.pack(fill='x')
        self.canvas = tk.Canvas(self.win, width=min(640, self.limits[0]), height=min(360, self.limits[1]),
                                highlightthickness=0, cursor='crosshair', bg=COLORS['black'])
        self.canvas.pack(padx=12, pady=(0, 12))
        self.image_id = self.canvas.create_image(0, 0, anchor='nw')
        self.canvas.bind('<ButtonPress-1>', self.mouse_down)
        self.canvas.bind('<B1-Motion>', self.mouse_move)
        self.canvas.bind('<ButtonRelease-1>', self.mouse_up)
        self.win.bind('<Escape>', lambda event: self.close())
        self.win.protocol('WM_DELETE_WINDOW', self.close)
        window_placement.show_popup(self.win, app.root)
        if screen and not window_placement.exclude_preview_from_capture(self.win):
            raise RuntimeError('Windows не удалось исключить окно предпросмотра из захвата экрана.')
        self.win.grab_set()
        self.win.focus_force()

    def publish_frame(self, frame):
        try:
            self.frames.get_nowait()
        except Empty:
            pass
        self.frames.put_nowait(frame)

    def capture_preview(self):
        _, mode, source = self.selection
        try:
            if mode == video_capture.MODE:
                if source is None:
                    raise video_capture.CaptureError('Выбери видеоустройство в списке источников.')
                if self.stop_preview.is_set():
                    return
                with video_capture.Session(source) as session:
                    self.capture_preview_frames(session.grab)
            else:
                self.capture_preview_frames(lambda: self.app.capture_frame(self.selection))
        except Exception as exc:
            if not self.stop_preview.is_set():
                self.publish_frame(exc)

    def capture_preview_frames(self, grab):
        size = None
        deadline = time.monotonic() + 2.5
        while not self.stop_preview.is_set():
            started = time.monotonic()
            if self.selection[0] != self.app.capture_generation:
                raise CaptureChanged()
            frame = grab()
            if self.stop_preview.is_set():
                break
            if size is None:
                changed = sum(frame.getpixel(point) != color for point, color in self.window_samples
                              if point[0] < frame.width and point[1] < frame.height)
                if self.window_samples and changed * 4 < len(self.window_samples) * 3:
                    if time.monotonic() >= deadline:
                        raise RuntimeError('Windows продолжает возвращать кадр с окном Lyona.')
                    self.stop_preview.wait(max(0.0, self.interval - (time.monotonic() - started)))
                    continue
                scale = min(self.limits[0] / frame.width, self.limits[1] / frame.height, 1.0)
                size = max(1, int(frame.width * scale)), max(1, int(frame.height * scale))
            self.publish_frame(frame.resize(size, Image.Resampling.BILINEAR) if frame.size != size else frame)
            self.stop_preview.wait(max(0.0, self.interval - (time.monotonic() - started)))

    def refresh_preview(self):
        self.refresh_id = None
        try:
            frame = self.frames.get_nowait()
        except Empty:
            frame = None
        if isinstance(frame, Exception):
            self.preview_failed(frame)
            return
        if frame is not None:
            first = self.photo is None
            self.photo = ImageTk.PhotoImage(frame)
            self.canvas.itemconfigure(self.image_id, image=self.photo)
            if first:
                self.width, self.height = frame.size
                self.canvas.configure(width=self.width, height=self.height)
                self.hint.configure(text='Мышкой обведи субтитры на видео (Esc — отмена)')
                if self.app.region:
                    r = self.app.region
                    self.canvas.create_rectangle(
                        r['x'] * self.width, r['y'] * self.height,
                        (r['x'] + r['w']) * self.width, (r['y'] + r['h']) * self.height,
                        outline=COLORS['orange'], dash=(6, 4), width=2,
                    )
                window_placement.show_popup(self.win, self.app.root)
        self.refresh_id = self.win.after(30, self.refresh_preview)

    def preview_failed(self, error):
        self.close()
        if not isinstance(error, CaptureChanged):
            self.app.show_message(messagebox.showerror, 'Не удалось получить кадр',
                                  str(error), parent=self.app.root)

    def close(self, *, resume=True):
        self.resume = self.resume and resume
        self.stop_preview.set()
        if self.handoff_id is not None:
            self.app.root.after_cancel(self.handoff_id)
            self.handoff_id = None
        if self.refresh_id is not None:
            self.win.after_cancel(self.refresh_id)
            self.refresh_id = None
        if self.win is not None:
            self.win.destroy()
            self.win = None
        if resume:
            self.finish_close()
        else:
            self.visibility.close()

    def finish_close(self):
        self.handoff_id = None
        if self.worker is not None and self.worker.is_alive():
            self.handoff_id = self.app.root.after(25, self.finish_close)
            return
        self.visibility.close()
        self.app.region_selector = None
        if (self.resume and self.selection == self.app.capture_selection()
                and self.engine == self.app.speech_engine):
            self.app.start()

    def mouse_down(self, event):
        if self.photo is None:
            return
        self.start = (event.x, event.y)
        if self.rect_id:
            self.canvas.delete(self.rect_id)
        self.rect_id = self.canvas.create_rectangle(event.x, event.y, event.x, event.y,
                                                     outline=COLORS['green'], width=3)

    def mouse_move(self, event):
        if self.rect_id and self.start:
            self.canvas.coords(self.rect_id, self.start[0], self.start[1], event.x, event.y)

    def mouse_up(self, event):
        if not self.start:
            return
        if self.selection != self.app.capture_selection():
            self.close()
            return
        xa, xb = sorted((max(0, min(self.width, self.start[0])),
                         max(0, min(self.width, event.x))))
        ya, yb = sorted((max(0, min(self.height, self.start[1])),
                         max(0, min(self.height, event.y))))
        if xb - xa < 80 or yb - ya < 18:
            self.app.show_message(messagebox.showwarning, 'Маленькая область',
                                  'Обведи текст чуть шире.', parent=self.win)
            return
        self.app.region = {
            'x': round(xa / self.width, 6), 'y': round(ya / self.height, 6),
            'w': round((xb - xa) / self.width, 6), 'h': round((yb - ya) / self.height, 6),
        }
        self.app.display_region()
        self.app.persist()
        origin = 'источника OBS' if self.selection[1] == OBS_CAPTURE else 'выбранного источника'
        self.app.log(f'Область сохранена относительно {origin}.')
        self.close()


class SubtitleApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.saved = load_settings()
        self.obs_region = self.saved.get('obs_region')
        mode = self.saved.get('capture_mode')
        self.capture_mode = mode if mode in CAPTURE_MODES else OBS_CAPTURE
        self.capture_mode_var = tk.StringVar(value=self.capture_mode)
        self.native_source_var = tk.StringVar()
        self.native_targets = {}
        self.auto_monitor_label = ''
        self.native_target = None
        saved_native = self.saved.get('native_capture')
        if not isinstance(saved_native, dict):
            saved_native = {}
        saved_screen = saved_native.get(windows_capture.SCREEN)
        screen = dict(saved_screen) if isinstance(saved_screen, dict) else {}
        saved_video = saved_native.get(video_capture.MODE)
        video = dict(saved_video) if isinstance(saved_video, dict) else {}
        self.native_settings = {windows_capture.SCREEN: screen, video_capture.MODE: video}
        if not isinstance(video.get('regions'), dict):
            video['regions'] = {}
        if not isinstance(screen.get('regions'), dict):
            screen['regions'] = {}
        # Earlier versions kept only the most recently configured monitor area.
        previous_monitor = screen.pop('region_monitor', None)
        previous_area = screen.pop('region', None)
        if isinstance(previous_monitor, str) and isinstance(previous_area, dict):
            screen['regions'].setdefault(previous_monitor, previous_area)
        self.capture_lock = threading.RLock()
        self.capture_generation = 0
        self.video_session = None
        self.video_session_owner = None
        self.obs = None
        self.obs_lock = threading.RLock()
        self.speech_lock = threading.RLock()
        self.events: Queue = Queue()
        self.qwen = QwenBridge(self.events)
        folder = self.saved.get('qwen_models_folder')
        if isinstance(folder, str) and Path(folder).is_absolute():
            self.qwen.models_folder = folder
        self.inworld = InworldBridge(self.events)
        self.silero = SileroBridge(self.events)
        self.speech_bridges = {QWEN_ENGINE: self.qwen, INWORLD_ENGINE: self.inworld, SILERO_ENGINE: self.silero}
        try:
            self.speech_volume_percent = max(0, min(200, int(self.saved.get('speech_volume_percent', 100))))
        except (TypeError, ValueError, OverflowError):
            self.speech_volume_percent = 100
        self.speech_volume = SpeechVolume(self.speech_volume_percent)
        for bridge in self.speech_bridges.values():
            bridge.volume_name = self.speech_volume.name
        self.volume_slider_var = tk.DoubleVar(value=self.speech_volume_percent)
        self.volume_label = tk.StringVar(value=f'{self.speech_volume_percent}%')
        self._save_volume = None
        engine = self.saved.get('speech_engine')
        self.speech_engine = engine if engine in SPEECH_ENGINES else QWEN_ENGINE
        self.engine_var = tk.StringVar(value=self.speech_engine)
        voice = self.saved.get('silero_voice')
        self.live_silero_voice = voice if voice in SILERO_VOICES else SILERO_DEFAULT_VOICE
        self.silero_voice_var = tk.StringVar(value=self.live_silero_voice)
        speed_label = f'{self.saved.get("silero_speed")}%'
        if speed_label not in SILERO_TEMPOS:
            speed_label = f'{SILERO_DEFAULT_SPEED}%'
        self.silero_tempo_var = tk.StringVar(value=speed_label)
        self.live_silero_tempo = SILERO_TEMPOS[speed_label]
        threads = self.saved.get('silero_threads')
        if type(threads) is not int or threads not in SILERO_THREADS:
            threads = SILERO_DEFAULT_THREADS
        self.silero.threads = threads
        self.silero_threads_var = tk.StringVar(value=str(threads))
        voice = self.saved.get('inworld_voice')
        self.inworld_voice_var = tk.StringVar(value=voice if voice in INWORLD_VOICES else INWORLD_VOICES[0])
        self.inworld_key_var = tk.StringVar()
        try:
            speed = float(self.saved.get('inworld_tempo', 1.25))
        except (TypeError, ValueError):
            speed = 1.25
        label = min(INWORLD_TEMPOS, key=lambda x: abs(INWORLD_TEMPOS[x] - speed))
        self.inworld_tempo_var = tk.StringVar(value=label)
        self.live_inworld_tempo = INWORLD_TEMPOS[label]
        saved_voice = self.saved.get('voice_choice')
        if saved_voice not in VOICE_OPTIONS:
            saved_model = self.saved.get('qwen_model')
            if isinstance(saved_model, str):
                saved_model = LEGACY_QWEN_PROFILES.get(saved_model, saved_model)
            saved_voice = REFERENCE_LABELS.get(saved_model, DEFAULT_VOICE) if isinstance(saved_model, str) else DEFAULT_VOICE
        self.voice_choice_var = tk.StringVar(value=saved_voice)
        self.scan_flag = threading.Event()
        self.scan_thread = None
        self.region_selector = None
        self.ocr_ready = False
        self.ocr_pending = None
        self.auto_character_voice = self.saved.get('auto_character_voice') is True
        self.auto_character_var = tk.BooleanVar(value=self.auto_character_voice)
        try:
            self.characters, self.character_lookup = character_dictionary(
                self.saved.get('character_dictionary', DEFAULT_CHARACTERS)
            )
        except (KeyError, TypeError, ValueError):
            self.characters, self.character_lookup = character_dictionary(DEFAULT_CHARACTERS)
        saved_roles = self.saved.get('qwen_character_voices')
        qwen_assignments = {}
        if isinstance(saved_roles, dict):
            for name, profile in saved_roles.items():
                name = name.casefold()
                if not isinstance(profile, str) or name not in self.character_lookup:
                    continue
                if (name, profile) in LEGACY_QWEN_PRESETS:
                    continue
                profile = LEGACY_QWEN_PROFILES.get(profile, profile)
                if profile in QWEN_ROLE_PROFILES:
                    qwen_assignments[name] = profile
        self.character_assignments = {QWEN_ENGINE: qwen_assignments}
        for engine, field, voices in (
            (SILERO_ENGINE, 'silero_character_voices', SILERO_VOICES),
            (INWORLD_ENGINE, 'inworld_character_voices', INWORLD_VOICES),
        ):
            saved_roles = self.saved.get(field)
            self.character_assignments[engine] = {
                name.casefold(): voice for name, voice in saved_roles.items()
                if name.casefold() in self.character_lookup and voice in voices
            } if isinstance(saved_roles, dict) else {}
        self.password_var = tk.StringVar()
        self.port_var = tk.StringVar(value=str(self.saved.get('obs_port', '4455')))
        self.source_var = tk.StringVar(value=self.saved.get('obs_source', ''))
        old_tempo = float(self.saved.get('qwen_tempo', 1.05))
        label = min(TEMPO_LABELS, key=lambda x: abs(TEMPO_LABELS[x] - old_tempo))
        self.qwen_tempo_var = tk.StringVar(value=label)
        self.live_qwen_tempo = TEMPO_LABELS[label]
        old_gain = max(1.0, min(MAX_GAIN, float(self.saved.get('qwen_gain', 1.0))))
        self.qwen_gain_db_var = tk.DoubleVar(value=20 * log10(old_gain))
        self.qwen_normalize_var = tk.BooleanVar(value=self.saved.get('qwen_normalize', True))
        self.qwen_levels = old_gain, self.qwen_normalize_var.get()
        self.pronunciation_var = tk.BooleanVar(value=self.saved.get('pronunciation_enabled', True))
        self.device_var = tk.StringVar(value=self.saved.get('device', 'По умолчанию'))
        self.interval_var = tk.StringVar(value=self.saved.get('interval', '0.55'))
        self.frames_var = tk.StringVar(value=str(self.saved.get('stability_frames', '2')))
        saved_profile = self.saved.get('scan_profile')
        if saved_profile not in SCAN_PROFILES:
            saved_profile = CUSTOM_SCAN_PROFILE
        self.scan_profile_var = tk.StringVar(value=saved_profile)
        self._build()
        if (mode is not None and mode not in CAPTURE_MODES) or saved_native.keys() - self.native_settings.keys():
            self.saved['capture_mode'] = self.capture_mode
            self.saved['native_capture'] = self.native_settings
            self.persist(self.saved)
        try:
            self.password_var.set(load_obs_password())
        except (OSError, UnicodeError):
            self.log('Не удалось прочитать сохранённый пароль OBS. Введи его заново.')
        self.refresh_devices()
        self._show_capture_controls()
        if self.capture_mode != OBS_CAPTURE:
            self.refresh_native_sources()
        self.display_region()
        self.root.protocol('WM_DELETE_WINDOW', self.on_close)
        self._pump_after = self.root.after(120, self.pump_events)
        if not CONFIG_FILE.exists():
            self.persist()
        if self.capture_mode == OBS_CAPTURE:
            self.log('Открой OBS → Инструменты → Настройки сервера WebSocket, затем подключись здесь.')

    def panel(self, parent, title):
        frame = tk.Frame(parent, bg=COLORS['panel'], padx=13, pady=9)
        frame.pack(fill='x', pady=(0, 8))
        tk.Label(frame, text=title, bg=COLORS['panel'], fg=COLORS['orange'],
                 font=('Segoe UI', 10, 'bold')).pack(anchor='w', pady=(0, 6))
        return frame

    def btn(self, parent, title, command, accent=False, large=False):
        return tk.Button(parent, text=title, command=command,
                         bg=COLORS['green'] if accent else COLORS['panel2'],
                         fg=COLORS['black'] if accent else COLORS['fg'],
                         activebackground=COLORS['orange'], activeforeground=COLORS['black'],
                         relief='flat', cursor='hand2', bd=0, padx=13, pady=8 if large else 6,
                         font=('Segoe UI', 11 if large else 10, 'bold' if accent else 'normal'))

    def field_label(self, parent, title):
        return tk.Label(parent, text=title, bg=COLORS['panel'], fg=COLORS['fg'],
                        font=('Segoe UI', 10))

    def _build(self):
        self.root.title('Lyona Subtitle Reader 3.8.1')
        height = min(990, self.root.winfo_screenheight() - 110)
        self.root.geometry(f'1050x{height}')
        self.root.minsize(900, 440)
        self.root.configure(bg=COLORS['bg'])
        style = ttk.Style(self.root)
        style.theme_use('clam')
        style.configure('TCombobox', fieldbackground=COLORS['panel2'],
                        background=COLORS['panel2'], foreground=COLORS['fg'],
                        selectbackground=COLORS['panel2'], selectforeground=COLORS['fg'], padding=5)
        style.map('TCombobox', fieldbackground=[('readonly', COLORS['panel2'])],
                  foreground=[('readonly', COLORS['fg'])])
        canvas = tk.Canvas(self.root, bg=COLORS['bg'], highlightthickness=0,
                           borderwidth=0, yscrollincrement=24)
        scrollbar = ttk.Scrollbar(self.root, orient='vertical', command=canvas.yview)
        scrollbar.pack(side='right', fill='y')
        canvas.pack(side='left', fill='both', expand=True)
        canvas.configure(yscrollcommand=scrollbar.set)
        wrap = tk.Frame(canvas, bg=COLORS['bg'], padx=18, pady=12)
        content = canvas.create_window((0, 0), window=wrap, anchor='nw')
        wrap.bind('<Configure>', lambda event: canvas.configure(scrollregion=canvas.bbox(content)))
        canvas.bind('<Configure>', lambda event: canvas.itemconfigure(content, width=event.width))
        tk.Label(wrap, text='ОЗВУЧКА СУБТИТРОВ', bg=COLORS['bg'], fg=COLORS['green'],
                 font=('Segoe UI', 21, 'bold')).pack(anchor='w')
        mode_row = tk.Frame(wrap, bg=COLORS['bg'])
        mode_row.pack(fill='x', pady=(0, 8))
        self.field_label(mode_row, 'Способ захвата').pack(side='left', padx=(0, 8))
        mode_combo = ttk.Combobox(mode_row, textvariable=self.capture_mode_var,
                                  values=CAPTURE_MODES, state='readonly', width=19)
        mode_combo.pack(side='left')
        mode_combo.bind('<<ComboboxSelected>>', self.on_capture_changed)

        panel = self.obs_panel = self.panel(wrap, '1   ПОДКЛЮЧЕНИЕ К OBS')
        row = tk.Frame(panel, bg=COLORS['panel'])
        row.pack(fill='x', pady=(0, 6))
        self.field_label(row, 'Порт').pack(side='left', padx=(0, 5))
        tk.Entry(row, textvariable=self.port_var, width=6, bg=COLORS['panel2'], fg=COLORS['fg'],
                 insertbackground=COLORS['fg'], relief='flat', font=('Segoe UI', 10)).pack(side='left', padx=(0, 13))
        self.field_label(row, 'Пароль WebSocket').pack(side='left', padx=(0, 7))
        self.password_entry = tk.Entry(row, textvariable=self.password_var, show='•', width=24,
                                       bg=COLORS['panel2'], fg=COLORS['fg'],
                                       insertbackground=COLORS['fg'], relief='flat',
                                       font=('Segoe UI', 10))
        self.password_entry.pack(side='left', padx=(0, 5))
        # Tkinter's default Ctrl+V / popup menu varies with keyboard layouts.
        # Provide a reliable clipboard button and explicit keyboard shortcuts.
        self.password_entry.bind('<Control-v>', self.paste_password_event)
        self.password_entry.bind('<Control-V>', self.paste_password_event)
        self.password_entry.bind('<Shift-Insert>', self.paste_password_event)
        self.password_entry.bind('<Button-3>', self.password_context_menu)
        self.btn(row, 'Вставить', self.paste_password).pack(side='left', padx=(0, 5))
        self.show_password_button = self.btn(row, 'Показать', self.toggle_password)
        self.show_password_button.pack(side='left', padx=(0, 5))
        self.btn(row, 'Подключить к OBS', self.connect_obs, accent=True).pack(side='left')
        self.obs_status = tk.Label(panel, text='Не подключено', bg=COLORS['panel'],
                                   fg=COLORS['muted'], anchor='w')
        self.obs_status.pack(fill='x')

        panel = self.capture_panel = self.panel(wrap, '2   ИСТОЧНИК И СУБТИТРЫ')
        row = self.obs_source_row = tk.Frame(panel, bg=COLORS['panel'])
        row.pack(fill='x', pady=(0, 4))
        self.field_label(row, 'Источник в OBS').pack(side='left', padx=(0, 8))
        self.source_combo = ttk.Combobox(row, textvariable=self.source_var, state='readonly', width=36)
        self.source_combo.pack(side='left', padx=(0, 8))
        self.source_combo.bind('<<ComboboxSelected>>', lambda _ev: self.source_changed())
        self.btn(row, 'Обновить', self.refresh_sources).pack(side='left')
        native_row = self.native_source_row = tk.Frame(panel, bg=COLORS['panel'])
        self.native_source_label = self.field_label(native_row, 'Монитор')
        self.native_source_label.pack(side='left', padx=(0, 8))
        self.native_source_combo = ttk.Combobox(native_row, textvariable=self.native_source_var,
                                                state='readonly', width=64)
        self.native_source_combo.pack(side='left', padx=(0, 8))
        self.native_source_combo.bind('<<ComboboxSelected>>', self.on_native_source_changed)
        self.btn(native_row, 'Обновить', self.refresh_native_sources).pack(side='left')
        row2 = self.area_actions = tk.Frame(panel, bg=COLORS['panel'])
        row2.pack(fill='x', pady=(2, 4))
        self.area_button = self.btn(row2, 'Выделить субтитры НА КАДРЕ ИЗ OBS', self.choose_region, accent=True)
        self.area_button.pack(side='left', padx=(0, 8))
        self.btn(row2, 'Проверить текст', self.test_ocr).pack(side='left', padx=(0, 6))
        self.btn(row2, 'ПОКАЗАТЬ ВЫРЕЗКУ', self.show_crop).pack(side='left')
        self.region_label = tk.Label(panel, text='', bg=COLORS['panel'], fg=COLORS['orange'], anchor='w')
        self.region_label.pack(fill='x')

        panel = self.panel(wrap, '3   ГОЛОС И АУДИО')
        engine_row = tk.Frame(panel, bg=COLORS['panel'])
        engine_row.pack(fill='x', pady=(0, 5))
        self.field_label(engine_row, 'Движок').pack(side='left', padx=(0, 8))
        engine_combo = ttk.Combobox(engine_row, textvariable=self.engine_var,
                                    values=SPEECH_ENGINES, state='readonly', width=26)
        engine_combo.pack(side='left')
        engine_combo.bind('<<ComboboxSelected>>', self.on_engine_changed)
        models_row = tk.Frame(panel, bg=COLORS['panel'])
        models_row.pack(fill='x', pady=(0, 5))
        self.qwen_models_button = self.btn(models_row, 'Папка моделей Qwen', self.open_qwen_models)
        self.silero_threads_controls = tk.Frame(models_row, bg=COLORS['panel'])
        self.field_label(self.silero_threads_controls, 'Потоки CPU').pack(side='left', padx=(0, 8))
        threads_combo = ttk.Combobox(self.silero_threads_controls, textvariable=self.silero_threads_var,
                                     values=SILERO_THREADS, width=5, state='readonly')
        threads_combo.pack(side='left')
        threads_combo.bind('<<ComboboxSelected>>', self.on_silero_threads_changed)
        row = tk.Frame(panel, bg=COLORS['panel'])
        row.pack(fill='x', pady=(0, 5))
        self.field_label(row, 'Голос').pack(side='left', padx=(0, 8))
        self.voice_combo = ttk.Combobox(row, state='readonly', width=38)
        self.voice_combo.pack(side='left', padx=(0, 8))
        self.voice_combo.bind('<<ComboboxSelected>>', self.on_voice_changed)
        self.btn(row, 'Послушать', self.test_voice).pack(side='left', padx=(0, 7))
        self.btn(row, 'Подготовить голос', self.prepare_voice).pack(side='left')
        row = tk.Frame(panel, bg=COLORS['panel'])
        row.pack(fill='x', pady=(0, 7))
        self.field_label(row, 'Темп твоего голоса').pack(side='left', padx=(0, 8))
        self.qwen_tempo_combo = ttk.Combobox(row, state='readonly', width=23)
        self.qwen_tempo_combo.pack(side='left', padx=(0, 8))
        self.qwen_tempo_combo.bind('<<ComboboxSelected>>', self.on_tempo_changed)
        self.tempo_hint = tk.Label(row, bg=COLORS['panel'], fg=COLORS['muted'], font=('Segoe UI', 9))
        self.tempo_hint.pack(side='left')
        row = self.qwen_gain_row = tk.Frame(panel, bg=COLORS['panel'])
        row.pack(fill='x', pady=(0, 7))
        self.field_label(row, 'Усиление Qwen').pack(side='left', padx=(0, 8))
        gain_scale = ttk.Scale(row, from_=0, to=MAX_GAIN_DB, variable=self.qwen_gain_db_var, length=210)
        gain_scale.pack(side='left', padx=(0, 8))
        self.qwen_gain_label = tk.StringVar(value=f'+{self.qwen_gain_db_var.get():.1f} дБ')
        tk.Label(row, textvariable=self.qwen_gain_label, width=9, anchor='w',
                 bg=COLORS['panel'], fg=COLORS['fg']).pack(side='left')
        self.qwen_gain_db_var.trace_add('write', self.on_qwen_levels_changed)
        tk.Checkbutton(row, text='Автонормализация',
                       variable=self.qwen_normalize_var, command=self.on_qwen_levels_changed,
                       bg=COLORS['panel'], fg=COLORS['fg'], selectcolor=COLORS['panel2'],
                       activebackground=COLORS['panel'], activeforeground=COLORS['green'],
                       highlightthickness=0).pack(side='left')
        row = self.audio_output_row = tk.Frame(panel, bg=COLORS['panel'])
        row.pack(fill='x', pady=(0, 4))
        self.field_label(row, 'Куда выводить').pack(side='left', padx=(0, 8))
        self.device_combo = ttk.Combobox(row, textvariable=self.device_var,
                                         state='readonly', width=39)
        self.device_combo.pack(side='left', padx=(0, 7))
        self.device_combo.bind('<<ComboboxSelected>>', self.on_voice_changed)
        self.btn(row, 'Обновить', self.refresh_devices).pack(side='left')
        volume_row = tk.Frame(panel, bg=COLORS['panel'])
        volume_row.pack(fill='x', pady=(0, 4))
        self.field_label(volume_row, 'Громкость озвучки').pack(side='left', padx=(0, 8))
        ttk.Scale(volume_row, from_=0, to=200, variable=self.volume_slider_var,
                  command=self.on_speech_volume_changed, length=210).pack(side='left', padx=(0, 8))
        tk.Label(volume_row, textvariable=self.volume_label, width=6, anchor='w',
                 bg=COLORS['panel'], fg=COLORS['fg']).pack(side='left')
        pronunciation_row = tk.Frame(panel, bg=COLORS['panel'])
        pronunciation_row.pack(fill='x', pady=(4, 0))
        tk.Checkbutton(pronunciation_row, text='Исправлять произношение (ё + словарь)',
                       variable=self.pronunciation_var, command=self.on_pronunciation_changed,
                       bg=COLORS['panel'], fg=COLORS['fg'], selectcolor=COLORS['panel2'],
                       activebackground=COLORS['panel'], activeforeground=COLORS['green'],
                       font=('Segoe UI', 10)).pack(side='left', padx=(0, 8))
        self.btn(pronunciation_row, 'Открыть словарь', self.open_pronunciation_dictionary).pack(side='left')
        tk.Label(pronunciation_row, text='Не меняет модель и образец голоса',
                 bg=COLORS['panel'], fg=COLORS['muted'],
                 font=('Segoe UI', 9)).pack(side='left', padx=(10, 0))

        character_row = tk.Frame(panel, bg=COLORS['panel'])
        character_row.pack(fill='x', pady=(5, 0))
        tk.Checkbutton(character_row, text='Автовыбор голоса по имени персонажа',
                       variable=self.auto_character_var, command=self.on_character_voice_changed,
                       bg=COLORS['panel'], fg=COLORS['fg'], selectcolor=COLORS['panel2'],
                       activebackground=COLORS['panel'], activeforeground=COLORS['green'],
                       highlightthickness=0).pack(side='left', padx=(0, 8))
        self.btn(character_row, 'Словарь персонажей', self.open_character_dictionary).pack(side='left')

        self.inworld_key_row = tk.Frame(panel, bg=COLORS['panel'])
        self.field_label(self.inworld_key_row, 'API-ключ Inworld').pack(side='left', padx=(0, 8))
        self.inworld_key_entry = ttk.Entry(self.inworld_key_row, textvariable=self.inworld_key_var,
                                           show='*', width=25)
        self.inworld_key_entry.pack(side='left', padx=(0, 7))
        self.btn(self.inworld_key_row, 'Сохранить', self.on_inworld_key_saved).pack(side='left')
        self.field_label(self.inworld_key_row, 'Текст реплик передаётся в Inworld.').pack(
            side='left', padx=(10, 0)
        )
        self.update_engine_controls()

        panel = self.panel(wrap, '4   РАСПОЗНАВАНИЕ')
        engine_row = tk.Frame(panel, bg=COLORS['panel'])
        engine_row.pack(fill='x', pady=(0, 5))
        self.field_label(engine_row, 'Движок OCR').pack(side='left', padx=(0, 8))
        self.field_label(engine_row, WINDOWS_OCR).pack(side='left')
        profile_row = tk.Frame(panel, bg=COLORS['panel'])
        profile_row.pack(fill='x', pady=(0, 5))
        self.field_label(profile_row, 'Скорость распознавания').pack(side='left', padx=(0, 8))
        self.scan_profile_combo = ttk.Combobox(profile_row, textvariable=self.scan_profile_var,
            values=[*SCAN_PROFILES, CUSTOM_SCAN_PROFILE], state='readonly', width=23)
        self.scan_profile_combo.pack(side='left')
        self.scan_profile_combo.bind('<<ComboboxSelected>>', self.on_scan_profile_changed)
        row = tk.Frame(panel, bg=COLORS['panel'])
        row.pack(fill='x')
        self.field_label(row, 'Частота проверки:').pack(side='left', padx=(0, 8))
        self.field_label(row, 'Каждые (сек)').pack(side='left', padx=(16, 7))
        interval_combo = ttk.Combobox(row, textvariable=self.interval_var,
            values=['0.15','0.20','0.25','0.35','0.45','0.55','0.7','0.8','1.0'],
            state='readonly', width=6)
        interval_combo.pack(side='left', padx=(0, 8))
        interval_combo.bind('<<ComboboxSelected>>', self.on_scan_manual_changed)
        self.field_label(row, 'Подтверждение (кадров)').pack(side='left', padx=(3, 6))
        frames_combo = ttk.Combobox(row, textvariable=self.frames_var, values=['1','2'],
            state='readonly', width=3)
        frames_combo.pack(side='left', padx=(0, 8))
        frames_combo.bind('<<ComboboxSelected>>', self.on_scan_manual_changed)

        row = tk.Frame(wrap, bg=COLORS['bg'])
        row.pack(fill='x', pady=(5, 8))
        self.start_button = self.btn(row, '▶  НАЧАТЬ ОЗВУЧКУ', self.start, accent=True, large=True)
        self.start_button.pack(side='left', padx=(0, 8))
        self.stop_button = self.btn(row, '■  ОСТАНОВИТЬ', self.stop, large=True)
        self.stop_button.pack(side='left')
        self.stop_button.config(state='disabled')
        self.status = tk.Label(row, text='●  Не запущено', bg=COLORS['bg'], fg=COLORS['muted'],
                               font=('Segoe UI', 11, 'bold'))
        self.status.pack(side='right')

        box = tk.Frame(wrap, bg=COLORS['panel'], padx=12, pady=9)
        box.pack(fill='both', expand=True)
        tk.Label(box, text='ПОСЛЕДНИЙ ТЕКСТ', bg=COLORS['panel'], fg=COLORS['green'],
                 font=('Segoe UI', 9, 'bold')).pack(anchor='w')
        self.last_text = tk.Label(box, text='Здесь появятся распознанные субтитры.',
                                  bg=COLORS['panel'], fg=COLORS['fg'], justify='left', anchor='nw',
                                  font=('Segoe UI', 11), wraplength=740)
        self.last_text.pack(fill='both', expand=True, pady=(4, 5))
        tk.Label(box, text='СОБЫТИЯ', bg=COLORS['panel'], fg=COLORS['muted'],
                 font=('Segoe UI', 9, 'bold')).pack(anchor='w')
        self.logs = tk.Text(box, height=3, bg=COLORS['black'], fg=COLORS['muted'],
                            wrap='word', state='disabled', padx=8, pady=6,
                            font=('Consolas', 9), relief='flat')
        self.logs.pack(fill='x', pady=(4, 0))

        def scroll_window(event):
            if event.delta:
                units = max(1, abs(event.delta) // 120) * 3
                canvas.yview_scroll(-units if event.delta > 0 else units, 'units')
            return 'break'

        def bind_scroll(widget):
            widget.bindtags((scroll_tag, *widget.bindtags()))
            for child in widget.winfo_children():
                bind_scroll(child)

        scroll_tag = 'LyonaWindowScroll'
        self.root.bind_class(scroll_tag, '<MouseWheel>', scroll_window)
        bind_scroll(self.root)

    def show_message(self, show, title, message, *, parent=None):
        return window_placement.show_message(self.root, show, title, message, parent=parent)

    def log(self, message):
        if not message.startswith(('К озвучке:', 'Прочитано:')):
            print(message, flush=True)
        self.logs.config(state='normal')
        self.logs.insert('end', '• ' + str(message) + '\n')
        self.logs.see('end')
        self.logs.config(state='disabled')

    def display_region(self):
        if not self.region:
            self.region_label.config(text='Область субтитров ещё не выбрана', fg=COLORS['orange'])
        else:
            r = self.region
            self.region_label.config(text=f'Выделено: X {r["x"]*100:.0f}%  Y {r["y"]*100:.0f}%   '
                                          f'{r["w"]*100:.0f}% × {r["h"]*100:.0f}% кадра',
                                     fg=COLORS['green'])

    def _set_running(self, is_running):
        self.start_button.config(state='disabled' if is_running else 'normal')
        self.stop_button.config(state='normal' if is_running else 'disabled')
        active = 'из OBS' if self.capture_mode == OBS_CAPTURE else f'· {self.capture_mode.lower()}'
        self.status.config(text=f'● Читаю {active}' if is_running else '● Не запущено',
                           fg=COLORS['green'] if is_running else COLORS['muted'])

    def pump_events(self):
        while True:
            try:
                kind, message = self.events.get_nowait()
            except Empty:
                break
            if kind == 'log':
                self.log(message)
            elif kind == 'vc_runtime_required':
                bridge, session, local = message
                approved = False
                if bridge is self.voice_bridge() and bridge.session == session:
                    action = ('Запустить официальный установщик из локального файла?' if local else
                              'Загрузить официальный установщик с сайта Microsoft и запустить его?')
                    approved = messagebox.askyesno(
                        'Microsoft Visual C++ для Silero',
                        'Для Silero нужен Microsoft Visual C++ Redistributable x64 версии 14.42 или новее.\n\n'
                        + action + '\nWindows может запросить права администратора. Lyona не перезагрузит ПК.',
                        parent=self.root,
                    )
                bridge.answer_runtime_prompt(session, approved)
            elif kind == 'speech_setup_error':
                bridge, detail = message
                if bridge is self.voice_bridge():
                    self.show_message(messagebox.showerror, 'Подготовка голоса',
                                      detail + '\n\nЖурналы находятся в папке data\\logs.', parent=self.root)
            elif kind == 'ocr_setup':
                self._ocr_setup_result(*message)
            elif kind == 'read':
                self.last_text.config(text=message)
            elif kind == 'text':
                self.last_text.config(text=message or 'Текст не найден. Дождись диалога и проверь область.')
            elif kind == 'error':
                self.log(message)
                self.show_message(messagebox.showerror, 'Ошибка', message, parent=self.root)
            elif kind == 'capture_test':
                generation, found = message
                if generation == self.capture_generation:
                    self.last_text.config(text=found or 'Текст не найден. Дождись диалога и проверь область.')
                    self.log('Проверка закончена.')
            elif kind == 'capture_crop':
                generation, cropped = message
                if generation == self.capture_generation:
                    self.open_crop_preview(cropped)
            elif kind == 'capture_error':
                generation, detail = message
                if generation == self.capture_generation:
                    self.log(detail)
                    self.show_message(messagebox.showerror, 'Ошибка', detail, parent=self.root)
            elif kind == 'stopped' and message is self.scan_flag:
                self._set_running(False)
        try:
            self._pump_after = self.root.after(120, self.pump_events)
        except tk.TclError:
            pass

    def paste_password(self):
        """Paste the OBS credential from the Windows clipboard without logging it."""
        try:
            pasted = self.root.clipboard_get()
        except tk.TclError:
            self.show_message(messagebox.showwarning, 'Не удалось вставить',
                              'Сначала нажми «Копировать» рядом с паролем в OBS, '
                              'потом вернись сюда и нажми «Вставить».',
                              parent=self.root)
            return
        if not pasted:
            self.show_message(messagebox.showwarning, 'Буфер обмена пуст',
                              'Сначала скопируй пароль WebSocket из OBS.',
                              parent=self.root)
            return
        # OBS-generated passwords do not include spaces, but preserve user-entered spaces.
        self.password_var.set(pasted.strip('\r\n'))
        self.password_entry.focus_set()
        self.password_entry.icursor('end')

    def paste_password_event(self, _event):
        self.paste_password()
        return 'break'

    def toggle_password(self):
        if self.password_entry.cget('show'):
            self.password_entry.configure(show='')
            self.show_password_button.configure(text='Скрыть')
        else:
            self.password_entry.configure(show='•')
            self.show_password_button.configure(text='Показать')

    def password_context_menu(self, event):
        menu = tk.Menu(self.root, tearoff=False)
        menu.add_command(label='Вставить пароль из буфера', command=self.paste_password)
        menu.add_command(label='Выделить всё',
                         command=lambda: (self.password_entry.focus_set(),
                                          self.password_entry.select_range(0, tk.END)))
        menu.add_command(label='Очистить', command=lambda: self.password_var.set(''))
        try:
            menu.tk_popup(*window_placement.popup_point(self.root, event.x_root, event.y_root))
        finally:
            menu.grab_release()

    def connect_obs(self):
        if self.capture_mode != OBS_CAPTURE:
            return
        if self.scan_flag.is_set():
            self.show_message(messagebox.showinfo, 'Останови озвучку', 'Сначала нажми «Остановить».')
            return
        password = self.password_var.get()
        try:
            port = int(self.port_var.get())
            if not 1 <= port <= 65535:
                raise ValueError('Неверный порт')
            # Localhost only: OBS WebSocket must not be exposed to the public internet.
            with self.obs_lock:
                self.obs = obsws_python.ReqClient(host='127.0.0.1', port=port,
                                                  password=password, timeout=6)
                version = self.obs.get_version().obs_version
            try:
                save_obs_password(password)
            except (OSError, UnicodeError):
                self.log('Не удалось обновить сохранённый пароль OBS. Подключение активно.')
            self.obs_status.configure(text=f'Подключено к OBS {version} ✓', fg=COLORS['green'])
            self.log('OBS подключён. Найди источник Elgato в списке.')
            self.refresh_sources()
            self.persist()
        except Exception as exc:
            self.obs = None
            self.obs_status.configure(text='Не подключено', fg=COLORS['danger'])
            detail = str(exc)
            if password:
                detail = detail.replace(password, '••••')
            self.show_message(messagebox.showerror, 'Не удалось подключиться к OBS',
                              'В OBS открой: Инструменты → Настройки сервера WebSocket.\n'
                              'Включи сервер. Скопируй пароль и проверь порт 4455.\n\n'
                              f'Техническая ошибка: {detail}', parent=self.root)

    def refresh_sources(self):
        if not self.obs:
            self.log('Сначала нажми «Подключить к OBS».')
            return
        try:
            with self.obs_lock:
                inputs = self.obs.get_input_list().inputs
            names = [item['inputName'] for item in inputs if item.get('inputName')]
            names.sort(key=lambda name: (not any(s in name.lower() for s in
                                               ['elgato', 'capture', 'захват', '4k', 'hd60', 'ps5']),
                                         name.casefold()))
            self.source_combo['values'] = names
            current = self.source_var.get()
            if current not in names:
                self.source_var.set(names[0] if names else '')
                if current:
                    self.region = None
                    self.display_region()
            self.log(f'Источники OBS: {len(names)}. Выбери тот, где PS5.')
        except Exception as exc:
            self.events.put(('error', f'Не удалось получить источники OBS: {exc}'))

    def source_changed(self):
        self.region = None
        self.display_region()
        self.persist()
        self.log('Источник изменён. Выдели субтитры заново.')

    def screenshot(self, source: str, image_format: str = 'png') -> Image.Image:
        if self.obs is None:
            raise RuntimeError('Сначала подключись к OBS.')
        if not source:
            raise RuntimeError('Выбери источник Elgato в списке OBS.')
        with self.obs_lock:
            result = self.obs.get_source_screenshot(source, image_format,
                                                     CAPTURE_WIDTH, CAPTURE_HEIGHT,
                                                     95 if image_format == 'jpg' else -1)
        return decode_obs_frame(result.image_data)

    @property
    def region(self):
        if self.capture_mode == OBS_CAPTURE:
            return self.obs_region
        if self.native_target is not None:
            return self.native_settings[self.capture_mode]['regions'].get(self.native_target.key)
        return None

    @region.setter
    def region(self, value):
        if self.capture_mode == OBS_CAPTURE:
            self.obs_region = value
        elif self.native_target is not None:
            regions = self.native_settings[self.capture_mode]['regions']
            if value is None:
                regions.pop(self.native_target.key, None)
            else:
                regions[self.native_target.key] = value

    def _show_capture_controls(self):
        if self.capture_mode == OBS_CAPTURE:
            self.native_source_row.pack_forget()
            self.obs_panel.pack(fill='x', pady=(0, 8), before=self.capture_panel)
            self.obs_source_row.pack(fill='x', pady=(0, 4), before=self.area_actions)
            self.area_button.configure(text='Выделить субтитры НА КАДРЕ ИЗ OBS')
        else:
            self.obs_panel.pack_forget()
            self.obs_source_row.pack_forget()
            self.native_source_row.pack(fill='x', pady=(0, 4), before=self.area_actions)
            name = 'Монитор' if self.capture_mode == windows_capture.SCREEN else 'Видеоустройство'
            self.native_source_label.configure(text=name)
            self.area_button.configure(text='Выделить область субтитров')

    def _disconnect_obs(self):
        with self.obs_lock:
            previous, self.obs = self.obs, None
            if previous is not None:
                try:
                    previous.disconnect()
                except Exception:
                    self.log('Соединение OBS уже закрыто.')
        self.obs_status.configure(text='Не подключено', fg=COLORS['muted'])

    def _close_video_session(self):
        if self.video_session is not None:
            self.video_session.close()
            self.video_session = None
        self.video_session_owner = None

    def on_capture_changed(self, _event=None):
        mode = self.capture_mode_var.get()
        if mode == self.capture_mode:
            return
        if self.scan_flag.is_set():
            self.stop()
        with self.capture_lock:
            self.capture_generation += 1
            if self.capture_mode == OBS_CAPTURE:
                self._disconnect_obs()
            elif self.capture_mode == video_capture.MODE:
                self._close_video_session()
            self.capture_mode = mode
            self.native_target = None
        self._show_capture_controls()
        if mode != OBS_CAPTURE:
            self.refresh_native_sources()
        self.display_region()
        self.persist()
        self.log(f'Выбран захват «{mode}». Если нужно, выбери источник и область субтитров.')

    def refresh_native_sources(self):
        if self.capture_mode == OBS_CAPTURE:
            return
        is_screen = self.capture_mode == windows_capture.SCREEN
        try:
            targets = windows_capture.list_targets() if is_screen else video_capture.list_devices()
        except OSError as exc:
            self.log(str(exc))
            return
        labels = [target.label for target in targets]
        self.native_targets = {}
        for target in targets:
            label = target.label
            if labels.count(label) > 1:
                identity = f'{target.handle:#x}' if is_screen else target.key[:8]
                label = f'{label} [{identity}]'
            self.native_targets[label] = target
        prefs = self.native_settings[self.capture_mode]
        saved_key = prefs.get('source')
        matches = [(label, target) for label, target in self.native_targets.items()
                   if target.key == saved_key]
        self.auto_monitor_label = ''
        if is_screen and targets:
            primary = next((target for target in targets if target.primary), targets[0])
            self.auto_monitor_label = f'Авто · {primary.label}'
            self.native_targets = {self.auto_monitor_label: primary, **self.native_targets}
            if len(matches) != 1:
                matches = [(self.auto_monitor_label, primary)]
        elif not is_screen and not saved_key and len(targets) == 1:
            matches = list(self.native_targets.items())
        self.native_source_combo.configure(values=list(self.native_targets))
        label, target = matches[0] if len(matches) == 1 else ('', None)
        self.native_source_var.set(label)
        automatic = bool(label) and label == self.auto_monitor_label
        # A disconnected monitor may come back after docking or powering it on.
        remembered_monitor_missing = automatic and bool(saved_key) and saved_key != AUTO_MONITOR
        self._set_native_target(target, remember=target is not None and not remembered_monitor_missing,
                                automatic=automatic)
        if not targets:
            self.log('Доступные источники не найдены.')

    def on_native_source_changed(self, _event=None):
        label = self.native_source_var.get()
        self._set_native_target(self.native_targets.get(label),
                                automatic=bool(label) and label == self.auto_monitor_label)

    def _set_native_target(self, target, *, remember=True, automatic=False):
        previous = self.native_target
        source_key = (AUTO_MONITOR if automatic else target.key) if target is not None else None
        prefs = self.native_settings[self.capture_mode]
        same_source = previous is not None and target is not None and previous.key == target.key
        if same_source and self.capture_mode == windows_capture.SCREEN:
            same_source = previous.handle == target.handle
        if same_source:
            self.native_target = target
            if remember and prefs.get('source') != source_key:
                prefs['source'] = source_key
                self.persist()
            return
        if previous is None and target is None:
            return
        if self.scan_flag.is_set():
            self.stop()
        with self.capture_lock:
            self.capture_generation += 1
            if self.capture_mode == video_capture.MODE:
                self._close_video_session()
            self.native_target = target
        if remember:
            prefs['source'] = source_key
        self.display_region()
        if remember:
            self.persist()

    def capture_selection(self):
        source = self.source_var.get() if self.capture_mode == OBS_CAPTURE else self.native_target
        return self.capture_generation, self.capture_mode, source

    def capture_frame(self, selection, region=None, image_format='png', *, owner=None):
        generation, mode, source = selection
        with self.capture_lock:
            if generation != self.capture_generation or mode != self.capture_mode:
                raise CaptureChanged()
            if mode == windows_capture.SCREEN:
                if source is None:
                    raise RuntimeError('Выбери монитор в списке источников.')
                return windows_capture.grab(source, region)
            if mode == video_capture.MODE:
                if source is None:
                    raise video_capture.CaptureError('Выбери видеоустройство в списке источников.')
                if owner is None and self.video_session is None:
                    with video_capture.Session(source) as session:
                        return session.grab(region)
                if owner is not None:
                    if owner is not self.scan_flag or not owner.is_set():
                        raise CaptureChanged()
                    if self.video_session_owner is not owner:
                        self._close_video_session()
                        self.video_session = video_capture.Session(source)
                        self.video_session_owner = owner
                try:
                    return self.video_session.grab(region)
                except video_capture.CaptureError:
                    self._close_video_session()
                    raise
            frame = self.screenshot(source, image_format)
            return crop_fractional(frame, region) if region is not None else frame

    def choose_region(self):
        if self.region_selector is not None:
            return
        selector = SubtitleSelector(self, self.capture_selection(), self.scan_flag.is_set())
        if selector.resume:
            self.stop()
        self.region_selector = selector
        selector.open()

    def on_speech_volume_changed(self, value):
        percent = round(float(value))
        if percent == self.speech_volume_percent:
            return
        self.speech_volume_percent = percent
        self.speech_volume.set(percent)
        self.volume_label.set(f'{percent}%')
        if self._save_volume is not None:
            self.root.after_cancel(self._save_volume)
        self._save_volume = self.root.after(300, self.persist)

    def refresh_devices(self):
        choices = playback_devices()
        old = self.device_var.get()
        self.device_combo['values'] = choices
        self.device_var.set(old if old in choices else 'По умолчанию')
        with self.speech_lock:
            self.live_silero_device = self.device_var.get()

    def settings_snapshot(self):
        try:
            interval = float(self.interval_var.get())
        except ValueError:
            interval = 0.55
        voice_choice = self.voice_choice_var.get()
        return {
            'capture_mode': self.capture_mode,
            'native_capture': self.native_settings,
            'obs_region': dict(self.obs_region) if self.obs_region else None,
            'obs_source': self.source_var.get(),
            'obs_port': self.port_var.get(),
            'voice_name': {QWEN_ENGINE: voice_choice, INWORLD_ENGINE: self.inworld_voice_var.get(),
                           SILERO_ENGINE: self.live_silero_voice}[self.speech_engine],
            'speech_engine': self.speech_engine,
            'auto_character_voice': self.auto_character_voice,
            'character_dictionary': self.characters,
            'qwen_character_voices': self.character_assignments[QWEN_ENGINE],
            'inworld_character_voices': self.character_assignments[INWORLD_ENGINE],
            'silero_character_voices': self.character_assignments[SILERO_ENGINE],
            'silero_voice': self.live_silero_voice,
            'silero_speed': round(self.live_silero_tempo * 100),
            'silero_threads': self.silero.threads,
            'inworld_voice': self.inworld_voice_var.get(),
            'inworld_tempo': self.live_inworld_tempo,
            'voice_choice': voice_choice,
            'qwen_model': VOICE_OPTIONS[voice_choice],
            'qwen_models_folder': self.qwen.models_folder,
            'qwen_tempo': TEMPO_LABELS.get(self.qwen_tempo_var.get(), 1.05),
            'qwen_gain': self.qwen_levels[0],
            'qwen_normalize': self.qwen_levels[1],
            'pronunciation_enabled': self.pronunciation_var.get(),
            'device': self.device_var.get(),
            'speech_volume_percent': self.speech_volume_percent,
            'ocr_engine': WINDOWS_OCR,
            'scan_profile': self.scan_profile_var.get(),
            'interval': max(0.15, min(3.0, interval)),
            'stability_frames': int(self.frames_var.get()) if self.frames_var.get() in ('1', '2') else 2,
        }

    def persist(self, settings=None):
        if settings is None:
            settings = self.settings_snapshot()
        temporary = None
        try:
            # The OBS password is intentionally never stored in settings.json.
            with NamedTemporaryFile(mode='w', encoding='utf-8', dir=CONFIG_FILE.parent,
                                    suffix='.tmp', delete=False) as out:
                temporary = Path(out.name)
                json.dump(settings, out, ensure_ascii=False, indent=2)
            temporary.replace(CONFIG_FILE)
        except OSError as exc:
            self.log(f'Не получилось сохранить настройки: {exc}')
            return False
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return True

    def on_character_voice_changed(self):
        with self.speech_lock:
            self.auto_character_voice = self.auto_character_var.get()
        self.persist()

    def open_character_dictionary(self):
        dialog = window_placement.popup(self.root, transient=True)
        dialog.title('Словарь персонажей')
        dialog.configure(bg=COLORS['panel'])
        content = tk.Frame(dialog, bg=COLORS['panel'], padx=12, pady=10)
        content.pack(fill='both', expand=True)
        self.field_label(content, 'По одному имени на строку').pack(anchor='w', pady=(0, 6))
        fields = {}
        for key, title in (('male', 'Мужские'), ('female', 'Женские')):
            self.field_label(content, title).pack(anchor='w')
            field = tk.Text(content, height=5, width=38, font=('Segoe UI', 10))
            field.insert('1.0', '\n'.join(self.characters[key]))
            field.pack(fill='x', pady=(0, 6))
            fields[key] = field

        engine = self.speech_engine
        assignments = self.character_assignments[engine].copy()
        if engine == QWEN_ENGINE:
            options = QWEN_ROLE_OPTIONS
        else:
            voices = SILERO_VOICES if engine == SILERO_ENGINE else INWORLD_VOICES
            options = {voice: voice for voice in voices}
        labels = {voice: label for label, voice in options.items()}
        selected_name = tk.StringVar()
        selected_voice = tk.StringVar()
        group_voice = 'По группе'
        self.field_label(content, f'Индивидуальный голос · {engine}').pack(anchor='w', pady=(4, 0))

        def input_groups():
            return {key: field.get('1.0', 'end-1c').splitlines() for key, field in fields.items()}

        def refresh_names():
            options = tuple(dict.fromkeys(name.strip() for group in input_groups().values()
                                          for name in group if name.strip()))
            name_combo['values'] = options
            if selected_name.get() not in options:
                selected_name.set(options[0] if options else '')
                show_assignment()

        def show_assignment(_event=None):
            profile = assignments.get(selected_name.get().casefold())
            selected_voice.set(labels.get(profile, group_voice))

        def assign_voice(_event=None):
            name = selected_name.get().casefold()
            if not name:
                return
            profile = options.get(selected_voice.get())
            if profile:
                assignments[name] = profile
            else:
                assignments.pop(name, None)

        name_combo = ttk.Combobox(content, textvariable=selected_name, state='readonly',
                                  postcommand=refresh_names)
        name_combo.pack(fill='x', pady=(0, 4))
        name_combo.bind('<<ComboboxSelected>>', show_assignment)
        voice_combo = ttk.Combobox(content, textvariable=selected_voice, state='readonly',
                                   values=(group_voice, *options))
        voice_combo.pack(fill='x', pady=(0, 8))
        voice_combo.bind('<<ComboboxSelected>>', assign_voice)
        refresh_names()

        def save():
            try:
                names, lookup = character_dictionary(input_groups())
            except ValueError as exc:
                self.show_message(messagebox.showerror, 'Словарь персонажей', str(exc), parent=dialog)
                return
            with self.speech_lock:
                old_names, old_lookup = self.characters, self.character_lookup
                old_assignments = self.character_assignments
                self.characters, self.character_lookup = names, lookup
                self.character_assignments = {
                    key: {name: voice for name, voice in (assignments if key == engine else saved).items()
                          if name in lookup}
                    for key, saved in old_assignments.items()
                }
                if not self.persist():
                    self.characters, self.character_lookup = old_names, old_lookup
                    self.character_assignments = old_assignments
                    return
            dialog.destroy()

        self.btn(content, 'Сохранить', save, accent=True).pack(anchor='e')
        window_placement.show_popup(dialog, self.root)
        dialog.grab_set()
        fields['male'].focus_set()

    def voice_bridge(self):
        return self.speech_bridges[self.speech_engine]

    def speech_model(self, cfg):
        if self.speech_engine == SILERO_ENGINE:
            return self.live_silero_voice
        return cfg['inworld_voice'] if self.speech_engine == INWORLD_ENGINE else cfg['qwen_model']

    def update_engine_controls(self):
        self.inworld_key_row.pack_forget()
        self.silero_threads_controls.pack_forget()
        self.qwen_models_button.pack_forget()
        if self.speech_engine == SILERO_ENGINE:
            self.silero_threads_controls.pack(side='left')
            self.qwen_gain_row.pack_forget()
            self.voice_combo.configure(textvariable=self.silero_voice_var, values=SILERO_VOICES)
            self.qwen_tempo_combo.configure(textvariable=self.silero_tempo_var, values=list(SILERO_TEMPOS))
            self.tempo_hint.configure(text='Без изменения тембра')
        else:
            self.qwen_models_button.pack(side='left')
            self.qwen_gain_row.pack(fill='x', pady=(0, 7), before=self.audio_output_row)
            if self.speech_engine == INWORLD_ENGINE:
                self.voice_combo.configure(textvariable=self.inworld_voice_var, values=INWORLD_VOICES)
                self.qwen_tempo_combo.configure(textvariable=self.inworld_tempo_var, values=list(INWORLD_TEMPOS))
                self.tempo_hint.configure(text='')
                self.inworld_key_row.pack(fill='x', pady=(5, 0))
            else:
                self.voice_combo.configure(textvariable=self.voice_choice_var, values=list(VOICE_OPTIONS))
                self.qwen_tempo_combo.configure(textvariable=self.qwen_tempo_var, values=list(TEMPO_LABELS))
                self.tempo_hint.configure(text='Без изменения высоты голоса · при тесте Qwen перезапуск не нужен')
        if self.speech_engine != INWORLD_ENGINE:
            self.inworld_key_var.set('')

    def on_engine_changed(self, _event=None):
        engine = self.engine_var.get()
        if engine == self.speech_engine:
            return
        try:
            with self.speech_lock:
                previous = self.voice_bridge()
                if previous is self.silero:
                    self.silero.release()
                else:
                    previous.stop()
                was_running = self.scan_flag.is_set()
                self.scan_flag.clear()
                self.speech_engine = engine
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            self.engine_var.set(self.speech_engine)
            self.show_message(messagebox.showerror, 'Смена движка', str(exc), parent=self.root)
            return
        self.update_engine_controls()
        if was_running:
            self._set_running(False)
        action = 'Нажми «НАЧАТЬ ОЗВУЧКУ» повторно.' if was_running else 'Нажми «Послушать».'
        self.persist()
        self.log(f'Выбран {engine}. {action}')

    def on_inworld_key_saved(self):
        try:
            with self.speech_lock:
                self.inworld.stop()
                save_inworld_key(self.inworld_key_var.get())
        except ValueError as exc:
            self.show_message(messagebox.showerror, 'Inworld', str(exc), parent=self.root)
            return
        except (OSError, RuntimeError, subprocess.SubprocessError):
            self.show_message(messagebox.showerror, 'Inworld', 'Не удалось сохранить API-ключ в Windows.', parent=self.root)
            return
        self.inworld_key_var.set('')
        self.log('API-ключ Inworld сохранён для текущего пользователя Windows.')

    def on_tempo_changed(self, _event=None):
        with self.speech_lock:
            if self.speech_engine == SILERO_ENGINE:
                self.live_silero_tempo = SILERO_TEMPOS[self.silero_tempo_var.get()]
            elif self.speech_engine == INWORLD_ENGINE:
                self.live_inworld_tempo = INWORLD_TEMPOS[self.inworld_tempo_var.get()]
            else:
                self.on_qwen_tempo_changed()
                return
        self.persist()
        if self.scan_flag.is_set():
            self.log('Новый темп применится к следующей реплике.')

    def on_silero_threads_changed(self, _event=None):
        with self.silero.lock:
            self.silero.threads = int(self.silero_threads_var.get())
        self.persist()

    def on_voice_changed(self, _event=None):
        if self.speech_engine == SILERO_ENGINE:
            with self.speech_lock:
                self.live_silero_voice = self.silero_voice_var.get()
                self.live_silero_device = self.device_var.get()
                with self.silero.lock:
                    self.silero.device = self.live_silero_device
            self.persist()
            if self.scan_flag.is_set():
                self.log('Изменение применится к следующей реплике.')
            return
        if self.scan_flag.is_set():
            self.stop()
            self.log('Голос переключён. Нажми «НАЧАТЬ ОЗВУЧКУ» повторно.')
        else:
            self.voice_bridge().stop()
        self.persist()
        self.log('Голос переключён. Нажми «Послушать».')

    def open_qwen_models(self):
        dialog = window_placement.popup(self.root, transient=True)
        dialog.title('Папка моделей Qwen')
        panel = ttk.Frame(dialog, padding=12)
        panel.pack(fill='both', expand=True)
        folder_text = tk.StringVar()
        status_text = tk.StringVar()
        ttk.Label(panel, text='Папка с двумя файлами GGUF').pack(anchor='w')
        ttk.Entry(panel, textvariable=folder_text, state='readonly', width=57).pack(fill='x', pady=(3, 8))
        ttk.Label(panel, textvariable=status_text, wraplength=430).pack(anchor='w')
        links = ttk.Frame(panel)
        for filename in MODEL_FILENAMES:
            ttk.Button(links, text='Скачать ' + filename,
                       command=lambda name=filename: webbrowser.open(
                           MODEL_DOWNLOAD_BASE + name + '?download=true')).pack(anchor='w', pady=(4, 0))

        def verify(folder):
            folder_text.set(str(qwen_models_directory(folder)))
            try:
                qwen_model_files(folder)
            except MissingQwenModels as exc:
                dialog.title('Не найдены модели Qwen')
                status_text.set(str(exc))
                links.pack(anchor='w', before=buttons)
                return False
            dialog.title('Папка моделей Qwen')
            status_text.set('Оба файла найдены.')
            links.pack_forget()
            return True

        def apply(folder):
            with self.speech_lock:
                if self.qwen.models_folder == folder:
                    return
                if self.speech_engine == QWEN_ENGINE and self.scan_flag.is_set():
                    self.stop()
                else:
                    self.qwen.stop()
                self.qwen.models_folder = folder
            self.persist()

        def choose():
            initial = qwen_models_directory(self.qwen.models_folder)
            folder = filedialog.askdirectory(parent=dialog, title='Выбрать папку с моделями Qwen',
                                             initialdir=str(initial if initial.is_dir() else Path.home()),
                                             mustexist=True)
            if folder:
                if verify(folder):
                    apply(folder)
                else:
                    status_text.set(status_text.get() + '\nВыбранная папка не сохранена.')

        def reset():
            apply('')
            verify('')

        buttons = ttk.Frame(panel)
        buttons.pack(fill='x', pady=(8, 0))
        ttk.Button(buttons, text='Выбрать папку…', command=choose).pack(side='left')
        ttk.Button(buttons, text='Папка по умолчанию', command=reset).pack(side='left', padx=6)
        ttk.Button(buttons, text='Закрыть', command=dialog.destroy).pack(side='right')
        verify(self.qwen.models_folder)
        window_placement.show_popup(dialog, self.root)
        dialog.grab_set()

    def prepare_voice(self):
        cfg = self.settings_snapshot()
        try:
            with self.speech_lock:
                self.voice_bridge().prepare(cfg['device'], self.speech_model(cfg))
            self.persist()
        except MissingQwenModels:
            self.open_qwen_models()
        except Exception as exc:
            self.show_message(messagebox.showerror, self.speech_engine, str(exc), parent=self.root)

    def on_qwen_tempo_changed(self, _event=None):
        # The current phrase finishes; the next queued phrase uses this speed.
        self.live_qwen_tempo = TEMPO_LABELS[self.qwen_tempo_var.get()]
        self.persist()
        if self.scan_flag.is_set():
            self.log('Новый темп применится к следующей реплике.')

    def on_scan_profile_changed(self, _event=None):
        profile = self.scan_profile_var.get()
        if profile in SCAN_PROFILES:
            interval, frames, _format, _quiet = SCAN_PROFILES[profile]
            self.interval_var.set(f'{interval:.2f}')
            self.frames_var.set(str(frames))
        self.persist()
        if self.scan_flag.is_set():
            self.log('Режим распознавания применится после остановки и нового запуска озвучки.')

    def on_scan_manual_changed(self, _event=None):
        self.scan_profile_var.set(CUSTOM_SCAN_PROFILE)
        self.persist()
        if self.scan_flag.is_set():
            self.log('Новые параметры OCR применятся после остановки и нового запуска озвучки.')

    def on_qwen_levels_changed(self, *_args):
        db = self.qwen_gain_db_var.get()
        self.qwen_gain_label.set(f'+{db:.1f} дБ')
        self.qwen_levels = 10 ** (db / 20), self.qwen_normalize_var.get()
        if getattr(self, '_save_qwen_levels', None) is not None:
            self.root.after_cancel(self._save_qwen_levels)
        self._save_qwen_levels = self.root.after(300, self.persist)

    def on_pronunciation_changed(self):
        self.persist()
        if self.scan_flag.is_set():
            self.log('Обработку произношения применим при следующем запуске озвучки.')

    def open_pronunciation_dictionary(self):
        path = APP_DIR / 'pronunciation_dictionary.json'
        if not path.is_file():
            self.show_message(messagebox.showerror, 'Словарь', 'Не найден pronunciation_dictionary.json. '
                              'Скопируй его из архива 3.6.', parent=self.root)
            return
        try:
            if sys.platform == 'win32':
                subprocess.Popen(['notepad.exe', str(path)])
            else:
                self.show_message(messagebox.showinfo, 'Словарь', f'Открой файл:\n{path}', parent=self.root)
        except OSError as exc:
            self.show_message(messagebox.showerror, 'Словарь', str(exc), parent=self.root)

    def deliver_speech(self, text, cfg, flag=None, preview=False, source_caption=None, source_lines=()):
        with self.speech_lock:
            if flag is not None and (flag is not self.scan_flag or not flag.is_set()):
                return
            self._deliver_speech(text, cfg, preview=preview, source_caption=source_caption,
                                 source_lines=source_lines)

    def _deliver_speech(self, text, cfg, preview=False, source_caption=None, source_lines=()):
        try:
            engine = self.speech_engine
            gain, normalize = self.qwen_levels
            device = cfg['device']
            if engine == SILERO_ENGINE:
                tempo = self.live_silero_tempo
                gain, normalize = 1.0, False
                device = self.live_silero_device
            elif engine == INWORLD_ENGINE:
                tempo = self.live_inworld_tempo
            else:
                tempo = self.live_qwen_tempo
            model = self.speech_model(cfg)
            text, name = character_speech(text, source_caption, source_lines,
                                          known_names=self.character_lookup)
            if not preview and self.auto_character_voice and name in self.character_lookup:
                gender = self.character_lookup[name]
                if engine == QWEN_ENGINE:
                    model = QWEN_ROLE_DEFAULTS[gender]
                elif engine == INWORLD_ENGINE:
                    model = INWORLD_CHARACTER_VOICES.get(gender, model)
                elif engine == SILERO_ENGINE:
                    model = silero_group_voice(name, gender)
                model = self.character_assignments[engine].get(name, model)
            if not text.strip():
                return
            self.voice_bridge().say(text, device, tempo, gain,
                          cfg['pronunciation_enabled'], model=model,
                          normalize=normalize, preview=preview)
            if not preview:
                self.events.put(('log', 'К озвучке: ' + text[:95]))
        except Exception as exc:
            self.events.put(('log', 'Ошибка голоса: ' + str(exc)))

    def test_voice(self):
        if self.speech_engine == QWEN_ENGINE:
            try:
                qwen_model_files(self.qwen.models_folder)
            except MissingQwenModels:
                self.open_qwen_models()
                return
        cfg = self.settings_snapshot()
        self.persist()
        self.deliver_speech('Привет! Что здесь происходит? Погоди, кажется, начинается самое интересное!',
                            cfg, preview=True)
        self.log(f'Проверяю голос: {cfg["voice_name"]}.')

    def show_crop(self):
        if not self.region or (self.capture_mode == OBS_CAPTURE and not self.obs):
            help_text = ('Сначала подключись к OBS и выдели область субтитров.' if self.capture_mode == OBS_CAPTURE
                         else 'Сначала выбери источник и выдели область субтитров.')
            self.show_message(messagebox.showinfo, 'Вырезка', help_text)
            return
        selection = self.capture_selection()
        region = dict(self.region)
        def work():
            try:
                cropped = self.capture_frame(selection, region)
                self.events.put(('capture_crop', (selection[0], cropped)))
            except CaptureChanged:
                return
            except Exception as exc:
                self.events.put(('capture_error', (selection[0], f'Не удалось показать вырезку: {exc}')))
        threading.Thread(target=work, daemon=True).start()

    def open_crop_preview(self, cropped):
        popup = window_placement.popup(self.root)
        popup.title('Только эта часть картинки распознаётся')
        popup.configure(bg=COLORS['bg'])
        tk.Label(popup, text='Область, передаваемая в Windows OCR.',
                 fg=COLORS['green'], bg=COLORS['bg'],
                 font=('Segoe UI', 11, 'bold')).pack(padx=12, pady=12)
        max_w, max_h = window_placement.preview_limits(self.root, 850, cropped.height * 3)
        scale = min(3.0, max_w / cropped.width, max_h / cropped.height)
        img = cropped.resize((max(1, int(cropped.width * scale)), max(1, int(cropped.height * scale))),
                             Image.Resampling.NEAREST)
        photo = ImageTk.PhotoImage(img)
        label = tk.Label(popup, image=photo, bg=COLORS['panel'])
        label.image = photo
        label.pack(padx=12, pady=(0, 12))
        tk.Button(popup, text='Закрыть', command=popup.destroy).pack(pady=(0, 12))
        window_placement.show_popup(popup, self.root)

    def _check_russian_ocr(self, action):
        if self.ocr_ready:
            return True
        if self.ocr_pending is None:
            self.ocr_pending = action, self.capture_generation
            self.log('Проверяю доступность русского Windows OCR…')
            self._run_ocr_setup(lambda: 'ready' if russian_ocr_available() else 'missing')
        return False

    def _run_ocr_setup(self, operation):
        def work():
            try:
                self.events.put(('ocr_setup', (operation(), '')))
            except Exception as exc:
                self.events.put(('ocr_setup', ('error', str(exc))))
        threading.Thread(target=work, daemon=True).start()

    def _ocr_setup_result(self, status, detail):
        action, generation = self.ocr_pending
        if status == 'missing':
            approved = messagebox.askyesno(
                'Русский Windows OCR',
                'В Windows отсутствует русское оптическое распознавание текста. '
                'Установить компонент через Центр обновления Windows? '
                'Windows может запросить права администратора.',
                parent=self.root,
            )
            if approved:
                self.log('Устанавливаю русский Windows OCR. Windows покажет ход установки.')
                self._run_ocr_setup(install_russian_ocr)
                return
            status = 'canceled'
        self.ocr_pending = None
        if status == 'ready':
            self.ocr_ready = True
            self.log('Русский Windows OCR доступен.')
            if generation == self.capture_generation:
                action()
        elif status == 'canceled':
            self.log('Установка русского Windows OCR отменена.')
        else:
            if status == 'restart':
                detail = 'Windows просит перезагрузку. После перезагрузки повторите распознавание.'
            self.log(detail)
            self.show_message(messagebox.showerror, 'Русский Windows OCR', detail, parent=self.root)

    def test_ocr(self):
        if not self.region:
            help_text = ('Сначала выдели область субтитров на кадре из OBS.' if self.capture_mode == OBS_CAPTURE
                         else 'Сначала выдели область субтитров на кадре выбранного источника.')
            self.show_message(messagebox.showinfo, 'Область', help_text)
            return
        if not self._check_russian_ocr(self.test_ocr):
            return
        selection = self.capture_selection()
        region = dict(self.region)
        self.persist()
        origin = 'из OBS' if self.capture_mode == OBS_CAPTURE else 'выбранного источника'
        self.log(f'Считываю кадр {origin} и распознаю субтитры…')
        def work():
            try:
                cropped = self.capture_frame(selection, region)
                worker = WindowsOCR()
                try:
                    found = worker.recognize(cropped)
                finally:
                    worker.close()
                self.events.put(('capture_test', (selection[0], found)))
            except CaptureChanged:
                return
            except Exception as exc:
                self.events.put(('capture_error', (selection[0], f'Ошибка проверки субтитров: {exc}')))
        threading.Thread(target=work, daemon=True).start()

    def start(self):
        if self.scan_flag.is_set() or self.region_selector is not None:
            return
        selection = self.capture_selection()
        use_obs = selection[1] == OBS_CAPTURE
        if not selection[2] or not self.region or (use_obs and not self.obs):
            help_text = ('Сначала подключись к OBS, выбери Elgato и выдели субтитры.' if use_obs
                         else 'Сначала выбери источник и выдели область субтитров.')
            self.show_message(messagebox.showinfo, 'Настройка', help_text)
            return
        if not self._check_russian_ocr(self.start):
            return
        region = dict(self.region)
        cfg = self.settings_snapshot()
        try:
            with self.speech_lock:
                self.voice_bridge().prepare(cfg['device'], self.speech_model(cfg))
        except MissingQwenModels:
            self.open_qwen_models()
            return
        except Exception as exc:
            self.show_message(messagebox.showerror, 'Голос не готов', str(exc), parent=self.root)
            return
        flag = threading.Event()
        flag.set()
        self.scan_flag = flag
        self.persist()
        self._set_running(True)
        self.log(f'Распознавание: {WINDOWS_OCR}, '
                 f'подтверждение {cfg["stability_frames"]} кадр(а).')
        self.scan_thread = threading.Thread(target=self.scan, args=(cfg, flag, selection, region), daemon=True)
        self.scan_thread.start()

    def scan(self, cfg, flag, selection, region):
        use_obs = selection[1] == OBS_CAPTURE
        use_card = selection[1] == video_capture.MODE
        capture_name = 'OBS' if use_obs else selection[1]
        settle = SCAN_PROFILES.get(cfg.get('scan_profile'), (0, 0, 'png', 0.25))[3]
        tracker = SubtitleTracker(frames=cfg['stability_frames'], repeat_seconds=12.0,
                                  settle_seconds=settle)
        frames: Queue = Queue(maxsize=1)
        capture_done = threading.Event()
        dropped = [0]
        image_format = SCAN_PROFILES.get(cfg.get('scan_profile'), (0, 0, 'png', 0.25))[2] if use_obs else 'rgb'
        interval = cfg['interval']
        last_text = None
        windows_worker = None

        def capture_loop():
            errors = 0
            capture_format = image_format
            try:
                while flag.is_set():
                    started = time.monotonic()
                    try:
                        if use_card:
                            frame = self.capture_frame(selection, region, owner=flag)
                        else:
                            frame = self.capture_frame(selection, None if use_obs else region, capture_format)
                        captured = time.monotonic()
                        cropped = crop_fractional(frame, region) if use_obs else frame
                        errors = 0
                    except CaptureChanged:
                        break
                    except video_capture.CaptureError as exc:
                        self.events.put(('capture_error', (selection[0], str(exc))))
                        flag.clear()
                        break
                    except Exception as exc:
                        if capture_format == 'jpg':
                            capture_format = 'png'
                            self.events.put(('log',
                                'Быстрый формат кадра недоступен; продолжаю в PNG.'))
                            continue
                        errors += 1
                        if errors <= 3:
                            self.events.put(('log', f'Ошибка кадра {capture_name}: ' + str(exc)[:220]))
                        if errors >= 6:
                            message = ('Не получается получить кадр из OBS. Проверь источник и WebSocket.'
                                       if use_obs else f'Не получается захватить источник. {exc}')
                            self.events.put(('error', message))
                            flag.clear()
                            break
                        time.sleep(0.8)
                        continue
                    if not flag.is_set():
                        break
                    item = (cropped, started, captured, capture_format)
                    try:
                        frames.put_nowait(item)
                    except Full:
                        try:
                            frames.get_nowait()
                            dropped[0] += 1
                        except Empty:
                            pass
                        frames.put_nowait(item)
                    remaining = interval - (time.monotonic() - started)
                    if remaining > 0:
                        deadline = time.monotonic() + remaining
                        while flag.is_set() and time.monotonic() < deadline:
                            time.sleep(min(0.03, max(0.005, deadline-time.monotonic())))
                    else:
                        time.sleep(0.01)
            finally:
                try:
                    if use_card:
                        with self.capture_lock:
                            if self.video_session_owner is flag:
                                self._close_video_session()
                finally:
                    capture_done.set()

        capture_thread = threading.Thread(target=capture_loop, daemon=True)
        capture_thread.start()
        ocr_errors = 0
        try:
            while flag.is_set() or not capture_done.is_set():
                try:
                    cropped, started, captured, capture_format = frames.get(timeout=0.15)
                except Empty:
                    continue
                if not flag.is_set():
                    break
                ocr_started = time.monotonic()
                try:
                    if windows_worker is None:
                        windows_worker = WindowsOCR()
                    found = windows_worker.recognize(cropped)
                except Exception as exc:
                    self.events.put(('log', 'Ошибка OCR: ' + str(exc)[:220]))
                    ocr_errors += 1
                    if ocr_errors >= 6:
                        self.events.put(('error', 'Windows OCR не распознаёт кадры. Проверь русский языковой пакет.'))
                        flag.clear()
                    continue
                ocr_errors = 0
                recognized = time.monotonic()
                if not flag.is_set():
                    break
                if found != last_text:
                    self.events.put(('text', found))
                    last_text = found
                spoken = tracker.observe(found, recognized)
                confirmed = time.monotonic()
                dispatch_ms = 0.0
                confirm_ms = 0.0
                if spoken:
                    self.events.put(('read', spoken))
                    confirm_ms = (confirmed - tracker.last_detection_at) * 1000
                    self.deliver_speech(spoken, cfg, flag, source_caption=found,
                                        source_lines=windows_worker.last_lines)
                    dispatch_ms = (time.monotonic() - confirmed) * 1000
                    self.events.put(('log',
                        f'Задержка: {capture_name} {(captured-started)*1000:.0f} мс; '
                        f'OCR {(recognized-ocr_started)*1000:.0f} мс; '
                        f'подтверждение {confirm_ms:.0f} мс; '
                        f'передача голосу {dispatch_ms:.1f} мс.'))
                append_ocr_timing({
                    'unix_time': round(time.time(), 3),
                    'profile': cfg.get('scan_profile', CUSTOM_SCAN_PROFILE),
                    'image_format': capture_format,
                    'obs_ms': round((captured-started)*1000, 2),
                    'frame_queue_ms': round((ocr_started-captured)*1000, 2),
                    'ocr_ms': round((recognized-ocr_started)*1000, 2),
                     'ocr_cached': 0,
                    'nonempty': int(bool(found)),
                    'accepted': int(bool(spoken)),
                    'confirm_ms': round(confirm_ms, 2),
                    'dispatch_ms': round(dispatch_ms, 2),
                    'dropped_frames': dropped[0],
                })
        finally:
            flag.clear()
            capture_thread.join()
            if windows_worker is not None:
                try:
                    windows_worker.close()
                except OSError:
                    pass
            if self.scan_flag is flag:
                self.events.put(('stopped', flag))

    def stop(self):
        try:
            with self.speech_lock:
                self.scan_flag.clear()
                self.voice_bridge().stop()
        finally:
            if self.capture_mode == video_capture.MODE:
                with self.capture_lock:
                    self._close_video_session()
        self._set_running(False)
        self.persist()
        self.log('Остановлено.')

    def on_close(self):
        try:
            with self.speech_lock:
                self.scan_flag.clear()
                for bridge in self.speech_bridges.values():
                    bridge.shutdown()
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            self._set_running(False)
            self.show_message(messagebox.showerror, 'Закрытие Lyona', str(exc), parent=self.root)
            return
        if self.region_selector is not None:
            self.region_selector.close(resume=False)
        self.root.after_cancel(self._pump_after)
        self.speech_volume.close()
        if self._save_volume is not None:
            self.root.after_cancel(self._save_volume)
        if getattr(self, '_save_qwen_levels', None) is not None:
            self.root.after_cancel(self._save_qwen_levels)
        with self.capture_lock:
            self.capture_generation += 1
            self._close_video_session()
            self._disconnect_obs()
        self.persist()
        self.root.destroy()


def main():
    configure_runtime()
    enable_dpi_awareness()
    root = tk.Tk()
    root.report_callback_exception = lambda typ, value, tb: logging.getLogger('lyona.ui').error(
        'Ошибка интерфейса', exc_info=(typ, value, tb))
    SubtitleApp(root)
    root.mainloop()


if __name__ == '__main__':
    main()
