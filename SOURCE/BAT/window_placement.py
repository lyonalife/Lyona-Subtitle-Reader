
"""Place Lyona dialogs using the current main-window monitor in native pixels."""
import ctypes as C
from ctypes import wintypes as W
import sys
import tkinter as tk

from windows_capture import _api, _monitor_details


_user = C.WinDLL('user32')
_kernel = C.WinDLL('kernel32')
_LRESULT = C.c_ssize_t
_HOOK = C.WINFUNCTYPE(_LRESULT, C.c_int, W.WPARAM, W.LPARAM)
_ancestor = _api(_user, 'GetAncestor', W.HWND, W.HWND, W.UINT)
_monitor = _api(_user, 'MonitorFromWindow', W.HMONITOR, W.HWND, W.DWORD)
_window_rect = _api(_user, 'GetWindowRect', W.BOOL, W.HWND, C.POINTER(W.RECT))
_client_rect = _api(_user, 'GetClientRect', W.BOOL, W.HWND, C.POINTER(W.RECT))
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
_WDA_NONE = 0
_WDA_EXCLUDEFROMCAPTURE = 0x11


def _handle(window):
    child = window.winfo_id()
    return _ancestor(child, 2) or child  # GA_ROOT includes the outer Tk frame.


def set_screen_capture_exclusion(window, exclude):
    # Before Windows 10 2004, 0x11 falls back to obscuring the window.
    if exclude and sys.getwindowsversion().build < 19041:
        return False
    affinity = _WDA_EXCLUDEFROMCAPTURE if exclude else _WDA_NONE
    return bool(_set_display_affinity(_handle(window), affinity))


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

