"""組員四：Agent 本機伺服器與頁面的測試。"""
from http.client import HTTPConnection
import json
from pathlib import Path
import re
from threading import Thread
import unittest

from src.ui.agent_server import MAX_SESSIONS, in_use, serve

PAGE = Path(__file__).parents[1] / "docs/agent.html"


class FakeAgent:
    scenarios, names = {"START": None}, {"vip_first": "急單優先"}

    def __init__(self):
        self.adopted = []

    def state(self):
        return {"scenario": "START"}

    def select(self, scenario_id):
        return {"scenario": scenario_id}

    def adopt(self, plan):
        if plan != "vip_first":
            raise ValueError("只能採用畫面上的方案")
        self.adopted.append(plan)
        return {"adopted": plan}

    def ask(self, text):
        yield {"type": "step", "label": "看懂問題"}
        if text == "壞掉":
            raise RuntimeError("內部細節")
        yield {"type": "reply", "text": text}


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.agents = []
        self.app, self.server = serve(self.make_agent, 0)
        self.port = self.server.server_port
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def make_agent(self, key):
        self.agents.append(FakeAgent())
        return self.agents[-1]

    def request(self, method, path, body=None, **headers):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(connection.close)
        headers = {"Content-Type": "application/json", **{k.replace("_", "-"): v for k, v in headers.items()}}
        connection.request(method, path, None if body is None else json.dumps(body).encode(), headers)
        response = connection.getresponse()
        self.cookie = (response.getheader("Set-Cookie") or "").split(";")[0]
        return response.status, response.read().decode("utf-8")

    def test_only_listens_on_this_computer(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_serves_page_and_state(self):
        self.assertIn("排程 Agent", self.request("GET", "/agent.html")[1])
        self.assertEqual(json.loads(self.request("GET", "/api/state")[1])["scenario"], "START")

    def test_ask_streams_one_json_per_line(self):
        status, body = self.request("POST", "/api/ask", {"text": "急單優先"})
        self.assertEqual((status, [json.loads(x)["type"] for x in body.splitlines()]), (200, ["step", "reply"]))

    def test_failure_is_reported_without_details(self):
        body = self.request("POST", "/api/ask", {"text": "壞掉"})[1]
        self.assertEqual(json.loads(body.splitlines()[-1])["tone"], "error")
        self.assertNotIn("內部細節", body)
        self.assertEqual(self.request("POST", "/api/ask", {"text": "好"})[0], 200)      # 鎖有放開

    def test_other_sites_are_refused(self):
        for headers in ({"Origin": "https://example.com"}, {"Host": "example.com"}, {"Content_Type": "text/plain"}):
            self.assertEqual(self.request("POST", "/api/adopt", {"plan": "vip_first"}, **headers)[0], 403, headers)
        self.assertEqual(self.agents, [])

    def test_bad_input(self):
        for path, body, status in (("/api/ask", {"text": " "}, 400), ("/api/ask", {"text": "a" * 501}, 400),
                                   ("/api/ask", [], 400), ("/api/event", {"id": "../x"}, 404),
                                   ("/api/adopt", {"plan": "cost_first"}, 400), ("/api/none", {}, 404)):
            self.assertEqual(self.request("POST", path, body)[0], status, (path, body))
        self.assertEqual(self.request("GET", "/api/plan.csv?scenario=START&plan=../../x")[0], 404)

    def test_one_question_at_a_time(self):
        self.request("GET", "/api/state")
        mine = self.cookie
        with next(iter(self.app.sessions.values())).lock:
            self.assertEqual(self.request("POST", "/api/ask", {"text": "急單優先"}, Cookie=mine)[0], 409)

    def test_each_browser_has_its_own_conversation(self):
        self.request("POST", "/api/adopt", {"plan": "vip_first"})
        first = self.cookie
        self.request("GET", "/api/state")       # 沒有帶 cookie，視為另一台電腦
        self.assertNotEqual(self.cookie, first)
        self.request("GET", "/api/state", Cookie=first)
        self.assertEqual(self.cookie, first)
        self.assertEqual([a.adopted for a in self.agents], [["vip_first"], []])

    def test_unknown_session_gets_a_new_one(self):
        self.request("GET", "/api/state", Cookie="agent_session=../../x")
        self.assertNotIn("../../x", self.app.sessions)
        self.assertEqual(len(self.app.sessions), 1)

    def test_old_sessions_are_dropped(self):
        for _ in range(MAX_SESSIONS + 5):
            self.request("GET", "/api/state")
        self.assertEqual(len(self.app.sessions), MAX_SESSIONS)

    def test_second_person_waits_in_line(self):
        found = []
        self.app.engine.acquire()
        asking = Thread(target=lambda: found.append(self.request("POST", "/api/ask", {"text": "急單優先"})[1]))
        asking.start()
        asking.join(0.3)
        self.assertEqual(found, [])
        self.app.engine.release()
        asking.join(5)
        steps = [json.loads(x) for x in found[0].splitlines()]
        self.assertEqual([s.get("label") for s in steps], ["排隊", "排隊", "看懂問題", None])
        self.assertFalse(self.app.engine.locked())

    def test_detects_a_running_server(self):
        self.assertTrue(in_use(self.port))

    def test_share_accepts_only_the_published_address(self):
        _, server = serve(self.make_agent, 0, share="192.0.2.7")
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        Thread(target=server.serve_forever, daemon=True).start()
        self.assertEqual(server.server_address[0], "0.0.0.0")
        self.port = server.server_port
        self.assertEqual(self.request("GET", "/api/state", Host=f"192.0.2.7:{self.port}")[0], 200)
        self.assertEqual(self.request("GET", "/api/state", Host=f"example.com:{self.port}")[0], 403)
        self.assertEqual(self.request("GET", "/../AGENTS.md")[0], 404)      # 只提供 docs/ 的檔案


class PageTests(unittest.TestCase):
    def test_page_never_renders_text_as_html(self):
        self.assertIsNone(re.search(r"innerHTML|insertAdjacentHTML|document\.write", PAGE.read_text(encoding="utf-8")))

    def test_page_explains_how_to_start_when_offline(self):
        self.assertIn("-m src.ui.agent_server", PAGE.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
