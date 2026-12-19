
"""Place Lyona dialogs using the current main-window monitor in native pixels."""
from contextlib import contextmanager
import ctypes as C
import sys
from ctypes import wintypes as W
import tkinter as tk

from windows_capture import _api, _monitor_details


_user = C.WinDLL('user32')
_kernel = C.WinDLL('kernel32')
_dwm = C.WinDLL('dwmapi')
_LRESULT = C.c_ssize_t
_HOOK = C.WINFUNCTYPE(_LRESULT, C.c_int, W.WPARAM, W.LPARAM)
_ancestor = _api(_user, 'GetAncestor', W.HWND, W.HWND, W.UINT)
_monitor = _api(_user, 'MonitorFromWindow', W.HMONITOR, W.HWND, W.DWORD)
_window_rect = _api(_user, 'GetWindowRect', W.BOOL, W.HWND, C.POINTER(W.RECT))
_client_rect = _api(_user, 'GetClientRect', W.BOOL, W.HWND, C.POINTER(W.RECT))
_is_visible = _api(_user, 'IsWindowVisible', W.BOOL, W.HWND)
_window_at = _api(_user, 'WindowFromPoint', W.HWND, W.POINT)
_flush_compositor = _api(_dwm, 'DwmFlush', C.c_long)
_set_display_affinity = _api(_user, 'SetWindowDisplayAffinity', W.BOOL, W.HWND, W.DWORD)
_position = _api(_user, 'SetWindowPos', W.BOOL, W.HWND, W.HWND,
                C.c_int, C.c_int, C.c_int, C.c_int, W.UINT)
try:
    _dpi = _api(_user, 'GetDpiForWindow', W.UINT, W.HWND)
except AttributeError:
    def _dpi(_window):
        return 96
_class_name = _api(_user, 'GetClassNameW', C.c_int, W.HWND, W.LPWSTR, C.c_int)
_related = _api(_user, 'GetWindow', W.HWND, W.HWND, W.UINT)
_set_hook = _api(_user, 'SetWindowsHookExW', W.HHOOK, C.c_int, _HOOK, W.HINSTANCE, W.DWORD)
_next_hook = _api(_user, 'CallNextHookEx', _LRESULT, W.HHOOK, C.c_int, W.WPARAM, W.LPARAM)
_remove_hook = _api(_user, 'UnhookWindowsHookEx', W.BOOL, W.HHOOK)
_thread_id = _api(_kernel, 'GetCurrentThreadId', W.DWORD)

_MOVE_ONLY = 0x0015  # SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOSIZE


def _handle(window):
    child = window.winfo_id()
    return _ancestor(child, 2) or child  # GA_ROOT includes the outer Tk frame.



@contextmanager
def hidden_for_capture(root):
    root.update_idletasks()
    frame = _handle(root)
    state, geometry = root.state(), root.geometry()
    root.withdraw()
    try:
        # Apply Tk's unmap before waiting for the desktop compositor.
        root.update_idletasks()
        if _is_visible(frame):
            raise RuntimeError('Не удалось скрыть окно Lyona перед захватом.')
        _flush_compositor()
        yield
    finally:
        if root.winfo_exists():
            if state == 'normal':
                root.geometry(geometry)
            root.state(state)
            root.update_idletasks()


def _visible_screen_points(root, target):
    """Sample only the visible part of Lyona on the monitor being captured."""
    if target is None:
        return []
    owner = _handle(root)
    info = _monitor_details(target.handle)
    window = W.RECT()
    if info is None or not _window_rect(owner, C.byref(window)):
        return []
    screen = info.rect
    left, top = max(screen.left, window.left), max(screen.top, window.top)
    width = min(screen.right, window.right) - left
    height = min(screen.bottom, window.bottom) - top
    if width <= 0 or height <= 0:
        return []
    points = []
    for row in range(1, 8):
        y = top + height * row // 8
        for column in range(1, 8):
            x = left + width * column // 8
            hit = _window_at(W.POINT(x, y))
            if hit and (_ancestor(hit, 2) or hit) == owner:
                points.append((x - screen.left, y - screen.top))
    return points


def screen_window_samples(root, target, capture):
    root.update_idletasks()
    points = _visible_screen_points(root, target)
    if not points:
        return ()
    _flush_compositor()
    before = capture()
    return tuple((point, before.getpixel(point)) for point in points)


def exclude_preview_from_capture(window):
    # WDA_EXCLUDEFROMCAPTURE is supported from Windows 10 version 2004.
    if sys.getwindowsversion().build < 19041:
        return False
    if not _set_display_affinity(_handle(window), 0x11):
        return False
    _flush_compositor()
    return True


def _work(owner):
    monitor = _monitor_details(_monitor(owner, 2))  # MONITOR_DEFAULTTONEAREST
    return monitor.work if monitor is not None else None


def _center(work, anchor, width, height):
    x = (anchor.left + anchor.right - width) // 2
    y = (anchor.top + anchor.bottom - height) // 2
    return (max(work.left, min(x, work.right - width)),
            max(work.top, min(y, work.bottom - height)))


def _anchor(owner, work):
    rect = W.RECT()
    if (_window_rect(owner, C.byref(rect))
            and rect.left < work.right and rect.right > work.left
            and rect.top < work.bottom and rect.bottom > work.top):
        return rect
    return work


def _move_on_monitor(window, owner):
    work = _work(owner)
    actual = W.RECT()
    if work is not None and _window_rect(window, C.byref(actual)):
        x, y = _center(work, _anchor(owner, work),
                       actual.right - actual.left, actual.bottom - actual.top)
        _position(window, None, x, y, 0, 0, _MOVE_ONLY)


def popup(root, *, transient=False):
    window = tk.Toplevel(root)
    window.withdraw()
    if transient:
        window.transient(root)
    return window


def show_popup(window, root):
    window.update_idletasks()
    owner = _handle(root)
    work = _work(owner)
    if work is not None:
        frame = _handle(window)
        outer, client = W.RECT(), W.RECT()
        chrome_w = chrome_h = 0
        if _window_rect(frame, C.byref(outer)) and _client_rect(frame, C.byref(client)):
            chrome_w = max(0, outer.right - outer.left - client.right)
            chrome_h = max(0, outer.bottom - outer.top - client.bottom)
        width = min(window.winfo_reqwidth(), max(1, work.right - work.left - chrome_w))
        height = min(window.winfo_reqheight(), max(1, work.bottom - work.top - chrome_h))
        x, y = _center(work, _anchor(owner, work), width + chrome_w, height + chrome_h)
        # '+' selects an absolute coordinate even when the virtual desktop origin is negative.
        window.geometry(f'{width}x{height}+{x}+{y}')
    window.deiconify()
    window.update_idletasks()
    _move_on_monitor(_handle(window), owner)


def preview_limits(root, width, height, *, vertical_margin=120):
    owner = _handle(root)
    work = _work(owner)
    if work is None:
        return width, height
    scale = (_dpi(owner) or 96) / 96
    return (max(1, min(width, work.right - work.left - round(48 * scale))),
            max(1, min(height, work.bottom - work.top - round(vertical_margin * scale))))


def popup_point(root, x, y):
    work = _work(_handle(root))
    if work is None:
        return x, y
    return max(work.left, min(x, work.right - 1)), max(work.top, min(y, work.bottom - 1))


def show_message(root, show, title, message, *, parent=None):
    """Keep the original native message box and position it before activation."""
    if parent is None:
        parent = root
    owner = _handle(root)
    dialog_owner = _handle(parent)
    placed = set()

    @_HOOK
    def before_activate(code, handle, details):
        if code == 5 and handle not in placed and _related(handle, 4) == dialog_owner:
            # HCBT_ACTIVATE, GW_OWNER; scoped to the current GUI thread and modal call.
            name = C.create_unicode_buffer(16)
            _class_name(handle, name, len(name))
            if name.value == '#32770':
                placed.add(handle)
                _move_on_monitor(handle, owner)
        return _next_hook(None, code, handle, details)

    hook = _set_hook(5, before_activate, None, _thread_id())  # WH_CBT
    try:
        return show(title, message, parent=parent)
    finally:
        if hook:
            _remove_hook(hook)

