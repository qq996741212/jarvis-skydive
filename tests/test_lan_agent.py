"""HTTP-level tests for lan_agent.py (no real LAN, random port, no lock test).

Run:  .venv\\Scripts\\python.exe tests\\test_lan_agent.py
"""
import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import lan_agent  # noqa: E402


def call(port, path, payload=None, token=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data,
                                 method="POST" if data is not None else "GET")
    if token:
        req.add_header("X-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def main():
    token = "test-token-123"
    lan_agent.Handler.state = {"name": "testbox", "token": token}
    srv = ThreadingHTTPServer(("127.0.0.1", 0), lan_agent.Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        code, body = call(port, "/hello")
        print("hello              ->", code, body)
        assert code == 200 and body == {"agent": "jarvis-lan", "name": "testbox"}

        code, body = call(port, "/cmd", {"action": "status"})
        print("no token           ->", code, body)
        assert code == 403

        code, body = call(port, "/cmd", {"action": "status"}, token="wrong")
        print("wrong token        ->", code, body)
        assert code == 403

        code, body = call(port, "/cmd", {"action": "status"}, token=token)
        print("status             ->", code, body)
        assert code == 200 and body["ok"] and "在线" in body["msg"]

        code, body = call(port, "/cmd", {"action": "shutdown"}, token=token)
        print("unknown action     ->", code, body)
        assert code == 400 and "not allowed" in body["msg"]

        code, body = call(port, "/cmd", {"action": "open", "app": "cmd.exe"}, token=token)
        print("non-whitelisted app->", code, body)
        assert code == 400 and "not whitelisted" in body["msg"]

        # success path without launching anything: stub Popen inside the agent module
        launched = []
        real_popen = lan_agent.subprocess.Popen
        lan_agent.subprocess.Popen = lambda args, *a, **kw: launched.append(args)
        try:
            code, body = call(port, "/cmd", {"action": "open", "app": "记事本"}, token=token)
        finally:
            lan_agent.subprocess.Popen = real_popen
        print("open 记事本(stub)  ->", code, body, launched)
        assert code == 200 and body["ok"] and launched == [["notepad.exe"]]

        code, body = call(port, "/nope", token=token)
        print("404                ->", code, body)
        assert code == 404
    finally:
        srv.shutdown()
    print("PASS")


if __name__ == "__main__":
    main()
