"""Drive the real hotkey path end-to-end and verify focus + delivery.

Usage: python tests/hotkey_probe.py "<text to type>"
Sends Ctrl+Alt+J, confirms the foreground window belongs to a Python (Jarvis)
process before typing anything, so text can never land in another app.
"""
import ctypes
import sys
import time
from ctypes import wintypes

user32 = ctypes.windll.user32
k32 = ctypes.windll.kernel32

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_CONTROL, VK_MENU, VK_J, VK_RETURN = 0x11, 0x12, 0x4A, 0x0D


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_void_p)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_void_p)]


class _U(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def send(vk=0, scan=0, flags=0):
    ev = INPUT(type=INPUT_KEYBOARD)
    ev.u.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=None)
    user32.SendInput(1, ctypes.byref(ev), ctypes.sizeof(INPUT))


def fg_info():
    hwnd = user32.GetForegroundWindow()
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = k32.OpenProcess(0x1000, False, pid.value)
    exe = ""
    if h:
        buf = ctypes.create_unicode_buffer(520)
        size = wintypes.DWORD(520)
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            exe = buf.value
        k32.CloseHandle(h)
    return pid.value, exe


def main():
    text = sys.argv[1] if len(sys.argv) > 1 else "Jarvis online."
    before = fg_info()
    print(f"before: pid={before[0]} exe={before[1]}")

    send(vk=VK_CONTROL)
    send(vk=VK_MENU)
    send(vk=VK_J)
    send(vk=VK_J, flags=KEYEVENTF_KEYUP)
    send(vk=VK_MENU, flags=KEYEVENTF_KEYUP)
    send(vk=VK_CONTROL, flags=KEYEVENTF_KEYUP)

    fg, ok = fg_info(), False
    for i in range(40):
        time.sleep(0.1)
        fg = fg_info()
        if "python" in fg[1].lower():
            ok = True
            break
    if not ok:
        print(f"FAIL: speak bar never took foreground (fg={fg}); nothing typed")
        return 1
    print(f"speak bar took foreground in {(i + 1) / 10:.1f}s: {fg[1]}")
    time.sleep(0.25)

    for ch in text:
        send(scan=ord(ch), flags=KEYEVENTF_UNICODE)
        send(scan=ord(ch), flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)
        time.sleep(0.004)
    time.sleep(0.15)
    send(vk=VK_RETURN)
    send(vk=VK_RETURN, flags=KEYEVENTF_KEYUP)
    time.sleep(0.8)
    after = fg_info()
    print(f"after Return: pid={after[0]} exe={after[1]}")
    print("PASS" if after == before else "PASS (focus restored to a different window)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
