"""Injection Windows : stylet synthétique (pression, inclinaison, survol, gomme) ou souris.

Stylet : CreateSyntheticPointerDevice + InjectSyntheticPointerInput (Windows 10 1809 et plus récent),
reconnu comme un vrai stylet par Windows Ink, Krita, OneNote, Photoshop, Xournal++...
Souris : SendInput, pour les applis qui ignorent les stylets.
Les coordonnées sont en pixels physiques : le processus est déclaré « DPI-aware » par Qt.
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from .stylet import Action, Rect

# ------------------------------------------------------------------ structures (winuser.h)
PT_PEN = 3
POINTER_FEEDBACK_DEFAULT = 1
POINTER_FLAG_NEW, POINTER_FLAG_INRANGE, POINTER_FLAG_INCONTACT = 0x1, 0x2, 0x4
POINTER_FLAG_FIRSTBUTTON, POINTER_FLAG_SECONDBUTTON, POINTER_FLAG_PRIMARY = 0x10, 0x20, 0x2000
POINTER_FLAG_DOWN, POINTER_FLAG_UPDATE, POINTER_FLAG_UP = 0x10000, 0x20000, 0x40000
PEN_FLAG_BARREL, PEN_FLAG_INVERTED, PEN_FLAG_ERASER = 0x1, 0x2, 0x4
PEN_MASK_PRESSURE, PEN_MASK_TILT_X, PEN_MASK_TILT_Y = 0x1, 0x4, 0x8
CHANGE_NONE, CHANGE_FIRST_DOWN, CHANGE_FIRST_UP = 0, 1, 2


class POINTER_INFO(ctypes.Structure):
    _fields_ = [("pointerType", wintypes.DWORD), ("pointerId", wintypes.UINT), ("frameId", wintypes.UINT),
                ("pointerFlags", wintypes.DWORD), ("sourceDevice", wintypes.HANDLE), ("hwndTarget", wintypes.HWND),
                ("ptPixelLocation", wintypes.POINT), ("ptHimetricLocation", wintypes.POINT),
                ("ptPixelLocationRaw", wintypes.POINT), ("ptHimetricLocationRaw", wintypes.POINT),
                ("dwTime", wintypes.DWORD), ("historyCount", wintypes.UINT), ("InputData", ctypes.c_int32),
                ("dwKeyStates", wintypes.DWORD), ("PerformanceCount", ctypes.c_uint64),
                ("ButtonChangeType", ctypes.c_int)]


class POINTER_PEN_INFO(ctypes.Structure):
    _fields_ = [("pointerInfo", POINTER_INFO), ("penFlags", wintypes.DWORD), ("penMask", wintypes.DWORD),
                ("pressure", wintypes.UINT), ("rotation", wintypes.UINT), ("tiltX", ctypes.c_int32),
                ("tiltY", ctypes.c_int32)]


class POINTER_TOUCH_INFO(ctypes.Structure):
    _fields_ = [("pointerInfo", POINTER_INFO), ("touchFlags", wintypes.DWORD), ("touchMask", wintypes.DWORD),
                ("rcContact", wintypes.RECT), ("rcContactRaw", wintypes.RECT), ("orientation", wintypes.UINT),
                ("pressure", wintypes.UINT)]


class _U(ctypes.Union):
    _fields_ = [("touchInfo", POINTER_TOUCH_INFO), ("penInfo", POINTER_PEN_INFO)]


class POINTER_TYPE_INFO(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


# SendInput (souris)
INPUT_MOUSE = 0
MOUSEEVENTF_MOVE, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x1, 0x2, 0x4
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x8, 0x10
MOUSEEVENTF_ABSOLUTE, MOUSEEVENTF_VIRTUALDESK = 0x8000, 0x4000


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _IU(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _IU)]


def struct_sizes() -> dict[str, int]:
    return {"POINTER_INFO": ctypes.sizeof(POINTER_INFO), "POINTER_PEN_INFO": ctypes.sizeof(POINTER_PEN_INFO),
            "POINTER_TYPE_INFO": ctypes.sizeof(POINTER_TYPE_INFO), "INPUT": ctypes.sizeof(INPUT)}


# ------------------------------------------------------------------ écrans
class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD), ("szDevice", wintypes.WCHAR * 32)]


def monitors() -> list[tuple[str, Rect, bool]]:
    """Écrans en pixels physiques : [(nom, rectangle, principal)], le principal en premier."""
    if sys.platform != "win32":
        return [("Écran", Rect(0, 0, 1920, 1080), True)]
    user32 = ctypes.windll.user32
    found: list[tuple[str, Rect, bool]] = []
    PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                              wintypes.LPARAM)

    def cb(hmon, _hdc, _rc, _lp):
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(mi)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcMonitor
            found.append((mi.szDevice.replace("\\\\.\\", ""), Rect(r.left, r.top, r.right - r.left, r.bottom - r.top),
                          bool(mi.dwFlags & 1)))
        return True
    user32.EnumDisplayMonitors(None, None, PROC(cb), 0)
    found.sort(key=lambda m: (not m[2], m[1].left, m[1].top))
    return found or [("Écran", Rect(0, 0, 1920, 1080), True)]


# ------------------------------------------------------------------ injecteurs
class PenInjector:
    """Stylet Windows synthétique. Lève OSError si Windows le refuse (version trop ancienne)."""

    def __init__(self):
        u = ctypes.windll.user32
        u.CreateSyntheticPointerDevice.restype = wintypes.HANDLE
        u.CreateSyntheticPointerDevice.argtypes = [wintypes.DWORD, wintypes.ULONG, wintypes.DWORD]
        u.InjectSyntheticPointerInput.restype = wintypes.BOOL
        u.InjectSyntheticPointerInput.argtypes = [wintypes.HANDLE, ctypes.POINTER(POINTER_TYPE_INFO), wintypes.UINT]
        u.DestroySyntheticPointerDevice.argtypes = [wintypes.HANDLE]
        self.u = u
        self.dev = u.CreateSyntheticPointerDevice(PT_PEN, 1, POINTER_FEEDBACK_DEFAULT)
        if not self.dev:
            raise ctypes.WinError()
        self.info = POINTER_TYPE_INFO()
        self.info.type = PT_PEN

    def send(self, a: Action) -> None:
        pen = self.info.penInfo
        pi = pen.pointerInfo
        pi.pointerType = PT_PEN
        pi.pointerId = 0
        flags = {"enter": POINTER_FLAG_INRANGE | POINTER_FLAG_UPDATE,
                 "hover": POINTER_FLAG_INRANGE | POINTER_FLAG_UPDATE,
                 "down": POINTER_FLAG_INRANGE | POINTER_FLAG_INCONTACT | POINTER_FLAG_FIRSTBUTTON | POINTER_FLAG_DOWN,
                 "move": POINTER_FLAG_INRANGE | POINTER_FLAG_INCONTACT | POINTER_FLAG_FIRSTBUTTON | POINTER_FLAG_UPDATE,
                 "up": POINTER_FLAG_INRANGE | POINTER_FLAG_UP,
                 "leave": POINTER_FLAG_UPDATE}[a.kind]
        if a.kind == "enter":
            flags |= POINTER_FLAG_NEW
        if a.barrel and a.kind in ("down", "move", "hover"):
            flags |= POINTER_FLAG_SECONDBUTTON
        pi.pointerFlags = flags | POINTER_FLAG_PRIMARY
        pi.ButtonChangeType = {"down": CHANGE_FIRST_DOWN, "up": CHANGE_FIRST_UP}.get(a.kind, CHANGE_NONE)
        pi.ptPixelLocation.x = pi.ptPixelLocationRaw.x = a.point.x
        pi.ptPixelLocation.y = pi.ptPixelLocationRaw.y = a.point.y
        pf = 0
        if a.barrel:
            pf |= PEN_FLAG_BARREL
        if a.eraser:
            pf |= PEN_FLAG_INVERTED | (PEN_FLAG_ERASER if a.kind in ("down", "move") else 0)
        pen.penFlags = pf
        pen.penMask = PEN_MASK_PRESSURE | PEN_MASK_TILT_X | PEN_MASK_TILT_Y
        pen.pressure = a.point.pressure if a.kind in ("down", "move") else 0
        pen.tiltX, pen.tiltY = a.point.tilt_x, a.point.tilt_y
        if not self.u.InjectSyntheticPointerInput(self.dev, ctypes.byref(self.info), 1):
            raise ctypes.WinError()

    def close(self) -> None:
        if self.dev:
            self.u.DestroySyntheticPointerDevice(self.dev)
            self.dev = None


class MouseInjector:
    """Souris : la pointe = clic gauche ; bouton latéral enfoncé en posant la pointe = clic droit."""

    def __init__(self):
        u = ctypes.windll.user32
        u.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        self.u = u
        self.vx, self.vy = u.GetSystemMetrics(76), u.GetSystemMetrics(77)          # bureau virtuel
        self.vw, self.vh = max(u.GetSystemMetrics(78), 2), max(u.GetSystemMetrics(79), 2)
        self.right = False

    def _send(self, flags: int, x: int, y: int) -> None:
        i = INPUT()
        i.type = INPUT_MOUSE
        i.mi.dx = round((x - self.vx) * 65535 / (self.vw - 1))
        i.mi.dy = round((y - self.vy) * 65535 / (self.vh - 1))
        i.mi.dwFlags = flags | MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
        self.u.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))

    def send(self, a: Action) -> None:
        x, y = a.point.x, a.point.y
        if a.kind == "down":
            self.right = a.barrel
            self._send(MOUSEEVENTF_RIGHTDOWN if self.right else MOUSEEVENTF_LEFTDOWN, x, y)
        elif a.kind == "up":
            self._send(MOUSEEVENTF_RIGHTUP if self.right else MOUSEEVENTF_LEFTUP, x, y)
        elif a.kind != "leave":
            self._send(0, x, y)

    def close(self) -> None:
        pass


def make_injector(mode: str):
    """« pen » : stylet Windows (repli automatique sur la souris si Windows le refuse) ; « mouse » : souris."""
    if mode == "pen":
        try:
            return PenInjector(), "pen"
        except (OSError, AttributeError):
            pass
    return MouseInjector(), "mouse"
