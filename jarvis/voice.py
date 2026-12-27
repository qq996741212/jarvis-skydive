"""Local Jarvis voice engine: edge-tts (neural voices) + ffmpeg + winsound.

English replies use a composed British male voice; replies in Chinese are read
by a calm Mandarin male voice (auto-detected per line).
"""
import asyncio
import ctypes
import hashlib
import json
import queue
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import edge_tts

winmm = ctypes.windll.winmm


def mci(cmd):
    """Send one MCI string command; returns the reply text ('' when none)."""
    buf = ctypes.create_unicode_buffer(512)
    rc = winmm.mciSendStringW(cmd, buf, 512, None)
    if rc:
        err = ctypes.create_unicode_buffer(256)
        winmm.mciGetErrorStringW(rc, err, 256)
        raise RuntimeError(f"mci '{cmd}' failed: {err.value}")
    return buf.value

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "cache"
CACHE.mkdir(exist_ok=True)

VOICES_EN = {
    "Ryan · calm male": "en-GB-RyanNeural",
    "Thomas · formal male": "en-GB-ThomasNeural",
    "Sonia · female": "en-GB-SoniaNeural",
    "Libby · female": "en-GB-LibbyNeural",
}
VOICES_ZH = {
    "云扬 · 沉稳男声": "zh-CN-YunyangNeural",
    "云希 · 年轻男声": "zh-CN-YunxiNeural",
    "晓晓 · 女声": "zh-CN-XiaoxiaoNeural",
    "云健 · 有力男声": "zh-CN-YunjianNeural",
}

_FALLBACK_FFMPEG = Path(
    r"C:\Users\li\AppData\Local\hermes\tools\ffmpeg-9.0.1-win32-x64\bin\ffmpeg.exe")

CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")


def is_chinese(text):
    letters = [c for c in text if c.isalpha() or CJK_RE.match(c)]
    if not letters:
        return False
    cjk = sum(1 for c in letters if CJK_RE.match(c))
    return cjk / len(letters) > 0.3


def find_ffmpeg():
    for cand in (shutil.which("ffmpeg"), str(_FALLBACK_FFMPEG)):
        if cand and Path(cand).exists():
            return cand
    raise RuntimeError("ffmpeg not found (needed to turn edge-tts mp3 into wav)")


FFMPEG = find_ffmpeg()


def speechify(text):
    """Turn a chat-style reply into something worth hearing."""
    text = text.strip()
    text = re.sub(r"```.*?```", " 代码我已经放在屏幕上了，先生。 ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(?m)^\s*#{1,6}\s*", "", text)
    text = re.sub(r"(?m)^\s*[-*+]\s+", "", text)
    text = re.sub(r"[*_>|]", " ", text)
    text = re.sub(r"https?://\S+", " 链接 ", text)
    text = re.sub(r"[A-Za-z]:\\[^\s,;)\"']+", " 文件路径 ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > 800:
        cut = text[:800]
        text = cut[:cut.rfind(" ")] + " 剩下的内容在屏幕上。"
    return text


async def _synth(text, voice, rate, out_path):
    comm = edge_tts.Communicate(text, voice, rate=rate)
    await comm.save(str(out_path))


class Speaker:
    """Serialised speech queue with stop / replay support."""

    def __init__(self, voice_en="en-GB-RyanNeural", voice_zh="zh-CN-YunyangNeural",
                 rate="-4%", on_state=None, log=print, volume=1.0, boost_db=8.0,
                 duck_others=True, duck_level=0.22):
        self.voice_en = voice_en
        self.voice_zh = voice_zh
        self.rate = rate
        self.boost_db = float(boost_db or 0.0)   # TTS 原始输出偏轻（mean -27 dB），统一抬 +8 dB
        # 有音乐/视频在放时把别人的音量压下去，让贾维斯的声音「置顶」
        self.duck_others = bool(duck_others)
        try:
            self.duck_level = max(0.0, min(1.0, float(duck_level)))
        except Exception:
            self.duck_level = 0.22
        self._ducked = {}          # pid -> 原音量
        self._listen_hold = False
        # 播报音量 0..1（只影响 Jarvis 自己的播放，不动系统音量）；mp3 走 MCI setaudio，
        # 老缓存里的 wav 由 ffmpeg 另存一份压低过的副本。
        try:
            self.volume = max(0.0, min(1.0, float(volume)))
        except Exception:
            self.volume = 1.0
        # on_state(speaking: bool, waiting: int) is called from worker threads
        self.on_state = on_state or (lambda speaking, waiting: None)
        self.log = log
        self._q = queue.Queue()
        self._gen = 0
        self._last = None
        self._busy = False
        self._mci_lock = threading.Lock()
        self._device_open = False
        self._open_kind = None
        self._worker = threading.Thread(target=self._run, daemon=True, name="jarvis-voice")
        self._worker.start()
        # 上次播报中途被杀留下的压音量状态，起来就还原
        threading.Thread(target=self._unduck, daemon=True, name="jarvis-unduck").start()

    # --- public API -------------------------------------------------------
    def voice_for(self, text):
        return self.voice_zh if is_chinese(text) else self.voice_en

    def set_volume(self, v):
        """0..1；正在播的那句立刻跟着变，不用等下一句。"""
        try:
            self.volume = max(0.0, min(1.0, float(v)))
        except Exception:
            return
        with self._mci_lock:
            if self._device_open and self._open_kind == "mpegvideo":
                try:
                    mci(f"setaudio jarvis volume to {int(self.volume * 1000)}")
                except Exception as exc:
                    self.log(f"[voice] setaudio failed: {exc}")
            # waveaudio（老缓存）没法中途改音量：下一句会按新音量重放

    def say(self, text, interrupt=False):
        clean = speechify(text)
        if not clean:
            return
        if interrupt:
            self.stop()
        self._last = clean
        self._q.put((self._gen, clean))
        if self._busy:
            self._notify()  # queue count changed while already speaking

    def replay(self):
        if self._last:
            self._q.put((self._gen, self._last))
            if self._busy:
                self._notify()

    def stop(self):
        self._gen += 1
        dropped = self._q.qsize()
        while not self._q.empty():
            try:
                self._q.get_nowait()
            except queue.Empty:
                break
        with self._mci_lock:
            if self._device_open:
                try:
                    mci("stop jarvis")
                    mci("close jarvis")
                except Exception:
                    pass
                self._device_open = False
        self._unduck()
        if dropped:
            self.log(f"[voice] stopped; dropped {dropped} waiting")
        self._busy = False
        self._notify()

    def prewarm(self, texts):
        """Render audio now so the first greeting plays instantly (no network wait)."""
        def work():
            for t in texts:
                clean = speechify(t)
                if not clean:
                    continue
                try:
                    self._render(clean)
                except Exception as exc:
                    self.log(f"[voice] prewarm failed: {exc}")
        threading.Thread(target=work, daemon=True, name="jarvis-prewarm").start()

    @property
    def speaking(self):
        return self._busy

    @property
    def waiting(self):
        return self._q.qsize()

    # --- internals --------------------------------------------------------
    def _notify(self):
        try:
            self.on_state(self._busy, self._q.qsize())
        except Exception:
            pass

    def _run(self):
        while True:
            gen, text = self._q.get()
            if gen != self._gen:
                self._notify()
                continue
            self._busy = True
            self._notify()
            try:
                wav = self._render(text)
                if gen == self._gen:
                    self._play(wav, gen)
            except Exception as exc:  # keep the companion alive
                self.log(f"[voice] speech failed: {exc}")
            finally:
                # stay "busy" while more sentences are queued: no idle flicker between
                # streamed sentences, and the follow-up window only opens when all is spoken
                if gen == self._gen and self._q.empty():
                    if not self._listen_hold:
                        self._unduck()   # 都说完了、也没在听指令，把别人的音量放回去
                    self._busy = False
                    self._notify()

    # --- 声音置顶：播报时把别人的音量压下去（音乐/视频），播完还原 -----------
    def _com(self):
        """worker 线程没有 COM 初始化，pycaw 会报「尚未调用 CoInitialize」。"""
        try:
            import comtypes
            comtypes.CoInitialize()
        except Exception:
            pass

    def _sessions(self):
        self._com()
        try:
            from pycaw.pycaw import AudioUtilities
        except Exception:
            return []
        out = []
        for s in AudioUtilities.GetAllSessions():
            try:
                if not s.Process:
                    continue
                name = (s.Process.name() or "").lower()
                if "python" in name:          # 自己（MCI 走 python.exe 的会话音轨）
                    continue
                out.append((s, name))
            except Exception:
                continue
        return out

    _DUCK_FILE = CACHE / "duck_state.json"

    def _duck_save(self):
        try:
            self._DUCK_FILE.write_text(json.dumps(self._ducked), encoding="utf-8")
        except Exception:
            pass

    def _duck_load(self):
        try:
            raw = json.loads(self._DUCK_FILE.read_text(encoding="utf-8"))
            return {int(k): float(v) for k, v in raw.items()}   # JSON 键是字符串，要转回 int
        except Exception:
            return {}

    def _duck(self):
        if not self.duck_others or self._ducked:
            return
        try:
            for s, name in self._sessions():
                try:
                    if s.State != 1:          # 只在真在出声的会话上动手
                        continue
                    sv = s.SimpleAudioVolume
                    cur = float(sv.GetMasterVolume())
                    if cur <= self.duck_level + 0.01:
                        continue
                    sv.SetMasterVolume(self.duck_level, None)
                    self._ducked[s.ProcessId] = cur
                except Exception:
                    continue
            if self._ducked:
                self._duck_save()        # 万一播到一半被杀，下次启动能还原
                self.log(f"[voice] ducked {len(self._ducked)} session(s) to {int(self.duck_level * 100)}%")
        except Exception as exc:
            self.log(f"[voice] duck failed: {exc}")

    def _unduck(self):
        if not self._ducked:
            self._ducked = self._duck_load()   # 上次没还原的残留
        if not self._ducked:
            return
        try:
            for s, name in self._sessions():
                try:
                    old = self._ducked.get(s.ProcessId)
                    if old is not None:
                        s.SimpleAudioVolume.SetMasterVolume(float(old), None)
                except Exception:
                    continue
            self.log(f"[voice] restored {len(self._ducked)} session(s)")
        except Exception as exc:
            self.log(f"[voice] unduck failed: {exc}")
        self._ducked = {}
        try:
            self._DUCK_FILE.unlink()
        except Exception:
            pass

    def begin_listen(self):
        """开始听指令：也把音乐/视频压低（不然识别会被盖）。"""
        self._listen_hold = True
        if not self._busy:
            self._duck()

    def end_listen(self):
        self._listen_hold = False
        if not self._busy and self._q.empty():
            self._unduck()

    def _play(self, wav, gen):
        self._duck()                     # 开口前先把音乐/视频压下去
        with self._mci_lock:
            try:
                mci("close jarvis")
            except Exception:
                pass
            kind = "mpegvideo" if str(wav).lower().endswith(".mp3") else "waveaudio"
            vol = float(self.volume)
            path = self._boost(wav)
            if kind == "waveaudio" and vol < 0.999:
                path = self._scaled_wav(path, vol)
            mci(f'open "{path}" type {kind} alias jarvis')
            self._device_open = True
            self._open_kind = kind
            if kind == "mpegvideo" and vol < 0.999:
                try:
                    mci(f"setaudio jarvis volume to {int(vol * 1000)}")
                except Exception as exc:
                    self.log(f"[voice] setaudio failed: {exc}")
            mci("play jarvis")
        try:
            while True:
                time.sleep(0.05)
                if gen != self._gen:
                    break
                with self._mci_lock:
                    mode = mci("status jarvis mode").strip().lower()
                if mode != "playing":
                    break
        finally:
            with self._mci_lock:
                try:
                    mci("stop jarvis")
                    mci("close jarvis")
                except Exception:
                    pass
                self._device_open = False

    def _scaled_wav(self, wav, vol):
        """wav 播放没法用 MCI setaudio，用 ffmpeg 另存一份压低音量的副本（按音量缓存）。"""
        p = Path(wav)
        out = CACHE / f"{p.stem}-v{int(round(vol * 100))}.wav"
        if out.exists() and out.stat().st_size > 1000:
            return out
        try:
            subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", str(p),
                            "-filter:a", f"volume={vol:.3f}", str(out)], check=True)
            return out
        except Exception as exc:
            self.log(f"[voice] volume scale failed: {exc}")
            return p

    def _boost(self, path):
        """把 TTS 原始音频抬 loudness：ffmpeg volume + alimiter（限幅防削波），按 dB 缓存。"""
        db = self.boost_db
        if db <= 0.05:
            return path
        p = Path(path)
        out = CACHE / f"{p.stem}-b{int(round(db))}{p.suffix}"
        if out.exists() and out.stat().st_size > 1000:
            return out
        try:
            subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", str(p),
                            "-af", f"volume={db:.1f}dB,alimiter=limit=0.95",
                            str(out)], check=True)
            return out
        except Exception as exc:
            self.log(f"[voice] boost failed: {exc}")
            return p

    def _render(self, text):
        """edge-tts mp3 straight to MCI: no ffmpeg pass (was ~0.1-0.3 s per new sentence)."""
        voice = self.voice_for(text)
        key = hashlib.sha1(f"{voice}|{self.rate}|{text}".encode()).hexdigest()[:20]
        mp3 = CACHE / f"{key}.mp3"
        if mp3.exists() and mp3.stat().st_size > 1000:
            return mp3
        wav = CACHE / f"{key}.wav"  # older cache entries stay usable
        if wav.exists() and wav.stat().st_size > 1000:
            return wav
        last = None
        for _ in range(2):
            try:
                asyncio.run(_synth(text, voice, self.rate, mp3))
                last = None
                break
            except Exception as exc:
                last = exc
        if last:
            raise last
        return mp3
