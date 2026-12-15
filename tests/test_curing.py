"""組員二：硫化排程（src/scheduling/curing）。

班表一律交給課程 ZIP 內的 check_schedule.py 判定，測試不另外重寫排程限制。
需要先安裝根目錄 requirements.txt 的套件。
"""
import json
from pathlib import Path
import unittest

from src.scheduling.curing.course import dataset
from src.scheduling.curing.decoder import Problem
from src.scheduling.curing.events import freeze
from src.scheduling.curing.preview import (
    ARCHIVE, EVENTS, OUTPUT, PreviewContext, preview_curing_schedule, recommend_previews,
)
from src.scheduling.curing.search import solve
from src.scheduling.curing.stability import STRATEGIES, priority

EXAMPLES = Path(__file__).parents[1] / "src/scheduling/curing/agent_examples.json"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class StrategyTests(unittest.TestCase):
    def test_preferences(self):
        # missing, A missed, all missed, hours, molds, scrap kg, setup minutes
        a = (0, 0, 6, 10, 3, 30, 90)
        b = (0, 1, 2, 10, 2, 20, 60)
        for policy in STRATEGIES:
            with self.subTest(policy=policy):
                left = priority(a, 40, 10, policy)
                right = priority(b, 0, 0, policy)
                self.assertEqual(left < right, policy == "vip_first")
                self.assertLess(left, priority((1, 0, 0, 0, 0, 0, 0), 0, 0, policy))

    def test_only_strategy_is_model_controlled(self):
        ctx = PreviewContext(event="E03")
        self.assertEqual(preview_curing_schedule(ctx, strategy="vip_first", seed=5)["status"],
                         "invalid_strategy")
        self.assertEqual(preview_curing_schedule(ctx, strategy="balanced")["status"],
                         "missing_context")

    def test_comparison_requires_same_baseline(self):
        rows = [pair["response"] for pair in read_json(EXAMPLES)]
        self.assertEqual(recommend_previews(rows)["selected"]["vip_first"], "vip_first")
        rows[0]["base_sha256"] = "other"
        self.assertEqual(recommend_previews(rows)["status"], "invalid_context")


class CourseCheckerTests(unittest.TestCase):
    """用課程檢核器驗收新產生的班表與 outputs/curing 的存檔。"""

    @classmethod
    def setUpClass(cls):
        context = dataset(ARCHIVE)
        cls.checker, cls.manual = context.__enter__()
        cls.addClassCleanup(context.__exit__, None, None, None)
        cls.data = cls.checker.load_data()

    def assert_passes(self, data, path, kpi, base=None, at=None):
        errors, actual, _ = self.checker.check(data, self.checker.read_schedule(path), base, at)
        self.assertEqual(errors, [], f"{path} 有違規")
        self.assertEqual(json.loads(json.dumps(actual)), kpi, f"{path} 的 KPI 和存檔不一致")

    def test_generated_schedules_have_no_violation(self):
        problem = Problem(self.checker, self.data)
        greedy, best, _ = solve(problem, iterations=10, seed=42)
        self.assertLessEqual(best.score, greedy.score)
        for name, solution in (("greedy", greedy), ("vns", best)):
            with self.subTest(method=name):
                rows = [dict(row, line=i) for i, row in enumerate(solution.rows, 2)]
                errors, kpi, _ = self.checker.check(self.data, rows)
                self.assertEqual(errors, [])
                self.assertEqual(kpi["未排產條數"], 0)

    def test_archived_static_schedules(self):
        names = {OUTPUT / f"{name}.csv" for name in ("manual", "greedy", "vns")}
        names |= {OUTPUT / "strategies/static_42_360" / s / "schedule.csv" for s in STRATEGIES}
        for path in sorted(names):
            with self.subTest(path=path.relative_to(OUTPUT).as_posix()):
                kpi = read_json(path.with_name(f"{path.stem}_kpi.json"))["KPI"]
                self.assert_passes(self.data, path, kpi)

    def test_archived_event_chains(self):
        # 每一版都以前一版為 base，確認已開始的批次沒有被改動。
        # vns.csv 是三條重排鏈共同的起點，換掉它卻沒重跑重排時，這裡會失敗。
        by_event = {name: self.checker.load_data(event_id=name) for name in EVENTS}
        for chain in ("events", "events_stable", "events_balanced"):
            base = OUTPUT / "vns.csv"
            for name in EVENTS:
                data = by_event[name]
                path = OUTPUT / chain / f"{name}.csv"
                with self.subTest(chain=chain, event=name):
                    kpi = read_json(path.with_name(f"{name}_kpi.json"))["KPI"]
                    self.assert_passes(data, path, kpi, self.checker.read_schedule(base),
                                       data["events"][-1]["t"])
                base = path

    def test_archived_e03_strategies(self):
        data = self.checker.load_data(event_id="E03")
        base = OUTPUT / "events_stable/E02.csv"
        for strategy in STRATEGIES:
            path = OUTPUT / "strategies/E03_45_120" / strategy / "schedule.csv"
            with self.subTest(strategy=strategy):
                kpi = read_json(path.with_name("schedule_kpi.json"))["KPI"]
                self.assert_passes(data, path, kpi, self.checker.read_schedule(base),
                                   data["events"][-1]["t"])

    def test_breakdown_before_first_cycle_needs_manual_handling(self):
        # 換線途中故障時產量為 0，R1 與 R14 無法同時滿足，必須明確中止，不可輸出違規班表。
        event = self.checker.load_data(event_id="E02")["events"][-1]
        at = event["t"]
        row = dict(next(r for r in self.manual if r["press"] == event["row"]["機台"]),
                   cs=at - 25, ps=at + 20, pe=at + 620)
        with self.assertRaisesRegex(ValueError, "需要人工處理"):
            freeze(self.data, [row], event)


if __name__ == "__main__":
    unittest.main()
