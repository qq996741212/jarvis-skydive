"""Jarvis LAN agent: lets the Jarvis on the main PC discover and voice-control this
machine on the same local network.

Runs on each *own* secondary PC. Stdlib only.

    python lan_agent.py --name shufang            # 启动（首次会生成令牌并打印配对信息）
    python lan_agent.py --name shufang --install-startup   # 同时加开机自启

Protocol (port 18765):
    GET  /hello  -> {"agent": "jarvis-lan", "name": "<name>"}          (no auth: discovery)
    POST /cmd    -> header X-Token: <token>, body {"action": ...}       (auth required)
        {"action": "open", "app": "记事本"}   whitelist: 记事本/计算器/画图/任务管理器/浏览器/设置
        {"action": "lock"}                    locks the workstation
        {"action": "status"}                  hostname, user, uptime
"""
import argparse
import ctypes
import hmac
import json
import logging
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE / "lan_agent_state.json"
LOG = HERE / "lan_agent.log"
PORT = 18765

APPS = {
    "记事本": "notepad.exe",
    "计算器": "calc.exe",
    "画图": "mspaint.exe",
    "任务管理器": "taskmgr.exe",
    "浏览器": "msedge.exe",
    "设置": "ms-settings:",
}

logging.basicConfig(filename=str(LOG), level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")


def log(msg):
    logging.info(msg)


def load_state(default_name):
    st = {"name": default_name or socket.gethostname(), "token": ""}
    try:
        st.update(json.loads(STATE.read_text(encoding="utf-8")))
    except Exception:
        pass
    if not st.get("token"):
        st["token"] = secrets.token_urlsafe(18)
        STATE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    if default_name:
        st["name"] = default_name
    return st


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


def local_ip():
    """This PC's LAN IPv4: default-route interface first, then hostname lookup."""
    ip = _route_default_ip()
    if ip:
        return ip
    cands = []
    try:
        cands = list(socket.gethostbyname_ex(socket.gethostname())[2])
    except Exception:
        pass
    for c in cands:
        if not c.startswith(("127.", "169.254.", "198.18.")):
            return c
    return cands[0] if cands else "127.0.0.1"


def do_open(app):
    exe = APPS.get(app)
    if not exe:
        return False, f"app not whitelisted: {app}"
    try:
        if exe.endswith(":"):
            subprocess.Popen(["explorer.exe", exe])
        else:
            subprocess.Popen([exe])
    except Exception as exc:
        return False, f"failed to start {exe}: {exc}"
    return True, f"{app}已打开"


def do_status():
    host = socket.gethostname()
    user = os.environ.get("USERNAME", os.environ.get("USER", "?"))
    up = "?"
    try:
        ms = int(ctypes.windll.kernel32.GetTickCount64())
        up = f"{ms // 3600000}小时{(ms % 3600000) // 60000}分"
    except Exception:
        pass
    return True, f"{host}（{user}）在线，已开机 {up}"


class Handler(BaseHTTPRequestHandler):
    server_version = "JarvisLanAgent/1.0"
    state = {"name": "pc", "token": ""}

    def log_message(self, fmt, *args):  # keep the console quiet
        log(fmt % args)

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip("/") == "/hello":
            self._send(200, {"agent": "jarvis-lan", "name": self.state["name"]})
        else:
            self._send(404, {"ok": False, "msg": "not found"})

    def do_POST(self):
        if self.path.rstrip("/") != "/cmd":
            return self._send(404, {"ok": False, "msg": "not found"})
        token = self.headers.get("X-Token", "")
        if not token or not hmac.compare_digest(token, self.state["token"]):
            log("rejected command: bad token")
            return self._send(403, {"ok": False, "msg": "forbidden"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > 4096:
                raise ValueError("body too large")
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except Exception as exc:
            return self._send(400, {"ok": False, "msg": f"bad request: {exc}"})
        action = str(payload.get("action", ""))
        log(f"command: {action} {payload.get('app', '')}")
        if action == "open":
            ok, msg = do_open(str(payload.get("app", "")))
        elif action == "lock":
            threading.Thread(target=self._lock, daemon=True).start()
            ok, msg = True, "已锁屏"
        elif action == "status":
            ok, msg = do_status()
        else:
            return self._send(400, {"ok": False, "msg": f"action not allowed: {action}"})
        return self._send(200 if ok else 400, {"ok": ok, "msg": msg, "name": self.state["name"]})

    @staticmethod
    def _lock():
        time.sleep(0.4)  # let the HTTP reply leave before the screen locks
        ctypes.windll.user32.LockWorkStation()


def install_startup(name):
    startup = (Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu"
               / "Programs" / "Startup")
    startup.mkdir(parents=True, exist_ok=True)
    py = Path(sys.executable).with_name("pythonw.exe")
    if not py.exists():
        py = Path(sys.executable)
    bat = startup / "JarvisLanAgent.bat"
    bat.write_text(f'@echo off\r\nstart "" "{py}" "{Path(__file__).resolve()}" --name {name}\r\n',
                   encoding="mbcs")
    return bat


def main(argv=None):
    p = argparse.ArgumentParser(prog="lan_agent")
    p.add_argument("--name", default=None, help="name Jarvis calls this machine (e.g. shufang)")
    p.add_argument("--port", type=int, default=PORT)
    p.add_argument("--install-startup", action="store_true")
    p.add_argument("--print-config", action="store_true", help="just show state and exit")
    args = p.parse_args(argv)

    st = load_state(args.name)
    Handler.state = st
    ip = local_ip()
    snippet = {"machines": {st["name"]: {"ip": ip, "mac": "", "token": st["token"]}}}
    if args.print_config:
        print(json.dumps(snippet, ensure_ascii=False, indent=2))
        return 0

    srv = ThreadingHTTPServer(("0.0.0.0", args.port), Handler)
    log(f"agent {st['name']} listening on {ip}:{args.port}")
    print("=" * 62)
    print(f" Jarvis LAN 代理已启动：{st['name']}")
    print(f" 本机 IP：{ip}    端口：{args.port}")
    print(f" 令牌：{st['token']}")
    print(" 把下面这段填进主电脑的 lan.json（machines 里加一项）：")
    print(json.dumps(snippet, ensure_ascii=False, indent=2))
    print(" 令牌只留在自己电脑上，不要发给别人。")
    print("=" * 62)
    if args.install_startup:
        bat = install_startup(st["name"])
        print(f"已设置开机自启：{bat}")
    sys.stdout.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
