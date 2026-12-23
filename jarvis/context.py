"""Session context for Jarvis.

Keeps a small in-memory picture of what was just listed / opened / said, so that
follow-up commands like 「第二个」「第2行第3个」「打开它」「下一个」 resolve in
milliseconds without a model round trip, and so Hermes / the direct-chat model
receive a short [上下文] block instead of being stateless.
"""
import ctypes
import re
import time
from pathlib import Path

_HOME = Path.home()
_CN = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
       "六": 6, "七": 7, "八": 8, "九": 9}
_NUM = r"[0-9一二两三四五六七八九十]+"
_PUNCT = re.compile(r"[\s，,。.!?！？、;；:：]+")
VIDEO_EXT = (".mp4", ".mkv", ".avi", ".mov", ".flv", ".wmv", ".webm", ".m4v", ".ts")


def cn_num(s):
    """一 / 十二 / 二十一 / 3 -> int, else None."""
    s = (s or "").strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    if s in _CN:
        return _CN[s]
    if "十" in s:
        a, _, b = s.partition("十")
        tens = _CN.get(a, 1) if a else 1
        ones = _CN.get(b, 0) if b else 0
        if (a and a not in _CN) or (b and b not in _CN):
            return None
        return tens * 10 + ones
    return None


def norm(text):
    return _PUNCT.sub("", text or "")


# ---------------------------------------------------------------- snapshots
def _desktop():
    for cand in (_HOME / "Desktop", _HOME / "OneDrive" / "Desktop",
                 _HOME / "桌面", _HOME / "OneDrive" / "桌面"):
        if cand.is_dir():
            return cand
    return _HOME / "Desktop"


def _dir_items(folder, by="mtime"):
    try:
        items = [p for p in Path(folder).iterdir()
                 if p.name.lower() != "desktop.ini" and not p.name.startswith(".")]
    except Exception:
        return []
    if by == "name":
        items.sort(key=lambda p: p.name.lower())
    else:
        items.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return [{"name": p.name, "path": str(p), "is_dir": p.is_dir()} for p in items]


def desktop_recent():
    """Same order fastpack speaks for 「桌面有什么」 (newest first)."""
    return _dir_items(_desktop())


def desktop_grid():
    """Icons in Windows layout order: name-sorted, filled top-to-bottom per column."""
    return _dir_items(_desktop(), by="name")


def folder_items(folder):
    return _dir_items(folder)


def find_items(kw):
    kw = (kw or "").lower()
    hits = []
    for root in [_desktop(), _HOME / "Downloads", _HOME / "Documents"]:
        try:
            hits += [p for p in root.iterdir() if kw and kw in p.name.lower()]
        except Exception:
            pass
    return [{"name": p.name, "path": str(p), "is_dir": p.is_dir()} for p in hits]


class _LOGFONTW(ctypes.Structure):
    _fields_ = [("lfHeight", ctypes.c_long), ("lfWidth", ctypes.c_long),
                ("lfEscapement", ctypes.c_long), ("lfOrientation", ctypes.c_long),
                ("lfWeight", ctypes.c_long), ("lfItalic", ctypes.c_byte),
                ("lfUnderline", ctypes.c_byte), ("lfStrikeOut", ctypes.c_byte),
                ("lfCharSet", ctypes.c_byte), ("lfOutPrecision", ctypes.c_byte),
                ("lfClipPrecision", ctypes.c_byte), ("lfQuality", ctypes.c_byte),
                ("lfPitchAndFamily", ctypes.c_byte), ("lfFaceName", ctypes.c_wchar * 32)]


class _ICONMETRICSW(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("iHorzSpacing", ctypes.c_int),
                ("iVertSpacing", ctypes.c_int), ("iTitleWrap", ctypes.c_int),
                ("lfFont", _LOGFONTW)]


def _grid_metrics():
    """Desktop icon grid: {'cols': n, 'rows': m} (icons per column) from the shell metrics."""
    try:
        from ctypes import wintypes
        im = _ICONMETRICSW()
        im.cbSize = ctypes.sizeof(_ICONMETRICSW)
        ok = ctypes.windll.user32.SystemParametersInfoW(0x2B, im.cbSize, ctypes.byref(im), 0)
        h, v = (im.iHorzSpacing, im.iVertSpacing) if ok else (0, 0)

        class RECT(ctypes.Structure):
            _fields_ = [("l", wintypes.LONG), ("t", wintypes.LONG),
                        ("r", wintypes.LONG), ("b", wintypes.LONG)]
        rc = RECT()
        ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(rc), 0)  # SPI_GETWORKAREA
        w, hh = rc.r - rc.l, rc.b - rc.t
        if h > 0 and v > 0 and w > 0:
            return {"cols": max(1, w // h), "rows": max(1, hh // v)}
    except Exception:
        pass
    # SPI_GETICONMETRICS can fail; the spacing lives in WindowMetrics in twips (1/15 px @96dpi)
    try:
        import winreg
        dpi = 0
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop\WindowMetrics") as k:
            h = abs(int(winreg.QueryValueEx(k, "IconSpacing")[0])) / 15.0
            v = abs(int(winreg.QueryValueEx(k, "IconVerticalSpacing")[0])) / 15.0
            try:
                dpi = int(winreg.QueryValueEx(k, "AppliedDPI")[0])
            except Exception:
                dpi = 0
        if not dpi:
            try:
                dpi = ctypes.windll.user32.GetDpiForSystem()
            except Exception:
                dpi = 96
        scale = dpi / 96.0
        h, v = h * scale, v * scale
        from ctypes import wintypes

        class RECT2(ctypes.Structure):
            _fields_ = [("l", wintypes.LONG), ("t", wintypes.LONG),
                        ("r", wintypes.LONG), ("b", wintypes.LONG)]
        rc = RECT2()
        ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(rc), 0)
        w, hh = rc.r - rc.l, rc.b - rc.t
        if h > 0 and v > 0 and w > 0:
            return {"cols": max(1, int(w // h)), "rows": max(1, int(hh // v))}
    except Exception:
        pass
    return {}


def foreground_window():
    try:
        u = ctypes.windll.user32
        hwnd = u.GetForegroundWindow()
        n = u.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value.strip()
    except Exception:
        return ""


# ---------------------------------------------------------------- state
class Context:
    def __init__(self):
        self.kind = ""
        self.items = []
        self.target = None      # {"name","path"} last opened
        self.cursor = None      # 0-based index of the last picked item
        self.history = []       # [(cmd, reply)] last 6

    def remember(self, kind, items):
        self.kind = kind
        self.items = list(items or [])[:30]
        self.cursor = None

    def remember_target(self, name, path=""):
        self.target = {"name": name, "path": path or ""}
        self.history  # keep attribute alive

    def add_history(self, cmd, reply):
        self.history.append((str(cmd)[:80], str(reply)[:120]))
        self.history = self.history[-6:]

    def brief(self, max_items=8):
        """Compact context block injected into prompts (~300 chars)."""
        parts = []
        if self.history:
            last_cmd, last_reply = self.history[-1]
            parts.append(f"上一句：先生「{last_cmd}」→ 你「{last_reply}」")
        if self.items:
            names = "；".join(f"{i + 1}.{it['name']}" for i, it in enumerate(self.items[:max_items]))
            more = f"…共{len(self.items)}项" if len(self.items) > max_items else ""
            parts.append(f"最近列出的{self.kind}：{names}{more}")
        if self.target:
            parts.append(f"最近打开：{self.target['name']}")
        fg = foreground_window()
        if fg:
            parts.append(f"前台窗口：{fg}")
        if not parts:
            return ""
        return "[上下文] " + "；".join(parts) + "。先生说的“第几个/第几行第几个/它”按这个顺序或前台窗口理解。"


# ---------------------------------------------------------------- observer
def _target_of(cmd):
    m = re.match(r"^打开(.+)$", norm(cmd))
    if not m:
        return None
    name = m.group(1).strip()
    low = name.lower()
    grid = desktop_grid()
    for it in grid:  # exact stem match first (微信 -> 微信.lnk, not 微信图片_….png)
        stem = it["name"].rsplit(".", 1)[0].lower()
        if stem == low or it["name"].lower() == low:
            return it
    for it in grid:
        stem = it["name"].rsplit(".", 1)[0].lower()
        if stem.startswith(low) and it["name"].lower().endswith(".lnk"):
            return it
    for it in grid:
        if it["name"].rsplit(".", 1)[0].lower().startswith(low):
            return it
    return {"name": name, "path": "", "is_dir": False}


def observe(ctx, cmd, reply):
    """Update the context from a command that was just answered locally."""
    ctx.add_history(cmd, reply)
    t = norm(cmd)
    if not t:
        return
    if "局域网" in t or "机器" in t or "扫描" in t:
        return
    m = re.match(r"^(找一下|找文件|搜索文件)[:：]?(.+)$", t)
    if m:
        ctx.remember("文件搜索结果", find_items(m.group(2)))
        return
    if "桌面" in t:
        ctx.remember("桌面项", desktop_recent())
        return
    for label, folder in (("下载", _HOME / "Downloads"), ("文档", _HOME / "Documents")):
        if label in t and folder.is_dir():
            ctx.remember(f"{label}文件夹", folder_items(folder))
            return
    if "窗口" in t:
        ctx.remember("窗口", windows())
        return
    tgt = _target_of(cmd)
    if tgt:
        ctx.remember_target(tgt["name"], tgt.get("path", ""))


def windows():
    """Visible top-level windows (title only), z-order from the foreground back."""
    out = []
    try:
        from . import winutil
        u = ctypes.windll.user32
        hwnds = []
        cb_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _cb(hwnd, _):
            if u.IsWindowVisible(hwnd):
                n = u.GetWindowTextLengthW(hwnd)
                if n > 0:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    u.GetWindowTextW(hwnd, buf, n + 1)
                    title = buf.value.strip()
                    if title and title != "Program Manager" and len(title) < 80:
                        hwnds.append((hwnd, title))
            return True

        u.EnumWindows(cb_type(_cb), 0)
        for hwnd, title in hwnds:
            out.append({"name": title, "path": "", "is_dir": False, "hwnd": hwnd})
    except Exception:
        pass
    return out[:20]


# ---------------------------------------------------------------- resolver
_DRY = False  # tests set this so probing never launches programs


def _open_item(it):
    import os
    import subprocess
    if _DRY:
        return True
    try:
        if it.get("hwnd"):
            from . import winutil
            winutil.force_foreground(it["hwnd"])
            return True
        if it.get("is_dir"):
            subprocess.Popen(["explorer.exe", it["path"]])
            return True
        os.startfile(it["path"])
        return True
    except Exception:
        return False


def _pick(items, noun):
    """Filter a list by the noun the user said (文件 / 文件夹 / 视频 / 窗口)."""
    if not noun:
        return items
    if noun == "文件夹":
        got = [i for i in items if i.get("is_dir")]
        return got or items
    if noun == "文件":
        got = [i for i in items if not i.get("is_dir")]
        return got or items
    if noun == "视频":
        return [i for i in items if not i.get("is_dir")
                and i["name"].lower().endswith(VIDEO_EXT)]
    return items


_ORD_RE = re.compile(
    r"^(?:打开|点开|看|切到|切换到|进入|播放|选中)?"
    r"(?:第(?P<n>" + _NUM + r")个|最后(?:一)?个|倒数第(?P<rev>" + _NUM + r")个|下一个|上一个|它|这个|那个|刚才(?:那个|的))"
    r"(?P<noun>文件|文件夹|视频|项|程序|窗口|机器|图标)?$")
_GRID_RE = re.compile(
    r"^(?:打开|点开|看|选|切到)?第(?P<r>" + _NUM + r")行第(?P<c>" + _NUM + r")个"
    r"(?P<noun>文件|文件夹|图标|项|视频)?$")


def resolve(ctx, text):
    """Answer an ordinal follow-up from context -> (reply, opened: bool) or None."""
    t = norm(text)
    if not t:
        return None

    m = _GRID_RE.match(t)
    if m:
        r, c = cn_num(m.group("r")), cn_num(m.group("c"))
        if r and c:
            grid = desktop_grid()
            met = _grid_metrics()
            rows = met.get("rows", 0)
            if not grid or not rows:
                return None
            idx = (c - 1) * rows + (r - 1)
            if not (0 <= idx < len(grid)):
                return f"先生，第{r}行第{c}个位置没有图标。", False
            it = grid[idx]
            ok = _open_item(it)
            ctx.remember("桌面图标", grid)
            ctx.cursor = idx
            ctx.remember_target(it["name"], it["path"])
            return (f"先生，第{r}行第{c}个是{it['name']}，已打开。" if ok
                    else f"先生，第{r}行第{c}个是{it['name']}，但没打开成功。"), ok

    m = _ORD_RE.match(t)
    if not m:
        return None
    noun = m.group("noun") or ""
    items = _pick(ctx.items, noun)
    if not items:
        return None  # nothing suitable in context (e.g. no videos listed) -> Hermes

    if m.group("n"):
        n = cn_num(m.group("n"))
        if n and items and 1 <= n <= len(items):
            idx = n - 1
        else:
            return None
    elif m.group("rev"):
        n = cn_num(m.group("rev"))
        if n and items and 1 <= n <= len(items):
            idx = len(items) - n
        else:
            return None
    elif t.endswith("最后一个") or "最后个" in t:
        if not items:
            return None
        idx = len(items) - 1
    elif "下一个" in t:
        if not items:
            return None
        idx = 0 if ctx.cursor is None else min(len(items) - 1, ctx.cursor + 1)
    elif "上一个" in t:
        if not items:
            return None
        idx = 0 if ctx.cursor is None else max(0, ctx.cursor - 1)
    else:  # 它 / 这个 / 那个 / 刚才那个
        if ctx.target and ctx.target.get("path"):
            ctx.history  # no-op
            ok = _open_item({"name": ctx.target["name"], "path": ctx.target["path"],
                             "is_dir": Path(ctx.target["path"]).is_dir()})
            return (f"先生，已重新打开{ctx.target['name']}。" if ok else None), ok
        # 「打开它」needs a known target or a previous pick, else let Hermes look
        if items and ctx.cursor is not None and 0 <= ctx.cursor < len(items):
            idx = ctx.cursor
        else:
            return None

    it = items[idx]
    ok = _open_item(it)
    ctx.cursor = idx
    ctx.remember_target(it["name"], it.get("path", ""))
    if not ok:
        return f"先生，{it['name']}没打开成功。", False
    return f"先生，已打开第{idx + 1}个：{it['name']}。", True
