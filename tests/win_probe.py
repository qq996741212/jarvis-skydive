"""List visible top-level windows of the Jarvis process: python tests/win_probe.py <pid>"""
import ctypes
import sys
from ctypes import wintypes

user32 = ctypes.windll.user32
EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


class RECT(ctypes.Structure):
    _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long), ("r", ctypes.c_long), ("b", ctypes.c_long)]


def main():
    target = int(sys.argv[1])
    rows = []

    def cb(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value != target:
            return True
        cls = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, cls, 128)
        title = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title, 256)
        r = RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        vis = bool(user32.IsWindowVisible(hwnd))
        rows.append((hwnd, vis, cls.value, title.value[:30], (r.l, r.t, r.r, r.b)))
        return True

    user32.EnumWindows(EnumWindowsProc(cb), 0)
    for hwnd, vis, cls, title, r in rows:
        if "Tk" in cls or "tk" in cls.lower() or title:
            print(f"hwnd={hwnd} visible={vis} class={cls} title={title!r} rect={r} size={(r[2]-r[0], r[3]-r[1])}")


if __name__ == "__main__":
    main()
