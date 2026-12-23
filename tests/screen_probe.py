"""Visual check of the HUD: speak bar shows, badge appears while speaking, both clear.

Usage: python tests/screen_probe.py
Requires the app running. Captures the bottom-left corner and looks for the
HUD accent colour (#00d4ff), so no eyeballing needed.
"""
import ctypes
import sys
import time
from ctypes import wintypes
from pathlib import Path

from PIL import ImageGrab

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hotkey_probe as hp  # noqa: E402

ACCENT = (0, 212, 255)
OUT = Path(__file__).resolve().parent.parent / "tmp"
OUT.mkdir(exist_ok=True)


def accent_box(img):
    px = img.convert("RGB")
    w, h = px.size
    step = 2
    minx, miny, maxx, maxy = w, h, -1, -1
    data = px.load()
    for y in range(0, h, step):
        for x in range(0, w, step):
            r, g, b = data[x, y]
            if abs(r - ACCENT[0]) < 40 and abs(g - ACCENT[1]) < 40 and abs(b - ACCENT[2]) < 40:
                if x < minx: minx = x
                if y < miny: miny = y
                if x > maxx: maxx = x
                if y > maxy: maxy = y
    if maxx < 0:
        return None
    return (minx, miny, maxx, maxy)


def corner():
    r = wintypes.RECT()
    ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)
    return (r.left, r.bottom - 140, r.left + 700, r.bottom)


def grab(name):
    img = ImageGrab.grab(bbox=corner())
    img.save(OUT / f"{name}.png")
    return img


def main():
    t0 = grab("01_before")
    print("before :", accent_box(t0))

    hp.send(vk=hp.VK_CONTROL); hp.send(vk=hp.VK_MENU); hp.send(vk=hp.VK_J)
    hp.send(vk=hp.VK_J, flags=hp.KEYEVENTF_KEYUP)
    hp.send(vk=hp.VK_MENU, flags=hp.KEYEVENTF_KEYUP)
    hp.send(vk=hp.VK_CONTROL, flags=hp.KEYEVENTF_KEYUP)
    time.sleep(0.7)
    t1 = grab("02_bar")
    print("bar    :", accent_box(t1))

    text = ("Diagnostics are complete, sir. All systems are nominal, and I am "
            "standing by for your next instruction.")
    for ch in text:
        hp.send(scan=ord(ch), flags=hp.KEYEVENTF_UNICODE)
        hp.send(scan=ord(ch), flags=hp.KEYEVENTF_UNICODE | hp.KEYEVENTF_KEYUP)
        time.sleep(0.003)
    time.sleep(0.2)
    hp.send(vk=hp.VK_RETURN); hp.send(vk=hp.VK_RETURN, flags=hp.KEYEVENTF_KEYUP)
    time.sleep(1.6)
    t2 = grab("03_speaking")
    print("speaking:", accent_box(t2))

    # stop speaking (Ctrl+Alt+.)
    hp.send(vk=hp.VK_CONTROL); hp.send(vk=hp.VK_MENU); hp.send(vk=0xBE)
    hp.send(vk=0xBE, flags=hp.KEYEVENTF_KEYUP)
    hp.send(vk=hp.VK_MENU, flags=hp.KEYEVENTF_KEYUP)
    hp.send(vk=hp.VK_CONTROL, flags=hp.KEYEVENTF_KEYUP)
    time.sleep(1.6)
    t3 = grab("04_after_stop")
    print("stopped:", accent_box(t3))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
