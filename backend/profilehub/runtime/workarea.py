"""The X screen's work area: the screen minus the OS taskbar / menu bar.

Xvfb has no window manager, so a browser on it reports screen.availHeight
equal to screen.height: a screen with no taskbar, which no Windows or macOS
desktop has (CreepJS "noTaskbar"; Camoufox pins its own avail size in the
identity). Chromium reads the work area from the root window's EWMH
properties, so the runtime publishes them before the browser starts: the
same reservation a real desktop has (Windows taskbar 40 px at 100 %, macOS
menu bar 25 px, a Linux panel 27 px; the values Camoufox uses).

Written with ctypes against libX11, which the runtime image already has for
the browser: no extra tool in the image.
"""

from __future__ import annotations

import ctypes
import ctypes.util

TASKBAR_PX = {"windows": 40, "macos": 25, "linux": 27}

_XA_ATOM = 4
_XA_CARDINAL = 6
_XA_WINDOW = 33
_PROP_MODE_REPLACE = 0
_RETAIN_PERMANENT = 1


def reserved(target_os: str) -> int:
    return TASKBAR_PX.get(target_os, 0)


def set_workarea(display: str, width: int, height: int, target_os: str) -> tuple[int, int, int, int]:
    """Publish _NET_WORKAREA (and the EWMH bits Chromium checks) on `display`.
    Returns the work area (x, y, w, h). Raises OSError when the display or
    libX11 is not there: the caller fails the launch instead of running a
    screen without a taskbar."""
    lib_name = ctypes.util.find_library("X11")
    if not lib_name:
        raise OSError("libX11 not found")
    x = ctypes.cdll.LoadLibrary(lib_name)
    x.XOpenDisplay.restype = ctypes.c_void_p
    x.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x.XDefaultRootWindow.restype = ctypes.c_ulong
    x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x.XInternAtom.restype = ctypes.c_ulong
    x.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    x.XChangeProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
    x.XCreateSimpleWindow.restype = ctypes.c_ulong
    x.XCreateSimpleWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_uint,
                                      ctypes.c_uint, ctypes.c_uint, ctypes.c_ulong, ctypes.c_ulong]
    x.XSetCloseDownMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
    x.XFlush.argtypes = [ctypes.c_void_p]
    x.XCloseDisplay.argtypes = [ctypes.c_void_p]
    dpy = x.XOpenDisplay(display.encode())
    if not dpy:
        raise OSError(f"cannot open display {display}")
    try:
        root = x.XDefaultRootWindow(dpy)
        bar = reserved(target_os)
        # Windows: taskbar at the bottom; macOS: menu bar at the top; Linux: a top panel.
        area = (0, bar, width, height - bar) if target_os in ("macos", "linux") else (0, 0, width, height - bar)

        def atom(name: str) -> int:
            return x.XInternAtom(dpy, name.encode(), 0)

        def prop(window: int, name: str, kind: int, values: list[int]) -> None:
            arr = (ctypes.c_long * len(values))(*values)  # format 32 is passed as C longs
            x.XChangeProperty(dpy, window, atom(name), kind, 32, _PROP_MODE_REPLACE, arr, len(values))

        # Chromium only trusts _NET_WORKAREA from a window manager that says it
        # supports it (_NET_SUPPORTED) and identifies itself (_NET_SUPPORTING_WM_CHECK).
        check = x.XCreateSimpleWindow(dpy, root, -10, -10, 1, 1, 0, 0, 0)
        x.XSetCloseDownMode(dpy, _RETAIN_PERMANENT)  # the check window outlives this connection
        prop(root, "_NET_SUPPORTING_WM_CHECK", _XA_WINDOW, [check])
        prop(check, "_NET_SUPPORTING_WM_CHECK", _XA_WINDOW, [check])
        prop(root, "_NET_SUPPORTED", _XA_ATOM,
             [atom(n) for n in ("_NET_WORKAREA", "_NET_CURRENT_DESKTOP", "_NET_NUMBER_OF_DESKTOPS",
                                "_NET_SUPPORTING_WM_CHECK")])
        prop(root, "_NET_NUMBER_OF_DESKTOPS", _XA_CARDINAL, [1])
        prop(root, "_NET_CURRENT_DESKTOP", _XA_CARDINAL, [0])
        prop(root, "_NET_WORKAREA", _XA_CARDINAL, list(area))
        x.XFlush(dpy)
        return area
    finally:
        x.XCloseDisplay(dpy)
