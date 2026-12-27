"""Always-on voice control: microphone -> Vosk (local) -> wake word -> command.

The microphone on this machine only yields audio through the WDM-KS (kernel
streaming) path, so the device is auto-probed at startup instead of trusting
the system default.
"""
import json
import queue
import re
import threading
import time

import numpy as np
import sounddevice as sd

try:
    from vosk import Model, KaldiRecognizer, SetLogLevel
except Exception:  # vosk missing -> voice control simply disabled
    Model = None
    KaldiRecognizer = None

ROOT_TARGET_RATE = 16000

WAKE_RE = re.compile(
    # low mic level makes Vosk drop the first syllable: "贾维斯" -> "维斯", so the
    # leading character is optional (2-char tail "维斯/为师" still counts as wake)
    r"(?:贾|假|加|嘉|佳|家|瓦)?(?:维|为|伟|威|微|唯|围|纬|雷)(?:斯|师|思|丝|司|士|死|肆|四)"
    r"|贾维|假维|贾伟|贾威|小贾|阿维|贾伟斯|扎维斯"
    r"|jarvis|javis|jarvi|jarv|jervis",
    re.IGNORECASE,
)

# partial text worth showing in the log when it did NOT match the wake word
_NEAR_RE = re.compile(r"[贾假加嘉佳瓦维为伟威微唯雷]")

# short, unambiguous commands we answer the moment they appear in a partial
# (no need to wait for the end-of-utterance silence)
EARLY_PHRASES = ("现在几点", "今天几号", "星期几", "桌面有什么", "桌面几个文件", "内存还剩多少")

STOP_WORDS = {"安静", "别说了", "停止", "闭嘴", "停", "安静点", "不要说了", "stop", "quiet", "shutup"}


def select_model_dir(models_root):
    """Prefer the large Chinese model (accurate) over the small one (fallback)."""
    from pathlib import Path
    root = Path(models_root)
    for name in ("vosk-model-cn-0.22", "vosk-model-small-cn-0.22"):
        d = root / name
        if d.exists():
            return d
    dirs = sorted(p for p in root.glob("vosk-model*") if p.is_dir())
    return dirs[0] if dirs else None


def compact(text):
    return re.sub(r"[\s,，。.!?！？、;；:：]+", "", text or "")


def strip_wake(text):
    """Return the text with the wake word (and leading punctuation) removed."""
    t = text or ""
    m = WAKE_RE.search(compact(t))
    if not m:
        return t.strip(" ，,。.！!？?、")
    # walk the original string, skipping characters that belong to the wake span
    # (works because compact() only removed punctuation/space)
    chars = [c for c in t if c not in " \t\r\n,，。.!?！？、;；:："]
    suffix = "".join(chars[m.end():])
    # rebuild with spaces removed: Vosk output is space-separated Chinese tokens
    return suffix.strip()


def pick_microphone(log=print, prefer_name="usb microphone"):
    """Pick a device that actually delivers audio; prefer the USB mic on WDM-KS."""
    try:
        devices = sd.query_devices()
        hostapis = sd.query_hostapis()
    except Exception as exc:
        log(f"[voice-in] cannot query audio devices: {exc}")
        return None
    cands = []
    for idx, d in enumerate(devices):
        if d["max_input_channels"] <= 0:
            continue
        api = hostapis[d["hostapi"]]["name"]
        name = d["name"].lower()
        score = 0
        if "wdm-ks" in api.lower():
            score += 10
        if prefer_name in name:
            score += 20
        if "realtek" in name or "stereo" in name or "line" in name or "主声音" in name or "mapper" in name or "microsoft" in name:
            score -= 15
        cands.append((score, idx, api, d))
    cands.sort(key=lambda t: -t[0])
    for _score, idx, api, d in cands:
        sr = int(d["default_samplerate"] or 16000)
        n = {"c": 0}
        done = threading.Event()

        def cb(indata, frames, t, status):
            n["c"] += 1
            if n["c"] >= 3:
                done.set()

        try:
            with sd.InputStream(device=idx, channels=1, samplerate=sr, dtype="int16",
                                callback=cb, blocksize=max(256, sr // 50)):
                done.wait(0.6)
        except Exception:
            continue
        if n["c"] > 0:
            log(f"[voice-in] microphone #{idx} {d['name']} ({api}, {sr} Hz)")
            return {"index": idx, "name": d["name"], "api": api, "samplerate": sr}
    log("[voice-in] no microphone delivers audio")
    return None


def to16k(block, sr):
    """int16 mono block at sr -> float array resampled to 16 kHz (int16)."""
    a = np.frombuffer(block, dtype=np.int16).astype(np.float32)
    if sr == ROOT_TARGET_RATE:
        return a.astype(np.int16).tobytes()
    if sr % ROOT_TARGET_RATE == 0:
        k = sr // ROOT_TARGET_RATE
        a = a[: len(a) // k * k].reshape(-1, k).mean(axis=1)
        return a.astype(np.int16).tobytes()
    n = int(len(a) * ROOT_TARGET_RATE / sr)
    if n <= 0:
        return b""
    x_old = np.arange(len(a)) / sr
    x_new = np.arange(n) / ROOT_TARGET_RATE
    a = np.interp(x_new, x_old, a)
    return a.astype(np.int16).tobytes()


class MicFrontEnd:
    """麦克风灵敏度前端：先压掉稳态本底噪声，再自动增益，喂给 Vosk 前把小声抬高。

    小声说话时 Vosk 的输出会掉内容甚至什么都不出（日志里 `heard` 都没一条）：
    实测（TTS 人声按 dBFS 衰减 + 真实房间本底噪声 -38 dBFS）原始流到 -42 dBFS 就丢了
    「贾维斯」，而本前端在 -48 dBFS（比本底噪声还低 10 dB）仍能听到唤醒词。

    两段：
    * 谱减降噪：320 点 FFT（20 ms 帧 / 10 ms 跳）、sqrt-hann 窗做 OLA（hop=N/2 严格可
      重构）；逐频点 Wiener 增益 1 - over*噪声/P，限幅到 [gfloor, 1]，时间/频率平滑；
      噪声谱只在"像噪声"的帧里慢慢更新（累计能量比 < 1.6）。
    * 自动增益：按 20 ms 块 RMS 追 target（满量程比例），上限 max_gain，正常音量增益
      保持 1.0 不动；低于 floor 的静音不放大。增益在块内线性斜坡，避免台阶声。

    只在监听线程里用；process() 吃 16 kHz int16 字节，返回近似等长字节（固定滞后 10 ms）。
    """

    N = 320
    HOP = N // 2

    def __init__(self, denoise=True, target=0.09, max_gain=20.0, floor=0.0008,
                 attack=0.5, release=0.06, over=1.0, gfloor=0.3):
        self.denoise = bool(denoise)
        self.target = float(target)
        self.max_gain = float(max_gain)
        self.floor = float(floor)
        self.attack = float(attack)
        self.release = float(release)
        self.over = float(over)
        self.gfloor = float(gfloor)
        self.gain = 1.0
        self._win = np.sqrt(np.hanning(self.N).astype(np.float32))
        self._noise = None
        self._nframes = 0
        self._g_smooth = np.ones(self.N // 2 + 1, np.float32)
        self._acc = np.zeros(self.N, np.float32)
        self._inbuf = np.zeros(0, np.float32)

    # --- 降噪（逐帧频谱增益） -------------------------------------------
    def _frame_gain(self, P):
        if self._noise is None:
            self._noise = P.copy()
            self._nframes = 1
            return None
        ratio = float(P.sum() / (self._noise.sum() + 1e-12))
        if self._nframes < 3:
            self._noise = 0.7 * self._noise + 0.3 * P
            self._nframes += 1
        elif ratio < 1.6:
            self._noise = 0.95 * self._noise + 0.05 * P
        g = np.clip(1.0 - self.over * self._noise / (P + 1e-12), self.gfloor, 1.0).astype(np.float32)
        gf = g.copy()
        gf[1:-1] = (g[:-2] + g[1:-1] + g[2:]) / 3.0
        self._g_smooth = 0.5 * self._g_smooth + 0.5 * gf
        return self._g_smooth

    def _agc(self, y):
        rms = float(np.sqrt(np.mean(y * y)) + 1e-9)
        want = 1.0 if rms < self.floor else min(self.max_gain, max(1.0, self.target / rms))
        prev = self.gain
        k = self.attack if want > prev else self.release
        self.gain = prev + (want - prev) * k
        if max(prev, self.gain) < 1.01:
            return y
        ramp = np.linspace(prev, self.gain, len(y), dtype=np.float32)
        return y * ramp

    def process(self, data):
        """16 kHz int16 bytes -> processed bytes (same stream, ~10 ms latency)."""
        if not data:
            return data
        x = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
        self._inbuf = np.concatenate([self._inbuf, x])
        outs = []
        while len(self._inbuf) >= self.N:
            fr = self._inbuf[:self.N]
            self._inbuf = self._inbuf[self.HOP:]
            if self.denoise:
                X = np.fft.rfft(fr * self._win)
                P = (X.real ** 2 + X.imag ** 2).astype(np.float32)
                g = self._frame_gain(P)
                if g is not None:
                    X = X * g
                y = np.fft.irfft(X, self.N).astype(np.float32) * self._win
            else:
                y = fr * self._win * self._win
            y = self._agc(y)
            self._acc += y
            outs.append(self._acc[:self.HOP].copy())
            self._acc = np.concatenate([self._acc[self.HOP:], np.zeros(self.HOP, np.float32)])
        if not outs:
            return b""
        y = np.clip(np.concatenate(outs), -1.0, 1.0)
        return (y * 32767.0).astype(np.int16).tobytes()


class Listener(threading.Thread):
    """Streams the microphone into Vosk and emits wake / command callbacks."""

    def __init__(self, model_dir, wake_words, on_wake, on_command, on_timeout=None,
                 is_muted=None, is_paused=None, device_index=None, log=print,
                 auto_gain=True, agc_target=0.09, agc_max=20.0, denoise=True):
        super().__init__(daemon=True, name="jarvis-listener")
        self.model_dir = str(model_dir)
        self.wake_words = wake_words or []
        self.on_wake = on_wake
        self.on_command = on_command
        self.on_timeout = on_timeout or (lambda: None)
        self.is_muted = is_muted or (lambda: False)
        self.is_paused = is_paused or (lambda: False)
        self.device_index = device_index
        self.log = log
        self._agc = (MicFrontEnd(target=agc_target, max_gain=agc_max, denoise=denoise)
                     if (auto_gain or denoise) else None)
        self._last_gain_log = 0.0

        self._stop = threading.Event()
        self._q = queue.Queue(maxsize=200)
        self._state = "idle"            # idle | armed | command
        self._deadline = 0.0
        self._was_muted = False
        self._device = None
        self._model = None
        self.ready = False

    # --- public controls (called from other threads) ----------------------
    def set_sensitivity(self, level):
        """麦克风灵敏度 0..100（越大越能听到小声）：直接改 AGC 上限，立刻生效。"""
        try:
            lv = max(0.0, min(100.0, float(level)))
        except Exception:
            return
        max_gain = 2.0 + lv * 0.38  # 0 → 2x, 50 → 21x, 100 → 40x
        if self._agc is not None:
            self._agc.max_gain = max_gain
        self.log(f"[voice-in] mic sensitivity {lv:.0f}% -> max gain x{max_gain:.1f}")

    def command_window(self, seconds=10.0):
        """Treat the next utterance as a command without needing the wake word."""
        self._state = "command"
        self._deadline = time.monotonic() + seconds

    def cancel_window(self):
        if self._state == "command":
            self._state = "idle"

    def stop(self):
        self._stop.set()

    # --- thread -----------------------------------------------------------
    def run(self):
        if Model is None:
            self.log("[voice-in] vosk is not installed; voice control off")
            return
        try:
            SetLogLevel(-1)
            self._model = Model(self.model_dir)
        except Exception as exc:
            self.log(f"[voice-in] cannot load model {self.model_dir}: {exc}")
            return
        self._device = self._resolve_device()
        if not self._device:
            return
        self.ready = True
        sr = self._device["samplerate"]

        def cb(indata, frames, t, status):
            try:
                self._q.put_nowait(bytes(indata))
            except queue.Full:
                pass

        try:
            with sd.InputStream(device=self._device["index"], channels=1, samplerate=sr,
                                dtype="int16", callback=cb, blocksize=max(256, sr // 50)):
                self.log("[voice-in] listening")
                rec = KaldiRecognizer(self._model, ROOT_TARGET_RATE)
                self._rec = rec
                while not self._stop.is_set():
                    try:
                        block = self._q.get(timeout=0.2)
                    except queue.Empty:
                        block = None
                    if block is not None:
                        self._feed(rec, to16k(block, sr))
                    self._check_deadline()
        except Exception as exc:
            self.log(f"[voice-in] stream error: {exc}")
        finally:
            self.log("[voice-in] stopped")

    def _resolve_device(self):
        override = self.device_index
        if override is not None:
            try:
                d = sd.query_devices(override)
                return {"index": override, "name": d["name"], "api": "",
                        "samplerate": int(d["default_samplerate"] or 48000)}
            except Exception as exc:
                self.log(f"[voice-in] bad mic index {override}: {exc}")
        return pick_microphone(self.log)

    def _feed(self, rec, data):
        if not data:
            return
        if self.is_paused() or self.is_muted():
            if not self._was_muted:
                self._was_muted = True
                try:
                    rec.Reset()
                except Exception:
                    pass
                self._state = "idle" if self._state == "armed" else self._state
            return
        if self._was_muted:
            self._was_muted = False
            try:
                rec.Reset()
            except Exception:
                pass

        if self._agc is not None:
            data = self._agc.process(data)
            g = self._agc.gain
            if g >= 2.0:
                # 只在增益档位变化、且间隔 >= 30 秒时记一行，免得刷日志
                bucket = int(round(g * 2))
                now = time.monotonic()
                if bucket != getattr(self, "_gain_bucket", 0) and now - self._last_gain_log >= 30.0:
                    self._last_gain_log = now
                    self._gain_bucket = bucket
                    self.log(f"[voice-in] mic boost x{g:.1f} (输入音量偏低)")

        try:
            final = rec.AcceptWaveform(data)
        except Exception as exc:
            self.log(f"[voice-in] recognizer error: {exc}")
            return
        if final:
            text = json.loads(rec.Result()).get("text", "").strip()
            if text:
                self._on_final(text)
        else:
            part = json.loads(rec.PartialResult()).get("partial", "")
            if part:
                self._on_partial(part)

    def _wake_pos(self, text):
        compacted = compact(text)
        m = WAKE_RE.search(compacted)
        if m:
            return True, compacted
        for w in self.wake_words:
            w = compact(w)
            if w and w.lower() in compacted.lower():
                return True, compacted
        return False, compacted

    def _on_partial(self, part):
        if self._state in ("armed", "command"):
            compacted = compact(part)
            for phrase in EARLY_PHRASES:
                if compacted.endswith(phrase):
                    self.log(f"[voice-in] early dispatch: {phrase}")
                    rec = getattr(self, "_rec", None)
                    if rec is not None:
                        try:
                            rec.Reset()  # swallow this utterance's final: no double dispatch
                        except Exception:
                            pass
                    self._dispatch(phrase)
                    return
        if self._state == "idle":
            hit, _ = self._wake_pos(part)
            if hit:
                self._state = "armed"
                self._deadline = time.monotonic() + 1.5
                self.log(f"[voice-in] wake (partial): {part}")
            elif _NEAR_RE.search(part):
                now = time.monotonic()
                if now - getattr(self, "_last_near_log", 0) >= 2.5:
                    self._last_near_log = now
                    self.log(f"[voice-in] near wake? partial: {part}")

    def _on_final(self, text):
        hit, _ = self._wake_pos(text)
        if self._state == "idle":
            if not hit:
                if len(compact(text)) >= 2:
                    now = time.monotonic()
                    if now - getattr(self, "_last_heard_log", 0) >= 2.0:
                        self._last_heard_log = now
                        self.log(f"[voice-in] heard (no wake): {text}")
                return
            self.log(f"[voice-in] wake (final): {text}")
            self._finish_utterance(hit, text)
            return
        self._finish_utterance(hit, text)

    def _finish_utterance(self, hit, text):
        """End of an utterance while armed or inside a command window."""
        rest = (strip_wake(text) if hit else text).strip()
        if len(rest) >= 2:
            self._dispatch(rest)
            return
        if hit:
            # the user only said the wake word: answer and wait for the command
            self._state = "command"
            self._deadline = time.monotonic() + 10.0
            self.log("[voice-in] wake only")
            self.on_wake()
        else:
            self._state = "idle"

    def _dispatch(self, rest):
        self._state = "idle"
        self.log(f"[voice-in] command: {rest}")
        try:
            self.on_command(rest)
        except Exception as exc:
            self.log(f"[voice-in] handler error: {exc}")

    def _check_deadline(self):
        if self._state in ("armed", "command") and self._deadline:
            if time.monotonic() > self._deadline:
                prev = self._state
                self._state = "idle"
                self._deadline = 0.0
                if prev == "armed":
                    # user said only the wake word; Vosk never emitted a final
                    self._state = "command"
                    self._deadline = time.monotonic() + 10.0
                    self.log("[voice-in] wake (silence)")
                    try:
                        self.on_wake()
                    except Exception:
                        pass
                else:
                    self.log("[voice-in] command window closed (no speech)")
                    try:
                        self.on_timeout()
                    except Exception:
                        pass
