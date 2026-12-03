
"""Capture Windows monitor pixels without a background capture session."""
import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass
from hashlib import sha256
import os

from PIL import Image


SCREEN = 'Экран'


@dataclass(frozen=True)
class Target:
    key: str
    label: str
    handle: int
    display: str = ""
    primary: bool = False
    resolution: tuple[int, int] | None = None
    rotation: int | None = None
    scale_percent: int | None = None


class _MonitorInfo(C.Structure):
    _fields_ = [('size', W.DWORD), ('rect', W.RECT), ('work', W.RECT),
                ('flags', W.DWORD), ('device', W.WCHAR * 32)]


class _DisplayDevice(C.Structure):
    _fields_ = [('size', W.DWORD), ('name', W.WCHAR * 32), ('description', W.WCHAR * 128),
                ('flags', W.DWORD), ('id', W.WCHAR * 128), ('key', W.WCHAR * 128)]


class _DisplayMode(C.Structure):
    """DEVMODEW using the display members of its unions."""
    _fields_ = [
        ('name', W.WCHAR * 32), ('spec_version', W.WORD), ('driver_version', W.WORD),
        ('size', W.WORD), ('driver_extra', W.WORD), ('fields', W.DWORD),
        ('position', W.POINT), ('orientation', W.DWORD), ('fixed_output', W.DWORD),
        ('color', W.SHORT), ('duplex', W.SHORT), ('y_resolution', W.SHORT),
        ('tt_option', W.SHORT), ('collate', W.SHORT), ('form_name', W.WCHAR * 32),
        ('logical_pixels', W.WORD), ('bits_per_pixel', W.DWORD), ('width', W.DWORD),
        ('height', W.DWORD), ('display_flags', W.DWORD), ('frequency', W.DWORD),
        ('icm_method', W.DWORD), ('icm_intent', W.DWORD), ('media_type', W.DWORD),
        ('dither_type', W.DWORD), ('reserved1', W.DWORD), ('reserved2', W.DWORD),
        ('panning_width', W.DWORD), ('panning_height', W.DWORD),
    ]


class _BitmapInfo(C.Structure):
    _fields_ = [('size', W.DWORD), ('width', W.LONG), ('height', W.LONG),
                ('planes', W.WORD), ('depth', W.WORD), ('compression', W.DWORD),
                ('image_size', W.DWORD), ('x_ppm', W.LONG), ('y_ppm', W.LONG),
                ('colors', W.DWORD), ('important', W.DWORD)]


_user = C.WinDLL('user32')
_gdi = C.WinDLL('gdi32')
_shcore = C.WinDLL('shcore')
_monitor_callback = C.WINFUNCTYPE(W.BOOL, W.HMONITOR, W.HDC, C.POINTER(W.RECT), W.LPARAM)


def _api(dll, name, result, *args):
    method = getattr(dll, name)
    method.restype = result
    method.argtypes = args
    return method


_enum_monitors = _api(_user, 'EnumDisplayMonitors', W.BOOL, W.HDC, C.POINTER(W.RECT), _monitor_callback, W.LPARAM)
_monitor_info = _api(_user, 'GetMonitorInfoW', W.BOOL, W.HMONITOR, C.POINTER(_MonitorInfo))
_display_device = _api(_user, 'EnumDisplayDevicesW', W.BOOL, W.LPCWSTR, W.DWORD,
                       C.POINTER(_DisplayDevice), W.DWORD)
_display_settings = _api(_user, 'EnumDisplaySettingsW', W.BOOL, W.LPCWSTR, W.DWORD,
                         C.POINTER(_DisplayMode))
_monitor_scale = _api(_shcore, 'GetScaleFactorForMonitor', C.c_long, W.HMONITOR, C.POINTER(C.c_int))
_get_dc = _api(_user, 'GetDC', W.HDC, W.HWND)
_release_dc = _api(_user, 'ReleaseDC', C.c_int, W.HWND, W.HDC)
_create_dc = _api(_gdi, 'CreateCompatibleDC', W.HDC, W.HDC)
_delete_dc = _api(_gdi, 'DeleteDC', W.BOOL, W.HDC)
_create_bitmap = _api(_gdi, 'CreateDIBSection', W.HBITMAP, W.HDC, C.POINTER(_BitmapInfo),
                      W.UINT, C.POINTER(C.c_void_p), W.HANDLE, W.DWORD)
_select_object = _api(_gdi, 'SelectObject', W.HANDLE, W.HDC, W.HANDLE)
_delete_object = _api(_gdi, 'DeleteObject', W.BOOL, W.HANDLE)
_bitblt = _api(_gdi, 'BitBlt', W.BOOL, W.HDC, C.c_int, C.c_int, C.c_int, C.c_int, W.HDC,
               C.c_int, C.c_int, W.DWORD)
_flush = _api(_gdi, 'GdiFlush', W.BOOL)


def _monitor_details(handle):
    info = _MonitorInfo(size=C.sizeof(_MonitorInfo))
    if not _monitor_info(handle, C.byref(info)):
        return None
    return info


def _monitor_key(display):
    device = _DisplayDevice(size=C.sizeof(_DisplayDevice))
    # EDD_GET_DEVICE_INTERFACE_NAME identifies the monitor independently of DISPLAY1, etc.
    has_device = _display_device(display, 0, C.byref(device), 1)
    identity = (device.id if has_device else '') or display
    local_name = os.environ.get('COMPUTERNAME', '')
    return sha256(f'{local_name}|{identity}'.casefold().encode('utf-8')).hexdigest()


def _monitor_target(handle, monitor):
    rect = monitor.rect
    width, height = rect.right - rect.left, rect.bottom - rect.top
    mode = _DisplayMode(size=C.sizeof(_DisplayMode))
    rotation = None
    if _display_settings(monitor.device, 0xFFFFFFFF, C.byref(mode)):  # ENUM_CURRENT_SETTINGS
        if mode.width and mode.height:
            width, height = mode.width, mode.height
        if mode.fields & 0x80 and mode.orientation in (0, 1, 2, 3):  # DM_DISPLAYORIENTATION
            rotation = mode.orientation * 90
    scale = C.c_int()
    scale_percent = scale.value if _monitor_scale(handle, C.byref(scale)) == 0 and scale.value > 0 else None
    primary = bool(monitor.flags & 1)
    title = monitor.device.rsplit('\\', 1)[-1].replace('DISPLAY', 'Монитор ')
    orientation = 'книжная' if height > width else 'альбомная' if width > height else 'квадратная'
    if rotation:
        orientation += f' ({rotation}°)'
    scale_label = f'{scale_percent}%' if scale_percent is not None else 'масштаб неизвестен'
    label = f'{title} · {width}×{height} · {orientation} · {scale_label}'
    if primary:
        label += ' · основной'
    return Target(_monitor_key(monitor.device), label, handle, display=monitor.device,
                  primary=primary, resolution=(width, height), rotation=rotation,
                  scale_percent=scale_percent)


def list_targets():
    targets = []

    @_monitor_callback
    def append_monitor(handle, _dc, _rect, _data):
        info = _monitor_details(handle)
        if info is not None:
            targets.append(_monitor_target(handle, info))
        return True

    if not _enum_monitors(None, None, append_monitor, 0):
        raise OSError('Windows не удалось получить список мониторов.')
    return sorted(targets, key=lambda target: (not target.primary, target.display))


def _capture_box(rect, region):
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if region is None:
        return rect.left, rect.top, width, height
    x, y = region['x'], region['y']
    right, bottom = x + region['w'], y + region['h']
    x1, x2 = (int(max(0.0, min(1.0, value)) * width) for value in (x, right))
    y1, y2 = (int(max(0.0, min(1.0, value)) * height) for value in (y, bottom))
    if x2 - x1 < 10 or y2 - y1 < 10:
        raise ValueError('Область слишком маленькая. Выбери субтитры заново.')
    return rect.left + x1, rect.top + y1, x2 - x1, y2 - y1


def grab(target, region=None):
    info = _monitor_details(target.handle)
    if info is None or info.device != target.display:
        raise OSError('Выбранный монитор недоступен. Обнови список источников.')
    left, top, width, height = _capture_box(info.rect, region)
    if width <= 0 or height <= 0:
        raise OSError('У выбранного источника нет видимой области.')
    dc = _get_dc(None)
    if not dc:
        raise OSError('Windows не удалось открыть поверхность захвата.')
    memory = bitmap = previous = None
    try:
        memory = _create_dc(dc)
        if not memory:
            raise OSError('Windows не удалось подготовить буфер захвата.')
        bits = C.c_void_p()
        info = _BitmapInfo(size=C.sizeof(_BitmapInfo), width=width, height=-height,
                           planes=1, depth=32)
        bitmap = _create_bitmap(memory, C.byref(info), 0, C.byref(bits), None, 0)
        if not bitmap or not bits.value:
            raise OSError('Windows не удалось создать изображение.')
        previous = _select_object(memory, bitmap)
        if not previous or previous == C.c_void_p(-1).value:
            previous = None
            raise OSError('Windows не удалось выбрать буфер захвата.')
        operation = 0x40CC0020  # SRCCOPY | CAPTUREBLT, including desktop overlays
        if not _bitblt(memory, 0, 0, width, height, dc, left, top, operation) or not _flush():
            raise OSError('Windows не удалось скопировать кадр.')
        return Image.frombytes('RGB', (width, height), C.string_at(bits.value, width * height * 4),
                               'raw', 'BGRX', 0, 1)
    finally:
        if previous:
            _select_object(memory, previous)
        if bitmap:
            _delete_object(bitmap)
        if memory:
            _delete_dc(memory)
        _release_dc(None, dc)
