"""Jarvis fast pack, local edition: daily time + desktop browsing only.

No cloud, no keys, no model download. Anything else returns None
and Hermes handles it.
"""
import datetime
import json
import os
import re
from pathlib import Path

SYS = "贾维斯，称先生。短答先结论，不确定明说，不编造。"
DAILY = {
    "你好": "先生好，我在。", "在吗": "在，先生。", "谢谢": "不客气，先生。",
    "早上好": "早上好，先生。", "晚安": "晚安，先生。",
    "你是谁": "我是贾维斯，先生。", "听得到吗": "听得很清楚，先生。",
}
PACK_BYTES = len(json.dumps([SYS, DAILY], ensure_ascii=False).encode())


# --- local brain: Ollama model "jarvis-brain" (Qwen3-1.7B + LoRA, ~1.1 GB, resident on GPU) ---
# Override with env JARVIS_BRAIN_MODEL / JARVIS_BRAIN_URL; set JARVIS_BRAIN_MODEL="" to disable.
BRAIN_MODEL = os.environ.get("JARVIS_BRAIN_MODEL", "jarvis-brain")
BRAIN_URL = os.environ.get("JARVIS_BRAIN_URL", "http://127.0.0.1:11434/api/chat")
BRAIN_SYSTEM = ('你是先生 Windows 电脑上的 AI 管家贾维斯。说话沉稳、有科技感，称呼用户“先生”。每次回答不超过三句中文口语，先给结论再补一句解释；不要 Markdown、列表、编号、表情符号。不知道就直说不知道，绝不编造。删除文件、付款、对外发送消息或邮件之前必须先请先生确认，没经确认绝不能说“已发送”“已删除”“已付款”。语音识别可能有同音错字，按最合理的意图理解。')


def brain_answer(text, timeout=15, system=None, model=None):
    """Ask the local Ollama kernel. Returns the reply text, or None when it is unavailable."""
    name = model or BRAIN_MODEL
    if not name or not (text or "").strip():
        return None
    msgs = []
    sys_txt = BRAIN_SYSTEM if system is None else system
    if sys_txt:
        msgs.append({"role": "system", "content": sys_txt})
    msgs.append({"role": "user", "content": text})
    body = {"model": name, "stream": False, "think": False,
            "options": {"temperature": 0.6, "num_predict": 140}, "messages": msgs}
    try:
        req = urllib.request.Request(BRAIN_URL, data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.load(r)
        out = ((d.get("message") or {}).get("content") or "").strip()
        return out or None
    except Exception:
        return None


# --- 打开程序时「已经开着」就切到前台 ---------------------------------------------
# 以前「打开音乐」只是 os.startfile(.lnk)：网易云已在托盘/后台时什么都不发生，
# 却还回一句「已打开」。现在先看进程在不在，在就把它的主窗口拎到前面。
_PROC_ALIASES = {
    "音乐": ("cloudmusic.exe", "qqmusic.exe", "kugou.exe", "spotify.exe"),
    "网易云": ("cloudmusic.exe",), "网易云音乐": ("cloudmusic.exe",),
    "抖音": ("douyin.exe",), "微信": ("weixin.exe",), "qq": ("qq.exe",),
    "浏览器": ("msedge.exe", "chrome.exe", "firefox.exe"),
    "记事本": ("notepad.exe",), "计算器": ("calculatorapp.exe", "calc.exe"),
    "终端": ("windowsterminal.exe", "wt.exe"), "vscode": ("code.exe",),
    "bilibili": ("bilibili.exe",), "哔哩哔哩": ("bilibili.exe",),
    "钉钉": ("dingtalk.exe",), "飞书": ("feishu.exe",), "企业微信": ("wxwork.exe",),
    # UU 远程（进程名 GameViewer.exe）；语音常听成「优优远程 / 网易优优远程」
    "uu": ("gameviewer.exe",), "uu远程": ("gameviewer.exe",), "网易uu": ("gameviewer.exe",),
    "网易uu远程": ("gameviewer.exe",), "优优": ("gameviewer.exe",), "优优远程": ("gameviewer.exe",),
    "网易优优远程": ("gameviewer.exe",), "网易优优": ("gameviewer.exe",),
    "gameviewer": ("gameviewer.exe",), "远程": ("gameviewer.exe",),
}


# 语音把通用量词/语气助词粘在程序名后面（「网易优优远程的」「抖音啊」）
_ASR_NOISE_WORDS = ("的", "了", "啊", "呀", "呢", "吧", "嘛", "哦", "哈")


def _norm_target(t):
    """把识别出来的程序名洗一遍：优优→UU、去掉尾巴助词。"""
    s = (t or "").strip()
    s = s.replace("优优", "UU").replace("悠悠", "UU").replace("优U", "UU")
    while s and s[-1] in _ASR_NOISE_WORDS and len(s) > 1:
        s = s[:-1]
    return s


_MUSIC_PROCS = ("cloudmusic.exe", "qqmusic.exe", "kugou.exe", "spotify.exe")


def _audio_peak(sub, secs=0.6):
    """这个进程最近有没有在出声（0..1）；pycaw 不在就返回 None。"""
    try:
        from pycaw.pycaw import AudioUtilities, IAudioMeterInformation
    except Exception:
        return None
    import time as _t
    mx, t0 = 0.0, _t.time()
    while _t.time() - t0 < secs:
        for s in AudioUtilities.GetAllSessions():
            try:
                n = (s.Process.name() if s.Process else "") or ""
            except Exception:
                continue
            if sub in n.lower():
                try:
                    mx = max(mx, s._ctl.QueryInterface(IAudioMeterInformation).GetPeakValue())
                except Exception:
                    pass
        _t.sleep(0.05)
    return mx


def _ensure_playing(proc_names, label=""):
    """网易云/QQ音乐 打开了但停在暂停：前台窗口按一下空格就开始放。返回 (是否在放, 动作说明)。"""
    import time as _t
    try:
        from . import winutil
    except Exception:
        winutil = None
    for pname in proc_names or ():
        # 只查真正在跑的进程，别为没装的播放器白等几秒
        if winutil is not None and not winutil.find_pids(pname):
            continue
        pk = _audio_peak(pname, 0.4)
        if pk is None:
            return False, ""
        if pk > 0.01:
            return True, "已经在放"
        try:
            import ctypes
            u = ctypes.windll.user32
            u.keybd_event(0x20, 0, 0, 0)
            _t.sleep(0.08)
            u.keybd_event(0x20, 0, 2, 0)
        except Exception:
            return False, ""
        _t.sleep(0.45)
        if (_audio_peak(pname, 0.7) or 0) > 0.01:
            return True, "按了播放"
        break
    return False, ""


def _bring_window(proc_names, title_kw=None):
    """把已在运行的这些进程的主窗口调到前台；没找到返回 False。

    跳过「桌面歌词」这类小工具窗口 —— 之前把焦点给了它，结果空格/按键全打在歌词窗上。
    """
    try:
        from . import winutil
    except Exception:
        return False
    _skip = ("桌面歌词", "歌词", "mini", "托盘")

    def _title(hwnd):
        import ctypes
        b = ctypes.create_unicode_buffer(256)
        ctypes.windll.user32.GetWindowTextW(hwnd, b, 256)
        return b.value or ""

    for pname in proc_names or ():
        for pid in winutil.find_pids(pname):
            for hwnd, area, w, h in winutil.visible_windows(pid):
                t = _title(hwnd)
                if not t or any(sk in t for sk in _skip):
                    continue
                if w < 320 or h < 200:      # 主窗口不会这么小
                    continue
                if winutil.force_foreground(hwnd):
                    return True
    if title_kw:
        try:
            import ctypes
            from ctypes import wintypes
            u = ctypes.windll.user32
            proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            hit = []

            def _cb(hwnd, lp):
                if not u.IsWindowVisible(hwnd):
                    return True
                buf = ctypes.create_unicode_buffer(256)
                u.GetWindowTextW(hwnd, buf, 256)
                if title_kw and title_kw in buf.value:
                    hit.append(hwnd)
                    return False
                return True

            u.EnumWindows(proc_t(_cb), 0)
            if hit and winutil.force_foreground(hit[0]):
                return True
        except Exception:
            return False
    return False


def _proc_names_for(label):
    return _PROC_ALIASES.get((label or "").strip().lower(), ())


def _app_path(name):
    """Resolve a program through the registry App Paths (works for most installed apps)."""
    try:
        import winreg
        key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
        want = name.lower().rstrip(".exe")
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                root = winreg.OpenKey(hive, key)
            except Exception:
                continue
            with root:
                i = 0
                while True:
                    try:
                        sub = winreg.EnumKey(root, i)
                    except OSError:
                        break
                    i += 1
                    if sub.lower().removesuffix(".exe") == want:
                        try:
                            with winreg.OpenKey(hive, key + "\\" + sub) as k:
                                val, _ = winreg.QueryValueEx(k, "")
                            if val and os.path.exists(val):
                                return val
                        except Exception:
                            pass
    except Exception:
        pass
    return None


def _desktop():
    home = Path.home()
    for cand in (home / "Desktop", home / "OneDrive" / "Desktop",
                 home / "桌面", home / "OneDrive" / "桌面"):
        if cand.is_dir():
            return cand
    return home / "Desktop"


def _items():
    desk = _desktop()
    try:
        items = [p for p in desk.iterdir()
                 if p.name.lower() != "desktop.ini" and not p.name.startswith(".")]
    except Exception:
        return desk, []
    return desk, sorted(items, key=lambda p: p.stat().st_mtime, reverse=True)


def _desktop_answer(clean):
    if "桌面" not in clean:
        return None
    _desk, items = _items()
    files = [p for p in items if p.is_file()]
    folders = [p for p in items if p.is_dir()]
    if any(k in clean for k in ("几个", "多少", "数量")):
        return f"先生，桌面有{len(files)}个文件、{len(folders)}个文件夹。"
    if any(k in clean for k in ("最近", "最新", "刚")):
        if not items:
            return "先生，桌面是空的。"
        top = items[0]
        when = datetime.datetime.fromtimestamp(top.stat().st_mtime)
        return f"先生，桌面最新的是{top.name}，{when.month}月{when.day}号{when.hour}点{when.minute:02d}分更新。"
    if any(k in clean for k in ("有什么", "看看", "浏览", "列一下", "文件")):
        if not items:
            return "先生，桌面是空的。"
        names = "、".join(p.name for p in items[:6])
        more = f"，还有{len(items) - 6}项" if len(items) > 6 else ""
        return f"先生，桌面共{len(items)}项，最近的是：{names}{more}。"
    return None


def _race_answer_inner(text, timeout=5, allow_network=True):
    """(provider, answer) or None -> Hermes handles it. Local only.

    allow_network=False answers only what is fully local (no weather lookup), so it is
    safe to call synchronously on the UI thread.
    """
    clean = re.sub(r"[\s，,。.!?！？]+", "", text or "")
    if clean in DAILY:
        return "local", DAILY[clean]
    now = datetime.datetime.now()
    # 语音里「打开音乐」常被听成「音乐」「那个音乐」「放首歌」——都算放音乐
    if clean in ("音乐", "放音乐", "听音乐", "来点音乐", "放首歌", "来首歌", "听歌", "来点歌",
                 "放点音乐", "那个音乐") or (len(clean) <= 6 and clean.endswith("音乐")):
        clean = "打开音乐"
    # 问时间：Vosk 几乎只会听成「精彩极点 / 绝点 / 极点」这类同音词，按关键词兜住而不是逐个列举
    if clean in ("报时", "时间", "竞赛") or (
            len(clean) <= 8 and any(w in clean for w in ("几点", "极点", "绝点", "精彩", "什么时间"))):
        return "local", f"先生，现在{now.hour}点{now.minute:02d}分。"
    if clean in ("今天几号", "今天星期几", "日期", "几号"):
        return "local", f"先生，今天{now.month}月{now.day}号，星期{'一二三四五六日'[now.weekday()]}。"
    work = _work(text or "", clean)
    if work:
        return "local", work
    off = _offline(clean)
    if off:
        return "local", off
    desk = _desktop_answer(clean)
    if desk:
        return "local", desk
    if allow_network:
        lan = _lan_scan_connect(clean) or _lan_classify(clean) or _lan(clean)
        if lan:
            return "local", lan
    if allow_network:
        try:
            weather = _weather(clean)
        except Exception:
            weather = None
        if weather:
            return "local", weather
    return None


# --- weather: autonomous, no key (IP location + Open-Meteo, cached) ---
import time
import urllib.parse
import urllib.request

_WC = {0: "晴", 1: "晴间多云", 2: "多云", 3: "阴", 45: "雾", 48: "雾",
       51: "毛毛雨", 53: "毛毛雨", 55: "毛毛雨", 61: "小雨", 63: "中雨",
       65: "大雨", 71: "小雪", 73: "中雪", 75: "大雪", 80: "阵雨",
       81: "阵雨", 82: "暴雨", 85: "阵雪", 86: "阵雪", 95: "雷阵雨",
       96: "雷阵雨", 99: "雷阵雨"}
_CACHE = Path(__file__).parent.parent / "weather_cache.json"


def _get(url, timeout=6):
    req = urllib.request.Request(url, headers={"User-Agent": "jarvis-fastpack"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _load_cache():
    try:
        return json.loads(_CACHE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_cache(data):
    try:
        _CACHE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _locate(cache):
    if cache.get("lat") and cache.get("lon"):
        return cache
    for url, lat_k, lon_k, city_k in (
            ("https://ipapi.co/json/", "latitude", "longitude", "city"),
            ("http://ip-api.com/json/?fields=status,city,lat,lon", "lat", "lon", "city")):
        try:
            d = _get(url)
            if d.get(lat_k) and d.get(lon_k):
                cache.update(lat=d[lat_k], lon=d[lon_k], city=d.get(city_k, ""))
                return cache
        except Exception:
            continue
    return cache


def _set_city(name):
    q = urllib.parse.quote(name)
    d = _get(f"https://geocoding-api.open-meteo.com/v1/search?name={q}&count=1&language=zh")
    hit = (d.get("results") or [None])[0]
    if not hit:
        return None
    cache = {"lat": hit["latitude"], "lon": hit["longitude"],
             "city": hit.get("name", name)}
    _save_cache(cache)
    return cache["city"]


def _weather(clean):
    if clean.startswith("我在") and len(clean) > 2:
        try:
            city = _set_city(clean[2:].strip("市"))
        except Exception:
            city = None
        return f"先生，位置已设为{city}。" if city else "先生，这个城市没查到。"
    if not any(k in clean for k in ("天气", "下雨", "温度", "冷不冷", "热不热", "带伞")):
        return None
    cache = _load_cache()
    fresh = time.time() - cache.get("ts", 0) < 1800 and cache.get("daily")
    if not fresh:
        cache = _locate(cache)
        if not cache.get("lat"):
            return "先生，我暂时定位不到位置，告诉我你在哪个城市就行。"
        url = ("https://api.open-meteo.com/v1/forecast"
               f"?latitude={cache['lat']}&longitude={cache['lon']}"
               "&current=temperature_2m,weather_code"
               "&daily=temperature_2m_max,temperature_2m_min,weather_code,"
               "precipitation_probability_max&timezone=auto&forecast_days=2")
        try:
            d = _get(url)
        except Exception:
            if not cache.get("daily"):
                return "先生，天气服务暂时连不上，稍后再问我。"
        else:
            cache.update(ts=time.time(), current=d["current"], daily=d["daily"])
            _save_cache(cache)
    cur, daily = cache["current"], cache["daily"]
    city = cache.get("city") or "本地"
    if "明天" in clean:
        return (f"先生，{city}明天{_WC.get(daily['weather_code'][1], '多云')}，"
                f"{round(daily['temperature_2m_min'][1])}到{round(daily['temperature_2m_max'][1])}度，"
                f"降雨概率{daily['precipitation_probability_max'][1]}%。")
    return (f"先生，{city}现在{_WC.get(cur['weather_code'], '多云')}，"
            f"{round(cur['temperature_2m'])}度；今天{round(daily['temperature_2m_min'][0])}到"
            f"{round(daily['temperature_2m_max'][0])}度，降雨概率{daily['precipitation_probability_max'][0]}%。")


# --- offline extras: system, folders, math, chance, IP ---
import random
import shutil
import socket

_CN = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
       "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "百": 100, "千": 1000}


def _num(s):
    if s.replace(".", "", 1).isdigit():
        return float(s)
    total, cur = 0, 0
    for ch in s:
        v = _CN.get(ch)
        if v is None:
            return None
        if v >= 10:
            total += (cur or 1) * v
            cur = 0
        else:
            cur = v
    return float(total + cur)


def _offline(clean):
    if "抛硬币" in clean or "扔硬币" in clean:
        return f"先生，{random.choice(['正面', '反面'])}。"
    if "骰子" in clean:
        return f"先生，{random.randint(1, 6)}点。"
    if "随机数" in clean:
        return f"先生，{random.randint(1, 100)}。"
    if "IP地址" in clean.upper() or "我的IP" in clean.upper():
        try:
            ip = socket.gethostbyname(socket.gethostname())
        except Exception:
            ip = "查不到"
        return f"先生，本机IP是{ip}。"
    m = re.match(r"^(.+?)(加|减|乘以|乘|除以|除)(.+?)(等于多少|是多少)?$", clean)
    if m:
        a, b = _num(m.group(1)), _num(m.group(3))
        if a is not None and b is not None:
            op = m.group(2)
            if op == "加":
                r = a + b
            elif op == "减":
                r = a - b
            elif op.startswith("乘"):
                r = a * b
            elif b == 0:
                return "先生，除数不能是零。"
            else:
                r = a / b
            return f"先生，等于{int(r) if r == int(r) else round(r, 2)}。"
    if any(k in clean for k in ("内存", "磁盘", "硬盘", "C盘", "电脑状态", "电量", "电池")):
        parts = []
        try:
            import ctypes
            class MS(ctypes.Structure):
                _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong),
                            ("total", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong),
                            ("pt", ctypes.c_ulonglong), ("pa", ctypes.c_ulonglong),
                            ("vt", ctypes.c_ulonglong), ("va", ctypes.c_ulonglong),
                            ("ea", ctypes.c_ulonglong)]
            ms = MS(); ms.len = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
            parts.append(f"内存用了{ms.load}%，剩{ms.avail / 2**30:.0f}G")
        except Exception:
            pass
        try:
            du = shutil.disk_usage(Path.home().anchor or "C:\\")
            parts.append(f"系统盘剩{du.free / 2**30:.0f}G")
        except Exception:
            pass
        return "先生，" + "，".join(parts) + "。" if parts else None
    for label, names in (("下载", ("Downloads", "下载")), ("文档", ("Documents", "文档"))):
        if label in clean and not clean.startswith("打开") and any(k in clean for k in ("有什么", "最新", "最近", "几个", "文件")):
            home = Path.home()
            folder = next((home / n for n in names if (home / n).is_dir()), None)
            if not folder:
                return f"先生，没找到{label}文件夹。"
            items = sorted((p for p in folder.iterdir() if not p.name.startswith(".")),
                           key=lambda p: p.stat().st_mtime, reverse=True)
            if not items:
                return f"先生，{label}文件夹是空的。"
            if any(k in clean for k in ("几个", "多少")):
                return f"先生，{label}文件夹有{len(items)}项。"
            return f"先生，{label}里最新的是{items[0].name}，共{len(items)}项。"
    return None


# --- work extras: notes, todos, find file, open apps, clipboard, timer ---
import subprocess

_WORK = Path(__file__).parent.parent / "work.json"


def _work_data():
    try:
        return json.loads(_WORK.read_text(encoding="utf-8"))
    except Exception:
        return {"notes": [], "todos": [], "timer": None}


def _work_save(d):
    try:
        _WORK.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _clipboard():
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        k = ctypes.windll.kernel32
        u.OpenClipboard.argtypes = [wintypes.HWND]
        u.OpenClipboard.restype = wintypes.BOOL
        u.GetClipboardData.argtypes = [wintypes.UINT]
        u.GetClipboardData.restype = ctypes.c_void_p
        k.GlobalLock.argtypes = [ctypes.c_void_p]
        k.GlobalLock.restype = ctypes.c_void_p
        k.GlobalUnlock.argtypes = [ctypes.c_void_p]
        k.GlobalUnlock.restype = wintypes.BOOL
        if not u.OpenClipboard(None):
            return ""
        try:
            h = u.GetClipboardData(13)  # CF_UNICODETEXT
            if not h:
                return ""
            ptr = k.GlobalLock(h)
            if not ptr:
                return ""
            try:
                text = ctypes.c_wchar_p(ptr).value or ""
            finally:
                k.GlobalUnlock(h)
            return text
        finally:
            u.CloseClipboard()
    except Exception:
        return ""


def _work(raw, clean):
    d = _work_data()
    now = datetime.datetime.now()
    stamp = f"{now.month}月{now.day}号{now.hour}点{now.minute:02d}分"
    m = re.match(r"^(记一下|记个备忘|备忘一下)[:：]?\s*(.+)$", raw.strip())
    if m:
        d["notes"].append({"t": stamp, "text": m.group(2).strip()})
        _work_save(d)
        return f"先生，记下了：{m.group(2).strip()}"
    if clean in ("我的备忘", "备忘有什么", "刚才记的", "备忘录"):
        if not d["notes"]:
            return "先生，还没有备忘。"
        last = d["notes"][-3:]
        return "先生，最近备忘：" + "；".join(n["text"] for n in last) + "。"
    m = re.match(r"^(加个待办|添加待办|待办加一个)[:：]?\s*(.+)$", raw.strip())
    if m:
        d["todos"].append(m.group(2).strip())
        _work_save(d)
        return f"先生，待办加上了，现在共{len(d['todos'])}项。"
    if clean in ("待办有什么", "我的待办", "待办列表"):
        if not d["todos"]:
            return "先生，待办是空的。"
        return "先生，待办：" + "；".join(
            f"{i + 1}.{t}" for i, t in enumerate(d["todos"][:5])) + "。"
    m = re.match(r"^完成第?([0-9一二三四五六七八九十]+)个?待办?$", clean)
    if m:
        idx = int(_num(m.group(1)) or 0) - 1
        if 0 <= idx < len(d["todos"]):
            done = d["todos"].pop(idx)
            _work_save(d)
            return f"先生，已完成：{done}。还剩{len(d['todos'])}项。"
        return "先生，没这个编号的待办。"
    if clean in ("开始计时", "计时开始"):
        d["timer"] = time.time()
        _work_save(d)
        return "先生，计时开始。"
    if clean in ("计时多久了", "过了多久", "停止计时", "计时结束"):
        if not d.get("timer"):
            return "先生，没有正在计的时。"
        mins = int((time.time() - d["timer"]) // 60)
        secs = int((time.time() - d["timer"]) % 60)
        if "停止" in clean or "结束" in clean:
            d["timer"] = None
            _work_save(d)
        return f"先生，已经{mins}分{secs}秒。"
    if clean in ("剪贴板里是什么", "剪贴板内容", "我复制了什么"):
        text = _clipboard().strip()
        return f"先生，剪贴板里是：{text[:80]}" if text else "先生，剪贴板是空的或不是文字。"
    if clean in ("这段多少字", "剪贴板多少字", "字数统计"):
        text = _clipboard()
        nospace = len(re.sub(r"\s", "", text))
        return f"先生，剪贴板共{len(text)}个字符，去掉空格{nospace}个。"
    m = re.match(r"^(找一下|找文件|搜索文件)[:：]?\s*(.+)$", raw.strip())
    if m:
        kw = m.group(2).strip().lower()
        home = Path.home()
        roots = [_desktop()] + [home / n for n in ("Downloads", "Documents") if (home / n).is_dir()]
        hits = []
        for root in roots:
            try:
                hits += [p for p in root.iterdir() if kw in p.name.lower()]
            except Exception:
                pass
        if not hits:
            return f"先生，桌面、下载、文档里没找到带“{kw}”的文件。"
        return "先生，找到：" + "、".join(p.name for p in hits[:5]) + "。"
    apps = {"记事本": "notepad.exe", "计算器": "calc.exe", "画图": "mspaint.exe",
            "任务管理器": "taskmgr.exe", "资源管理器": "explorer.exe",
            "控制面板": "control.exe", "设置": "ms-settings:",
            "浏览器": "msedge.exe", "edge浏览器": "msedge.exe",
            "word": "winword.exe", "excel": "excel.exe", "ppt": "powerpnt.exe",
            "终端": "wt.exe", "命令提示符": "cmd.exe", "powershell": "powershell.exe",
            "截图工具": "SnippingTool.exe", "录音机": "SoundRecorder.exe"}
    m = re.match(r"^打开(.+)$", clean)
    if m:
        target = _norm_target(m.group(1).strip())
        home = Path.home()
        folders = {"下载文件夹": home / "Downloads", "文档文件夹": home / "Documents",
                   "桌面文件夹": _desktop(), "下载": home / "Downloads",
                   "文档": home / "Documents", "桌面": _desktop()}
        try:
            # 已经开着就先切到前台：不然「打开音乐」只是往托盘里的网易云再发一次启动，等于没反应
            procs = _proc_names_for(target)
            is_music = bool(procs) and any(p in _MUSIC_PROCS for p in procs)
            if procs and _bring_window(procs, target):
                if is_music:
                    playing, act = _ensure_playing(procs, target)
                    if playing:
                        if act == "已经在放":
                            return f"先生，{target}正放着呢，给您切到前面了。"
                        return f"先生，{target}给您开了，刚才是暂停着的，我替您按了播放。"
                return f"先生，{target}已开着，给您切到前面了。"
            if target.lower() in apps:
                cmd = apps[target.lower()]
                if cmd.endswith(":"):
                    subprocess.Popen(["explorer.exe", cmd])
                else:
                    subprocess.Popen([cmd])
                return f"先生，{target}已打开。"
            if target in folders:
                subprocess.Popen(["explorer.exe", str(folders[target])])
                return f"先生，{target}已打开。"
            # any desktop / start-menu shortcut by name, e.g. 打开微信
            roots = [_desktop(),
                     Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
                     Path(os.environ.get("ProgramData", "")) / "Microsoft/Windows/Start Menu/Programs"]
            hits = []
            for root in roots:
                if not root.is_dir():
                    continue
                for p in root.rglob("*.lnk"):
                    stem = p.stem.lower()
                    if target.lower() == stem:
                        hits = [p]  # exact name wins outright
                        break
                    if target.lower() in stem:
                        hits.append(p)
                if hits and hits[0].stem.lower() == target.lower():
                    break
            if hits:
                os.startfile(str(hits[0]))
                # 让刚启动的程序窗口（如果马上就出现了）到前面，别只留一句口头承诺
                time.sleep(0.8)
                _hw = _proc_names_for(hits[0].stem)
                _bring_window(_hw, hits[0].stem)
                if any(p in _MUSIC_PROCS for p in _hw):
                    # 网易云刚起来常停在暂停，冷启动要等一会儿
                    for _ in range(8):
                        playing, act = _ensure_playing(_hw, hits[0].stem)
                        if playing:
                            return (f"先生，{hits[0].stem}已打开，"
                                    + ("正放着呢。" if act == "已经在放" else "我替您按了播放。"))
                        time.sleep(1.0)
                return f"先生，{hits[0].stem}已打开。"
            # App Paths registered programs (e.g. chrome / code / wechat / douyin)
            exe = _app_path(target)
            if exe:
                subprocess.Popen([exe])
                return f"先生，{target}已打开。"
            # anything on PATH
            import shutil
            for cand in (target, target + ".exe", target + ".cmd", target + ".bat"):
                w = shutil.which(cand)
                if w:
                    subprocess.Popen([w])
                    return f"先生，{target}已打开。"
            return None  # not found locally, Hermes takes it
        except Exception:
            return None
    if clean in ("今天干了什么", "今日小结", "工作小结"):
        notes = [n["text"] for n in d["notes"][-3:]]
        return (f"先生，今天记了{len(d['notes'])}条备忘，待办还剩{len(d['todos'])}项。"
                + ("最近记的是：" + "；".join(notes) + "。" if notes else ""))
    return None


# --- LAN: discover own machines, wake, voice-control paired agents ---
_LAN = Path(__file__).parent.parent / "lan.json"


def _lan_data():
    try:
        return json.loads(_LAN.read_text(encoding="utf-8"))
    except Exception:
        return {"machines": {}}


def _lan_save(d):
    try:
        _LAN.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _arp_table():
    out = {}
    try:
        raw = subprocess.run(["arp", "-a"], capture_output=True, timeout=8).stdout or b""
    except Exception:
        return out
    # arp.exe prints in the console code page (GBK here): decode as mbcs, fall back gracefully
    try:
        text = raw.decode("mbcs", "replace")
    except Exception:
        text = raw.decode("utf-8", "replace")
    for ip, mac in re.findall(r"(\d+\.\d+\.\d+\.\d+)\s+([0-9a-fA-F-]{17})", text):
        if not ip.endswith(".255") and not ip.startswith(("224.", "239.")):
            out[ip] = mac.replace("-", ":").lower()
    return out


def _probe_agents(ips, timeout=1.0):
    """Ask every IP in parallel whether a Jarvis LAN agent is listening."""
    found = {}
    if not ips:
        return found

    def probe(ip):
        try:
            d = _get(f"http://{ip}:18765/hello", timeout=timeout)
            if d.get("agent") == "jarvis-lan":
                found[ip] = d.get("name", ip)
        except Exception:
            pass

    try:
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(32, len(ips))) as pool:
            list(pool.map(probe, ips))
    except Exception:
        for ip in ips:
            probe(ip)
    return found


def _route_default_ip():
    """Interface IP of the default route (route print: dest mask gateway interface metric),
    skipping proxy/TUN routes in 198.18/15."""
    try:
        raw = subprocess.run(["route", "print", "-4"], capture_output=True, timeout=5).stdout or b""
    except Exception:
        return ""
    try:
        text = raw.decode("mbcs", "replace")
    except Exception:
        text = raw.decode("utf-8", "replace")
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[0] == "0.0.0.0" and parts[1] == "0.0.0.0":
            iface = parts[3] if parts[3].count(".") == 3 else parts[-2]
            if iface and not iface.startswith(("198.18.", "127.")):
                return iface
    return ""


def _own_ips():
    """All IPv4 addresses of this PC (default-route LAN interface first), no proxy/TUN ones."""
    ips = []
    first = _route_default_ip()
    if first:
        ips.append(first)
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        if ip not in ips:
            ips.append(ip)
    except Exception:
        pass
    real = [ip for ip in ips
            if not ip.startswith(("127.", "169.254.")) and not ip.startswith("198.18.")]
    # the default-route interface is the LAN we care about; virtual adapters (e.g. 10.222.222.x)
    # would only duplicate the same agent or waste sweeps
    return [first] if first in real else real


def _subnet_sweep():
    """Kick the ARP cache for every address in each of this PC's /24s so live hosts show up."""
    own = _own_ips()
    if not own:
        return set()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
        for ip in own:
            base = ".".join(ip.split(".")[:3])
            for i in range(1, 255):
                try:
                    u.sendto(b"", (f"{base}.{i}", 9))
                except Exception:
                    pass
    time.sleep(0.8)
    return set(own)


def _discover():
    """Sweep own /24s, read ARP, probe Jarvis agents on every host (incl. this PC)."""
    own = _subnet_sweep()
    arp = _arp_table()
    for ip in own:
        arp.pop(ip, None)  # this PC is probed below, not counted as a neighbour
    agents = _probe_agents(list(arp) + list(own))
    return arp, agents


def _hosts(arp, agents):
    """Every host worth inspecting: ARP neighbours plus agent IPs outside the ARP table."""
    return list(arp) + [ip for ip in agents if ip not in arp]


def _lan(clean):
    d = _lan_data()
    if clean in ("扫描局域网", "局域网有什么机器", "局域网机器", "看看局域网"):
        arp, agents = _discover()
        for ip, name in agents.items():
            m = d["machines"].setdefault(name, {})
            m.update(ip=ip, mac=arp.get(ip, m.get("mac", "")), agent=True)
        for ip, mac in arp.items():
            d["machines"].setdefault(ip, {}).update(ip=ip, mac=mac)
        _lan_save(d)
        names = "、".join(dict.fromkeys(agents.values())) if agents else "无已配对代理"
        return (f"先生，局域网发现{len(arp)}台机器，已装代理可控制的：{names}。"
                "其余机器只能唤醒，装上代理才能语音控制。")
    m = re.match(r"^唤醒(.+)$", clean)
    if m:
        name = m.group(1)
        mac = d["machines"].get(name, {}).get("mac", "")
        if not mac:
            return f"先生，还不知道{name}的网卡地址，先扫描局域网或配对一次。"
        raw = bytes.fromhex(mac.replace(":", ""))
        packet = b"\xff" * 6 + raw * 16
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.sendto(packet, ("255.255.255.255", 9))
        return f"先生，已向{name}发送唤醒信号。"
    m = re.match(r"^让(.+?)(打开记事本|打开计算器|打开画图|打开任务管理器|打开浏览器|锁屏|报状态)$", clean)
    if m:
        name, act = m.group(1), m.group(2)
        info = d["machines"].get(name, {})
        if not info.get("ip") or not info.get("token"):
            return f"先生，{name}还没配对。先在它上面装代理，再把它的IP和令牌填进lan.json。"
        payload = ({"action": "lock"} if act == "锁屏" else
                   {"action": "status"} if act == "报状态" else
                   {"action": "open", "app": act[2:]})
        try:
            req = urllib.request.Request(
                f"http://{info['ip']}:18765/cmd",
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json", "X-Token": info["token"]})
            with urllib.request.urlopen(req, timeout=4) as r:
                resp = json.load(r)
            return f"先生，{resp.get('msg', '已执行')}。"
        except Exception:
            return f"先生，联系不上{name}，它可能关机或代理没开。"
    return None


# --- LAN classify by name/service + connect via legitimate routes ---
import concurrent.futures

_PORTS = {18765: "代理", 3389: "远程桌面", 445: "文件共享", 22: "SSH",
          80: "网页", 443: "网页", 9100: "打印机", 5000: "NAS", 5001: "NAS",
          32400: "媒体", 554: "摄像头"}
_RULES = [
    ("打印机", ("print", "printer", "canon", "epson", "brother", "打印机")),
    ("NAS/存储", ("nas", "synology", "qnap", "diskstation", "存储")),
    ("服务器", ("server", "srv", "服务器")),
    ("游戏机/游戏电脑", ("game", "gaming", "xbox", "playstation", "ps5", "游戏")),
    ("电视/盒子", ("tv", "television", "电视", "盒子", "mi-box", "appletv")),
    ("手机/平板", ("iphone", "android", "phone", "ipad", "手机", "平板", "galaxy", "redmi", "huawei", "xiaomi")),
    ("路由器/网关", ("router", "gateway", "openwrt", "路由器", "网关")),
    ("摄像头", ("camera", "cam", "摄像头", "hikvision", "dahua")),
    ("办公电脑", ("desktop", "laptop", "pc", "work", "office", "办公", "thinkpad", "dell", "lenovo", "hp-", "asus", "msi")),
]


def _classify(name, ports):
    low = (name or "").lower()
    for cat, keys in _RULES:
        if any(k in low for k in keys):
            return cat
    if 9100 in ports:
        return "打印机"
    if 5000 in ports or 5001 in ports:
        return "NAS/存储"
    if 554 in ports:
        return "摄像头"
    if 3389 in ports or 445 in ports or 18765 in ports:
        return "办公电脑"
    if 22 in ports:
        return "服务器"
    return "未知设备"


def _probe_ports(ip, timeout=0.35):
    open_ports = []

    def one(port):
        try:
            with socket.create_connection((ip, port), timeout=timeout):
                return port
        except Exception:
            return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(_PORTS)) as ex:
        for p in ex.map(one, list(_PORTS)):
            if p:
                open_ports.append(p)
    return open_ports


def _hostname(ip):
    try:
        return socket.gethostbyaddr(ip)[0]
    except Exception:
        return ""


def _lan_classify(clean):
    d = _lan_data()
    if clean in ("分类局域网", "局域网分类", "扫描并分类", "机器分类"):
        arp, agents = _discover()
        def inspect(ip):
            name = agents.get(ip) or _hostname(ip) or ip
            ports = _probe_ports(ip)
            return ip, name, ports, _classify(name, ports)
        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
            rows = list(ex.map(inspect, _hosts(arp, agents)))
        groups = {}
        for ip, name, ports, cat in rows:
            groups.setdefault(cat, []).append(f"{name}({ip})")
            key = name if name in agents.values() else ip
            d["machines"].setdefault(key, {}).update(
                ip=ip, mac=arp.get(ip, ""), name=name, category=cat,
                ports=ports, agent=ip in agents)
        _lan_save(d)
        summary = "；".join(f"{cat}{len(v)}台：{'、'.join(v[:3])}"
                             for cat, v in sorted(groups.items()))
        return f"先生，局域网共{len(rows)}台，已按名称和服务分类。{summary}。"
    m = re.match(r"^连接(.+)$", clean)
    if m:
        target = m.group(1)
        info = d["machines"].get(target)
        if not info:
            for v in d["machines"].values():
                if target in (v.get("name", ""), v.get("category", ""), v.get("ip", "")):
                    info = v
                    break
        if not info:
            return f"先生，还没发现{target}，先说扫描并分类。"
        ip, ports = info["ip"], info.get("ports", [])
        try:
            if info.get("token"):
                return _lan(f"让{target}报状态") or f"先生，{target}代理未响应。"
            if 3389 in ports:
                subprocess.Popen(["mstsc.exe", f"/v:{ip}"])
                return f"先生，正在用远程桌面连接{target}，登录要用它自己的账号密码，我不破解。"
            if 445 in ports:
                subprocess.Popen(["explorer.exe", f"\\\\{ip}"])
                return f"先生，已打开{target}的文件共享，需要登录时会弹框。"
            if 80 in ports or 443 in ports or 5000 in ports:
                port = 5000 if 5000 in ports else (443 if 443 in ports else 80)
                scheme = "https" if port == 443 else "http"
                subprocess.Popen(["explorer.exe", f"{scheme}://{ip}:{port}"])
                return f"先生，已打开{target}的管理网页。"
            return (f"先生，{target}是{info.get('category', '未知设备')}，"
                    "没有可直接连接的正规通道；装上代理或开启远程桌面/共享后才能连。")
        except Exception:
            return f"先生，连接{target}失败，它可能已关机。"
    return None


def _lan_scan_connect(clean):
    if clean not in ("扫描并连接", "扫了连接", "连接所有机器", "全部连接"):
        return None
    d = _lan_data()
    arp, agents = _discover()
    def inspect(ip):
        name = agents.get(ip) or _hostname(ip) or ip
        ports = _probe_ports(ip)
        return ip, name, ports, _classify(name, ports)
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        rows = list(ex.map(inspect, _hosts(arp, agents)))
    connected, waiting = [], []
    for ip, name, ports, cat in rows:
        key = name if ip in agents else ip
        info = d["machines"].setdefault(key, {})
        info.update(ip=ip, mac=arp.get(ip, ""), name=name, category=cat,
                    ports=ports, agent=ip in agents)
        state = None
        if ip in agents and info.get("token"):
            state = "代理已连接，可语音控制"
        elif 445 in ports:
            try:
                r = subprocess.run(["net", "use", f"\\\\{ip}\\IPC$"],
                                   capture_output=True, timeout=6)
                state = "文件共享已连接" if r.returncode == 0 else "文件共享需登录"
            except Exception:
                state = "文件共享需登录"
        elif 3389 in ports:
            state = "可远程桌面，连接时输它自己的密码"
        elif 80 in ports or 443 in ports or 5000 in ports:
            state = "管理网页可达"
        elif ip in agents:
            state = "代理已发现，填令牌后可控制"
        (connected if state and "需" not in state and "填" not in state
         else waiting).append(f"{name}[{cat}] {state or '无可连接通道'}")
    _lan_save(d)
    return (f"先生，扫描完成共{len(rows)}台。可直接连上的{len(connected)}台："
            + ("、".join(connected) or "无")
            + f"。待处理{len(waiting)}台：" + ("、".join(waiting) or "无") + "。")


# --- local self-evolution: learns aliases, habits, corrections on-device ---
_EVOLVE = Path(__file__).parent.parent / "evolve.json"


def _evolve_data():
    try:
        d = json.loads(_EVOLVE.read_text(encoding="utf-8"))
    except Exception:
        d = {}
    d.setdefault("enabled", True)
    d.setdefault("aliases", {})
    d.setdefault("counts", {})
    d.setdefault("unknown", {})
    return d


def _evolve_save(d):
    try:
        _EVOLVE.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _evolve_command(raw, clean, d):
    if clean in ("开启自我进化", "打开自我进化"):
        d["enabled"] = True; _evolve_save(d)
        return "先生，本地自我进化已开启。我会记住你的说法和习惯，只存本机。"
    if clean in ("关闭自我进化", "停止进化"):
        d["enabled"] = False; _evolve_save(d)
        return "先生，自我进化已关闭，已学到的保留。"
    m = re.match(r"^以后我说(.+?)就是(.+)$", clean)
    if m:
        d["aliases"][m.group(1)] = m.group(2); _evolve_save(d)
        return f"先生，学会了：以后你说“{m.group(1)}”，我就按“{m.group(2)}”办。"
    m = re.match(r"^忘记(.+)$", clean)
    if m and m.group(1) in d["aliases"]:
        del d["aliases"][m.group(1)]; _evolve_save(d)
        return f"先生，已忘记“{m.group(1)}”这个说法。"
    m = re.match(r"^把(.+?)归为(.+?)类?$", clean)
    if m:
        lan = _lan_data()
        for key, info in lan["machines"].items():
            if m.group(1) in (key, info.get("name", ""), info.get("ip", "")):
                info["category"] = m.group(2); _lan_save(lan)
                return f"先生，已把{m.group(1)}归为{m.group(2)}，以后扫描按这个算。"
        return f"先生，还没发现{m.group(1)}，先扫描并连接一次。"
    if clean in ("进化报告", "你学到了什么", "学习报告"):
        top = sorted(d["counts"].items(), key=lambda x: -x[1])[:3]
        miss = sorted(d["unknown"].items(), key=lambda x: -x[1])[:3]
        return (f"先生，自我进化{'开' if d['enabled'] else '关'}，"
                f"学会{len(d['aliases'])}个你的说法。"
                + ("最常用：" + "、".join(f"{k}({v}次)" for k, v in top) + "。" if top else "")
                + ("还没学会本地处理：" + "、".join(f"{k}({v}次)" for k, v in miss)
                   + "。你教我一句“以后我说…就是…”我就能记住。" if miss else ""))
    return None


_CMD_VERBS = ("打开", "关闭", "关掉", "调高", "调低", "调大", "调小", "放大", "查一下", "看看",
              "播放", "暂停", "下一首", "上一首", "记住", "忘了", "忘记", "提醒我", "记一下",
              "扫描并分类", "扫描局域网", "唤醒", "把系统音量", "调音量")


def _trim_to_verb(clean):
    """识别文本常在动词前粘了垃圾词（「此为打开音乐」）——截到动词开头再试。"""
    for v in _CMD_VERBS:
        i = clean.find(v)
        if i > 0:
            return clean[i:]
    return None


_POLITE_HEAD = ("帮我", "请帮我", "请你", "请", "你给我", "给我", "你帮我", "你能帮我", "你能不能",
                "可不可以", "可以", "能不能", "麻烦你", "麻烦")
_POLITE_TAIL = ("好吗", "行吗", "一下吧", "吧", "呢", "啊", "呀")


def _strip_polite(clean):
    """「帮我打开音乐」「现在几点呀」这种口头包装剥掉，留下核心指令。"""
    s = clean
    changed = True
    while changed:
        changed = False
        for h in _POLITE_HEAD:
            if s.startswith(h) and len(s) > len(h) + 1:
                s = s[len(h):]
                changed = True
                break
    for t in _POLITE_TAIL:
        if s.endswith(t) and len(s) > len(t) + 1:
            s = s[:-len(t)]
            break
    return s


def race_answer(text, timeout=5, allow_network=True):
    """Local fast pack with on-device learning. None -> Hermes."""
    raw = text or ""
    clean = re.sub(r"[\s，,。.!?！？]+", "", raw)
    d = _evolve_data()
    learned = _evolve_command(raw, clean, d)
    if learned:
        return "local", learned
    if d["enabled"] and clean in d["aliases"]:
        raw = d["aliases"][clean]
        clean = re.sub(r"[\s，,。.!?！？]+", "", raw)
    out = _race_answer_inner(raw, timeout, allow_network)
    if not out:
        # 语音识别常带口头包装或把句首抠坏（「帮我打开音乐」「此为打开音乐」）→ 清洗后再试
        for cand in (_strip_polite(clean), _trim_to_verb(clean),
                     _strip_polite(_trim_to_verb(clean) or "")):
            if cand and cand != clean:
                out = _race_answer_inner(cand, timeout, allow_network)
                if out:
                    raw, clean = cand, cand
                    break
    if d["enabled"] and clean:
        if out:
            d["counts"][clean] = d["counts"].get(clean, 0) + 1
        else:
            d["unknown"][clean] = d["unknown"].get(clean, 0) + 1
        _evolve_save(d)
    return out
