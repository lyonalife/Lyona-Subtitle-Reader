"""Persistent CPU worker using the synthesis and playback from Silero_Test."""
from __future__ import annotations

import json
import os
from queue import Queue
import re
import sys
import traceback
from threading import Event, Thread
from time import perf_counter
from xml.sax.saxutils import escape

from ru_pronunciation import prepare_text
from silero_config import DEFAULT_THREADS, MODEL, SAMPLE_RATE, THREADS, VOICES

from silero_numbers import expand_numbers

from voice_protocol import await_worker_start, emit
from voice_volume import PlaybackVolume

LOCK_SPELLING = re.compile(r'\bзомок\b', re.IGNORECASE)
ACUTE = re.compile('([аеёиоуыэюя])\u0301', re.IGNORECASE)
INVALID_XML_CHAR = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')
SSML_ERRORS = ('Failed to parse SSML:', 'Failed to process SSML:', 'Invalid XML format',
               'Invalid SSML format:', 'Некорректная разметка эмфазы.',
               'ssml word count mismatch:', 'focus word moved:')


def load_model(source):
    import torch

    if torch.version.cuda is not None or torch.version.hip is not None:
        raise RuntimeError('Для Silero требуется CPU-версия PyTorch.')
    torch.set_num_threads(DEFAULT_THREADS)
    torch.set_num_interop_threads(1)
    model = torch.package.PackageImporter(source).load_pickle('tts_models', 'model', map_location='cpu')
    for package in model.packages:
        # v5_6_ru calls ext_alph.keys() in SSML for letters outside the
        # Russian alphabet. An empty map means no alphabet extensions.
        if package.ext_alph is None:
            package.ext_alph = {}
    model.to(torch.device('cpu'))
    # The model package sets one thread when its internal module is imported.
    torch.set_num_threads(DEFAULT_THREADS)
    if not set(VOICES).issubset(model.speakers):
        raise RuntimeError('В модели v5_6_ru отсутствуют ожидаемые голоса.')
    return model


def synthesize(model, text, voice, speed, threads):
    import torch

    if torch.get_num_threads() != threads:
        torch.set_num_threads(threads)
    started = perf_counter()
    with torch.inference_mode():
        wave = None
        if speed != 100:
            ssml = f'<speak><prosody rate="{speed}%">{escape(text)}</prosody></speak>'
            try:
                wave = model.apply_tts(ssml_text=ssml, speaker=voice, sample_rate=SAMPLE_RATE)
            except (ValueError, AssertionError) as exc:
                if not str(exc).startswith(SSML_ERRORS):
                    raise
            if wave is None or wave.numel() == 0:
                emit('status', message='SSML не обработан. Повторяю реплику обычным текстом при темпе 100%.')
                # Asterisks are interpreted as emphasis even on the plain-text path.
                wave = model.apply_tts(text=text.replace('*', ''), speaker=voice, sample_rate=SAMPLE_RATE)
        else:
            wave = model.apply_tts(text=text, speaker=voice, sample_rate=SAMPLE_RATE)
    if wave.numel() == 0:
        raise ValueError('Модель не создала звуковых данных. Проверьте текст.')
    return wave.numpy(), perf_counter() - started


def output_index(device):
    import sounddevice as sd

    if not device or device == 'По умолчанию':
        return None
    wanted = device.strip().casefold()
    hosts = sd.query_hostapis()
    devices = [(i, info['name'].strip().casefold(), hosts[info['hostapi']]['name'])
               for i, info in enumerate(sd.query_devices()) if info['max_output_channels']]
    matches = [item for item in devices if item[1] == wanted]
    if not matches:
        # Legacy Windows audio APIs can truncate the names supplied by SDL.
        matches = [item for item in devices if len(item[1]) >= 20 and wanted.startswith(item[1])]
    if not matches or len({name for _, name, _ in matches}) != 1:
        raise ValueError(f'Аудиоустройство Silero недоступно или неоднозначно: {device}.')
    return min(matches, key=lambda item: item[2] != 'Windows WASAPI')[0]


def play_audio(wave, device, canceled, on_first):
    import numpy as np
    import sounddevice as sd

    info = sd.query_devices(device, 'output')
    channels = min(2, int(info['max_output_channels']))
    rate = SAMPLE_RATE
    try:
        sd.check_output_settings(device, channels=channels, dtype='float32', samplerate=rate)
    except sd.PortAudioError:
        # Some Windows endpoints only accept their system sample rate.
        rate = round(info['default_samplerate'])
        if rate == SAMPLE_RATE:
            raise
        sd.check_output_settings(device, channels=channels, dtype='float32', samplerate=rate)
        frames = max(1, round(len(wave) * rate / SAMPLE_RATE))
        positions = np.arange(frames, dtype=np.float64) * (SAMPLE_RATE / rate)
        wave = np.interp(positions, np.arange(len(wave)), wave).astype(np.float32)
    pcm = np.repeat(wave[:, None], channels, axis=1)
    block = max(1, rate // 50)
    volume = PlaybackVolume(rate)
    if canceled.is_set():
        return
    with sd.OutputStream(device=device, channels=channels, dtype='float32', samplerate=rate) as output:
        for index in range(0, len(pcm), block):
            if canceled.is_set():
                output.abort()
                return
            output.write(volume.float_block(pcm[index:index + block]))
            if index == 0:
                on_first()
        if canceled.is_set():
            output.abort()


def silero_text(text, pronunciation):
    try:
        # Translate the dictionary's phonetic spelling into Silero's stress notation.
        text = prepare_text(text, use_dictionary=pronunciation,
                            adapt_replacement=lambda value: LOCK_SPELLING.sub('зам+ок', value))
    except (ValueError, OSError):
        emit('status', message='Словарь произношения не применён.')
        text = prepare_text(text, use_dictionary=False)
    text = INVALID_XML_CHAR.sub(' ', text).strip()
    return ACUTE.sub(r'+\1', expand_numbers(text))


def read_commands(commands):
    request = None
    canceled = Event()
    try:
        for line in sys.stdin:
            try:
                cmd = json.loads(line)
                if cmd.get('cmd') == 'generate':
                    request = cmd['id']
                    canceled = Event()
                    commands.put((cmd, canceled))
                elif cmd.get('cmd') == 'cancel' and cmd.get('id') == request:
                    canceled.set()
            except (TypeError, ValueError, KeyError, AttributeError) as exc:
                emit('status', message='Некорректная команда Silero: ' + str(exc))
    finally:
        canceled.set()
        commands.put(None)


def generate(model, cmd, canceled):
    request = cmd['id']
    started = perf_counter()
    text = silero_text(cmd['text'], cmd['pronunciation'])
    if not text or canceled.is_set():
        return
    voice, threads = cmd['model'], cmd['threads']
    speed = round(cmd['tempo'] * 100)
    if voice not in VOICES or threads not in THREADS or not 70 <= speed <= 150:
        raise ValueError('Неизвестный голос, скорость или число потоков Silero.')
    began = perf_counter()
    wave, elapsed = synthesize(model, text, voice, speed, threads)
    emit('first_generated', id=request, seconds=elapsed, duration=len(wave) / SAMPLE_RATE,
         voice=voice, speed=speed, threads=threads)
    if canceled.is_set():
        return

    def on_first():
        emit('first_chunk', id=request, seconds=perf_counter() - began,
             text_prep=began - started, queue_wait=max(0, started - cmd['queued_at']))

    play_audio(wave, output_index(cmd['device']), canceled, on_first)


def main():
    commands = Queue()
    # Python opens Unicode paths on Windows. The native ZIP reader takes the stream.
    with MODEL.open('rb') as source:
        model = load_model(source)
        Thread(target=read_commands, args=(commands,), daemon=True).start()
        emit('ready', pid=os.getpid())
        while (item := commands.get()) is not None:
            cmd, canceled = item
            try:
                generate(model, cmd, canceled)
            except Exception as exc:
                emit('error', id=cmd['id'], message=str(exc))
            finally:
                emit('done', id=cmd['id'], canceled=canceled.is_set())


if __name__ == '__main__':
    await_worker_start()
    try:
        main()
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        emit('setup_error', message='Ошибка загрузки Silero: ' + str(exc))
        sys.exit(1)
