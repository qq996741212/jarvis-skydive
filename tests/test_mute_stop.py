# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, r"C:\Users\li\jarvis-skydive")
from jarvis.app import is_mute_stop

CASES = [
    ("闭嘴", True), ("关闭", True), ("关闭﹔没教你。", True), ("谁让你退下了?", True),
    ("退下", True), ("别说了", True), ("安静点", True), ("不用了", True), ("算了", True),
    ("关闭吧", True), ("关掉", True), ("停一下", True), ("够了", True), ("stop", True),
    ("贾维斯闭嘴", True), ("你先停了", True),
    ("关闭记事本", False), ("关掉这个窗口", False), ("关闭当前窗口", False), ("关掉音乐", False),
    ("停一下音乐", False), ("打开记事本", False), ("现在几点", False), ("关闭自我进化", False),
    ("停止进化", False), ("看看屏幕上有什么", False), ("关闭浏览器", False),
]
bad = 0
for text, want in CASES:
    got = is_mute_stop(text)
    ok = got == want
    bad += (not ok)
    print("%s %-14s want=%-5s got=%s" % ("OK " if ok else "FAIL", text[:14], want, got))
print("mismatch:", bad)
