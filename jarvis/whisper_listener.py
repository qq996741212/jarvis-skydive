"""Whisper (faster-whisper) 版语音监听：替代 Vosk，方言/口音普通话准确得多。

外部接口和 Listener 一模一样（on_wake / on_command / on_timeout / command_window /
cancel_window / set_sensitivity / stop ），app.py 里按 config 的 asr_engine 选用。

做法：麦克风 → MicFrontEnd（降噪+自动增益）→ 能量 VAD 切句 → faster-whisper 识别 →
     WAKE_RE 找唤醒词 → 有剩下的话就当指令派发。
"""
import os
import queue
import threading
import time

import numpy as np
import sounddevice as sd

from . import listener as _L


def _setup_cuda_dlls():
    """pip 装的 nvidia-cublas-cu12 / nvidia-cudnn-cu12 把 dll 放在
    site-packages/nvidia/*/bin，ctranslate2 找不到——把它们加进 DLL 搜索路径。"""
    try:
        import site
        roots = list(site.getsitepackages() or [])
        if site.getusersitepackages():
            roots.append(site.getusersitepackages())
        for r in roots:
            nv = os.path.join(r, "nvidia")
            if not os.path.isdir(nv):
                continue
            for sub in os.listdir(nv):
                for leaf in ("bin", "lib"):
                    d = os.path.join(nv, sub, leaf)
                    if os.path.isdir(d):
                        try:
                            os.add_dll_directory(d)
                        except Exception:
                            pass
                        os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
    except Exception:
        pass


try:
    from opencc import OpenCC
    _T2S = OpenCC("t2s")
except Exception:
    _T2S = None


def to_simplified(text):
    if _T2S is None or not text:
        return text or ""
    try:
        return _T2S.convert(text)
    except Exception:
        return text


DEFAULT_PROMPT = (
    "贾维斯、小贾。常用指令：现在几点、今天几号、打开记事本、打开音乐、打开抖音、打开微信、"
    "打开UU远程、桌面有什么、看看屏幕上有什么、把系统音量调到、查一下天气、讲个笑话。"
)


def _looks_hallucinated(text):
    """whisper 在纯音乐/噪声上会说「提前提前提前…」这种复读，直接判废。"""
    t = (text or "").replace(" ", "")
    if len(t) < 8:
        return False
    for n in (2, 3, 4):
        for i in range(0, max(0, len(t) - n * 4 + 1)):
            sub = t[i:i + n]
            if sub * 4 in t:
                return True
    return False


class WhisperListener(threading.Thread):
    """麦克风 → VAD 切句 → faster-whisper 识别 → 唤醒词 / 指令。"""

    def __init__(self, wake_words, on_wake, on_command, on_timeout=None,
                 is_muted=None, is_paused=None, device_index=None, log=print,
                 auto_gain=True, agc_target=0.09, agc_max=20.0, denoise=True,
                 model_name="small", device="cuda", compute_type="float16",
                 download_root=None, prompt=None, workers=1):
        super().__init__(daemon=True, name="jarvis-whisper-listener")
        self.wake_words = wake_words or []
        self.on_wake = on_wake
        self.on_command = on_command
        self.on_timeout = on_timeout or (lambda: None)
        self.is_muted = is_muted or (lambda: False)
        self.is_paused = is_paused or (lambda: False)
        self.device_index = device_index
        self.log = log
        self.model_name = model_name or "small"
        self.device = device or "cuda"
        self.compute_type = compute_type or "float16"
        self.download_root = download_root
        self.prompt = prompt if prompt is not None else DEFAULT_PROMPT

        self._agc = (_L.MicFrontEnd(target=agc_target, max_gain=agc_max, denoise=denoise)
                     if (auto_gain or denoise) else None)
        self._last_gain_log = 0.0

        self._stop = threading.Event()
        self._q = queue.Queue(maxsize=400)
        self._state = "idle"            # idle | command
        self._deadline = 0.0
        self._device = None
        self._model = None
        self.ready = False

        # VAD 状态
        self._buf = []                  # 当前这句的 16k int16 块（float32）
        self._speaking = False
        self._silence = 0.0
        self._noise = 0.004
        self._speech_start = 0.0
        # Silero VAD（人声检测，抗音乐/环境噪声）
        self._vad = None
        self._vad_ctx = np.zeros(64, dtype=np.float32)
        self._vad_h = np.zeros((1, 1, 128), dtype=np.float32)
        self._vad_c = np.zeros((1, 1, 128), dtype=np.float32)
        self._pend = None
        self._pre = []

    # --- public controls ---------------------------------------------------
    def set_sensitivity(self, level):
        try:
            lv = max(0.0, min(100.0, float(level)))
        except Exception:
            return
        max_gain = 2.0 + lv * 0.38
        if self._agc is not None:
            self._agc.max_gain = max_gain
        self.log(f"[voice-in] mic sensitivity {lv:.0f}% -> max gain x{max_gain:.1f}")

    def command_window(self, seconds=10.0):
        self._state = "command"
        self._deadline = time.monotonic() + seconds

    def cancel_window(self):
        if self._state == "command":
            self._state = "idle"

    def stop(self):
        self._stop.set()

    # --- thread -----------------------------------------------------------
    def run(self):
        try:
            from faster_whisper import WhisperModel
        except Exception as exc:
            self.log(f"[voice-in] faster-whisper 不可用: {exc}")
            return
        try:
            import logging
            logging.getLogger("faster_whisper").setLevel(logging.WARNING)
        except Exception:
            pass
        if self.device == "cuda":
            _setup_cuda_dlls()
        t0 = time.time()
        try:
            ref = self.model_name
            if self.download_root:
                local = os.path.join(self.download_root, self.model_name)
                if os.path.isfile(os.path.join(local, "model.bin")):
                    ref = local           # 本地模型目录（models/whisper/medium）
            self._model = WhisperModel(ref, device=self.device,
                                       compute_type=self.compute_type,
                                       download_root=self.download_root)
            self.log(f"[voice-in] whisper {self.model_name} on {self.device} "
                     f"loaded in {time.time() - t0:.1f}s")
        except Exception as exc:
            self.log(f"[voice-in] whisper ({self.device}) 加载失败: {exc}；退到 CPU int8")
            try:
                self._model = WhisperModel(self.model_name, device="cpu", compute_type="int8",
                                           download_root=self.download_root)
                self.device = "cpu"
            except Exception as exc2:
                self.log(f"[voice-in] whisper CPU 也失败: {exc2}")
                return

        self._device = _L.pick_microphone(self.log)
        if not self._device:
            return
        try:
            from faster_whisper.vad import get_vad_model
            self._vad = get_vad_model()          # Silero VAD
            self.log("[voice-in] silero vad ready")
        except Exception as exc:
            self.log(f"[voice-in] silero vad 不可用（用能量阈值）: {exc}")
            self._vad = None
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
                while not self._stop.is_set():
                    try:
                        block = self._q.get(timeout=0.2)
                    except queue.Empty:
                        block = None
                    if block is not None:
                        self._feed(_L.to16k(block, sr))
                    self._check_deadline()
        except Exception as exc:
            self.log(f"[voice-in] stream error: {exc}")
        finally:
            self.log("[voice-in] stopped")

    # --- audio → utterances ----------------------------------------------
    def _feed(self, data):
        if not data:
            return
        if self.is_paused() or self.is_muted():
            # 自己在说话/被暂停：丢弃当前片段，别把自己的声音当成指令
            self._buf = []
            self._pre = []
            self._pend = None
            self._speaking = False
            self._silence = 0.0
            self._vad_ctx = np.zeros(64, dtype=np.float32)
            self._vad_h = np.zeros((1, 1, 128), dtype=np.float32)
            self._vad_c = np.zeros((1, 1, 128), dtype=np.float32)
            return
        if self._agc is not None:
            data = self._agc.process(data)
            g = self._agc.gain
            if g >= 2.0:
                bucket = int(round(g * 2))
                now = time.monotonic()
                if bucket != getattr(self, "_gain_bucket", 0) and now - self._last_gain_log >= 30.0:
                    self._last_gain_log = now
                    self._gain_bucket = bucket
                    self.log(f"[voice-in] mic boost x{g:.1f} (输入音量偏低)")

        x = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
        if x.size == 0:
            return
        # 拼成 512 点一帧交给 VAD（Silero 用 32 ms 帧）
        self._pend = np.concatenate([self._pend, x]) if getattr(self, "_pend", None) is not None else x
        while self._pend.size >= 512:
            fr = self._pend[:512]
            self._pend = self._pend[512:]
            self._on_frame(fr)

    def _vad_prob(self, fr):
        """Silero VAD 给这一帧「像不像人声」的概率 0..1；没模型就返回 None。"""
        if self._vad is None:
            return None
        try:
            ctx = self._vad_ctx
            inp = np.concatenate([ctx, fr]).astype(np.float32)[None, :]
            out, self._vad_h, self._vad_c = self._vad.session.run(
                None, {"input": inp, "h": self._vad_h, "c": self._vad_c})
            self._vad_ctx = fr[-64:].copy()
            return float(np.asarray(out).reshape(-1)[0])
        except Exception as exc:
            self._vad_error = exc
            self._vad = None
            return None

    def _on_frame(self, fr):
        prob = self._vad_prob(fr)
        if prob is None:
            rms = float(np.sqrt(np.mean(fr * fr)) + 1e-9)
            is_speech = rms > max(0.008, self._noise * 3.0)
            if not is_speech:
                self._noise = 0.97 * self._noise + 0.03 * rms
        else:
            is_speech = prob > (0.35 if self._speaking else 0.55)
        dur = fr.size / float(_L.ROOT_TARGET_RATE)

        if is_speech:
            if not self._speaking:
                self._speaking = True
                self._buf = list(self._pre)      # 带上说话前的 0.3 秒，别切掉「贾」字
                self._speech_start = time.monotonic()
            self._buf.append(fr)
            self._silence = 0.0
            self._pre = []
        else:
            if self._speaking:
                self._buf.append(fr)
                self._silence += dur
                if self._silence >= 0.6:
                    self._finish()
            else:
                self._pre.append(fr)
                if len(self._pre) > 10:
                    self._pre.pop(0)
        # 单句最长 10 秒，防止一直说不停
        if self._speaking and sum(b.size for b in self._buf) > _L.ROOT_TARGET_RATE * 10:
            self._finish(forced=True)

    def _finish(self, forced=False):
        audio = np.concatenate(self._buf) if self._buf else None
        self._buf = []
        self._pre = []
        self._speaking = False
        self._silence = 0.0
        if audio is None or audio.size < _L.ROOT_TARGET_RATE * 0.3:
            return
        if forced and self._vad is None:
            # 能量 VAD 下 10 秒还不停 = 多半是音乐/视频，把本底抬上去
            rms = float(np.sqrt(np.mean(audio * audio)) + 1e-9)
            self._noise = max(self._noise, 0.85 * rms)
        text = self._transcribe(audio)
        if text:
            self._handle_text(text)

    def _transcribe(self, audio):
        try:
            t0 = time.time()
            segs, _info = self._model.transcribe(
                audio, language="zh", beam_size=1, vad_filter=False,
                condition_on_previous_text=False,
                initial_prompt=self.prompt or None,
                no_speech_threshold=0.6, temperature=0.0)
            text = "".join(s.text for s in segs).strip()
            text = to_simplified(text)
            if text and _looks_hallucinated(text):
                self.log(f"[voice-in] whisper {time.time() - t0:.2f}s: (复读幻觉，丢弃) {text[:40]}")
                return ""
            if text:
                self.log(f"[voice-in] whisper {time.time() - t0:.2f}s: {text}")
            return text
        except Exception as exc:
            self.log(f"[voice-in] whisper error: {exc}")
            return ""

    # --- text → wake / command -------------------------------------------
    def _wake_pos(self, text):
        compacted = _L.compact(text)
        if _L.WAKE_RE.search(compacted):
            return True, compacted
        for w in self.wake_words:
            w = _L.compact(w)
            if w and w.lower() in compacted.lower():
                return True, compacted
        return False, compacted

    def _handle_text(self, text):
        hit, _ = self._wake_pos(text)
        if self._state == "idle":
            if not hit:
                # 听不清的长句多半是背景的音乐/视频，别刷 "heard (no wake)" 日志
                if 2 <= len(_L.compact(text)) <= 24:
                    now = time.monotonic()
                    if now - getattr(self, "_last_heard_log", 0) >= 4.0:
                        self._last_heard_log = now
                        self.log(f"[voice-in] heard (no wake): {text}")
                return
            rest = _L.strip_wake(text).strip()
            if len(_L.compact(rest)) >= 2:
                self._dispatch(rest)
                return
            self._state = "command"
            self._deadline = time.monotonic() + 10.0
            self.log("[voice-in] wake only")
            self.on_wake()
            return
        # 命令窗口内：不用唤醒词
        rest = _L.strip_wake(text).strip() if hit else text.strip()
        if len(_L.compact(rest)) >= 2:
            self._dispatch(rest)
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
        if self._state == "command" and self._deadline and time.monotonic() > self._deadline:
            self._state = "idle"
            self._deadline = 0.0
            self.log("[voice-in] command window closed (no speech)")
            try:
                self.on_timeout()
            except Exception:
                pass
