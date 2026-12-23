"""Offline state-machine test for the voice listener (no microphone needed).

Feeds pre-recorded/TTS wav files through the real KaldiRecognizer and the
Listener's wake/command logic, so wake detection and command splitting are
verified deterministically.
"""
import json
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jarvis import listener  # noqa: E402
from vosk import KaldiRecognizer, Model, SetLogLevel  # noqa: E402

MODEL = listener.select_model_dir(ROOT / "models")
TMP = ROOT / "tmp" / "wakewav"


def feed_wav(rec, L, path):
    wf = wave.open(str(path), "rb")
    while True:
        data = wf.readframes(4000)
        if not data:
            break
        if rec.AcceptWaveform(data):
            text = json.loads(rec.Result()).get("text", "").strip()
            if text:
                L._on_final(text)
        else:
            part = json.loads(rec.PartialResult()).get("partial", "")
            if part:
                L._on_partial(part)
    final = json.loads(rec.FinalResult()).get("text", "").strip()
    if final:
        L._on_final(final)


def make_listener():
    events = []
    L = listener.Listener(str(MODEL), ["贾维斯"],
                          on_wake=lambda: events.append(("wake",)),
                          on_command=lambda t: events.append(("cmd", t)),
                          on_timeout=lambda: events.append(("timeout",)))
    return L, events


def main():
    SetLogLevel(-1)
    model = Model(str(MODEL))
    rec = KaldiRecognizer(model, 16000)

    wavs = sorted(TMP.glob("*.wav"))
    assert wavs, "no wav files in tmp/wakewav (run tests/make_wake_wavs.py first)"

    # 1) wake word + command in one breath
    L, ev = make_listener()
    feed_wav(rec, L, TMP / "wake_cmd.wav")
    print("wake+command ->", ev)
    flat = [listener.compact(e[1]) for e in ev if e[0] == "cmd"]
    assert any("点" in t for t in flat), ev

    # 2) bare wake word, then a command in the next utterance
    L, ev = make_listener()
    feed_wav(rec, L, TMP / "wake_only.wav")
    print("wake only    ->", ev)
    assert ev == [("wake",)], ev
    feed_wav(rec, L, TMP / "cmd_only.wav")
    print("then command ->", ev)
    assert len(ev) == 2 and ev[1][0] == "cmd" and "浏览器" in ev[1][1], ev

    # 3) command without wake in idle: must be ignored
    L, ev = make_listener()
    feed_wav(rec, L, TMP / "cmd_only.wav")
    print("no wake      ->", ev)
    assert ev == [], ev

    print("PASS")


if __name__ == "__main__":
    main()
