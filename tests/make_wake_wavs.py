"""Render the wav fixtures used by tests/test_listener.py (edge-tts -> 16 kHz wav)."""
import asyncio
import subprocess
from pathlib import Path

import edge_tts

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "tmp" / "wakewav"
OUT.mkdir(parents=True, exist_ok=True)
FF = r"C:\Users\li\AppData\Local\hermes\tools\ffmpeg-9.0.1-win32-x64\bin\ffmpeg.exe"

CLIPS = {
    "wake_cmd.wav": "贾维斯，现在几点了",
    "wake_only.wav": "贾维斯",
    "cmd_only.wav": "帮我打开浏览器",
}


async def synth(text, mp3):
    await edge_tts.Communicate(text, "zh-CN-YunyangNeural").save(str(mp3))


def main():
    for name, text in CLIPS.items():
        mp3 = OUT / (name + ".mp3")
        wav = OUT / name
        asyncio.run(synth(text, mp3))
        subprocess.run([FF, "-y", "-loglevel", "error", "-i", str(mp3), "-ar", "16000",
                        "-ac", "1", str(wav)], check=True)
        mp3.unlink()
        print("wrote", wav)


if __name__ == "__main__":
    main()
