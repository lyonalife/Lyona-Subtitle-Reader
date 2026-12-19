# -*- coding: utf-8 -*-
"""Isolated native Qwen TTS process: persistent model, one line of speech at a time.

This script runs in the application's dedicated Qwen environment.
No samples or synthesized audio are uploaded or saved.
"""
from __future__ import annotations

import json
import sys
import time
import traceback

from ru_pronunciation import prepare_text
from qwen_profiles import voice_profile
from qwen_candidates import DEFAULT_PROFILE, REFERENCE_LABELS
from qwen_audio import LoudnessNormalizer, MAX_GAIN

PREFIX = 'LYONA_EVENT::'

def emit(kind, **kwargs):
    print(PREFIX + json.dumps({'type': kind, **kwargs}, ensure_ascii=False), flush=True)


def resolve_output_device(device: str):
    try:
        import pyaudio
        audio = pyaudio.PyAudio()
        try:
            if not device or device == 'По умолчанию':
                info = audio.get_default_output_device_info()
                emit('status', message='Вывод по умолчанию: ' + str(info['name']))
                return int(info['index'])
            choices = []
            for i in range(audio.get_device_count()):
                info = audio.get_device_info_by_index(i)
                if int(info.get('maxOutputChannels', 0)) > 0:
                    choices.append((i, str(info['name'])))
        finally:
            audio.terminate()
        normalize = lambda s: ''.join(ch for ch in s.casefold() if ch.isalnum())
        wanted = normalize(device)
        matches = [item for item in choices if normalize(item[1]) == wanted]
        if not matches:
            matches = [item for item in choices if wanted in normalize(item[1]) or normalize(item[1]) in wanted]
        if len({normalize(name) for _, name in matches}) > 1:
            raise RuntimeError('Неоднозначное аудиоустройство: ' + device + '. Выбери полное название.')
        if not matches:
            listing = ', '.join(n for _, n in choices[:12])
            raise RuntimeError('Аудиоустройство Qwen не найдено: ' + device + '. Доступны: ' + listing)
        idx, name = matches[0]
        emit('status', message=f'Вывод через {name} (PortAudio #{idx})')
        return idx
    except ImportError as exc:
        raise RuntimeError('В среде Qwen не найден PyAudio.') from exc



def play_adjusted(stream, tempo: float, gain: float, normalize: bool, audio_idx,
                  on_generated, on_first):
    """Apply streaming gain and normalization after optional pitch-preserving tempo."""
    import pyaudio
    from qwen_tempo import LiveTempo

    pa = pyaudio.PyAudio()
    output = None
    shifter = None
    levels = None
    started = False
    generated = False

    try:
        def write_pcm(pcm):
            nonlocal started
            if pcm:
                output.write(levels.process(pcm))
                if not started:
                    started = True
                    on_first()

        def accept_pcm(chunk):
            nonlocal output, shifter, levels, generated
            if not chunk:
                return
            if not generated:
                generated = True
                on_generated()
            if output is None:
                # Stream player can use a different output rate than Qwen's 24 kHz.
                player_audio = stream.player.audio_stream
                sample_rate = int(player_audio.actual_sample_rate or player_audio.config.rate)
                if not (8000 <= sample_rate <= 192000):
                    raise RuntimeError('Unsupported Qwen audio rate: ' + str(sample_rate))
                levels = LoudnessNormalizer(sample_rate, gain, normalize)
                if tempo > 1.001:
                    shifter = LiveTempo(sample_rate, tempo)
                output = pa.open(format=pyaudio.paInt16, channels=1,
                                 rate=sample_rate, output=True,
                                 output_device_index=audio_idx,
                                 frames_per_buffer=512)
            write_pcm(shifter.feed(chunk) if shifter is not None else chunk)

        stream.play(muted=True, on_audio_chunk=accept_pcm)
        if shifter is not None and output is not None:
            write_pcm(shifter.finish())
    finally:
        try:
            if output is not None:
                output.stop_stream()
                output.close()
        finally:
            pa.terminate()


def main():
    device = sys.argv[1] if len(sys.argv) > 1 else 'По умолчанию'
    model = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_PROFILE
    folder = sys.argv[3] if len(sys.argv) > 3 else ''
    profile = voice_profile(model, folder)
    from RealtimeTTS import QwenEngine, QwenVoice, TextToAudioStream
    audio_idx = resolve_output_device(device)

    def clone(reference):
        return QwenVoice(name=reference['name'], ref_audio=str(reference['sample']),
                         ref_text=reference.get('ref_text'), language='russian')

    voice = clone(profile)
    voices = {model: voice}
    engine = QwenEngine(
        voice=voice, max_new_tokens=140, repetition_penalty=1.15, warmup=False,
        **profile['engine'],
    )
    try:
        # Keep the original startup warm-up, without warming up again for each voice.
        engine.warmup()
    except Exception:
        engine.shutdown()
        raise
    emit('status', message=REFERENCE_LABELS[model])
    emit('ready')
    try:
        for line in sys.stdin:
            if not line.strip():
                continue
            cmd = None
            try:
                cmd = json.loads(line)
                if cmd.get('cmd') != 'generate':
                    continue
                request_id = int(cmd['id'])
                request_started = time.perf_counter()
                original = str(cmd['text']).strip()
                try:
                    text = prepare_text(original, use_dictionary=cmd.get('pronunciation', True), qwen=True)
                except (ValueError, OSError) as exc:
                    emit('status', message='Словарь не применён: ' + str(exc)[:130])
                    text = prepare_text(original, use_dictionary=False, qwen=True)
                text_prep = time.perf_counter() - request_started
                tempo = max(1.0, min(1.35, float(cmd.get('tempo', 1.0))))
                gain = max(1.0, min(MAX_GAIN, float(cmd.get('gain', 1.0))))
                normalize = bool(cmd.get('normalize', False))
                if not text:
                    emit('done', id=request_id)
                    continue
                requested_voice = cmd.get('model', model)
                if requested_voice != model:
                    if requested_voice not in voices:
                        voices[requested_voice] = clone(voice_profile(requested_voice, folder))
                    engine.set_voice(voices[requested_voice])
                    model = requested_voice
                # Bound the generation to avoid the Qwen "clicking forever" failure.
                limit = max(100, min(420, int(len(text) * 1.4 + 24)))
                engine.set_voice_parameters(max_new_tokens=limit, repetition_penalty=1.15)
                began = time.perf_counter()
                seen_audio = False
                seen_generated = False

                def generated_cb():
                    nonlocal seen_generated
                    if not seen_generated:
                        seen_generated = True
                        emit('first_generated', id=request_id,
                             seconds=round(time.perf_counter()-began, 3))

                def chunk_cb(chunk):
                    nonlocal seen_audio
                    if not seen_audio:
                        seen_audio = True
                        emit('first_chunk', id=request_id,
                             seconds=round(time.perf_counter()-began, 3),
                             text_prep=round(text_prep, 3),
                             queue_wait=round(max(0., began-float(cmd.get('queued_at', began))), 3))

                stream = TextToAudioStream(engine, output_device_index=audio_idx)
                stream.feed(text)
                if tempo > 1.001 or gain > 1.001 or normalize:
                    play_adjusted(stream, tempo, gain, normalize, audio_idx,
                                  generated_cb, lambda: chunk_cb(b'x'))
                else:
                    # Normal speed follows the identical playback path that
                    # already works on the user's PC.
                    def passthrough_cb(chunk):
                        generated_cb()
                        chunk_cb(chunk)
                    stream.play(on_audio_chunk=passthrough_cb)
                emit('done', id=request_id, elapsed=round(time.perf_counter()-began, 3))
            except Exception as exc:
                traceback.print_exc(file=sys.stderr)
                emit('error', id=cmd.get('id') if isinstance(cmd, dict) else None,
                     message=str(exc)[:300])
    finally:
        try:
            engine.shutdown()
        except Exception:
            traceback.print_exc(file=sys.stderr)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        emit('error', message='Ошибка запуска Qwen: ' + str(exc)[:300])
        sys.exit(1)
