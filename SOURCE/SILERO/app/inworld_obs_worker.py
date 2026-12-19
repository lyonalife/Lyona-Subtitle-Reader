"""Stream raw Inworld PCM to the configured Lyona audio device."""
import base64
from contextlib import closing
import http.client
import json
import sys
import time

from portable_layout import enable_long_import_paths

enable_long_import_paths()

import pyaudio

from inworld_credentials import load_key
from qwen_audio import LoudnessNormalizer, MAX_GAIN
from qwen_obs_worker import emit, resolve_output_device
from ru_pronunciation import prepare_text
from voice_protocol import await_worker_start
from voice_volume import PcmPlayback

MODEL = 'inworld-tts-2-flash'
RATE = 24000


class InworldError(RuntimeError):
    """Fixed messages safe for the Lyona status log."""


def pcm_chunks(key, voice, text, tempo):
    payload = json.dumps({
        'text': text, 'voiceId': voice, 'modelId': MODEL, 'language': 'ru-RU',
        'audioConfig': {'audioEncoding': 'PCM', 'sampleRateHertz': RATE, 'speakingRate': tempo},
    }, ensure_ascii=False).encode('utf-8')
    connection = http.client.HTTPSConnection('api.inworld.ai', timeout=20)
    try:
        connection.request('POST', '/tts/v1/voice:stream', body=payload, headers={
            'Authorization': 'Basic ' + key, 'Content-Type': 'application/json',
            'Accept': 'application/json',
        })
        response = connection.getresponse()
        if response.status in (401, 403):
            raise InworldError('Inworld отклонил API-ключ или доступ к модели.')
        if response.status == 429:
            raise InworldError('Достигнут лимит запросов Inworld.')
        if response.status != 200:
            raise InworldError(f'Inworld вернул HTTP {response.status}. Проверь ключ, модель и голос.')
        received = False
        while line := response.readline(24 * 1024 * 1024):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
                if event.get('error'):
                    raise InworldError('Inworld прервал генерацию звука.')
                encoded = event.get('result', {}).get('audioContent')
                if not encoded:
                    continue
                pcm = base64.b64decode(encoded, validate=True)
            except (ValueError, TypeError, AttributeError):
                raise InworldError('Inworld вернул повреждённый блок PCM.') from None
            if len(pcm) % 2:
                raise InworldError('Inworld вернул неполный PCM-сэмпл.')
            if pcm:
                received = True
                yield pcm
        if not received:
            raise InworldError('Inworld не вернул звук.')
    except TimeoutError:
        raise InworldError('Inworld не ответил вовремя.') from None
    except (OSError, http.client.HTTPException):
        raise InworldError('Не удалось получить поток от Inworld. Проверь интернет.') from None
    finally:
        connection.close()


def generate(key, voice, audio, device_index, cmd):
    requested = time.perf_counter()
    request_id = int(cmd['id'])
    original = str(cmd['text']).strip()
    try:
        text = prepare_text(original, use_dictionary=cmd.get('pronunciation', True))
    except (ValueError, OSError):
        emit('status', message='Словарь произношения не применён.')
        text = prepare_text(original, use_dictionary=False)
    if not text:
        emit('done', id=request_id)
        return
    if len(text.encode('utf-16-le')) // 2 > 4000:
        raise InworldError('Реплика превышает лимит Inworld в 4000 символов UTF-16.')
    tempo = max(1.0, min(1.50, float(cmd.get('tempo', 1.25))))
    gain = max(1.0, min(MAX_GAIN, float(cmd.get('gain', 1.0))))
    normalize = bool(cmd.get('normalize', False))
    levels = LoudnessNormalizer(RATE, gain, normalize)
    began = time.perf_counter()
    output = None

    def on_first():
        emit('first_chunk', id=request_id, seconds=time.perf_counter() - began,
             text_prep=began - requested,
             queue_wait=max(0., requested - float(cmd.get('queued_at', requested))))

    try:
        with closing(pcm_chunks(key, voice, text, tempo)) as chunks:
            for pcm in chunks:
                first = output is None
                if first:
                    output = PcmPlayback(audio, RATE, device_index)
                if normalize or gain > 1.001:
                    pcm = levels.process(pcm)
                output.write(pcm, on_first if first else None)
        output.finish()
    finally:
        if output is not None:
            output.close()
    emit('done', id=request_id)


def main():
    device, voice = sys.argv[1:]
    try:
        key = load_key()
    except (ValueError, OSError) as exc:
        raise InworldError(str(exc)) from None
    device_index = resolve_output_device(device)
    audio = pyaudio.PyAudio()
    try:
        emit('ready')
        for line in sys.stdin:
            try:
                cmd = json.loads(line)
                if cmd.get('cmd') == 'generate':
                    requested_voice = cmd.get('model', voice)
                    if requested_voice not in ('Svetlana', 'Rodion'):
                        raise InworldError('Выбран неизвестный голос Inworld.')
                    generate(key, requested_voice, audio, device_index, cmd)
            except InworldError as exc:
                emit('error', message=str(exc))
            except Exception:
                emit('error', message='Не удалось воспроизвести поток Inworld.')
    finally:
        audio.terminate()


if __name__ == '__main__':
    await_worker_start()
    try:
        main()
    except InworldError as exc:
        emit('error', message=str(exc))
        sys.exit(1)
    except Exception:
        emit('error', message='Не удалось запустить Inworld или открыть аудиоустройство.')
        sys.exit(1)
