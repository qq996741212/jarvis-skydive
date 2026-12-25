"""离线回归：小声说话时前端（降噪 + 自动增益）要能把唤醒词救回来。

做法：把 tests/make_wake_wavs.py 生成的 wake_cmd.wav 衰减到 -44 dBFS，混入 -38 dBFS
的白噪声（本机实测房间本底约 -38 dBFS rms），按 20 ms 块走 Listener._feed 同款路径
（MicFrontEnd），对比关闭/开启前端时的结果，并检查输出电平确实被抬高。

实测（2026-12-25，seed=13）：裸流只得「哪 几 种」，开前端后是「贾维斯 现在 几点」。
"""
import json
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from vosk import KaldiRecognizer, Model, SetLogLevel  # noqa: E402

from jarvis import listener  # noqa: E402

MODEL = listener.select_model_dir(ROOT / "models")
WAV = ROOT / "tmp" / "wakewav" / "wake_cmd.wav"
SEED = 13


def load_speech():
    wf = wave.open(str(WAV), "rb")
    assert wf.getframerate() == 16000 and wf.getnchannels() == 1
    return np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0


def mix(db, noise_rms=0.0127, seed=SEED):
    speech = load_speech()
    s = speech * (10 ** (db / 20) / np.sqrt((speech ** 2).mean()))
    lead = 16000
    rng = np.random.default_rng(seed)
    nz = rng.standard_normal(len(s) + 2 * lead).astype(np.float32)
    nz *= noise_rms / np.sqrt((nz ** 2).mean())
    x = nz.copy()
    x[lead:lead + len(s)] += s
    return x


def run(model, x, front):
    """按 20 ms 块处理（同 Listener._feed），返回 (识别文本, 处理后 float 数组或 None)。"""
    rec = KaldiRecognizer(model, 16000)
    fe = listener.MicFrontEnd() if front else None
    data = (np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes()
    texts, out = [], []
    for i in range(0, len(data), 640):
        blk = data[i:i + 640]
        if fe is not None:
            blk = fe.process(blk)
        if not blk:
            continue
        out.append(np.frombuffer(blk, dtype=np.int16).astype(np.float32) / 32768.0)
        if rec.AcceptWaveform(blk):
            t = json.loads(rec.Result()).get("text", "").strip()
            if t:
                texts.append(t)
    t = json.loads(rec.FinalResult()).get("text", "").strip()
    if t:
        texts.append(t)
    y = np.concatenate(out) if out else None
    return " ".join(texts), y


def rms(a):
    return float(np.sqrt(np.mean(a.astype(np.float32) ** 2)))


def main():
    SetLogLevel(-1)
    assert WAV.exists(), "run tests/make_wake_wavs.py first"
    model = Model(str(MODEL))

    x = mix(-44)
    raw, _ = run(model, x, front=False)
    boosted, y = run(model, x, front=True)
    ratio = rms(y) / rms(x)
    print("raw    :", raw)
    print("front  :", boosted)
    print("level boost: %.1fx" % ratio)

    # 小声时裸流听不到唤醒词，开前端后能听到
    assert "贾" not in raw, raw
    assert listener.WAKE_RE.search(listener.compact(boosted)), boosted
    # 前端确实抬了电平（对 -44 dBFS 输入应在数倍以上）
    assert ratio > 3.0, ratio
    print("PASS")


if __name__ == "__main__":
    main()
