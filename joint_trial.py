"""Local-only integration harness. Run from a clean project copy."""
import argparse
import json
from http.client import HTTPConnection, HTTPException
import os
from functools import partial
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from src.ui import agent_server as server
from src.ai.llm import DEFAULT_MODEL, ModelError
from src.ui.decision_bridge import JointAgent, Client


class LocalOllama:
    """Loopback-only chat_json adapter for the decision site, with no proxy or redirects."""
    model = DEFAULT_MODEL
    direct_explanations = True

    def __init__(self, port):
        self.port = port

    def chat_json(self, system, user, schema):
        body = {
            "model": self.model, "stream": False, "think": False, "format": schema,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": 0, "seed": 42, "num_ctx": 8192},
        }
        connection = HTTPConnection("127.0.0.1", self.port, timeout=45)
        try:
            connection.request("POST", "/api/chat", json.dumps(body).encode(),
                               {"Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status != 200:
                raise ModelError(f"Ollama HTTP {response.status}")
            raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ModelError("模型回傳內容過長")
            packet = json.loads(raw)
            if packet["model"] != self.model or packet["done"] is not True:
                raise ModelError("模型回傳的身分不符或產生尚未完成")
            def unique(items):
                if len(dict(items)) != len(items):
                    raise ValueError("duplicate field")
                return dict(items)
            result = json.loads(packet["message"]["content"], object_pairs_hook=unique)
            if not isinstance(result, dict):
                raise ModelError("模型回傳格式不符")
            return result
        except (HTTPException, OSError) as exc:
            raise ModelError("無法連線到指定的 Ollama 服務") from exc
        except (ValueError, KeyError, TypeError, RecursionError) as exc:
            raise ModelError("模型回傳格式不符") from exc
        finally:
            connection.close()


def site_backend(port):
    """The decision website accepts only tool and focus selections after startup."""
    transport = LocalOllama(port)
    transport.guided = True
    return transport


class Handler(server.Handler):
    page = "/decision.html"

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ("/", "/agent.html"):
            self.path = self.page
        if path == "/api/state" and self.allowed():
            session = self.open_session()
            with session.lock:
                return self.send_json(dict(session.agent.state(), model=self.app.model))
        return super().do_GET()

    def act(self, agent, path, body):
        fields = {"/api/event":"id", "/api/adopt":"plan", "/api/ask":"text",
                  "/api/cancel":None, "/api/dismiss":None}
        key = fields.get(path)
        if (path not in fields or set(body) != ({"seq", key} if key else {"seq"})
                or key and not isinstance(body[key], str)):
            return self.send_json({"error":"無效操作"}, 400)
        if type(body["seq"]) is not int or body["seq"] != agent.seq:
            return self.send_json({"error":"版本過期，請重新整理並核對狀態"}, 409)
        if path == "/api/ask":
            if not body[key].strip() or len(body[key]) > server.MAX_TEXT:
                return self.send_json({"error":"問題長度不符"}, 400)
            agent.seq += 1
            return super().act(agent, path, body)
        with self.app.engine:
            try:
                action = {"/api/event":agent.navigate, "/api/adopt":agent.adopt,
                          "/api/cancel":agent.revoke, "/api/dismiss":agent.dismiss}[path]
                action(body[key]) if key else action()
            except ValueError as err:
                return self.send_json({"error":str(err)}, 400)
            agent.seq += 1
            self.send_json(agent.state())

    def send_plan(self, session, query):
        with session.lock, self.app.engine:
            a = session.agent
            kind = query.get("plan", [""])[0]
            scene = a.scenario.id
            if (query != dict(plan=[kind], scenario=[scene], seq=[str(a.seq)])
                    or not a.verified(kind)):
                return self.send_json({"error":"需重新確認班表"}, 409)
            data = a.planner.get(a.scenario, kind)[0].with_suffix(".csv").read_bytes()
            if sha256(data).hexdigest() != a.ticket[2]:
                return self.send_json({"error":"班表已更新"}, 409)
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition", f'attachment; filename="{scene}_{kind}.csv"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8350)
    parser.add_argument("--ollama", action="store_true")
    parser.add_argument("--authorized-qwen", action="store_true")
    parser.add_argument("--ollama-port", type=int, help="Ollama 在 127.0.0.1 的連接埠，預設 11434")
    args = parser.parse_args()
    if args.ollama and not (args.authorized_qwen and os.getenv("MFACTORY_QWEN") == "authorized"):
        parser.error("啟用 Qwen 前須取得授權，設定 MFACTORY_QWEN 並明示 --authorized-qwen")
    if (args.authorized_qwen or args.ollama_port is not None) and not args.ollama:
        parser.error("請同時指定 --ollama")
    if not 1 <= args.port <= 65535:
        parser.error("invalid port")
    ollama_port = 11434 if args.ollama_port is None else args.ollama_port
    if args.ollama and (not 1 <= ollama_port <= 65535 or ollama_port == args.port):
        parser.error("模型連接埠須為 1 至 65535，且須與網站連接埠不同")
    server.COOKIE = f"joint_c1_{args.port}"
    backend = site_backend(ollama_port) if args.ollama else None
    with TemporaryDirectory() as root:
        def make(key):
            folder = Path(root)/key
            folder.mkdir()
            return JointAgent(server.Planner(folder, iterations=0), backend)
        app = server.App(make)
        with server.ThreadingHTTPServer(("127.0.0.1", args.port), partial(Handler, app=app)) as http:
            ready = Client(backend).available()
            app.model = dict(ready=ready, note=backend.model if ready else "Ollama 啟動探測未通過，請查看本輪來源" if backend else "本機規則 · 未啟用模型")
            print(http.server_address, flush=True)
            try:
                http.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
