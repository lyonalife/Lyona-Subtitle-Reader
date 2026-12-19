"""Application-only master volume shared with the voice worker processes."""
from functools import lru_cache
import mmap
import os
from queue import Empty, Full, Queue
from time import sleep
from uuid import uuid4

VOLUME_ENV = 'LYONA_PLAYBACK_VOLUME'


class SpeechVolume:
    def __init__(self, percent):
        self.name = f'LyonaVoiceVolume-{uuid4().hex}'
        self._level = mmap.mmap(-1, 1, tagname=self.name)
        self.set(percent)

    def set(self, percent):
        self._level[0] = percent

    def close(self):
        self._level.close()


@lru_cache(maxsize=1)
def _worker_level():
    name = os.environ.get(VOLUME_ENV)
    if name:
        return mmap.mmap(-1, 1, tagname=name, access=mmap.ACCESS_READ)
    return None


class PlaybackVolume:
    """Apply gain after synthesis and limit peaks without flattening the waveform."""

    def __init__(self, rate):
        import numpy

        self.np = numpy
        self.level = _worker_level()
        self.gain = self._target()
        self.ramp_frames = max(1, rate // 200)  # 5 ms
        self.block_bytes = max(1, rate // 50) * 2  # 20 ms of mono PCM16

    def _target(self):
        return min(200, self.level[0]) / 100 if self.level is not None else 1.0

    def _apply(self, samples, target, full_scale):
        previous = self.gain
        if target == previous == 1.0:
            return samples
        if max(previous, target) > 1.0:
            peak = max(float(samples.max()), -float(samples.min()))
            if peak:
                safe = full_scale * 0.98 / peak
                previous, target = min(previous, safe), min(target, safe)
        self.gain = target
        if target == previous:
            return samples * target
        size = min(len(samples), self.ramp_frames)
        envelope = self.np.linspace(previous, target, size, dtype=self.np.float32)
        if samples.ndim == 2:
            envelope = envelope[:, None]
        adjusted = samples.astype(self.np.float32, copy=True)
        adjusted[:size] *= envelope
        adjusted[size:] *= target
        return adjusted

    def float_block(self, samples):
        return self._apply(samples, self._target(), 1.0)

    def pcm_blocks(self, pcm):
        for offset in range(0, len(pcm), self.block_bytes):
            block = pcm[offset:offset + self.block_bytes]
            target = self._target()
            if target == self.gain == 1.0:
                yield block
            else:
                samples = self.np.frombuffer(block, dtype='<i2').astype(self.np.float32)
                output = self._apply(samples, target, 32767)
                yield self.np.rint(output).astype('<i2').tobytes()

class PcmPlayback:
    """Supply raw mono PCM16 to PortAudio and apply volume as it is consumed."""

    def __init__(self, audio, rate, device):
        import pyaudio

        self.volume = PlaybackVolume(rate)
        self.queue = Queue(maxsize=8)
        self.pending = b''
        self.failure = None
        self.continue_code = pyaudio.paContinue
        self.complete_code = pyaudio.paComplete
        self.abort_code = pyaudio.paAbort
        self.stream = audio.open(format=pyaudio.paInt16, channels=1, rate=rate,
                                 output=True, output_device_index=device,
                                 frames_per_buffer=512, stream_callback=self._callback)

    def _callback(self, _input, frames, _timing, _status):
        length = frames * 2
        block = bytearray()
        status = self.continue_code
        try:
            while len(block) < length:
                if not self.pending:
                    try:
                        self.pending = self.queue.get_nowait()
                    except Empty:
                        break
                    if self.pending is None:
                        status = self.complete_code
                        break
                take = length - len(block)
                block.extend(self.pending[:take])
                self.pending = self.pending[take:]
            padded = bytes(block).ljust(length, b'\0')
            return b''.join(self.volume.pcm_blocks(padded)), status
        except Exception as exc:
            self.failure = exc
            return bytes(length), self.abort_code

    def _check(self):
        if self.failure is not None:
            raise RuntimeError('Ошибка обработки звукового потока.') from self.failure

    def _enqueue(self, block):
        while self.stream.is_active():
            self._check()
            try:
                self.queue.put(block, timeout=0.1)
                return
            except Full:
                pass
        self._check()
        raise RuntimeError('Устройство вывода прервало воспроизведение.')

    def write(self, pcm, on_first=None):
        size = self.volume.block_bytes
        for offset in range(0, len(pcm), size):
            self._enqueue(pcm[offset:offset + size])
            if offset == 0 and on_first is not None:
                on_first()

    def finish(self):
        self._enqueue(None)
        while self.stream.is_active():
            sleep(0.01)
        self._check()

    def close(self):
        self.stream.close()
