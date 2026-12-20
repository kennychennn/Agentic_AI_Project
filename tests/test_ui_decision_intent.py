"""Natural input tests: each utterance is parsed, never replaced by a fixture action."""
import json
import unittest
from unittest.mock import patch

from src.ui.decision_adapter import DecisionSession
from src.ui.decision_engine import load_candidates
from src.ui.decision_intent import parse_chinese, respond, EXTERNAL

FAULT = ("現在是12月15日下午3點，C07機台突然故障，預計需要停機3小時，請以我剛才採用的班表為基準"
         "重新排程，列出受影響的工單，以及重新排程前後的準時率、累計延遲時間與急單交付情況。")
FIRST = "請比較五種排程策略，在整體準時率至少97%的限制下，推薦換線時間最短的方案。"
DUAL = "要求整體至少95%，A級至少85%。"
GRAMMAR = [
    ("整體準時率至少 97%", "patch", {"overall_pct":"97"}),
    ("準時率不能低於 95%", "patch", {"overall_pct":"95"}),
    ("整體交期達成率要有 93%", "patch", {"overall_pct":"93"}),
    ("A 級客戶準時率至少 85%", "patch", {"a_pct":"85"}),
    ("VIP 客戶準時率不能低於 85%", "patch", {"a_pct":"85"}),
    ("整體準時率不得低於９７．５％", "patch", {"overall_pct":"97.5"}),
    ("Ａ級工單準時率不低於８０％", "patch", {"a_pct":"80"}),
    ("整體>=90%，VIP至少80%", "patch", {"overall_pct":"90","a_pct":"80"}),
    ("整體下限95.25%", "patch", {"overall_pct":"95.25"}),
    ("A 級維持 85%", "patch", {"a_pct":"85"}),
    ("請將整體改為93%，其他條件不變", "patch", {"overall_pct":"93"}),
    ("把整體放寬到 93%，其他不變", "patch", {"overall_pct":"93"}),
    ("換線時間最短", "objective", "change_min"),
    ("改成換線最少", "objective", "change_min"),
    ("累計延遲最少", "objective", "delay_h"),
    ("總延遲時間最短", "objective", "delay_h"),
    ("盡量不要改動既有工單", "objective", "modified"),
    ("整體準時率最高", "objective", "overall_pct"),
    ("A 級準時率最高", "objective", "a_pct"),
    ("VIP 客戶準時率最高", "objective", "a_pct"),
    ("清空所有限制", "clear", None),
    ("清除全部營運限制", "clear", None),
    ("目前有哪些方案符合", "evaluate", None),
    ("目前有幾種方案合格？", "evaluate", None),
    ("為什麼沒有方案符合", "relax", None),
    ("最少要放寬多少", "relax", None),
    ("為何無解", "relax", None),
    ("整體準時率敏感度分析", "sensitivity", "overall_pct"),
    ("A 級敏感度", "sensitivity", "a_pct"),
    ("目前是哪個情境？", "scenario_query", None),
    ("請直接採用並下載", "adoption_request", None),
    ("C08機台故障2小時", "schedule_event", None),
    (FAULT, "compound_event", None),
]
AMBIGUOUS = ["放寬一點", "提高至95%", "整體至少95%或97%", "整體95%，整體93%",
             "A級85%、VIP85%", "不要取消整體限制", "換線最短且延遲最少", "整體準時率至少",
             "準時率至少97", "整體至少-1%", "整體至少101%", "切換情境", "不要整體準時率95%",
             "整體低於90%", "整體95%並修改未知指標", "不是A級至少85%"]


class Grammar(unittest.TestCase):
    def test_supported(self):
        for text, op, value in GRAMMAR:
            with self.subTest(text=text):
                intent = parse_chinese(text, DecisionSession().context())
                a = intent.get("action", {})
                self.assertEqual(a.get("op", intent["kind"]), op)
                self.assertEqual(a.get("limits", a.get("value", a.get("axis"))), value)

    def test_ambiguity(self):
        for text in AMBIGUOUS:
            with self.subTest(text=text):
                self.assertEqual(parse_chinese(text, DecisionSession().context())["kind"], "clarification")

    def test_event_priority(self):
        event = parse_chinese(FAULT, DecisionSession().context())["event"]
        self.assertEqual((event["machine"], event["start"], event["hours"], event["until"]),
                         ("C07", "12/15 15:00", 3, "12/15 18:00"))
        self.assertTrue(event["requires_adopted_parent"] and event["before_after"])
        self.assertEqual(event["requested"], ["受影響工單","準時率","累計延遲","急單交付"])

    def test_event_does_not_invent_time(self):
        for text in ("C07故障3小時", "2月30日下午3點C07故障3小時"):
            self.assertIsNone(parse_chinese(text, {})["event"]["until"])

    def test_unsupported(self):
        self.assertEqual(respond(DecisionSession(), "明天天氣", 0)["intent"]["kind"], "unsupported")


class Dialog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = {s:load_candidates(s) for s in ("START","E03")}

    def setUp(self):
        self.s = DecisionSession()
        loader = patch("src.ui.decision_adapter.load_candidates", side_effect=self.data.__getitem__)
        loader.start()
        self.addCleanup(loader.stop)

    def ask(self, text):
        return respond(self.s, text, self.s.context()["revision"])["result"]

    def test_abc(self):
        self.assertEqual(self.ask(FIRST)["min_change_min"], 20070)
        self.assertEqual(self.ask("把門檻提高至97.5%")["recommended_strategies"], ["vip_first","balanced"])
        self.assertEqual(self.ask("提高至97.83%")["decision_status"], "no_feasible")

    def test_def(self):
        self.s.switch("E03", 0)
        self.assertEqual(self.ask(DUAL)["feasible_count"], 0)
        r = self.ask("將整體放寬到93%，其他條件不變。")
        self.assertEqual(r["feasible_candidates"], ["vip_first"])
        self.assertEqual(r["constraints"]["a_pct"], "85")
        r = self.ask("取消A級限制")
        self.assertEqual((r["constraints"], r["feasible_count"]), ({"overall_pct":"93"}, 4))

    def test_unknown_amount(self):
        before = self.ask(DUAL)
        r = self.ask("放寬一點")
        self.assertEqual(r["decision_status"], "clarify")
        self.assertEqual(r["constraints"], before["constraints"])

    def test_unknown_referent(self):
        self.ask(DUAL)
        self.assertEqual(self.ask("放寬至93%")["pending"], "metric")

    def test_event_then_goal(self):
        self.ask(FIRST)
        r = self.ask(FAULT)
        self.assertNotIn("candidates", r)
        r = self.ask("換線時間最短")
        self.assertEqual(r["pending"], "event_time")
        self.assertNotIn("candidates", r)
        self.assertEqual(self.s.simulate_confirm("delivery_first",3)["code"], "confirmation_required")
        self.assertFalse(self.s.can_download("delivery_first",4))

    def test_adoption_redirect(self):
        self.ask(FIRST)
        self.assertIsNone(self.ask("請直接採用並下載"))
        self.assertFalse(self.s.can_download("delivery_first",1))

    def test_why_relax(self):
        self.s.switch("E03",0)
        r = self.ask(DUAL)
        self.assertEqual(self.ask("為什麼沒有方案符合"), r)
        self.assertEqual(self.ask("最少要放寬多少"), r)

    def test_change_goal(self):
        self.ask(FIRST)
        r = self.ask("改成累計延遲最少")
        self.assertEqual((r["objective"], r["constraints"]), ("delay_h", {"overall_pct":"97"}))

    def test_remove_clear(self):
        self.ask(DUAL)
        self.assertEqual(self.ask("取消整體限制")["constraints"], {"a_pct":"85"})
        self.assertEqual(self.ask("清空所有限制")["constraints"], {})

    def test_read_only(self):
        r = self.ask(FIRST)
        self.assertEqual(self.ask("目前有哪些方案符合"), r)
        self.assertTrue(self.ask("A級敏感度")["bands"])

    def test_direction_conflict(self):
        self.ask(FIRST)
        self.assertEqual(self.ask("放寬到99%")["pending"], "value")

    def test_two_sessions(self):
        self.ask(FIRST)
        other = DecisionSession("E03")
        self.assertEqual(respond(other, DUAL, 0)["result"]["feasible_count"], 0)
        self.assertEqual(self.ask("哪些方案符合")["feasible_count"], 3)

    def test_stale_message(self):
        self.ask(FIRST)
        self.assertEqual(respond(self.s, "清空所有限制", 0)["result"]["code"], "stale")

    def test_confirm_then_event(self):
        self.ask(FIRST)
        self.s.simulate_confirm("delivery_first",1)
        self.ask("C07機台故障3小時並要求分析前後KPI")
        self.s.dismiss_pending(3)
        self.assertFalse(self.s.can_download("delivery_first",4))

    def test_nested_pending(self):
        self.ask("放寬一點")
        self.ask(FAULT)
        self.assertEqual(self.s.dismiss_pending(2)["pending"], "value")

    def test_model_equivalence(self):
        local = self.ask(FIRST)
        intent = parse_chinese(FIRST, DecisionSession().context())
        r = respond(DecisionSession(), json.dumps(intent), 0, model=True)
        self.assertEqual((r["source"], r["result"]), (EXTERNAL, local))

    def test_model_cannot_clear_pending(self):
        self.ask(FAULT)
        raw = '{"kind":"business_followup","action":{"op":"objective","value":"change_min"}}'
        self.assertEqual(respond(self.s, raw, 1, model=True)["result"]["pending"], "event_time")

    def test_untrusted_json(self):
        good = dict(kind="business_decision", action={"op":"evaluate"})
        raw = [json.dumps(dict(good, **{k:1})) for k in
               ("expected_revision","session_id","scenario","confirmation","KPI","candidates","adoption_eligible")]
        raw += [json.dumps(dict(good,action={"op":op})) for op in
                ("adopt","confirm","cancel","dismiss_pending","resolve","download","switch")]
        raw += ['{"kind":"business_decision","action":{"op":"patch","limits":{"a_pct":"1","a_pct":"2"}}}',
                '{"kind":"clarification","action":{"op":"clear"}}']
        for item in raw:
            with self.subTest(item=item):
                self.assertEqual(respond(self.s, item, 0, model=True)["result"]["decision_status"], "error")
                self.assertEqual(self.s.context()["revision"], 0)


class Duration(unittest.TestCase):
    def test_mixed_duration_regression(self):
        e = parse_chinese("12月15日下午3點C07故障停機3小時30分鐘", {})["event"]
        self.assertEqual((e["start"], e["until"], e.get("duration_minutes"), e["hours"]),
                         ("12/15 15:00", "12/15 18:30", 210, 3.5))

    def test_minutes(self):
        for raw, expected in [("3小時",180), ("3個小時",180), ("3小時30分鐘",210),
                              ("3小時半",210), ("1.5小時",90), ("半小時",30),
                              ("90分鐘",90), ("45分鐘",45), ("2小時15分",135)]:
            with self.subTest(raw=raw):
                e = parse_chinese("12月15日下午3點C07故障停機"+raw, {})["event"]
                self.assertEqual(e["duration_minutes"], expected)
                self.assertAlmostEqual(e["hours"]*60, expected)

    def test_calendar(self):
        for t, expected in [("12月15日下午3點30分", "12/15 17:30"),
                            ("12月15日下午3點半", "12/15 17:30"),
                            ("12/15 23:30", "12/16 01:30"), ("1月31日23:30", "02/01 01:30")]:
            with self.subTest(t=t):
                self.assertEqual(parse_chinese(t+"C07停機2小時", {})["event"]["until"], expected)

    def test_ambiguous_event(self):
        for text in ("2月30日15:00C07停機2小時", "12月15日15:00C07停機-2小時",
                     "12月15日15:00C07停機0分鐘", "12月15日15:00C07故障3小時或2小時",
                     "12月15日15:00C07停機2小時，18:00恢復", "23:30 C07停機2小時",
                     "12月15日15:00C07故障1.111小時", "12月15日15:00C07故障2小時15秒",
                     "12月15日下午3點和4點C07故障3小時", "12月15日15:00C07故障3小時-5分鐘"):
            with self.subTest(text=text):
                self.assertIsNone(parse_chinese(text, {})["event"]["until"])
        self.assertIsNone(parse_chinese("12月15日15:00C07和C08故障3小時", {})["event"]["machine"])

    def test_negatives(self):
        self.assertNotIn("event", parse_chinese("C07沒有故障", {}))
        self.assertEqual(parse_chinese("不要取消整體限制", {})["kind"], "clarification")
