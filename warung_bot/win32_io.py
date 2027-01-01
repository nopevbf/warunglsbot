"""Win32 window detection, Google Play Games viewport alignment, SendInput clicks, and hotkeys."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import time
from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np
from PIL import Image, ImageGrab

user32 = ctypes.windll.user32

# Enable per-monitor DPI awareness so coordinates match physical pixels
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

SW_RESTORE = 9
INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("union", _INPUT_UNION)]


@dataclass
class WindowRect:
    hwnd: int
    title: str
    left: int
    top: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height

    def norm_to_screen(self, rx: float, ry: float) -> Tuple[int, int]:
        x = int(round(self.left + rx * self.width))
        y = int(round(self.top + ry * self.height))
        return x, y

    def screen_to_norm(self, x: int, y: int) -> Tuple[float, float]:
        rx = (x - self.left) / max(1, self.width)
        ry = (y - self.top) / max(1, self.height)
        return round(rx, 4), round(ry, 4)


def find_game_window(title_contains: str) -> Optional[WindowRect]:
    """Find the first visible top-level window whose title contains `title_contains`."""
    matches: list[Tuple[int, str]] = []
    needle = title_contains.lower()

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def enum_cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value
        if needle in title.lower():
            matches.append((hwnd, title))
        return True

    user32.EnumWindows(enum_cb, 0)
    if not matches:
        return None

    hwnd, title = matches[0]
    crect = wt.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(crect)):
        return None
    pt = wt.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return WindowRect(
        hwnd=hwnd,
        title=title,
        left=pt.x,
        top=pt.y,
        width=crect.right - crect.left,
        height=crect.bottom - crect.top,
    )


def compute_game_viewport(win: WindowRect, raw_img: Image.Image) -> Tuple[WindowRect, Image.Image]:
    """Strip Google Play Games' black title bar & collapsible left/right sidebar, then align to 16:9 HUD."""
    arr = np.asarray(raw_img)
    h, w, _ = arr.shape
    if w < 100 or h < 100:
        return win, raw_img

    # 1. Detect dark neutral top bar (e.g. Google Play Games ~45px custom title bar inside client area)
    # Start at y=3 to skip any 1-2px bright Windows 11 active-window focus border at y=0..2.
    top_bar = 0
    max_y_scan = min(120, h // 5)
    x_step = max(1, w // 64)
    for y in range(3, max_y_scan):
        row = arr[y, ::x_step, :].astype(np.int16)
        mx = row.max(axis=1)
        mn = row.min(axis=1)
        dark_neutral = (mx <= 28) & ((mx - mn) <= 10)
        if float(dark_neutral.mean()) < 0.75:
            top_bar = y
            break

    # Only treat as a title bar if at least 12px of dark rows were present
    if top_bar < 12:
        top_bar = 0

    # 2. Detect dark neutral left/right sidebars or pillarboxes (e.g. Google Play Games ~81px pinned sidebar)
    # Start at x=3 / dx=3 to skip any 1-2px bright Windows 11 active-window border.
    y_step = max(1, (h - top_bar) // 80)
    max_x_scan = min(260, w // 4)

    left_bar = 0
    for x in range(3, max_x_scan):
        col = arr[top_bar::y_step, x, :].astype(np.int16)
        mx = col.max(axis=1)
        mn = col.min(axis=1)
        dark_neutral = (mx <= 30) & ((mx - mn) <= 10)
        if float(dark_neutral.mean()) < 0.75:
            left_bar = x
            break
    if left_bar < 12:
        left_bar = 0

    right_bar = 0
    for dx in range(3, max_x_scan):
        col = arr[top_bar::y_step, w - 1 - dx, :].astype(np.int16)
        mx = col.max(axis=1)
        mn = col.min(axis=1)
        dark_neutral = (mx <= 30) & ((mx - mn) <= 10)
        if float(dark_neutral.mean()) < 0.75:
            right_bar = dx
            break
    if right_bar < 12:
        right_bar = 0

    inner_h = h - top_bar
    inner_w = max(100, w - left_bar - right_bar)
    target_ratio = 16.0 / 9.0
    cur_ratio = inner_w / max(1, inner_h)

    if cur_ratio > target_ratio + 0.01:
        hud_w = int(round(inner_h * target_ratio))
        hud_h = inner_h
        off_x = left_bar + (inner_w - hud_w) // 2
        off_y = top_bar
    elif cur_ratio < target_ratio - 0.01:
        hud_w = inner_w
        hud_h = int(round(inner_w / target_ratio))
        off_x = left_bar
        off_y = top_bar + (inner_h - hud_h) // 2
    else:
        hud_w = inner_w
        hud_h = inner_h
        off_x = left_bar
        off_y = top_bar

    viewport = WindowRect(
        hwnd=win.hwnd,
        title=win.title,
        left=win.left + off_x,
        top=win.top + off_y,
        width=hud_w,
        height=hud_h,
    )
    cropped = raw_img.crop((off_x, off_y, off_x + hud_w, off_y + hud_h))
    return viewport, cropped


def focus_window(hwnd: int) -> None:
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(0.2)
    fg_hwnd = user32.GetForegroundWindow()
    if fg_hwnd == hwnd:
        return
    fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
    cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
    attached = False
    if fg_tid and fg_tid != cur_tid:
        attached = bool(user32.AttachThreadInput(fg_tid, cur_tid, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(fg_tid, cur_tid, False)
    time.sleep(0.15)


def is_window_foreground(hwnd: int) -> bool:
    return user32.GetForegroundWindow() == hwnd


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


_VIEWPORT_CACHE: dict[tuple[int, int, int], tuple[float, int, int, int, int]] = {}
_VIEWPORT_CACHE_TTL_SEC = 5.0


def grab_window_printwindow(win: WindowRect) -> Optional[Image.Image]:
    """Capture a window's own compositor buffer via PrintWindow (immune to overlapping topmost GUIs)."""
    if not win.hwnd or win.width < 100 or win.height < 100:
        return None
    crect = wt.RECT()
    if not user32.GetClientRect(win.hwnd, ctypes.byref(crect)):
        return None
    cw, ch = crect.right - crect.left, crect.bottom - crect.top
    # Only use PrintWindow when `win` represents the full client rect (not an already-cropped viewport)
    if abs(cw - win.width) > 4 or abs(ch - win.height) > 4:
        return None

    gdi32 = ctypes.windll.gdi32
    w, h = win.width, win.height
    hdc_win = user32.GetDC(win.hwnd)
    if not hdc_win:
        return None
    hdc_mem = gdi32.CreateCompatibleDC(hdc_win)
    hbmp = gdi32.CreateCompatibleBitmap(hdc_win, w, h)
    old = gdi32.SelectObject(hdc_mem, hbmp)
    try:
        ok = user32.PrintWindow(win.hwnd, hdc_mem, 2)  # PW_RENDERFULLCONTENT
        if not ok:
            return None
        bmi = _BITMAPINFOHEADER(
            ctypes.sizeof(_BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0
        )
        buf = ctypes.create_string_buffer(w * h * 4)
        gdi32.GetDIBits(hdc_mem, hbmp, 0, h, buf, ctypes.byref(bmi), 0)
        img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
        # Reject blank/all-black PrintWindow captures
        if float(np.asarray(img)[::16, ::16].max()) < 15.0:
            return None
        return img
    except Exception:
        return None
    finally:
        gdi32.SelectObject(hdc_mem, old)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(win.hwnd, hdc_win)


def grab_client_image(win: WindowRect) -> Image.Image:
    """Capture the game window's client area as an RGB PIL Image."""
    bbox = (win.left, win.top, win.right, win.bottom)
    return ImageGrab.grab(bbox=bbox, all_screens=True).convert("RGB")


def grab_game_viewport(win: WindowRect) -> Tuple[WindowRect, Image.Image]:
    """Capture the window and return (aligned_16_9_viewport, cropped_hud_image).

    Uses a 5s-cached PrintWindow probe to measure Google Play Games' title bar and left/right
    sidebar offsets without interference from overlapping always-on-top GUI windows, then grabs
    the aligned HUD quickly via ImageGrab.
    """
    cache_key = (win.hwnd, win.width, win.height)
    now = time.monotonic()
    cached = _VIEWPORT_CACHE.get(cache_key)
    if cached and (now - cached[0]) < _VIEWPORT_CACHE_TTL_SEC:
        _, off_x, off_y, hud_w, hud_h = cached
        viewport = WindowRect(
            hwnd=win.hwnd,
            title=win.title,
            left=win.left + off_x,
            top=win.top + off_y,
            width=hud_w,
            height=hud_h,
        )
        return viewport, grab_client_image(viewport)

    probe_img = grab_window_printwindow(win)
    if probe_img is not None:
        viewport, _ = compute_game_viewport(win, probe_img)
        off_x = viewport.left - win.left
        off_y = viewport.top - win.top
        _VIEWPORT_CACHE[cache_key] = (now, off_x, off_y, viewport.width, viewport.height)
        return viewport, grab_client_image(viewport)

    raw_img = grab_client_image(win)
    viewport, cropped = compute_game_viewport(win, raw_img)
    off_x = viewport.left - win.left
    off_y = viewport.top - win.top
    _VIEWPORT_CACHE[cache_key] = (now, off_x, off_y, viewport.width, viewport.height)
    return viewport, cropped


def _send_mouse_input(x: int, y: int, flags: int) -> None:
    vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    vw = max(1, user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
    vh = max(1, user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
    abs_x = int(round((x - vx) * 65535 / max(1, vw - 1)))
    abs_y = int(round((y - vy) * 65535 / max(1, vh - 1)))

    inp = _INPUT()
    inp.type = INPUT_MOUSE
    inp.union.mi = _MOUSEINPUT(
        dx=abs_x,
        dy=abs_y,
        mouseData=0,
        dwFlags=flags | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
        time=0,
        dwExtraInfo=None,
    )
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))


def click_screen(x: int, y: int, hold_sec: float = 0.06) -> None:
    """Move cursor and send a reliable Win32 SendInput click (works with Google Play Games / crosvm)."""
    xi, yi = int(x), int(y)
    user32.SetCursorPos(xi, yi)
    _send_mouse_input(xi, yi, MOUSEEVENTF_MOVE)
    time.sleep(0.025)
    _send_mouse_input(xi, yi, MOUSEEVENTF_LEFTDOWN)
    time.sleep(hold_sec)
    _send_mouse_input(xi, yi, MOUSEEVENTF_LEFTUP)


def click_norm(win: WindowRect, rx: float, ry: float, clicks: int = 1, delay_sec: float = 0.14) -> None:
    x, y = win.norm_to_screen(rx, ry)
    for i in range(clicks):
        click_screen(x, y)
        if i + 1 < clicks:
            time.sleep(delay_sec)


def get_cursor_pos() -> Tuple[int, int]:
    pt = wt.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def is_key_pressed(vk_code: int) -> bool:
    """Return True if key with virtual-key code was pressed since last check or is currently down."""
    return bool(user32.GetAsyncKeyState(vk_code) & 0x8001)
