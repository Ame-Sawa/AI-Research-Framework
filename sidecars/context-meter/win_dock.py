"""Win32 Antigravity window tracker for titlebar docking (pure stdlib + ctypes)."""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
MONITOR_DEFAULTTONEAREST = 2
MIN_AGY_WIDTH = 480
MIN_AGY_HEIGHT = 320


@dataclass(frozen=True)
class DockTarget:
    hwnd: int
    left: int
    top: int
    right: int
    bottom: int
    dpi: int
    zoomed: bool
    foreground_is_agy: bool
    foreground_pid: int
    mon_left: int = 0
    mon_top: int = 0
    mon_right: int = 0
    mon_bottom: int = 0
    monitor_name: str = ""
    title: str = ""


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _RECT(ctypes.Structure):
        _fields_ = [
            ("left", wintypes.LONG),
            ("top", wintypes.LONG),
            ("right", wintypes.LONG),
            ("bottom", wintypes.LONG),
        ]

    class _MONITORINFOEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", _RECT),
            ("rcWork", _RECT),
            ("dwFlags", wintypes.DWORD),
            ("szDevice", wintypes.WCHAR * 32),
        ]

    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32
    try:
        _dwmapi = ctypes.windll.dwmapi
    except OSError:
        _dwmapi = None

    _WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    _user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
    _user32.EnumWindows.restype = wintypes.BOOL
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL
    _user32.IsZoomed.argtypes = [wintypes.HWND]
    _user32.IsZoomed.restype = wintypes.BOOL
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user32.MonitorFromWindow.restype = wintypes.HMONITOR
    _user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFOEXW)]
    _user32.GetMonitorInfoW.restype = wintypes.BOOL

    _get_dpi_for_window = getattr(_user32, "GetDpiForWindow", None)
    if _get_dpi_for_window is not None:
        _get_dpi_for_window.argtypes = [wintypes.HWND]
        _get_dpi_for_window.restype = wintypes.UINT

    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _query_full_proc = getattr(_kernel32, "QueryFullProcessImageNameW", None)
    if _query_full_proc is not None:
        _query_full_proc.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        _query_full_proc.restype = wintypes.BOOL

    if _dwmapi is not None:
        _dwmapi.DwmGetWindowAttribute.argtypes = [
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        _dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

    def get_window_dpi(hwnd: int) -> int:
        if _get_dpi_for_window is None or not hwnd:
            return 96
        try:
            dpi = int(_get_dpi_for_window(hwnd))
            return dpi if dpi > 0 else 96
        except OSError:
            return 96

    def _get_window_pid(hwnd: int) -> int:
        if not hwnd:
            return 0
        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)

    def _is_agy_pid(pid: int, cache: dict[int, bool]) -> bool:
        if pid <= 0:
            return False
        hit = cache.get(pid)
        if hit is not None:
            return hit
        result = False
        if _query_full_proc is not None:
            handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if handle:
                try:
                    size = wintypes.DWORD(1024)
                    buf = ctypes.create_unicode_buffer(1024)
                    if _query_full_proc(handle, 0, buf, ctypes.byref(size)):
                        result = Path(buf.value).name.lower() == "antigravity.exe"
                except OSError:
                    result = False
                finally:
                    _kernel32.CloseHandle(handle)
        cache[pid] = result
        return result

    def _is_cloaked(hwnd: int) -> bool:
        if _dwmapi is None:
            return False
        cloaked = wintypes.DWORD(0)
        hr = _dwmapi.DwmGetWindowAttribute(
            hwnd,
            DWMWA_CLOAKED,
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked),
        )
        return hr == 0 and cloaked.value != 0

    def _get_visible_rect(hwnd: int) -> tuple[int, int, int, int] | None:
        rect = _RECT()
        if _dwmapi is not None:
            hr = _dwmapi.DwmGetWindowAttribute(
                hwnd,
                DWMWA_EXTENDED_FRAME_BOUNDS,
                ctypes.byref(rect),
                ctypes.sizeof(rect),
            )
            if hr == 0 and rect.right > rect.left and rect.bottom > rect.top:
                return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
        if _user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            if rect.right > rect.left and rect.bottom > rect.top:
                return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
        return None

    def _get_monitor_info(hwnd: int) -> tuple[int, int, int, int, str]:
        hmon = _user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        if not hmon:
            return (0, 0, 0, 0, "")
        mi = _MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(_MONITORINFOEXW)
        if not _user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return (0, 0, 0, 0, "")
        r = mi.rcMonitor
        return (int(r.left), int(r.top), int(r.right), int(r.bottom), str(mi.szDevice or ""))

    def find_agy_window(own_pid: int) -> tuple[DockTarget | None, bool]:
        """Locate the active visible Antigravity top-level window and decide visibility."""
        try:
            fg = int(_user32.GetForegroundWindow() or 0)
            fg_pid = _get_window_pid(fg) if fg else 0
            pid_cache: dict[int, bool] = {}
            candidates: list[tuple[int, tuple[int, int, int, int]]] = []
            cls_buf = ctypes.create_unicode_buffer(128)

            def _enum_cb(hwnd: int, _lparam: int) -> bool:
                if not _user32.IsWindowVisible(hwnd) or _user32.IsIconic(hwnd):
                    return True
                pid = _get_window_pid(hwnd)
                if not _is_agy_pid(pid, pid_cache):
                    return True
                n = _user32.GetClassNameW(hwnd, cls_buf, 128)
                cls_name = cls_buf.value[:n] if n > 0 else ""
                if cls_name and cls_name != "Chrome_WidgetWin_1":
                    return True
                if _is_cloaked(hwnd):
                    return True
                rect = _get_visible_rect(hwnd)
                if rect is None:
                    return True
                if (rect[2] - rect[0]) < MIN_AGY_WIDTH or (rect[3] - rect[1]) < MIN_AGY_HEIGHT:
                    return True
                candidates.append((int(hwnd), rect))
                return True

            _user32.EnumWindows(_WNDENUMPROC(_enum_cb), 0)
            if not candidates:
                return (None, False)

            chosen_hwnd, chosen_rect = candidates[0]
            fg_matches_candidate = False
            for hwnd, rect in candidates:
                if hwnd == fg:
                    chosen_hwnd, chosen_rect = hwnd, rect
                    fg_matches_candidate = True
                    break

            foreground_is_agy = fg_matches_candidate or _is_agy_pid(fg_pid, pid_cache)
            foreground_is_own = own_pid > 0 and fg_pid == own_pid
            mon_left, mon_top, mon_right, mon_bottom, mon_name = _get_monitor_info(chosen_hwnd)
            title_buf = ctypes.create_unicode_buffer(512)
            tlen = _user32.GetWindowTextW(chosen_hwnd, title_buf, 512)
            win_title = title_buf.value[:tlen] if tlen > 0 else ""
            target = DockTarget(
                hwnd=chosen_hwnd,
                left=chosen_rect[0],
                top=chosen_rect[1],
                right=chosen_rect[2],
                bottom=chosen_rect[3],
                dpi=get_window_dpi(chosen_hwnd),
                zoomed=bool(_user32.IsZoomed(chosen_hwnd)),
                foreground_is_agy=foreground_is_agy,
                foreground_pid=fg_pid,
                mon_left=mon_left,
                mon_top=mon_top,
                mon_right=mon_right,
                mon_bottom=mon_bottom,
                monitor_name=mon_name,
                title=win_title,
            )
            should_show = foreground_is_agy or foreground_is_own
            return (target, should_show)
        except Exception:
            return (None, False)

else:

    def get_window_dpi(hwnd: int) -> int:
        return 96

    def find_agy_window(own_pid: int) -> tuple[DockTarget | None, bool]:
        return (None, False)
