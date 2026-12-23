"""Detects Skydive listening (microphone registry) and Skydive process state (Windows)."""
import threading
import winreg

from . import winutil

MIC_KEY = (r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager"
           r"\ConsentStore\microphone")
MATCH = ("skydive", "openai", "chatgpt", "codex")


def skydive_mic_active():
    """True if a Skydive/OpenAI process currently holds the microphone."""
    try:
        top = winreg.OpenKey(winreg.HKEY_CURRENT_USER, MIC_KEY)
    except OSError:
        return False
    with top:
        stack = [(top, "")]
        try:
            while stack:
                key, path = stack.pop()
                idx = 0
                while True:
                    try:
                        name = winreg.EnumKey(key, idx)
                    except OSError:
                        break
                    idx += 1
                    full = f"{path}\\{name}" if path else name
                    try:
                        sub = winreg.OpenKey(key, name)
                    except OSError:
                        continue
                    with sub:
                        if any(m in full.lower() for m in MATCH):
                            try:
                                start = winreg.QueryValueEx(sub, "LastUsedTimeStart")[0]
                                stop = winreg.QueryValueEx(sub, "LastUsedTimeStop")[0]
                            except OSError:
                                start = stop = 0
                            if start and not stop:
                                return True
                        stack.append((sub, full))
        except OSError:
            pass
    return False


def skydive_running():
    """True while the Skydive.exe helper process exists (started when Skydive opens)."""
    return bool(winutil.find_pids("skydive.exe"))


def detect():
    return {"listening": skydive_mic_active(), "running": skydive_running(),
            "idle": winutil.idle_seconds()}


class Watcher(threading.Thread):
    """Calls on_tick(listening, idle_seconds, skydive_running) every `interval` seconds."""

    def __init__(self, on_tick, interval=2.0, log=print):
        super().__init__(daemon=True, name="jarvis-watcher")
        self.on_tick = on_tick
        self.interval = interval
        self.log = log
        self._stop = threading.Event()

    def run(self):
        while not self._stop.is_set():
            try:
                listening = skydive_mic_active()
                running = skydive_running()
                idle = winutil.idle_seconds()
                self.on_tick(listening, idle, running)
            except Exception as exc:
                self.log(f"[watcher] {exc}")
            self._stop.wait(self.interval)

    def stop(self):
        self._stop.set()
