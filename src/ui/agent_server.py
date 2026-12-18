"""組員四：排程 Agent 的本機伺服器。只用標準函式庫，提供 docs/ 的網頁和對話 API。

.venv/bin/python -m src.ui.agent_server            開啟 http://127.0.0.1:8000/agent.html
.venv/bin/python -m src.ui.agent_server --port 8080
.venv/bin/python -m src.ui.agent_server --share        同一個 Wi-Fi 的電腦也能開啟

預設只接受這台電腦的連線。加上 --share 才開放區域網路，沒有密碼，用完請關閉。
即時算出的班表放在暫存資料夾，關閉後就刪除，不會改到 outputs/。
"""
import argparse
from collections import OrderedDict
from contextlib import closing
from functools import partial
from http.cookies import CookieError, SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from secrets import token_urlsafe
import socket
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from urllib.parse import parse_qs, urlsplit

from src.ai.agent import Agent
from src.ai.llm import ModelError, OllamaClient
from src.ai.planning import Planner

DOCS = Path(__file__).parents[2] / "docs"
MAX_TEXT = 500
MAX_BODY = 10_000
MAX_SESSIONS = 20
COOKIE = "agent_session"


class Session:
    """一個瀏覽器的對話。每台電腦各自選事件、採用方案，互不影響。"""

    def __init__(self, agent):
        self.agent, self.lock = agent, Lock()      # 同一個瀏覽器一次只處理一個請求


class App:
    def __init__(self, make_agent, client=None):
        self.make_agent, self.client = make_agent, client
        self.sessions, self.guard = OrderedDict(), Lock()
        self.engine = Lock()        # 模型和排程很吃資源，所有人輪流使用
        self.hosts = {"127.0.0.1", "localhost"}
        self.model = {"ready": False, "note": "正在載入模型"}

    def session(self, key):
        """回傳 (代號, 對話)。沒見過的代號會換發新的，不採用對方自己指定的。"""
        with self.guard:
            if key not in self.sessions:
                for old in [k for k, s in self.sessions.items() if not s.lock.locked()]:
                    if len(self.sessions) < MAX_SESSIONS:
                        break
                    del self.sessions[old]      # 太多人時，先清掉最久沒用的
                key = token_urlsafe(16)
                self.sessions[key] = Session(self.make_agent(key))
            self.sessions.move_to_end(key)
            return key, self.sessions[key]

    def warm_up(self):
        """先讓模型載入記憶體，第一個問題才不會等太久。"""
        try:
            with self.engine:
                self.client.chat_json("回答 ok。", "ok", {
                    "type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]})
            self.model = {"ready": True, "note": getattr(self.client, "model", "模型")}
        except ModelError as error:
            self.model = {"ready": False, "note": str(error)}


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, app, **kwargs):
        self.app, self.key = app, None
        super().__init__(*args, directory=str(DOCS), **kwargs)

    def log_message(self, *args):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        if self.key:
            self.send_header("Set-Cookie", f"{COOKIE}={self.key}; Path=/; HttpOnly; SameSite=Strict")
        super().end_headers()

    def open_session(self):
        try:
            found = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
        except CookieError:
            found = None
        self.key, session = self.app.session(found and found.value)
        return session

    def allowed(self) -> bool:
        """擋下其他網站借使用者的瀏覽器呼叫 API。網址必須是伺服器自己公布的位址。"""
        allowed = {f"{name}:{self.server.server_port}".lower() for name in self.app.hosts}
        origin = self.headers.get("Origin")
        return (self.headers.get("Host", "").lower() in allowed
                and (origin is None or urlsplit(origin).netloc.lower() in allowed))

    def send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlsplit(self.path)
        if not url.path.startswith("/api/"):
            return super().do_GET()
        if not self.allowed():
            return self.send_json({"error": "請用啟動時顯示的網址開啟"}, 403)
        session = self.open_session()
        if url.path == "/api/state":
            return self.send_json({**session.agent.state(), "model": self.app.model})
        if url.path == "/api/plan.csv":
            return self.send_plan(session, parse_qs(url.query))
        self.send_json({"error": "沒有這個功能"}, 404)

    def send_plan(self, session, query):
        agent = session.agent
        scenario, kind = (query.get(k, [""])[0] for k in ("scenario", "plan"))
        if scenario not in agent.scenarios or kind not in agent.names:
            return self.send_json({"error": "沒有這份班表"}, 404)
        with self.app.engine:       # 班表還沒算過時會即時計算
            body = Path(f"{agent.planner.get(agent.scenarios[scenario], kind)[0]}.csv").read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition", f'attachment; filename="{scenario}_{kind}.csv"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if not self.allowed() or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            return self.send_json({"error": "只接受本頁送出的 JSON"}, 403)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 <= length <= MAX_BODY:
                raise ValueError
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self.send_json({"error": "內容不是有效的 JSON"}, 400)
        session = self.open_session()
        if not session.lock.acquire(blocking=False):
            return self.send_json({"error": "Agent 正在處理上一個問題，請稍候"}, 409)
        try:
            self.act(session.agent, urlsplit(self.path).path, body)
        finally:
            session.lock.release()

    def act(self, agent, path, body):
        if path == "/api/event":
            if body.get("id") not in agent.scenarios:
                return self.send_json({"error": "沒有這個事件"}, 404)
            return self.send_json(agent.select(body["id"]))
        if path == "/api/adopt":
            try:
                return self.send_json(agent.adopt(body.get("plan")))
            except ValueError as error:
                return self.send_json({"error": str(error)}, 400)
        if path == "/api/ask":
            text = body.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
                return self.send_json({"error": f"請輸入 1 到 {MAX_TEXT} 個字"}, 400)
            return self.stream(self.in_turn(agent.ask(text)))
        self.send_json({"error": "沒有這個功能"}, 404)

    def in_turn(self, items):
        """別人正在問時先排隊，並讓畫面知道在等什麼。"""
        waited = not self.app.engine.acquire(blocking=False)
        if waited:
            yield {"type": "step", "label": "排隊", "state": "running", "note": "等前一個問題處理完"}
            self.app.engine.acquire()
        try:
            if waited:
                yield {"type": "step", "label": "排隊", "state": "done", "note": "輪到你了"}
            yield from items
        finally:
            self.app.engine.release()

    def stream(self, items):
        """一行一個 JSON，做完一步就送一步。"""
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.end_headers()
        try:
            with closing(items):        # 使用者中途離開也要放開排隊的位置
                for item in items:
                    self.wfile.write((json.dumps(item, ensure_ascii=False) + "\n").encode("utf-8"))
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass        # 使用者關掉網頁
        except Exception as error:      # 已經開始回傳，只能把錯誤當成最後一則訊息
            print(f"處理問題時發生錯誤：{type(error).__name__}: {error}", flush=True)
            self.wfile.write((json.dumps({"type": "reply", "text": "處理時發生錯誤，請換個說法再試一次。", "lines": [],
                                          "tone": "error"}, ensure_ascii=False) + "\n").encode("utf-8"))


def lan_address():
    """這台電腦在區域網路的 IP。connect 只用來查路由，UDP 不會真的送出資料。"""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
            address = probe.getsockname()[0]
        except OSError:
            return None
    return None if address.startswith("127.") else address


def in_use(port) -> bool:
    """macOS 允許兩個伺服器共用同一個連接埠，會連到舊的那個，所以啟動前先問問看。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(1)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def serve(make_agent, port=8000, client=None, share=None):
    """share 是要對外公布的 IP；沒給就只接受這台電腦。"""
    app = App(make_agent, client)
    if share:
        app.hosts.add(share)
    return app, ThreadingHTTPServer((share and "0.0.0.0" or "127.0.0.1", port), partial(Handler, app=app))


def main():
    parser = argparse.ArgumentParser(description="排程 Agent 伺服器")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--share", action="store_true", help="開放同一個 Wi-Fi 的電腦連線")
    args = parser.parse_args()
    try:
        import openpyxl, pandas  # noqa: F401, E401
    except ImportError:
        parser.exit(1, "缺少套件，請先執行：python3 -m pip install -r requirements.txt\n")
    if in_use(args.port):
        parser.exit(1, f"連接埠 {args.port} 已經有程式在使用。請先關閉之前啟動的 Agent，或改用 --port 8080。\n")
    share = lan_address() if args.share else None
    if args.share and not share:
        parser.exit(1, "找不到區域網路位址，請先連上 Wi-Fi 再啟動。\n")
    client = OllamaClient()
    with TemporaryDirectory(prefix="agent-plans-") as work:
        def make_agent(key):
            folder = Path(work) / key
            folder.mkdir()
            return Agent(Planner(folder), client)
        app, server = serve(make_agent, args.port, client, share)
        Thread(target=app.warm_up, daemon=True).start()
        print(f"排程 Agent 已啟動（按 Ctrl+C 結束）\n  這台電腦：http://127.0.0.1:{args.port}/agent.html", flush=True)
        if share:
            print(f"  同一個 Wi-Fi 的電腦：http://{share}:{args.port}/agent.html\n"
                  "  沒有密碼，知道網址的人都能使用。換 Wi-Fi 後請重新啟動。", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\n已結束")


if __name__ == "__main__":
    main()
