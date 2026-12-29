"""Jarvis companion for Skydive on Windows: voice, speak bar, reminder panel, tray.

Ported behaviours from plazatm/skydive-jarvis-voice (macOS): speak bar with idle
auto-close, "speaking" badge with queue count, idle reminder panel with
Stop / Keep listening, guarded auto-stop countdown, per-start greeting from
pre-rendered audio, single instance.
"""
import argparse
import ctypes
import datetime
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import threading
import time
import traceback
import tkinter as tk
from pathlib import Path

import pystray
from PIL import Image, ImageDraw

from . import hotkeys, voice, winutil, watcher as watcher_mod

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"
LOG_PATH = ROOT / "jarvis.log"

DEFAULTS = {
    "voice_en": "en-GB-RyanNeural",
    "voice_zh": "zh-CN-YunyangNeural",
    "rate": "-4%",
    "greeting": True,
    "lang": "zh",
    "remind_after": 300,
    "stop_after": 600,
    "countdown": 30,
    "snooze": 900,
    "speak_reminder": True,
    "auto_stop": True,
    "monitor": True,
    "bar_position": "bottomLeft",
    "voice_control": True,
    "voice_followup": 10,
    "mic_device": None,
    # 麦克风灵敏度：软增益把说话音量偏低时的输入抬到正常电平（Vosk 太小声听不到）
    "mic_auto_gain": True,
    "mic_agc_target": 0.09,
    "mic_agc_max": 20.0,
    "mic_denoise": True,
    # 语音识别引擎：whisper（faster-whisper，方言/口音友好）或 vosk（旧引擎）
    "asr_engine": "whisper",
    "whisper_model": "medium",
    "whisper_device": "cuda",
    "whisper_compute": "float16",
    "whisper_prompt": None,
    # 三秋「语音」页的两个滑块：贾维斯的播报音量 / 我的麦克风灵敏度（0..100）
    "speaker_volume": 100,
    "mic_level": 50,
    # TTS 原始输出偏轻，统一抬多少 dB（0 = 原声；音量滑块仍然在它之上缩放）
    "speaker_gain_db": 8.0,
    # 音乐/视频在放时把别人的音量压到这个百分比，贾维斯说完立刻还原（「声音置顶」）
    "duck_others": True,
    "duck_level": 22,
    "voice_fast_answers": True,
    "voice_lean": True,
    "voice_toolsets": "terminal,file,web,computer_use",
    "voice_model": "deepseek-flash",
    "voice_provider": "deepseek",
    # when the primary provider fails (bad key, 429, rate limit, slow/empty) retry once here
    "voice_fallback_model": None,
    "voice_fallback_provider": None,
    # free fallback via Kilo Gateway's anonymous lane (no key; free models only)
    "kilo_fallback": True,
    "kilo_base": "https://api.kilo.ai/api/gateway",
    "kilo_models": ["upstage/solar-mini-4-5-free",
                    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
                    "kilo-auto/free",
                    "reflection/beam-contributor"],
    "voice_ack": True,
    "voice_ack_text": None,
    # 回答要等多久才开口「打圆场」（秒）；之前不吭声，答得快就根本不插嘴
    "voice_ack_delay": 3.0,
    "voice_fastpack": True,
    # streaming chat-only path (no tools): first sentence in ~2 s instead of ~5-7 s
    "voice_direct": True,
    "voice_direct_base": "https://api.deepseek.com",
    "voice_context": True,
    "voice_local_brain": True,
}

L = {
    "zh": {
        "title": "Skydive 还在聆听",
        "idle": "已经 {t} 没有动静了。静默聆听同样计入用量。",
        "countdown": "已经 {t} 没有动静了。如果不需要我留着，{s} 秒后我会停止 Skydive。",
        "stop_btn": "停止 Skydive",
        "keep_btn": "继续聆听",
        "spoken_reminder": "Skydive 还在听，先生。",
        "keep_spoken": "好，我再多听 {m} 分钟。",
        "stopped_spoken": "已停止 Skydive，先生。",
        "stop_failed": "我没能停止 Skydive，先生。",
        "notify_stopped": "已停止 Skydive",
        "notify_stopped_body": "你离开了一会儿，已自动停止聆听。",
        "stopped_title": "Skydive 已停止",
        "stopped_detail": "聆听已经结束。需要时再启动就好。",
        "failed_title": "Skydive 可能还在聆听",
        "failed_detail": "我没能确认已经停止（{r}）。可以直接在 Skydive 上点停止。",
        "ok_btn": "好",
    },
    "en": {
        "title": "Skydive is still listening",
        "idle": "No activity for {t}. Listening time counts toward your usage, even in silence.",
        "countdown": "No activity for {t}. I'll stop Skydive in {s} s unless you'd rather I didn't.",
        "stop_btn": "Stop Skydive",
        "keep_btn": "Keep listening",
        "spoken_reminder": "Skydive is still listening, sir.",
        "keep_spoken": "Very good, sir. I'll keep listening for {m} more minutes.",
        "stopped_spoken": "Skydive has been stopped, sir.",
        "stop_failed": "I couldn't stop Skydive, sir.",
        "notify_stopped": "Skydive stopped",
        "notify_stopped_body": "Auto-stopped after you walked away.",
        "stopped_title": "Skydive stopped",
        "stopped_detail": "Listening has ended. Start it again whenever you need it.",
        "failed_title": "Skydive may still be listening",
        "failed_detail": "I couldn't confirm the stop ({r}).",
        "ok_btn": "OK",
    },
}

ACCENT = "#00d4ff"
BG = "#070c12"
FG = "#dff6ff"
DIM = "#8fb4c4"

logging.basicConfig(filename=str(LOG_PATH), level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")


def log(msg):
    logging.info(msg)


def load_config():
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    except Exception:
        pass
    return cfg


def save_config(cfg):
    try:
        CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        log(f"config save failed: {exc}")


def enable_dpi_awareness():
    try:
        ctypes.windll.shcore.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def greeting_for(hour, lang):
    if lang == "en":
        part = "Good morning" if 5 <= hour < 12 else "Good afternoon" if hour < 18 else "Good evening"
        return f"{part}, sir."
    part = "早上好" if 5 <= hour < 12 else "下午好" if hour < 18 else "晚上好"
    return f"{part}，先生。"


def greeting_for_now(lang):
    return greeting_for(datetime.datetime.now().hour, lang)


def all_greetings():
    """Every greeting the app can say, so all of them can be pre-rendered."""
    return [greeting_for(h, lang) for h in (9, 14, 21) for lang in ("zh", "en")]


def idle_text(idle, lang):
    minutes = int(idle // 60)
    if minutes >= 1:
        return f"{minutes} 分钟" if lang == "zh" else f"{minutes} min"
    return f"{int(idle)} 秒" if lang == "zh" else f"{int(idle)} s"


def is_mute_stop(text):
    """「闭嘴/关闭/退下/别说了」这类叫停。

    识别文本常带尾巴噪音（「关闭﹔没教你。」），所以除了整句相等，
    还接受「以叫停词开头 + 后面没有具体对象」的短句；带对象的（关闭记事本/关掉窗口）不算。
    """
    clean = re.sub(r"[\s，,。.!?！？、；;：:\-]+", "", text or "")
    clean = re.sub(r"^(喂|贾维斯|小贾|小维|阿维|哈喽|hello|hey)", "", clean, flags=re.I)
    clean = re.sub(r"^(你|您|请你|麻烦)", "", clean)
    if not clean:
        return False
    low = clean.lower()
    if low in ("stop", "quiet", "shutup", "cancel", "shutup!", "stopit", "stopit!"):
        return True
    if clean in _STOP_EXACT:
        return True
    for w in _STOP_HEADS:
        if clean.startswith(w):
            rest = clean[len(w):]
            if not _STOP_OBJ.search(rest):
                return True
    if len(clean) <= 10 and any(w in clean for w in _STOP_STRONG):
        return True
    return False


_STOP_EXACT = {
    "安静", "安静点", "别说了", "别说话", "不要说了", "别说", "闭嘴", "停", "停下", "停止", "停一下",
    "够了", "行了", "退了", "退下", "你退下", "你走吧", "走开", "不用了", "算了", "别搜了", "别找了",
    "关掉", "关闭", "关", "歇着", "去休息", "别吵", "别闹", "你闭嘴", "休息去", "一边去", "滚",
}
_STOP_HEADS = ("关闭", "关掉", "停了", "停下", "停止", "安静", "闭嘴", "退下", "别说了", "别说话",
               "不用了", "算了", "别搜了", "别找了", "够了", "行了", "歇着", "先停")
_STOP_STRONG = ("闭嘴", "退下", "别说了", "别说话", "别吵", "别搜了", "一边去")
# 说明这是「关某个东西」的真实指令，不是叫停
_STOP_OBJ = re.compile(
    r"记事本|浏览器|音乐|抖音|微信|窗口|文件|文件夹|程序|电脑|屏幕|记事|qq|QQ|网易云|计算器|任务管理器|"
    r"远程|视频|音量|下载|桌面|这个文件|这首歌|网页|标签页|当前|那个窗口|语音|对话|聊天|录音|进化")


def stop_skydive(mic_active):
    """Guarded stop: must be frontmost before any Esc is sent. Returns a result tag."""
    pids = winutil.find_pids("skydive.exe")
    prev = winutil.get_foreground()
    target = None
    owner = None
    for pid in pids:
        wins = winutil.visible_windows(pid)
        if wins:
            target, owner = wins[0][0], pid
            break
    if target is None:
        # fallback: any visible window whose class/title mentions Skydive
        found = []

        def is_skydive_owner(owner_pid):
            if owner_pid == winutil.k32.GetCurrentProcessId():
                return False
            img = winutil.process_image(owner_pid).lower()
            return ("skydive" in img) or ("\\windowsapps\\openai." in img) or ("\\openai\\" in img)

        def cb(hwnd, _):
            try:
                if not winutil.user32.IsWindowVisible(hwnd):
                    return True
                cls = ctypes.create_unicode_buffer(128)
                title = ctypes.create_unicode_buffer(256)
                winutil.user32.GetClassNameW(hwnd, cls, 128)
                winutil.user32.GetWindowTextW(hwnd, title, 256)
                if "skydive" not in (cls.value + " " + title.value).lower():
                    return True
                owner_pid = winutil.window_pid(hwnd)
                if is_skydive_owner(owner_pid):
                    found.append((hwnd, owner_pid))
            except Exception:
                pass
            return True

        winutil.user32.EnumWindows(winutil.EnumWindowsProc(cb), 0)
        if found:
            target, owner = found[0]
    if target is None:
        return "no_window"
    log(f"stop: target hwnd={target} pid={owner} pids={pids}")

    winutil.force_foreground(target)
    t0 = time.time()
    while time.time() - t0 < 1.0 and winutil.window_pid(winutil.get_foreground()) != owner:
        time.sleep(0.05)
    if winutil.window_pid(winutil.get_foreground()) != owner:
        return "focus_refused"

    winutil.send_esc()
    time.sleep(0.25)
    if winutil.window_pid(winutil.get_foreground()) != owner:
        return "focus_moved"
    winutil.send_esc()

    result = "still_listening"
    for _ in range(12):  # up to ~3 s for the mic capture to end
        time.sleep(0.25)
        if not mic_active():
            result = "stopped"
            break
    if prev and winutil.window_pid(prev) not in (owner, winutil.k32.GetCurrentProcessId()):
        winutil.force_foreground(prev)
    return result


class JarvisApp:
    def __init__(self, args):
        self.cfg = load_config()
        self.args = args
        self.run = dict(self.cfg)
        for key in ("remind_after", "stop_after", "countdown", "snooze"):
            val = getattr(args, key, None)
            if val is not None:
                self.run[key] = val
        if args.no_auto_stop:
            self.run["auto_stop"] = False
        if args.no_speak:
            self.run["speak_reminder"] = False
        if args.no_greet:
            self.run["greeting"] = False
        if args.no_monitor:
            self.run["monitor"] = False
        if getattr(args, "no_voice", False):
            self.run["voice_control"] = False
        self.run["stop_after"] = max(self.run["stop_after"], self.run["remind_after"])
        if getattr(args, "simulate_primary_fail", False):
            # test knob: break both primary routes so the Kilo fallback is exercised (not saved)
            self.cfg["voice_direct_base"] = "https://api.deepseek.invalid"
            self.cfg["voice_provider"] = "no-such-provider-zz"

        self.q = queue.Queue()
        self.ui = None
        self.tray = None
        self.mutex = None

        # observation state
        self.listening = False
        self.was_running = None
        self.greeted_this_start = False

        # reminder episode state
        self.episode_start = None
        self.spoke_this_episode = False
        self.snoozed_until = 0.0
        self.countdown_start = None
        self.attempted_stop = False
        self.active_since = None
        self.reminder_shown = False
        self.result_until = 0.0  # keep a stop result on screen until then

        # voice control (microphone -> Vosk -> Hermes)
        self.thinking = False
        self._stream_cancel = threading.Event()
        from .context import Context
        self.ctx = Context()          # session context: last list / last opened / history
        self.listener = None
        self._ack_pending = None
        self._followup_after_speech = False
        self._voice_prompt_file = ROOT / "voice_prompt.txt"

        self.speaker = voice.Speaker(
            voice_en=self.cfg["voice_en"], voice_zh=self.cfg["voice_zh"],
            rate=self.cfg["rate"],
            on_state=lambda speaking, waiting: self.q.put(("state", speaking, waiting)),
            log=log,
            volume=(float(self.cfg.get("speaker_volume", 100) or 0) / 100.0),
            boost_db=float(self.cfg.get("speaker_gain_db", 8.0) or 0.0),
            duck_others=bool(self.cfg.get("duck_others", True)),
            duck_level=(float(self.cfg.get("duck_level", 22) or 0) / 100.0))

        self.watcher = watcher_mod.Watcher(
            on_tick=lambda listening, idle, running: self.q.put(("tick", listening, idle, running)),
            log=log)

        self.hotkeys = hotkeys.HotkeyThread(
            {1: (hotkeys.MOD_CONTROL | hotkeys.MOD_ALT, hotkeys.VK["J"]),
             2: (hotkeys.MOD_CONTROL | hotkeys.MOD_ALT, hotkeys.VK["."])},
            dispatch=self._on_hotkey)

    # --- helpers ----------------------------------------------------------
    def t(self, key, **kw):
        lang = self.run.get("lang", "zh")
        line = L.get(lang, L["zh"]).get(key, key)
        return line.format(**kw) if kw else line

    def _on_hotkey(self, hid):
        self.q.put(("open_bar",) if hid == 1 else ("stop_speak",))

    def run_generic(self):
        enable_dpi_awareness()
        self.ui = JarvisUI(self)
        self.hotkeys.start()
        self.watcher.start()
        self._start_tray()
        self.speaker.prewarm(all_greetings() + ["好的，先生。", "Right away, sir."]
                             + list(self._ACK_LINES_ZH) + list(self._ACK_LINES_EN))
        if self.run.get("voice_control"):
            self._start_listener()
        try:
            self._cfg_mtime = CONFIG_PATH.stat().st_mtime
        except Exception:
            self._cfg_mtime = None
        self.ui.root.after(16, self._pump)
        if getattr(self.args, "simulate_voice", None):
            self.ui.root.after(2500, lambda: self.q.put(("voice_command", self.args.simulate_voice)))
        if self.args.speak_now:
            self.ui.root.after(500, lambda: self.speak(self.args.speak_now))
        self.ui.root.mainloop()

    # --- voice control: microphone -> Vosk -> Hermes ----------------------
    @staticmethod
    def _boost_mic():
        """Push the active microphone's input gain to 100% so quiet speech still transcribes."""
        try:
            from pycaw.pycaw import AudioUtilities
            for d in AudioUtilities.GetAllDevices():
                if str(d.state) != "AudioDeviceState.Active":
                    continue
                name = (d.FriendlyName or "").lower()
                if "麦克风" in name or "microphone" in name or "mic" in name:
                    ev = d.EndpointVolume
                    if ev:
                        if ev.GetMute():
                            ev.SetMute(0, None)
                        cur = d.volume_percent or 0
                        if cur < 99:
                            ev.SetMasterVolumeLevelScalar(1.0, None)
                            log(f"mic gain raised: {d.FriendlyName} {cur:.0f}% -> 100%")
        except Exception as exc:
            log(f"mic gain boost skipped: {exc}")

    def _start_listener(self):
        if self.listener is not None:
            return
        self._boost_mic()
        try:
            from . import listener as listener_mod
        except Exception as exc:
            log(f"voice control: listener unavailable: {exc}")
            return
        _common = dict(
            on_wake=lambda: self.q.put(("voice_wake",)),
            on_command=lambda text: self.q.put(("voice_command", text)),
            on_timeout=lambda: self.q.put(("voice_timeout",)),
            is_muted=lambda: self.speaker.speaking or self.thinking,
            device_index=self.cfg.get("mic_device"),
            log=log,
            auto_gain=bool(self.cfg.get("mic_auto_gain", True)),
            agc_target=float(self.cfg.get("mic_agc_target") or 0.09),
            agc_max=(2.0 + float(self.cfg.get("mic_level", 50) or 0) * 0.38),
            denoise=bool(self.cfg.get("mic_denoise", True)),
        )
        _wake = self.cfg.get("wake_words") or ["贾维斯", "小贾", "jarvis"]
        engine = str(self.cfg.get("asr_engine") or "whisper").lower()
        if engine == "whisper":
            try:
                from . import whisper_listener as wl_mod
                self.listener = wl_mod.WhisperListener(
                    _wake,
                    model_name=self.cfg.get("whisper_model") or "small",
                    device=self.cfg.get("whisper_device") or "cuda",
                    compute_type=self.cfg.get("whisper_compute") or "float16",
                    download_root=str(ROOT / "models" / "whisper"),
                    prompt=self.cfg.get("whisper_prompt"),
                    **_common)
                self.listener.start()
                log(f"voice control: whisper ({self.cfg.get('whisper_model') or 'small'})")
                return
            except Exception as exc:
                log(f"voice control: whisper unavailable ({exc}); falling back to Vosk")
        model_dir = listener_mod.select_model_dir(ROOT / "models")
        if not model_dir:
            log("voice control: no Vosk model under models/")
            return
        self.listener = listener_mod.Listener(model_dir, _wake, **_common)
        self.listener.start()

    def _stop_listener(self):
        if self.listener is not None:
            self.listener.stop()
            self.listener = None

    def _hermes_args(self, prompt, provider=None, model=None):
        """argv for one headless Hermes turn (lean call unless voice_lean is off)."""
        exe = (shutil.which("hermes")
               or str(Path.home() / "AppData/Local/hermes/bin/hermes.exe"))
        args = [exe, "-z", prompt]
        if self.cfg.get("voice_lean", True):
            # lean call: no rules/memory/skills injection, only the toolsets a desktop
            # butler needs, and the configured voice model/provider
            args += ["--ignore-rules", "-t",
                     self.cfg.get("voice_toolsets") or "terminal,file,web,computer_use"]
            if model:
                args += ["-m", model]
            if provider:
                args += ["--provider", provider]
        return args

    def _run_hermes(self, args):
        """Run one hermes subprocess -> (returncode, stdout_text, elapsed_seconds)."""
        t0 = time.time()
        try:
            r = subprocess.run(args, capture_output=True, timeout=480,
                               cwd=str(Path.home()), stdin=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            out = r.stdout.decode("utf-8", "replace").strip()
            if not out and r.returncode:
                log(f"hermes rc={r.returncode} err={r.stderr.decode('utf-8', 'replace')[-200:]}")
            return r.returncode, out, time.time() - t0
        except subprocess.TimeoutExpired:
            log("hermes timed out")
            return 124, "", time.time() - t0
        except Exception as exc:
            log(f"hermes failed: {exc}")
            return 1, "", time.time() - t0

    @staticmethod
    def _hermes_failed(rc, out):
        """True when the turn produced no usable reply (credential/route error or empty)."""
        if rc != 0 or not out.strip():
            return True
        low = out.lower()
        return any(m in low for m in (
            "rejected your api key", "can't be reached", "provider said:",
            "http 401", "http 429", "invalid api key", "usage limit", "rate limit"))

    def _ask_hermes(self, text):
        """Run one headless Hermes turn for a spoken command and return its reply."""
        prompt = self._voice_prompt(text)
        lean = self.cfg.get("voice_lean", True)
        provider = self.cfg.get("voice_provider") if lean else None
        model = self.cfg.get("voice_model") if lean else None
        args = self._hermes_args(prompt, provider, model)
        log(f"hermes call: {' '.join(' '.join(args[2:]).split())[:200]}")
        rc, out, dt = self._run_hermes(args)
        fb_provider = self.cfg.get("voice_fallback_provider")
        fb_model = self.cfg.get("voice_fallback_model")
        failed = self._hermes_failed(rc, out)
        if (failed and (fb_provider or fb_model)
                and (fb_provider, fb_model) != (provider, model)):
            log(f"hermes primary failed in {dt:.1f}s (rc={rc}); retry with fallback "
                f"{fb_provider}/{fb_model}")
            rc2, out2, dt2 = self._run_hermes(self._hermes_args(prompt, fb_provider, fb_model))
            dt += dt2
            failed = self._hermes_failed(rc2, out2)
            if not failed or not out.strip():
                out = out2
        if failed:
            # every Hermes route failed: free Kilo fallback for chat, honest apology for actions
            log(f"hermes failed in {dt:.1f}s (rc={rc})")
            if self.cfg.get("kilo_fallback", True) and not self._needs_tools(text):
                self._ask_kilo(text)
                return
            self.q.put(("voice_reply", self._apology(self._needs_tools(text))))
            return
        log(f"voice reply in {dt:.1f}s: {out[:160]!r}")
        self.q.put(("voice_reply", out))

    def _apology(self, needs_tools):
        if self.run.get("lang", "zh") != "zh":
            return ("I'm sorry, sir. I can't operate the computer right now."
                    if needs_tools else "I'm sorry, sir. I can't reach my brain right now.")
        if needs_tools:
            return "抱歉，先生，执行通道出了点问题，我这会儿没法操作电脑。"
        return "抱歉，先生，我这会儿连不上大脑，请稍后再叫我。"

    def _voice_prompt(self, text):
        lang = self.run.get("lang", "zh")
        template = None
        try:
            template = self._voice_prompt_file.read_text(encoding="utf-8")
        except Exception:
            pass
        brief = self.ctx.brief() if self.cfg.get("voice_context", True) else ""
        if template:
            prompt = template.replace("{{COMMAND}}", text)
            if brief:
                prompt = brief + "\n\n" + prompt
            return prompt
        if lang == "en":
            return (
                "You are the user's AI butler on a Windows PC, called Jarvis. Speak calmly, briefly, "
                "address the user as 'sir'. The instruction below comes from speech recognition and may "
                "contain homophone errors; infer the intended meaning.\n"
                "You have full computer control, the same kind Codex has: terminal/file/web tools plus "
                "the computer_use desktop tool (screenshot the screen, mouse click and drag, keyboard "
                "typing, scrolling, switching windows). For anything that lives in a GUI - 'what's on "
                "my screen', 'click that button', 'type X into the app', 'move the window', 'turn on "
                "dark mode in settings' - look at the screen and do it with computer_use (take a "
                "screenshot first, then act); don't just describe the steps. Prefer fast terminal/file "
                "tools when they can do the job (launch apps, volume, files, time). Only ask before "
                "irreversible or risky actions (delete/overwrite files, send messages or mail, pay, "
                "close unsaved work, change critical system settings); never type passwords or card "
                "numbers. If something failed, say plainly what didn't work.\n"
                "Report the outcome in one or two short spoken sentences of plain English: no "
                "markdown, no lists, no emoji.\n\n"
                + (brief + "\n\n" if brief else "") + f"The user said: {text}"
            )
        return (
            "你是用户 Windows 电脑上的 AI 管家，叫“贾维斯”（Jarvis）。说话沉稳简短，称呼用户“先生”。\n"
            "下面这条指令来自语音识别，可能有同音错字，请按最合理的意图理解，不要反问错字：\n"
            "- 开头的“贾维斯”常被听成“假为师”“家里”“瓦雷斯”“加维斯”等，遇到这种看不懂的开头词直接忽略，把后面的内容当作真正的指令。\n"
            "- 其余同音字按上下文纠正（例如“精彩极点”多半是“现在几点”）。\n"
            "你有完整的电脑操作权限，和 Codex 的电脑操作一模一样：\n"
            "- 终端/文件/网页工具 + computer_use 桌面操控工具（截屏看屏幕、鼠标点击拖动、键盘输入、滚动、切换窗口）。\n"
            "- 凡是图形界面里的事（“屏幕上现在是什么”“点一下那个按钮”“在这个软件里输入……”“把窗口挪一下”"
            "“在设置里打开深色模式”），直接用 computer_use 看屏幕、动手做，先截图看清再点，不要只告诉用户怎么做。\n"
            "- 能用命令行/文件工具更快完成的（开应用、调音量、改文件、查时间），就用那些工具，别绕远路。\n"
            "- 只有不可逆或有风险的动作才先停下来问一句（删除或覆盖文件、发送消息或邮件、付款、关闭未保存的东西、"
            "改系统关键设置）：“先生，确定要……吗？”得到肯定再做。\n"
            "- 不乱输密码、银行卡号、验证码。一次没成功就如实说哪里没成，不要假装做成了。\n"
            "如果指令只是聊天或提问，就简短回答；实在听不懂才简短反问一句。\n"
            "完成后用一到两句中文口语回报结果；不要 Markdown、不要列表、不要表情符号，因为回答会被朗读出来。\n\n"
            + (brief + "\n\n" if brief else "") + f"用户说：{text}"
        )

    def ack_text(self):
        """Short filler said the moment a command goes to Hermes, so the pause feels alive."""
        lang = self.run.get("lang", "zh")
        return self.cfg.get("voice_ack_text") or ("好的，先生。" if lang == "zh" else "Right away, sir.")

    _ACK_LINES_ZH = (
        "先生稍等，我正翻箱倒柜地找呢。",
        "别急，先生，这就给您刨根问底。",
        "在查了在查了，先生，我这脑子转得慢您又不是不知道。",
        "先生稍候，给我三秒钟，我保证不偷懒。",
        "嗯……让我想想，先生，这题有点费脑子。",
        "马上就好，先生，我正跟电脑商量呢。",
        "先生别催，好东西都得多等一会儿。",
        "这就来，先生，我先把线头捋清楚。",
    )
    _ACK_LINES_EN = (
        "One moment, sir — I am rummaging through the drawers.",
        "Working on it, sir. Do not rush a good butler.",
        "Give me three seconds, sir, I promise not to nap.",
        "Thinking, sir. This one needs a little more brain grease.",
    )

    def ack_delay_line(self):
        """等久了才说的调皮话（答得快就一句都不插）。"""
        import random
        if self.run.get("lang", "zh") == "zh":
            return random.choice(self._ACK_LINES_ZH)
        return random.choice(self._ACK_LINES_EN)

    def _voice_command(self, text):
        self.speaker.end_listen()      # 指令已收到，不再需要压低
        clean = re.sub(r"[\s，,。.!?！？]+\s*", "", text)
        if is_mute_stop(text):
            # 先生叫停：不出声、不确认、更不许去调云端模型搜索
            log(f"voice: stop/mute ({text!r})")
            self._stream_cancel.set()
            self._ack_pending = None
            self._followup_after_speech = False
            try:
                self.speaker.stop()
            except Exception:
                pass
            if self.listener:
                try:
                    self.listener.cancel_window()
                except Exception:
                    pass
            self.thinking = False
            return
        if self.cfg.get("voice_fast_answers", True) and self._fast_answer(clean):
            return
        if self.cfg.get("voice_context", True):
            got = self._context_followup(text)
            if got:
                return
        if self.cfg.get("voice_fastpack", True):
            quick = self._fastpack_local(text)
            if quick:
                self._followup_after_speech = True
                self.speak(quick)
                return
        if self.thinking:
            log(f"voice: busy, ignoring {text!r}")
            return
        if len(clean) <= 2:
            # 两个字的碎词（多半是噪音/口误）不值得去调云端模型
            log(f"voice: too short, ignore {text!r}")
            return
        self.thinking = True
        self._followup_after_speech = False
        self._stream_cancel.clear()
        if self.listener:
            self.listener.cancel_window()
        log(f"voice: command -> fast pack / Hermes: {text!r}")
        self._ack_pending = None
        if self.cfg.get("voice_ack", True):
            if self.cfg.get("voice_ack_text"):
                # 明确配了一句固定开场白 → 还是立刻说（老行为）
                self.speak(self.ack_text())
                log(f"voice: ack {self.ack_text()!r}")
            else:
                # 默认不吭声：真答得快就不插嘴；等过 voice_ack_delay 才说一句调皮话
                self._ack_pending = text
                delay = float(self.cfg.get("voice_ack_delay") or 3.0)
                self.ui.root.after(int(max(0.5, delay) * 1000),
                                   lambda t=text: self.q.put(("ack_due", t)))
        self.ui.set_thinking(True)
        threading.Thread(target=self._ask_fast, args=(text,), daemon=True,
                         name="jarvis-hermes").start()

    def _context_followup(self, text):
        """Answer 「第二个」「第2行第3个」「打开它」「下一个」 from the session context (ms)."""
        try:
            from .context import resolve
            got = resolve(self.ctx, text)
        except Exception as exc:
            log(f"context follow-up failed: {exc}")
            return None
        if not got:
            return None
        msg, _ok = got
        log(f"voice: context follow-up -> {msg[:70]!r}")
        self.ctx.add_history(text, msg)
        self._followup_after_speech = True
        self.speak(msg)
        return msg

    def _fastpack_local(self, text):
        """Try the local-only part of the fast pack synchronously (no network, no Hermes)."""
        try:
            from .fastpack import race_answer
            out = race_answer(text, allow_network=False)
        except Exception as exc:
            log(f"fastpack(local) failed: {exc}")
            return None
        if out:
            log(f"fastpack(local) reply via {out[0]}")
            self._observe(text, out[1])
            return out[1]
        return None

    def _observe(self, cmd, reply):
        """Remember what was just listed/opened so follow-ups and prompts have context."""
        try:
            from .context import observe
            observe(self.ctx, cmd, reply)
        except Exception as exc:
            log(f"context observe failed: {exc}")

    def _ask_fast(self, text):
        """Fast pack first (incl. weather), Hermes for everything else."""
        try:
            from .fastpack import race_answer
            out = race_answer(text)
        except Exception as exc:
            log(f"fastpack failed: {exc}")
            out = None
        if out:
            log(f"fastpack reply via {out[0]}")
            self._observe(text, out[1])
            self.q.put(("voice_reply", out[1]))
        elif (self.cfg.get("voice_local_brain", True) and not self._needs_tools(text)):
            self._ask_brain(text)
        elif self.cfg.get("voice_direct", True) and not self._needs_tools(text):
            self._ask_direct(text)
        else:
            self._ask_hermes(text)

    # --- direct streaming chat path (no tools) ----------------------------
    _TOOL_HINTS = ("打开", "关闭", "关掉", "启动", "运行", "执行", "安装", "卸载", "删除", "删掉",
                   "移动", "复制", "重命名", "新建", "创建", "保存", "截图", "截屏", "屏幕",
                   "点击", "点一下", "拖动", "滚动", "输入", "打字", "窗口", "切换", "音量",
                   "静音", "播放", "暂停", "搜", "查一下", "查查", "下载", "上传", "发送",
                   "发消息", "邮件", "提醒", "闹钟", "关机", "重启", "锁屏", "设置",
                   "配置", "替换", "压缩", "解压", "扫描", "连接", "唤醒", "整理", "备份",
                   "文件", "文件夹", "天气", "视频", "抖音", "第几个", "第几行")

    def _needs_tools(self, text):
        """True when the spoken command likely has to operate the computer (tools)."""
        clean = re.sub(r"[\s，,。.!?！？]+", "", text or "")
        return any(w in clean for w in self._TOOL_HINTS)

    def _deepseek_key(self):
        k = os.environ.get("DEEPSEEK_API_KEY")
        if k:
            return k.strip()
        try:
            env = Path.home() / "AppData/Local/hermes/.env"
            for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("DEEPSEEK_API_KEY="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
        except Exception:
            pass
        return ""

    def _context_brief(self):
        if not self.cfg.get("voice_context", True):
            return ""
        try:
            return self.ctx.brief()
        except Exception:
            return ""

    def _direct_system(self):
        if self.run.get("lang", "zh") != "zh":
            base = ("You are Jarvis, the AI butler on the user's Windows PC. Answer in one or two "
                    "short spoken sentences of plain English, address the user as 'sir', give the "
                    "answer first, no markdown, no lists, no emoji. Say plainly when you don't know.")
        else:
            base = ("你是先生 Windows 电脑上的 AI 管家贾维斯。用一到两句中文口语回答，称呼“先生”；"
                    "先给结论再补细节；不要 Markdown、列表、表情符号（会被朗读）；不确定就直说，不编造。"
                    "用户的话来自语音识别，可能有同音错字（如“精彩极点”其实是“现在几点”），按最合理意图理解。")
        brief = self._context_brief()
        return base + ("\n" + brief if brief else "")

    def _stream_chat(self, base, headers, model, system, text, label, timeout=60):
        """SSE chat completion -> speaks sentence by sentence. Returns True when any text came."""
        import urllib.request
        body = {"model": model, "stream": True, "max_tokens": 400, "temperature": 0.5,
                "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": text}]}
        hdrs = {"Content-Type": "application/json", "User-Agent": "jarvis-skydive"}
        hdrs.update(headers or {})
        req = urllib.request.Request(base.rstrip("/") + "/chat/completions",
                                     data=json.dumps(body).encode("utf-8"), headers=hdrs)
        t0 = time.time()
        buf, spoken, got = "", 0, False
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                for raw in r:
                    if self._stream_cancel.is_set():
                        break
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        delta = json.loads(data)["choices"][0].get("delta", {})
                    except Exception:
                        continue
                    piece = delta.get("content") or ""
                    if not piece:
                        continue
                    got = True
                    buf += piece
                    while True:
                        m = re.search(r"[。！？!?；;\n]", buf)
                        if not m:
                            break
                        sent, buf = buf[:m.end()].strip(), buf[m.end():]
                        if sent:
                            if spoken == 0:
                                log(f"{label}: first sentence in {time.time() - t0:.1f}s")
                            spoken += 1
                            self.q.put(("voice_sentence", sent))
        except Exception as exc:
            log(f"{label} stream failed: {exc}")
        if not got:
            return False
        rest = buf.strip()
        if rest:
            spoken += 1
            self.q.put(("voice_sentence", rest))
        log(f"{label}: {spoken} sentence(s) in {time.time() - t0:.1f}s")
        self.q.put(("voice_stream_done", None))
        return True

    def _ask_brain(self, text):
        """Local Ollama kernel (jarvis-brain) first; DeepSeek streaming chat as fallback."""
        try:
            from .fastpack import BRAIN_MODEL, brain_answer
        except Exception as exc:
            log(f"brain import failed: {exc}")
            self._ask_direct(text)
            return
        brief = self._context_brief()
        system = None
        if brief:
            from .fastpack import BRAIN_SYSTEM
            system = BRAIN_SYSTEM + "\n" + brief
        t0 = time.time()
        out = brain_answer(text, system=system)
        if out:
            log(f"brain[{BRAIN_MODEL}]: reply in {time.time() - t0:.2f}s: {out[:120]!r}")
            self.q.put(("voice_reply", out))
            return
        log("brain: local kernel unavailable; trying direct")
        self._ask_direct(text)

    def _ask_direct(self, text):
        """Stream a chat-only answer straight from the DeepSeek API, one sentence at a time."""
        base = self.cfg.get("voice_direct_base") or "https://api.deepseek.com"
        key = self._deepseek_key()
        model = self.cfg.get("voice_model") or "deepseek-flash"
        if key and self._stream_chat(base, {"Authorization": "Bearer " + key}, model,
                                     self._direct_system(), text, "direct"):
            return
        log("direct: failed; trying Kilo free fallback")
        self._ask_kilo(text)

    def _ask_kilo(self, text):
        """Free fallback: Kilo Gateway anonymous lane (no key, free :free models only)."""
        base = self.cfg.get("kilo_base") or "https://api.kilo.ai/api/gateway"
        models = list(self.cfg.get("kilo_models") or ["upstage/solar-mini-4-5-free"])
        if self.run.get("lang", "zh") != "zh":
            system = ("You are Jarvis, the AI butler on the user's Windows PC. Answer in one or two "
                      "short spoken sentences of plain English, address the user as 'sir', give the "
                      "answer first, no markdown, no lists, no emoji. Say plainly when you don't know.")
        else:
            system = ("你是先生 Windows 电脑上的 AI 管家贾维斯。用一到两句中文口语回答，称呼“先生”；"
                      "先给结论再补细节；不要 Markdown、列表、符号；不确定就直说，不编造。"
                      "用户的话来自语音识别，可能有同音错字，按最合理意图理解。")
        brief = self._context_brief()
        if brief:
            system += "\n" + brief
        for model in models:
            log(f"kilo: trying {model}")
            if self._stream_chat(base, None, model, system, text, f"kilo[{model}]"):
                return
            time.sleep(1.0)
        log("kilo: all free models failed")
        self.q.put(("voice_reply", self._apology(False)))

    def _fast_answer(self, clean):
        """Answer trivial, fully deterministic questions locally (no Hermes round trip)."""
        low = clean.lower()
        zh = self.run.get("lang", "zh") == "zh"
        time_qs = {"现在几点", "现在几点了", "现在几点钟", "几点了", "几点", "几点钟", "报时", "现在什么时间", "现在时间",
                   "whattimeisit", "whatsthetime", "whatisthetime", "whattimeisitnow"}
        date_qs = {"今天几号", "今天几月几号", "今天星期几", "今天周几", "今天日期", "几号", "星期几", "今天多少号",
                   "whatsthedate", "whatisthedate", "whatdayisit", "whatstoday", "whatstodaysdate", "today"}
        if low in {q.lower() for q in time_qs}:
            now = datetime.datetime.now()
            log("voice: local fast answer (time)")
            self._followup_after_speech = True
            if zh:
                self.speak(f"先生，现在{now.hour}点{now.minute:02d}分。")
            else:
                self.speak(f"It is {now.hour}:{now.minute:02d}, sir.")
            return True
        if low in {q.lower() for q in date_qs}:
            now = datetime.datetime.now()
            log("voice: local fast answer (date)")
            self._followup_after_speech = True
            if zh:
                wk = "一二三四五六日"[now.weekday()]
                self.speak(f"先生，今天{now.month}月{now.day}号，星期{wk}。")
            else:
                self.speak(f"Today is {now.strftime('%A, %B %d')}, sir.")
            return True
        return False

    def _voice_reply(self, out):
        self.thinking = False
        self.ui.set_thinking(False)
        if not out:
            reply = "抱歉，先生，我没能处理好这件事。" if self.run.get("lang") == "zh" else \
                "I'm sorry, sir. I couldn't complete that."
        else:
            reply = out
        self.speak(reply)
        self._followup_after_speech = True

    # --- event pump -------------------------------------------------------
    def _pump(self):
        try:
            while True:
                try:
                    msg = self.q.get_nowait()
                except queue.Empty:
                    break
                try:
                    self._handle(msg)
                except Exception:
                    log("handler error: " + traceback.format_exc())
        finally:
            self._pump_n = getattr(self, "_pump_n", 0) + 1
            if self._pump_n % 60 == 0:   # ~1 s：看三秋有没有改 config.json 里的音量
                try:
                    self._check_cfg_live()
                except Exception:
                    log("cfg watch error: " + traceback.format_exc())
            self.ui.root.after(16, self._pump)

    # --- 音量：三秋「语音」页写的 speaker_volume / mic_level，热加载不重启 ------
    def _apply_volume_cfg(self, spk=None, mic=None, src="config"):
        if spk is not None:
            try:
                v = int(round(max(0.0, min(100.0, float(spk)))))
            except Exception:
                v = None
            if v is not None and v != self.cfg.get("speaker_volume"):
                self.cfg["speaker_volume"] = v
                self.speaker.set_volume(v / 100.0)
                log(f"volume: 贾维斯播报 {v}% ({src})")
        if mic is not None:
            try:
                lv = int(round(max(0.0, min(100.0, float(mic)))))
            except Exception:
                lv = None
            if lv is not None and lv != self.cfg.get("mic_level"):
                self.cfg["mic_level"] = lv
                if self.listener is not None:
                    self.listener.set_sensitivity(lv)
                log(f"volume: 我的麦克风灵敏度 {lv}% ({src})")

    def _check_cfg_live(self):
        try:
            m = CONFIG_PATH.stat().st_mtime
        except Exception:
            return
        if m == getattr(self, "_cfg_mtime", None):
            return
        self._cfg_mtime = m
        try:
            disk = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            return
        self._apply_volume_cfg(disk.get("speaker_volume"), disk.get("mic_level"))

    def _handle(self, msg):
        kind = msg[0]
        if kind == "open_bar":
            self.ui.show_bar()
        elif kind == "stop_speak":
            log("stop speaking (hotkey/tray)")
            self.speaker.stop()
        elif kind == "state":
            self.ui.set_badge(msg[1], msg[2])
            if not msg[1]:
                if self.thinking:
                    # 一句说完了、还在等后面的 → 徽标切回「正在处理」
                    self.ui.set_thinking(True)
                elif self._followup_after_speech and self.listener:
                    self._followup_after_speech = False
                    self.listener.command_window(self.cfg.get("voice_followup", 10))
                    log("voice: follow-up window open")
                    self.speaker.begin_listen()      # 听指令时也压低音乐，识别更准
        elif kind == "voice_wake":
            line = "在，先生。" if self.run.get("lang") == "zh" else "Yes, sir?"
            self._followup_after_speech = True
            self.speak(line)
        elif kind == "voice_command":
            self._voice_command(msg[1])
        elif kind == "ack_due":
            # 等了 voice_ack_delay 还没出答案 → 说一句调皮话撑着，别让先生干等
            if self._ack_pending == msg[1] and self.thinking:
                line = self.ack_delay_line()
                self._ack_pending = None
                log(f"voice: ack {line!r} (delayed {self.cfg.get('voice_ack_delay')}s)")
                self.speak(line)
        elif kind == "voice_sentence":
            self._ack_pending = None
            self.speak(msg[1])
        elif kind == "voice_stream_done":
            self._ack_pending = None
            self.thinking = False
            self.ui.set_thinking(False)
            self._followup_after_speech = True
            log("voice: stream done")
        elif kind == "voice_reply":
            self._ack_pending = None
            self._voice_reply(msg[1])
        elif kind == "voice_timeout":
            log("voice: command window closed")
            self.speaker.end_listen()
        elif kind == "tick":
            self._on_tick(msg[1], msg[2], msg[3])
        elif kind == "speak":
            self.speak(msg[1])
        elif kind == "replay":
            self.speaker.replay()
        elif kind == "set_voice":
            field, name = msg[1], msg[2]
            self.cfg[field] = name
            if field == "voice_en":
                self.speaker.voice_en = name
            else:
                self.speaker.voice_zh = name
            save_config(self.cfg)
            self.tray_update()
        elif kind == "toggle":
            self.toggle(msg[1])
        elif kind == "toggle_monitor":
            self.set_monitor(self.watcher_paused())
        elif kind == "toggle_lang":
            self.set_lang("en" if self.run.get("lang", "zh") == "zh" else "zh")
        elif kind == "set_bar_position":
            self.cfg["bar_position"] = msg[1]
            self.run["bar_position"] = msg[1]
            save_config(self.cfg)
            self.tray_update()
        elif kind == "snooze":
            self._keep_listening()
        elif kind == "stop_now":
            self._do_stop(auto=False)
        elif kind == "stop_result":
            self._on_stop_result(msg[1])
        elif kind == "quit":
            self.quit()

    def watcher_paused(self):
        return not self.run.get("monitor", True)

    # --- observation tick (ports Jarvis.swift tick()) ---------------------
    def _on_tick(self, listening, idle, running):
        now = time.monotonic()

        # greeting: once per Skydive start, while its helper process is still connecting
        if self.was_running is None:
            self.was_running = running
            if running:
                self.greeted_this_start = True
        elif running and not self.was_running:
            self.greeted_this_start = False
        if not running:
            self.greeted_this_start = False
        self.was_running = running
        if running and not self.greeted_this_start and self.run["greeting"]:
            self.greeted_this_start = True
            line = greeting_for_now(self.run.get("lang", "zh"))
            log(f"greeting: {line}")
            self.speak(line)

        if not self.run.get("monitor", True):
            self._reset_episode("monitor paused")
            if self.listening:
                self.listening = False
                self.tray_update()
            return

        if listening != self.listening:
            self.listening = listening
            log(f"listening={listening} skydive_running={running}")
            self.tray_update()
            if not listening:
                self._reset_episode("stopped listening")
        if not listening:
            return
        if now < self.result_until:
            return  # a stop result is showing

        if now < self.snoozed_until:
            self._reset_episode("snoozed")
            return

        user_active = idle < self.run["remind_after"]
        showing = self.episode_start is not None
        if not showing:
            if user_active:
                return
            self.episode_start = now
            self.spoke_this_episode = False
            self.active_since = None
            log(f"reminder shown idle={int(idle)}s")
        elif user_active:
            # Keep the reminder so it can be acted on; fade after a stretch of ignoring it.
            if self.countdown_start is not None:
                self.countdown_start = None
                log("auto-stop countdown cancelled: user active")
            if self.active_since is None:
                self.active_since = now
            if now - self.active_since >= self.active_grace:
                log(f"reminder faded: user active {self.active_grace:.0f}s")
                self._reset_episode("user active")
                return
        else:
            self.active_since = None

        idle_s = idle_text(idle, self.run.get("lang", "zh"))
        detail = self.t("idle", t=idle_s)
        user_away = idle >= self.run["stop_after"]
        if (self.run["auto_stop"] and not self.attempted_stop and user_away
                and idle >= self.run["stop_after"]):
            if self.countdown_start is None:
                self.countdown_start = now
                log("auto-stop countdown started")
            remaining = max(0.0, self.run["countdown"] - (now - self.countdown_start))
            detail = self.t("countdown", t=idle_s, s=int(round(remaining)))
            if remaining <= 0:
                self._do_stop(auto=True)
        elif self.countdown_start is not None:
            self.countdown_start = None
            log("auto-stop countdown cancelled")

        self.ui.show_reminder(self.t("title"), detail,
                              self.t("stop_btn"), self.t("keep_btn"))
        self.reminder_shown = True

        if self.run["speak_reminder"] and not self.spoke_this_episode:
            self.spoke_this_episode = True
            self.speak(self.t("spoken_reminder"))

    active_grace = 30.0  # seconds of user activity before an ignored reminder fades

    def _reset_episode(self, reason=""):
        if self.episode_start is not None and reason:
            log(f"reminder closed: {reason}")
        self.episode_start = None
        self.countdown_start = None
        self.active_since = None
        self.attempted_stop = False
        self.spoke_this_episode = False
        if self.reminder_shown and time.monotonic() >= self.result_until:
            self.reminder_shown = False
            try:
                self.ui.hide_reminder()
            except Exception:
                pass

    # --- stop / snooze ----------------------------------------------------
    def _do_stop(self, auto=False):
        if self.attempted_stop:
            return
        self.attempted_stop = True
        self.countdown_start = None
        log(f"stop requested ({'auto' if auto else 'manual'})")
        self.reminder_shown = False
        try:
            self.ui.hide_reminder()
        except Exception:
            pass
        threading.Thread(
            target=lambda: self.q.put(("stop_result", stop_skydive(watcher_mod.skydive_mic_active))),
            daemon=True, name="jarvis-stop").start()

    def _on_stop_result(self, result):
        log(f"stop result: {result}")
        ok = result == "stopped"
        if ok:
            self.speak(self.t("stopped_spoken"))
            self.ui.show_reminder(self.t("stopped_title"), self.t("stopped_detail"), "", self.t("ok_btn"))
        else:
            title = self.t("failed_title")
            detail = self.t("failed_detail", r=result)
            self.speak(self.t("stop_failed"))
            self.ui.show_reminder(title, detail, "", self.t("ok_btn"))
        self.episode_start = None
        self.active_since = None
        self.countdown_start = None
        self.reminder_shown = True
        self.result_until = time.monotonic() + 6
        self.ui.root.after(6000, self._dismiss_result)
        if ok:
            try:
                self.tray.notify(self.t("notify_stopped_body"), self.t("notify_stopped"))
            except Exception:
                pass

    def _dismiss_result(self):
        if time.monotonic() >= self.result_until - 0.05:
            self.reminder_shown = False
            try:
                self.ui.hide_reminder()
            except Exception:
                pass

    def _keep_listening(self):
        if time.monotonic() < self.result_until:
            # a stop result is showing: the button just dismisses it
            self.result_until = time.monotonic()
            self._dismiss_result()
            return
        self.snoozed_until = time.monotonic() + self.run["snooze"]
        log(f"kept listening; snoozed {self.run['snooze']}s")
        self.speak(self.t("keep_spoken", m=int(self.run["snooze"] // 60)))
        self._reset_episode("keep listening")

    # --- settings ---------------------------------------------------------
    def speak(self, text):
        if text:
            self._ack_pending = None      # 真要开口了，那句打圆场的就免了
        self.speaker.say(text)

    def set_monitor(self, on):
        self.run["monitor"] = bool(on)
        self.cfg["monitor"] = bool(on)
        save_config(self.cfg)
        self.tray_update()

    def set_lang(self, lang):
        self.run["lang"] = lang
        self.cfg["lang"] = lang
        save_config(self.cfg)
        self.speak(greeting_for_now(lang))
        self.tray_update()

    def toggle(self, key):
        new = not self.run.get(key, DEFAULTS[key])
        self.run[key] = new
        self.cfg[key] = new
        save_config(self.cfg)
        if key == "voice_control":
            if new:
                self._start_listener()
            else:
                self._stop_listener()
        self.tray_update()

    def quit(self):
        try:
            self.watcher.stop()
            self.hotkeys.stop()
            if self.tray:
                self.tray.stop()
        finally:
            log("quit")
            self.ui.root.destroy()

    # --- tray -------------------------------------------------------------
    def _start_tray(self):
        self.tray = pystray.Icon("jarvis-skydive", self._icon_image(), "Jarvis · Skydive",
                                 self._tray_menu())
        self.tray.run_detached()

    def tray_update(self):
        try:
            self.tray.update_menu()
        except Exception:
            pass

    def _tray_menu(self):
        import functools
        # pystray inspects callables and insists on exactly (icon, item) / (item): bind
        # extra values with partial (lambdas with default args are rejected -> tray dies)

        def _set_voice(f, v, icon=None, item=None):
            self.q.put(("set_voice", f, v))

        def _voice_on(f, v, item=None):
            return self.cfg.get(f) == v

        def _set_pos(p, icon=None, item=None):
            self.q.put(("set_bar_position", p))

        def _pos_on(p, item=None):
            return self.run.get("bar_position") == p

        def voice_items(field, table):
            for label, vname in table.items():
                yield pystray.MenuItem(
                    label, functools.partial(_set_voice, field, vname),
                    checked=functools.partial(_voice_on, field, vname), radio=True)

        def positions():
            for label, pid in (("Bottom Left", "bottomLeft"), ("Bottom Right", "bottomRight"),
                               ("Top Center", "topCenter")):
                yield pystray.MenuItem(
                    label, functools.partial(_set_pos, pid),
                    checked=functools.partial(_pos_on, pid), radio=True)

        return pystray.Menu(
            pystray.MenuItem("Speak text…  (Ctrl+Alt+J)",
                             lambda: self.q.put(("open_bar",)), default=True),
            pystray.MenuItem("Stop speaking  (Ctrl+Alt+.)",
                             lambda: self.q.put(("stop_speak",))),
            pystray.MenuItem("Replay last line", lambda: self.q.put(("replay",))),
            pystray.MenuItem("Speak Bar Position", pystray.Menu(*positions())),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(lambda item: "语音控制 “贾维斯”（麦克风）",
                             lambda: self.q.put(("toggle", "voice_control")),
                             checked=lambda item: self.run.get("voice_control", True)),
            pystray.MenuItem("English voice", pystray.Menu(*voice_items("voice_en", voice.VOICES_EN))),
            pystray.MenuItem("中文声音", pystray.Menu(*voice_items("voice_zh", voice.VOICES_ZH))),
            pystray.MenuItem(lambda item: f"Jarvis 语言: {'中文' if self.run.get('lang') == 'zh' else 'English'}",
                             lambda: self.q.put(("toggle_lang",))),
            pystray.MenuItem("Greeting when Skydive starts",
                             lambda: self.q.put(("toggle", "greeting")),
                             checked=lambda item: self.run["greeting"]),
            pystray.MenuItem("Watch for idle Skydive",
                             lambda: self.q.put(("toggle_monitor",)),
                             checked=lambda item: self.run.get("monitor", True)),
            pystray.MenuItem("Auto-stop when I walk away",
                             lambda: self.q.put(("toggle", "auto_stop")),
                             checked=lambda item: self.run["auto_stop"]),
            pystray.MenuItem("Speak the reminder",
                             lambda: self.q.put(("toggle", "speak_reminder")),
                             checked=lambda item: self.run["speak_reminder"]),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit Jarvis", lambda: self.q.put(("quit",))),
        )

    @staticmethod
    def _icon_image(size=64):
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((3, 3, size - 3, size - 3), fill=(7, 12, 18, 255), outline=(0, 212, 255, 255), width=3)
        d.ellipse((16, 16, size - 16, size - 16), outline=(0, 212, 255, 255), width=2)
        d.ellipse((26, 26, size - 26, size - 26), fill=(0, 212, 255, 255))
        return img


class JarvisUI:
    """Tk thread: speak bar, 'JARVIS SPEAKING' badge and reminder panel."""

    BAR_W, BAR_H = 620, 56
    REM_W, REM_H = 430, 132

    def __init__(self, app):
        self.app = app
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("Jarvis · Skydive")

        self.work = self._work_area()
        self._prev = None
        self._bar_hwnd = None
        self._idle_job = None
        self._watch_job = None
        self._badge_key = None
        log(f"work area {self.work}")

        # --- speak bar ------------------------------------------------------
        self.bar = tk.Toplevel(self.root)
        self.bar.overrideredirect(True)
        self.bar.attributes("-topmost", True)
        self.bar.configure(bg=ACCENT)
        self.bar.withdraw()
        inner = tk.Frame(self.bar, bg=BG)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        # 左边不放名字：一条会动的语音波纹
        self.bar_wave = tk.Canvas(inner, width=78, height=26, bg=BG, bd=0,
                                  highlightthickness=0)
        self.bar_wave.pack(side="left", padx=(14, 12))
        self.entry = tk.Entry(inner, bg=BG, fg=FG, insertbackground=ACCENT,
                              relief="flat", font=("Segoe UI", 13),
                              highlightthickness=0, bd=0)
        self.entry.pack(side="left", fill="both", expand=True, padx=(0, 14))
        self.entry.bind("<Return>", self._submit)
        self.entry.bind("<Escape>", lambda e: self.hide_bar(restore=True))
        self.entry.bind("<KeyRelease>", lambda e: self._arm_idle())

        # --- speaking badge -------------------------------------------------
        self.badge = tk.Toplevel(self.root)
        self.badge.overrideredirect(True)
        self.badge.attributes("-topmost", True)
        self.badge.configure(bg=ACCENT)
        self.badge.withdraw()
        binner = tk.Frame(self.badge, bg=BG)
        binner.pack(fill="both", expand=True, padx=1, pady=1)
        self.badge_wave = tk.Canvas(binner, width=78, height=22, bg=BG, bd=0,
                                    highlightthickness=0, cursor="hand2")
        self.badge_wave.pack(side="left", padx=(12, 4), pady=3)
        self.badge_label = tk.Label(binner, text="", bg=BG, fg=ACCENT,
                                    font=("Segoe UI", 10, "bold"), padx=6, pady=6)
        self.badge_label.pack(side="left")
        for w in (self.badge_wave, self.badge_label, binner):
            w.bind("<Button-1>", lambda e: self.app.speaker.stop())

        # --- reminder panel -------------------------------------------------
        self.reminder = tk.Toplevel(self.root)
        self.reminder.overrideredirect(True)
        self.reminder.attributes("-topmost", True)
        self.reminder.configure(bg=ACCENT)
        self.reminder.withdraw()
        rinner = tk.Frame(self.reminder, bg=BG)
        rinner.pack(fill="both", expand=True, padx=1, pady=1)
        rtop = tk.Frame(rinner, bg=BG)
        rtop.pack(fill="x", padx=16, pady=(12, 2))
        tk.Label(rtop, text="◉", bg=BG, fg=ACCENT, font=("Segoe UI", 13)).pack(side="left")
        self.rem_title = tk.Label(rtop, text="", bg=BG, fg=FG, anchor="w",
                                  font=("Segoe UI", 12, "bold"))
        self.rem_title.pack(side="left", padx=(8, 0))
        self.rem_detail = tk.Label(rinner, text="", bg=BG, fg=DIM, justify="left",
                                   wraplength=396, font=("Segoe UI", 10))
        self.rem_detail.pack(fill="x", padx=16, pady=(0, 8))
        rbtns = tk.Frame(rinner, bg=BG)
        rbtns.pack(fill="x", padx=16, pady=(0, 12))
        self.rem_secondary = tk.Label(rbtns, text="", bg="#12202c", fg=FG, padx=14, pady=6,
                                      cursor="hand2", font=("Segoe UI", 10))
        self.rem_secondary.pack(side="right", padx=(8, 0))
        self.rem_primary = tk.Label(rbtns, text="", bg=ACCENT, fg="#06121a", padx=14, pady=6,
                                    cursor="hand2", font=("Segoe UI", 10, "bold"))
        self.rem_primary.pack(side="right")
        self.rem_primary.bind("<Button-1>", lambda e: self.app.q.put(("stop_now",)))
        self.rem_secondary.bind("<Button-1>", lambda e: self.app.q.put(("snooze",)))

        self._wave_phase = 0.0
        self.root.after(90, self._animate)

    # --- 语音波纹（代替原来的 JARVIS / ● JARVIS SPEAKING 文字） ------------
    def _animate(self):
        self._wave_phase += 0.55
        amp_bar = 1.0 if self.app.speaker.speaking else 0.35
        try:
            if self.bar.winfo_ismapped():
                self._draw_wave(self.bar_wave, self._wave_phase, amp_bar)
            if self.badge.winfo_ismapped():
                amp = 0.55 if self._badge_key == ("thinking",) else 1.0
                self._draw_wave(self.badge_wave, self._wave_phase, amp)
        except Exception:
            pass
        self.root.after(90, self._animate)

    @staticmethod
    def _draw_wave(cv, phase, amp):
        import math
        cv.delete("all")
        w = int(cv.cget("width"))
        h = int(cv.cget("height"))
        n, bw = 13, 2
        gap = (w - n * bw) / (n + 1)
        cy = h / 2.0
        for i in range(n):
            v = abs(math.sin(phase + i * 0.62)) * 0.62 + abs(math.sin(phase * 0.53 + i * 1.27)) * 0.38
            hh = max(2.0, min(h - 2.0, (h - 2.0) * (0.18 + 0.82 * amp * v)))
            x = gap + i * (bw + gap) + bw / 2.0
            cv.create_line(x, cy - hh / 2.0, x, cy + hh / 2.0, fill=ACCENT, width=bw,
                           capstyle="round")

    # --- geometry ---------------------------------------------------------
    def _work_area(self):
        from ctypes import wintypes
        rect = wintypes.RECT()
        ok = ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0)
        if not ok or rect.right <= rect.left:
            return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        return rect.left, rect.top, rect.right, rect.bottom

    def _place_bar(self, win, w, h, above=False):
        l, t, r, b = self.work
        pos = self.app.run.get("bar_position", "bottomLeft")
        if pos == "bottomRight":
            x, y = r - w - 24, b - h - 24
        elif pos == "topCenter":
            x, y = (l + r - w) // 2, t + 16
        else:
            x, y = l + 24, b - h - 24
        if above:
            y -= 48
        win.geometry(f"{w}x{h}+{x}+{y}")

    # --- speak bar --------------------------------------------------------
    def show_bar(self):
        if self._bar_hwnd and self.bar.state() == "normal" and \
                winutil.get_foreground() == self._bar_hwnd:
            return
        self._prev = winutil.get_foreground()
        self._place_bar(self.bar, self.BAR_W, self.BAR_H)
        self.bar.deiconify()
        self.bar.lift()
        self.bar.update_idletasks()
        self._bar_hwnd = winutil.root_hwnd(self.bar.winfo_id())
        winutil.force_foreground(self._bar_hwnd)
        self.entry.delete(0, "end")
        self.entry.focus_force()
        self._arm_idle()
        self._watch_job = self.root.after(700, self._watch_bar)
        log(f"speak bar opened (hwnd {self._bar_hwnd})")

    def _watch_bar(self):
        """The bar is only useful while it has focus: if focus moved, close it."""
        if self.bar.state() != "normal":
            return
        fg = winutil.get_foreground()
        if self._bar_hwnd and fg != self._bar_hwnd:
            log(f"speak bar lost focus (fg {fg} != {self._bar_hwnd}); closing")
            self.hide_bar(restore=False)
            return
        self._watch_job = self.root.after(700, self._watch_bar)

    def _arm_idle(self):
        if self._idle_job:
            try:
                self.root.after_cancel(self._idle_job)
            except Exception:
                pass
        self._idle_job = self.root.after(20000, self._idle_check)

    def _idle_check(self):
        self._idle_job = None
        if self.bar.state() != "normal":
            return
        if not self.entry.get():
            log("speak bar closed: nothing typed for 20 s")
            self.hide_bar(restore=True)
        else:
            self._arm_idle()

    def hide_bar(self, restore=False):
        if self._idle_job:
            try:
                self.root.after_cancel(self._idle_job)
            except Exception:
                pass
            self._idle_job = None
        if self._watch_job:
            try:
                self.root.after_cancel(self._watch_job)
            except Exception:
                pass
            self._watch_job = None
        self.bar.withdraw()
        if restore and self._prev and winutil.window_pid(self._prev):
            winutil.force_foreground(self._prev)
        self._prev = None

    def _submit(self, _event=None):
        text = self.entry.get().strip()
        prev = self._prev
        self.entry.delete(0, "end")
        self.hide_bar()
        self._prev = None
        if prev and winutil.window_pid(prev):
            winutil.force_foreground(prev)
        if text:
            log(f"speak bar: {len(text)} chars")
            self.app.speak(text)

    # --- badge ------------------------------------------------------------
    def set_badge(self, speaking, waiting):
        if not speaking or self.app.run.get("bar_position") == "hidden":
            if self._badge_key is not None and self._badge_key != ("thinking",):
                self._badge_key = None
                self.badge.withdraw()
            return
        key = (waiting > 0, waiting)
        if key != self._badge_key:
            self._badge_key = key
            text = f"+{waiting}" if waiting > 0 else ""
            log("badge: wave" + (f" (+{waiting})" if waiting > 0 else ""))
            self._show_badge(text)

    # --- thinking badge (voice command being processed) -------------------
    def set_thinking(self, on):
        if on:
            self._badge_key = ("thinking",)
            text = "正在处理，先生…" if self.app.run.get("lang", "zh") == "zh" \
                else "Working on it, sir…"
            log("badge: thinking")
            self._show_badge(text)
        elif self._badge_key == ("thinking",):
            self._badge_key = None
            self.badge.withdraw()

    def _show_badge(self, text=""):
        self.badge_label.configure(text=text or "")
        self.badge.update_idletasks()
        w = 78 + 28 + (self.badge_label.winfo_reqwidth() if text else 0) + 4
        w = max(106, w)
        h = max(26, self.badge_label.winfo_reqheight() + 4)
        self._place_bar(self.badge, w, h, above=True)
        self.badge.deiconify()
        self.badge.lift()
        self._draw_wave(self.badge_wave, self._wave_phase,
                        0.55 if self._badge_key == ("thinking",) else 1.0)

    # --- reminder ---------------------------------------------------------
    def show_reminder(self, title, detail, primary, secondary):
        if self.rem_title.cget("text") != title:
            self.rem_title.configure(text=title)
        if self.rem_detail.cget("text") != detail:
            self.rem_detail.configure(text=detail)
        if self.rem_primary.cget("text") != primary:
            self.rem_primary.configure(text=primary)
        if primary:
            if not self.rem_primary.winfo_ismapped():
                self.rem_primary.pack(side="right")
        else:
            self.rem_primary.pack_forget()
        if self.rem_secondary.cget("text") != secondary:
            self.rem_secondary.configure(text=secondary)
        if self.reminder.state() != "normal":
            l, t, r, b = self.work
            self.reminder.geometry(f"{self.REM_W}x{self.REM_H}+{r - self.REM_W - 24}+{t + 24}")
            self.reminder.deiconify()
        self.reminder.lift()

    def hide_reminder(self):
        self.reminder.withdraw()


def main(argv=None):
    p = argparse.ArgumentParser(prog="jarvis")
    p.add_argument("--speak", metavar="TEXT", dest="speak_now", help="say TEXT once the app is up")
    p.add_argument("--speak-and-exit", metavar="TEXT", dest="speak_exit",
                   help="speak TEXT without starting the HUD, then exit (probe)")
    p.add_argument("--remind-after", type=float, default=None)
    p.add_argument("--stop-after", type=float, default=None)
    p.add_argument("--countdown", type=float, default=None)
    p.add_argument("--snooze", type=float, default=None)
    p.add_argument("--no-auto-stop", action="store_true")
    p.add_argument("--no-speak", action="store_true")
    p.add_argument("--no-greet", action="store_true")
    p.add_argument("--no-monitor", action="store_true")
    p.add_argument("--simulate", action="store_true",
                   help="pretend Skydive is listening (UI test of the reminder flow)")
    p.add_argument("--simulate-away", action="store_true",
                   help="pretend the user is away (with --simulate: exercises auto-stop)")
    p.add_argument("--no-voice", action="store_true", help="disable microphone voice control")
    p.add_argument("--simulate-voice", metavar="TEXT", default=None,
                   help="feed TEXT as if it were a spoken command (pipeline test)")
    p.add_argument("--mic-device", type=int, default=None, help="force a sounddevice input index")
    p.add_argument("--instance", default=None,
                   help="run a second copy under its own single-instance name (testing)")
    p.add_argument("--log-file", default=None, help="write the log to this file instead of jarvis.log")
    p.add_argument("--simulate-primary-fail", action="store_true",
                   help="break the primary API routes to exercise the Kilo fallback (testing)")
    p.add_argument("--status", action="store_true", help="print detection state and exit")
    args = p.parse_args(argv)
    if args.log_file:
        logging.basicConfig(filename=args.log_file, level=logging.INFO, force=True,
                            format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")

    if args.mic_device is not None:
        cfg = load_config()
        cfg["mic_device"] = args.mic_device
        save_config(cfg)


    if args.simulate:
        watcher_mod.skydive_mic_active = lambda: True
        watcher_mod.skydive_running = lambda: False
    if args.simulate_away:
        winutil.idle_seconds = lambda: 3600.0
    if args.status:
        d = watcher_mod.detect()
        print(f"listening={d['listening']} skydive_running={d['running']} "
              f"idle={d['idle']:.0f}s skydive_pids={winutil.find_pids('skydive.exe')}")
        try:
            from . import listener as listener_mod
            mic = listener_mod.pick_microphone(lambda m: None)
            print("mic:", mic)
        except Exception as exc:
            print("mic: unavailable:", exc)
        return 0
    if args.speak_exit:
        s = voice.Speaker()
        s.say(args.speak_exit)
        while not s._q.empty() or s.speaking:
            time.sleep(0.1)
        time.sleep(0.3)
        return 0

    handle = winutil.single_instance(
        "JarvisSkydiveCompanion" + (":" + args.instance if args.instance else ""))
    if handle is None:
        log("another Jarvis is already running; exiting")
        print("another Jarvis is already running")
        return 0
    app = JarvisApp(args)
    app.mutex = handle
    app.run_generic()
    return 0
