"""Integration checks use temporary plans and never contact inference services."""
import tempfile
import unittest
from unittest.mock import Mock, patch

from src.ai.agent import CHOICE
from src.ai.llm import OllamaClient
from src.ai.planning import Planner
from src.ui.decision_bridge import Client, JointAgent, digest
from tests.test_ui_decision_intent import FAULT, DUAL


class JointTests(unittest.TestCase):
    def agent(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return JointAgent(Planner(tmp.name, iterations=0))

    def test_business_to_checked_event(self):
        a = self.agent()
        a.navigate("E03")
        list(a.ask(DUAL))
        self.assertEqual(a.result["feasible_count"], 0)
        list(a.ask("將整體調整至93%，A級維持85%"))
        self.assertEqual(a.result["feasible_candidates"], ["vip_first"])
        list(a.ask("請比較急單優先"))
        list(a.ask("請採用"))
        self.assertFalse(a.adopted)
        a.adopt("vip_first")
        self.assertTrue(a.verified("vip_first"))
        list(a.ask(FAULT))
        u = a.audit
        self.assertEqual(u["parent_sha"], digest(a.scenario.base))
        self.assertEqual(u["parent_sha"], "2e2ccd5d62df61fbc5784cde225c95f0225ff8bbb932a5ad623978d75fab41fe")
        self.assertEqual(u["duration_minutes"], 180)
        self.assertEqual(u["affected"], ["WO26120033", "WO26120167"])
        self.assertEqual(u["teacher_errors"] + u["overlap_after"] + u["newly_late"], [])
        self.assertEqual([u[k]["kpi"]["批次數"] for k in ("before","after")], [602,603])
        self.assertFalse(a.ticket)

    def test_scoped_decision(self):
        a, b = self.agent(), self.agent()
        a.navigate("E03")
        list(a.ask(DUAL))
        list(a.ask("整體準時率敏感度分析"))
        self.assertEqual(a.result["feasible_count"], 0)
        self.assertFalse(b.decision.context()["constraints"])
        a.navigate("E04")
        self.assertIsNone(a.result)
        self.assertFalse(a.decision.context()["constraints"])

    def test_pending(self):
        a = self.agent()
        list(a.ask("C07故障停機3小時"))
        list(a.ask("換線時間最短"))
        self.assertEqual(a.state()["pending"], "event_time")
        a.dismiss()
        self.assertFalse(a.state()["pending"])
        list(a.ask(FAULT))
        self.assertFalse(a.audit)

    def test_disconnect_and_recovery(self):
        with patch("src.ai.llm.urlopen", side_effect=TimeoutError) as mock:
            self.assertFalse(Client(OllamaClient(timeout=3)).available())
            self.assertEqual(mock.call_args.kwargs["timeout"], 3)
        backend = Mock()
        client = Client(backend)
        choice = Client().chat_json("", "請比較成本優先", CHOICE)
        backend.chat_json.side_effect = [None, dict(choice, tool="download"), dict(choice, tool="adopt_plan"),
                                         dict(choice, strategy="bogus"), choice, {"ok": True}]
        for _ in range(4):
            self.assertEqual(client.chat_json("", "請比較VIP優先", CHOICE)["strategy"], "vip_first")
            self.assertIn("備援", client.origin)
        self.assertEqual(client.chat_json("", "成本優先", CHOICE), choice)
        self.assertTrue(client.available())

    def test_fake_kpi(self):
        backend = Mock()
        choice = Client().chat_json("", "請比較VIP優先", CHOICE)
        backend.chat_json.side_effect = [choice, {"headline":"整體準時率999999%"}]
        a = self.agent()
        a.client = Client(backend)
        answer = next(i for i in a.ask("請比較VIP優先") if i["type"]=="answer")
        self.assertNotIn("999999",answer["headline"])
        self.assertNotEqual(answer["source"],"Qwen")
