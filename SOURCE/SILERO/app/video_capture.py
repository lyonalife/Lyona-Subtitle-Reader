
"""Video-only Windows Media Foundation capture in an isolated reader process."""
from contextlib import contextmanager
import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
import threading
from uuid import UUID

from portable_layout import enable_long_import_paths

enable_long_import_paths()

from PIL import Image


MODE = 'Карта видеозахвата'
_P = C.c_void_p
_HR = C.c_long
_U32 = W.UINT
_U64 = C.c_uint64
_FIRST_VIDEO = 0xFFFFFFFC
_ALL_STREAMS = 0xFFFFFFFE


def _guid(text):
    return (C.c_ubyte * 16).from_buffer_copy(UUID(text).bytes_le)


_SOURCE_TYPE = _guid('c60ac5fe-252a-478f-a0ef-bc8fa5f7cad3')
_VIDEO_SOURCE = _guid('8ac3587a-4ae7-42d8-99e0-0a6013eef90f')
_DEVICE_NAME = _guid('60d0e559-52f8-4fa2-bbce-acdb34a8ec01')
_DEVICE_LINK = _guid('58f0aad8-22bf-4f8a-bb3d-d2c4978c6e2f')
_MAX_BUFFERS = _guid('7dd9b730-4f2d-41d5-8f95-0cc9a912ba26')
_VIDEO_PROCESSING = _guid('fb394f3d-ccf1-42ee-bbb3-f9b845d5681d')
_MAJOR = _guid('48eba18e-f8c9-4687-bf11-0a74c9f96a8f')
_VIDEO = _guid('73646976-0000-0010-8000-00aa00389b71')
_SUBTYPE = _guid('f7e34c9a-42e8-4714-b74b-cb29d72c35e5')
_RGB32 = _guid('00000016-0000-0010-8000-00aa00389b71')
_SIZE = _guid('1652c33d-d6b2-4012-b834-72030849a37d')
_RATE = _guid('c459a2e8-3d2c-4e44-b132-fee5156c7bb0')
_ASPECT = _guid('c6376a1e-8d0a-4027-be45-6d9a0ad39bb6')
_STRIDE = _guid('644b4e48-1e02-4516-b0eb-c01ca9d49ac6')
_IID_BUFFER_2D = _guid('33ae5ea6-4316-436f-8ddd-d73d22f829ec')


@dataclass(frozen=True)
class Device:
    key: str
    label: str
    link: str


class CaptureError(OSError):
    pass


class _MediaError(CaptureError):
    def __init__(self, value):
        self.code = value & 0xFFFFFFFF
        if self.code in (0x80070020, 0x80070021, 0x800700AA):
            message = 'Устройство видеозахвата занято. Закрой приложение, которое использует карту, и попробуй снова.'
        elif self.code == 0x80070005:
            message = ('Windows отказала в доступе к видеоустройству. Проверь разрешение камеры для '
                       'классических приложений. Если доступ включён, закрой OBS, Veyra или другую программу, '
                       'которая может использовать карту.')
        elif self.code == 0xC00D3704:
            message = ('Windows не запустила видеопоток. Закрой другие программы, использующие карту, '
                       'и проверь наличие HDMI-сигнала.')
        elif self.code in (0x8007048F, 0xC00D3EA2):
            message = 'Видеоустройство стало недоступно. Проверь подключение и обнови список.'
        else:
            message = ('Карта не отдала видео. Проверь HDMI-сигнал и убедись, что устройство не занято '
                       f'OBS, Veyra или другой программой (0x{self.code:08X}).')
        super().__init__(message)


def _check(result):
    if result < 0:
        raise _MediaError(result)


def _api(dll, name, result, *arguments):
    method = getattr(dll, name)
    method.restype = result
    method.argtypes = arguments
    return method


def _method(pointer, index, result, *arguments):
    # Win32 COM interfaces use the IUnknown prefix and the SDK vtable slots.
    table = C.cast(pointer, C.POINTER(C.POINTER(_P))).contents
    return C.WINFUNCTYPE(result, _P, *arguments)(table[index])


def _invoke(pointer, index, signature=(), *arguments):
    return _method(pointer, index, _HR, *signature)(pointer, *arguments)


def _release(pointer):
    if pointer:
        _method(pointer, 2, W.ULONG)(pointer)


@contextmanager
def _owned(pointer):
    try:
        yield pointer
    finally:
        _release(pointer)


@contextmanager
def _media_foundation():
    try:
        ole = C.WinDLL('ole32')
        platform = C.WinDLL('mfplat')
        capture = C.WinDLL('mf')
        reader = C.WinDLL('mfreadwrite')
    except OSError as exc:
        raise CaptureError('В Windows отсутствуют компоненты Media Foundation для карт захвата.') from exc
    initialize = _api(ole, 'CoInitializeEx', _HR, _P, W.DWORD)
    uninitialize = _api(ole, 'CoUninitialize', None)
    startup = _api(platform, 'MFStartup', _HR, W.ULONG, W.DWORD)
    shutdown = _api(platform, 'MFShutdown', _HR)
    result = initialize(None, 0)  # MTA, including requests from the dedicated worker.
    if result != -2147417850:  # Existing STA (for example during device enumeration).
        _check(result)
    try:
        _check(startup(0x00020070, 0))
        try:
            yield ole, platform, capture, reader
        finally:
            shutdown()
    finally:
        if result >= 0:
            uninitialize()


def _attributes(platform, count):
    pointer = _P()
    create = _api(platform, 'MFCreateAttributes', _HR, C.POINTER(_P), _U32)
    _check(create(C.byref(pointer), count))
    return pointer


def _string(pointer, key, free):
    address = _P()
    hr = _invoke(pointer, 13, (_P, C.POINTER(_P), _P), key, C.byref(address), None)
    try:
        return C.wstring_at(address) if hr >= 0 and address else ''
    finally:
        if address:
            free(address)


def list_devices():
    devices = []
    with _media_foundation() as (ole, platform, capture, _reader):
        free = _api(ole, 'CoTaskMemFree', None, _P)
        enum = _api(capture, 'MFEnumDeviceSources', _HR, _P, C.POINTER(_P), C.POINTER(_U32))
        entries = _P()
        count = _U32()
        with _owned(_attributes(platform, 1)) as attributes:
            _check(_invoke(attributes, 24, (_P, _P), _SOURCE_TYPE, _VIDEO_SOURCE))
            _check(enum(attributes, C.byref(entries), C.byref(count)))
        if not entries:
            return []
        objects = C.cast(entries, C.POINTER(_P))
        try:
            for index in range(count.value):
                activation = objects[index]
                link = _string(activation, _DEVICE_LINK, free)
                if link:
                    label = _string(activation, _DEVICE_NAME, free) or 'Видеоустройство'
                    key = sha256(link.casefold().encode('utf-8')).hexdigest()
                    devices.append(Device(key, label, link))
        finally:
            for index in range(count.value):
                _release(objects[index])
            free(entries)
    return sorted({device.key: device for device in devices}.values(), key=lambda device: device.label.casefold())


def _attribute_number(pointer, key, number_type, slot):
    value = number_type()
    hr = _invoke(pointer, slot, (_P, C.POINTER(number_type)), key, C.byref(value))
    return value.value if hr >= 0 else None


def _pair(pointer, key):
    value = _attribute_number(pointer, key, _U64, 8)
    return (value >> 32, value & 0xFFFFFFFF) if value is not None else (0, 0)


def _format_score(width, height, numerator, denominator):
    pixels = width * height
    # Prefer native HD, then cheaper formats up to 1080p, then larger ones.
    tier = 0 if (width, height) == (1920, 1080) else 1 if pixels <= 1920 * 1080 else 2
    rate = numerator / denominator if denominator else 0
    return tier, -pixels if tier != 2 else pixels, rate < 15, abs(rate - 30)


def _set_type(reader, media_type):
    return _invoke(reader, 7, (_U32, _P, _P), _FIRST_VIDEO, None, media_type)


def _rgb_type(platform, size=None, rate=None):
    pointer = _P()
    create_type = _api(platform, 'MFCreateMediaType', _HR, C.POINTER(_P))
    _check(create_type(C.byref(pointer)))
    try:
        _check(_invoke(pointer, 24, (_P, _P), _MAJOR, _VIDEO))
        _check(_invoke(pointer, 24, (_P, _P), _SUBTYPE, _RGB32))
        for key, pair in ((_SIZE, size), (_RATE, rate)):
            if pair and all(pair):
                _check(_invoke(pointer, 22, (_P, _U64), key, (pair[0] << 32) | pair[1]))
    except BaseException:
        _release(pointer)
        raise
    return pointer


def _choose_video_type(reader, platform):
    types = []
    try:
        for index in range(256):
            native = _P()
            if _invoke(reader, 5, (_U32, _U32, C.POINTER(_P)), _FIRST_VIDEO, index, C.byref(native)) < 0:
                break
            size, rate = _pair(native, _SIZE), _pair(native, _RATE)
            if all(size):
                types.append((_format_score(*size, *rate), native, size, rate, _pair(native, _ASPECT)))
            else:
                _release(native)
        for _score, native, size, rate, aspect in sorted(types, key=lambda row: row[0]):
            if _set_type(reader, native) >= 0:
                with _owned(_rgb_type(platform, size, rate)) as output:
                    if _set_type(reader, output) >= 0:
                        return aspect
        with _owned(_rgb_type(platform)) as output:
            _check(_set_type(reader, output))
        return 0, 0
    finally:
        for _score, native, _size, _rate, _aspect in types:
            _release(native)


@contextmanager
def _reader(link):
    with _media_foundation() as (_ole, platform, capture, library):
        open_device = _api(capture, 'MFCreateDeviceSource', _HR, _P, C.POINTER(_P))
        open_reader = _api(library, 'MFCreateSourceReaderFromMediaSource', _HR, _P, _P, C.POINTER(_P))
        source = _P()
        reader = _P()
        try:
            with _owned(_attributes(platform, 3)) as query:
                _check(_invoke(query, 24, (_P, _P), _SOURCE_TYPE, _VIDEO_SOURCE))
                _check(_invoke(query, 25, (_P, W.LPCWSTR), _DEVICE_LINK, link))
                _check(_invoke(query, 21, (_P, _U32), _MAX_BUFFERS, 2))
                _check(open_device(query, C.byref(source)))
            with _owned(_attributes(platform, 1)) as options:
                _check(_invoke(options, 21, (_P, _U32), _VIDEO_PROCESSING, 1))
                _check(open_reader(source, options, C.byref(reader)))
            _check(_invoke(reader, 4, (_U32, W.BOOL), _ALL_STREAMS, False))
            _check(_invoke(reader, 4, (_U32, W.BOOL), _FIRST_VIDEO, True))
            aspect = _choose_video_type(reader, platform)
            yield reader, aspect
        finally:
            _release(reader)  # This also shuts down its IMFMediaSource.
            if source and not reader:
                _invoke(source, 12)  # IMFMediaSource::Shutdown if reader creation failed.
            _release(source)


def _video_info(reader, aspect):
    media = _P()
    _check(_invoke(reader, 6, (_U32, C.POINTER(_P)), _FIRST_VIDEO, C.byref(media)))
    with _owned(media):
        width, height = _pair(media, _SIZE)
        numerator, denominator = _pair(media, _ASPECT)
        stride = _attribute_number(media, _STRIDE, _U32, 7)
    if not (0 < width <= 8192 and 0 < height <= 8192):
        raise CaptureError('Видеоустройство вернуло недопустимое разрешение.')
    if not numerator or not denominator:
        numerator, denominator = aspect
    ratio = numerator / denominator if numerator and denominator else 1
    # Contiguous MF RGB video uses the negotiated signed stride, or bottom-up DIB order.
    return width, height, ratio, C.c_int32(stride).value if stride else -width * 4


def _image_box(width, height, region):
    if region is None:
        return 0, 0, width, height
    x, y = region['x'], region['y']
    xa, xb = (int(max(0.0, min(1.0, value)) * width) for value in (x, x + region['w']))
    ya, yb = (int(max(0.0, min(1.0, value)) * height) for value in (y, y + region['h']))
    if xb - xa < 10 or yb - ya < 10:
        raise CaptureError('Область слишком маленькая. Выбери субтитры заново.')
    return xa, ya, xb, yb


def _copy_rgb(address, stride, box):
    left, top, right, bottom = box
    row_size = (right - left) * 4
    first = address + top * stride + left * 4
    if row_size == stride:
        return C.string_at(first, row_size * (bottom - top))
    return b''.join(C.string_at(first + index * stride, row_size) for index in range(bottom - top))


def _read_pixels(sample, info, region):
    width, height, ratio, stride = info
    box = _image_box(width, height, region)
    buffer = _P()
    _check(_invoke(sample, 41, (C.POINTER(_P),), C.byref(buffer)))
    with _owned(buffer):
        address = _P()
        plane = _P()
        if _invoke(buffer, 0, (_P, C.POINTER(_P)), _IID_BUFFER_2D, C.byref(plane)) >= 0:
            with _owned(plane):
                pitch = W.LONG()
                _check(_invoke(plane, 3, (C.POINTER(_P), C.POINTER(W.LONG)), C.byref(address), C.byref(pitch)))
                try:
                    if not address or abs(pitch.value) < width * 4:
                        raise CaptureError('Видеокадр имеет неверный размер строки.')
                    raw = _copy_rgb(address.value, pitch.value, box)
                finally:
                    _invoke(plane, 4)
        else:
            length = _U32()
            _check(_invoke(buffer, 3, (C.POINTER(_P), _P, C.POINTER(_U32)),
                           C.byref(address), None, C.byref(length)))
            try:
                if not address or abs(stride) < width * 4 or length.value < abs(stride) * (height - 1) + width * 4:
                    raise CaptureError('Видеоустройство вернуло неполный RGB-кадр.')
                top_row = address.value - min(0, stride) * (height - 1)
                raw = _copy_rgb(top_row, stride, box)
            finally:
                _invoke(buffer, 4)
    left, top, right, bottom = box
    frame = Image.frombytes('RGB', (right - left, bottom - top), raw, 'raw', 'BGRX')
    corrected_width = round(frame.width * ratio)
    if 0 < corrected_width <= 8192 and corrected_width != frame.width:
        frame = frame.resize((corrected_width, frame.height), Image.Resampling.BILINEAR)
    return frame


def _snapshot(reader, info, aspect, region):
    for _ in range(30):
        flags = W.DWORD()
        sample = _P()
        _check(_invoke(reader, 9, (_U32, W.DWORD, _P, C.POINTER(W.DWORD), _P, C.POINTER(_P)),
                       _FIRST_VIDEO, 0, None, C.byref(flags), None, C.byref(sample)))
        with _owned(sample):
            if flags.value & 3:  # Error or end of stream.
                raise CaptureError('Видеопоток карты прервался. Проверь сигнал и подключение устройства.')
            if flags.value & 0x30:  # Native or current format changed.
                info = _video_info(reader, aspect)
            if sample:
                return _read_pixels(sample, info, region), info
    raise CaptureError('Видеоустройство не отдаёт кадры. Проверь HDMI и закрой программы, использующие карту.')


def _reply(output, header, pixels=b''):
    output.write(json.dumps(header, ensure_ascii=False).encode('utf-8') + b'\n')
    if pixels:
        output.write(pixels)
    output.flush()


def _worker(input_stream, output):
    try:
        opening = input_stream.readline()
        if not opening:
            return
        with _reader(json.loads(opening)['link']) as (reader, aspect):
            info = _video_info(reader, aspect)
            _reply(output, {'ready': True})
            for line in input_stream:
                request = json.loads(line)
                frame, info = _snapshot(reader, info, aspect, request.get('region'))
                _reply(output, {'size': frame.size}, frame.tobytes())
    except (OSError, ValueError, KeyError) as exc:
        _reply(output, {'error': str(exc)[:240]})


class Session:
    """One selected device. Close stdin for graceful release, terminate stalled drivers."""

    def __init__(self, device):
        try:
            self.process = subprocess.Popen(
                [sys.executable, '-B', '-u', str(Path(__file__).resolve())],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except OSError as exc:
            raise CaptureError('Не удалось запустить процесс видеозахвата.') from exc
        self.responses = Queue()
        self.thread = threading.Thread(target=self._receive, daemon=True)
        self.thread.start()
        try:
            self._send({'link': device.link})
            if not self._response(5)[0].get('ready'):
                raise CaptureError('Видеоустройство не подтвердило запуск.')
        except BaseException:
            self.close()
            raise

    def _receive(self):
        try:
            with self.process.stdout as output:
                for line in output:
                    header = json.loads(line)
                    pixels = b''
                    if 'size' in header:
                        width, height = header['size']
                        if not (0 < width <= 8192 and 0 < height <= 8192):
                            raise CaptureError('Недопустимый размер кадра.')
                        length = width * height * 3
                        pixels = output.read(length)
                        if len(pixels) != length:
                            raise CaptureError('Видеоустройство вернуло неполный кадр.')
                    self.responses.put((header, pixels))
        except (OSError, ValueError, TypeError):
            pass
        finally:
            self.responses.put(({'error': 'Захват видео завершился. Проверь подключение карты.'}, b''))

    def _send(self, request):
        try:
            self.process.stdin.write(json.dumps(request).encode('ascii') + b'\n')
            self.process.stdin.flush()
        except (OSError, ValueError) as exc:
            raise CaptureError('Видеоустройство отключилось или завершило захват.') from exc

    def _response(self, timeout):
        try:
            header, pixels = self.responses.get(timeout=timeout)
        except Empty as exc:
            raise CaptureError('Карта не ответила. Проверь HDMI и закрой другую программу, если она использует устройство.') from exc
        if 'error' in header:
            raise CaptureError(header['error'])
        return header, pixels

    def grab(self, region=None):
        self._send({'region': region})
        header, pixels = self._response(3)
        return Image.frombytes('RGB', tuple(header['size']), pixels)

    def close(self):
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(timeout=0.6)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=2)
        self.thread.join(timeout=1)

    def __enter__(self):
        return self

    def __exit__(self, *_error):
        self.close()


if __name__ == '__main__':
    _worker(sys.stdin.buffer, sys.stdout.buffer)

