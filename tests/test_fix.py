import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from src.ai.planning import Planner
from src.ui.decision_bridge import JointAgent


class Fix(unittest.TestCase):
    def fresh(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return JointAgent(Planner(Path(tmp.name), iterations=0))

    def test_compound(self):
        agent = self.fresh()
        turn = list(agent.ask("整體準時率至少97%，在符合條件的方案中，選擇換線時間最短的方案。"))
        self.assertTrue(agent.result, turn)
        self.assertEqual(agent.result["recommended_strategies"], ["delivery_first"])

    def test_forms(self):
        from functools import lru_cache
        from unittest.mock import patch
        from src.ui.decision_adapter import load_candidates
        forms = [
            "整體準時率至少97%，換線時間最短。",
            "整體準時率至少97%，在符合條件的方案中，選擇換線時間最短的方案。",
            "請比較五種策略，先篩選準時率不低於97%的方案，再找出換線時間最短者。",
            "在整體準時率達到97%的前提下，哪一個方案的換線時間最少？",
            "準時率至少97%，並且盡可能降低換線時間。",
            "換線時間最短；整體準時率至少97%。",
            "整體 準時率 至少 ９７ ％、換線 時間 最短！",
            "整體準時率至少97.83%，換線時間最短。",
        ]
        with patch("src.ui.decision_adapter.load_candidates", lru_cache()(load_candidates)):
            for text in forms:
                for prior in ("", "整體準時率至少96%"):
                    with self.subTest(text=text, prior=prior):
                        a = self.fresh()
                        if prior:
                            list(a.ask(prior))
                        list(a.ask(text))
                        r = a.result
                        self.assertFalse(a.state()["pending"])
                        self.assertEqual(r["objective"], "change_min")
                        empty = "97.83" in text
                        self.assertEqual(r["feasible_count"], 0 if empty else 3)
                        self.assertEqual(r["recommended_strategies"], [] if empty else ["delivery_first"])
                        c = next(x for x in r["candidates"] if x["strategy"] == "delivery_first")
                        self.assertEqual((c["on"], c["total"], c["change_min"]), (224, 230, 20070))

    def test_partial(self):
        a = self.fresh()
        list(a.ask("整體準時率至少97%"))
        list(a.ask("換線時間最短"))
        self.assertEqual(a.result["feasible_count"], 3)
        self.assertEqual(a.result["recommended_strategies"], ["delivery_first"])

    def test_dual(self):
        a = self.fresh()
        a.navigate("E03")
        list(a.ask("E03 整體至少95%，A級至少85%。"))
        self.assertEqual(a.result["feasible_count"], 0)
        self.assertEqual(a.result["relaxation_suggestions"]["overall_pct"]["suggested_pct"], "93.10")
        list(a.ask("只放寬整體至93%，保留A級85%。"))
        self.assertEqual(a.result["constraints"], {"overall_pct":"93","a_pct":"85"})
        self.assertEqual(a.result["feasible_candidates"], ["vip_first"])

    def test_pending_inputs(self):
        for text in ("整體至少95%，整體至少93%", "整體至少", "至少97%"):
            for prior in ("", "換線時間最短"):
                with self.subTest(text=text, prior=prior):
                    a = self.fresh()
                    if prior:
                        list(a.ask(prior))
                    list(a.ask(text))
                    self.assertTrue(a.state()["pending"])
                    self.assertFalse(a.decision.context()["constraints"])

    def test_origins(self):
        from src.ui.decision_bridge import Client, LOCAL, VALID, INVALID, UNAVAILABLE
        from tests.test_ai_agent import FakeModel, GOOD, tool
        a = self.fresh()
        a.navigate("E03")
        for output, expected in [(None, LOCAL), (OSError(), UNAVAILABLE),
                                 ({"headline":"999999%"}, INVALID), ({"headline":GOOD}, VALID)]:
            with self.subTest(expected=expected):
                a.client = Client(FakeModel(tool("compare_plans", "vip_first", "manual"), output) if output else None)
                items = list(a.ask("請比較VIP優先"))
                answer = next(i for i in items if i["type"] == "answer")
                self.assertEqual(answer["summary_origin"], expected)
                self.assertEqual(answer["detail"]["counts"]["affected"], 13)
                self.assertEqual(answer["detail"]["counts"]["moved"], 12)
                if output is None:
                    self.assertNotIn("Qwen", str(items))
