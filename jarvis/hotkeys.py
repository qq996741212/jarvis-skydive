"""Global hotkeys on a dedicated Win32 message-loop thread."""
import ctypes
import threading
from ctypes import wintypes

user32 = ctypes.windll.user32
k32 = ctypes.windll.kernel32

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

# virtual-key codes
VK = {
    "J": 0x4A, "K": 0x4B, "R": 0x52, "S": 0x53, ".": 0xBE, ",": 0xBC,
    "SPACE": 0x20, "F9": 0x78,
}


class HotkeyThread(threading.Thread):
    def __init__(self, bindings, dispatch):
        """bindings: {hotkey_id: (mods, vk)}; dispatch(hotkey_id) runs on this thread."""
        super().__init__(daemon=True, name="jarvis-hotkeys")
        self.bindings = bindings
        self.dispatch = dispatch
        self.registered = {}
        self.thread_id = None

    def run(self):
        self.thread_id = k32.GetCurrentThreadId()
        for hid, (mods, vk) in self.bindings.items():
            self.registered[hid] = bool(
                user32.RegisterHotKey(None, hid, mods | MOD_NOREPEAT, vk))
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                try:
                    self.dispatch(int(msg.wParam))
                except Exception:
                    pass

    def stop(self):
        if self.thread_id:
            user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)
