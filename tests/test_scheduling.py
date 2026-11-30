"""組員二：排程引擎。

這裡用寫在測試裡的工單，不讀 data/scenario.json，
這樣組員一改模擬案例時，不會讓排程引擎的測試跟著壞掉。
"""
import unittest

from src.contracts import Order
from src.scheduling.engine import build_schedules, evaluate
from tests.checks import assert_valid_schedule

SETTINGS = {
    "shift_start_minute": 480,   # 08:00
    "shift_end_minute": 1020,    # 17:00
    "initial_family": "Y",
    "changeover_minutes": 45,
    "scenario_name": "測試案例",
}

# 和初版教學案例相同的四張工單
ORDERS = (
    Order("A", "X", 120, due_minute=930, material_ready_minute=480),
    Order("B", "Y", 120, due_minute=720, material_ready_minute=480),
    Order("C", "X", 90, due_minute=705, material_ready_minute=480),
    Order("D", "Y", 60, due_minute=630, material_ready_minute=480, urgent=True),
)


def sequence(result):
    return [item.order_id for item in result.items]


class BuildSchedulesTest(unittest.TestCase):
    def test_both_schedules_pass_acceptance_checks(self):
        baseline, proposed = build_schedules(ORDERS, SETTINGS)
        assert_valid_schedule(self, baseline, ORDERS, SETTINGS)
        assert_valid_schedule(self, proposed, ORDERS, SETTINGS)

    def test_baseline_is_sorted_by_due_date(self):
        baseline, _ = build_schedules(ORDERS, SETTINGS)
        self.assertEqual(sequence(baseline), ["D", "C", "B", "A"])
        self.assertEqual(baseline.method, "依交期排序")

    def test_proposed_is_feasible_and_not_worse_than_baseline(self):
        baseline, proposed = build_schedules(ORDERS, SETTINGS)
        self.assertTrue(proposed.feasible)
        self.assertTrue(baseline.feasible)
        self.assertLessEqual(proposed.total_tardiness_minutes, baseline.total_tardiness_minutes)

    def test_known_result_for_teaching_case(self):
        """固定已知答案：之後換演算法時，結果變了要能馬上發現。"""
        baseline, proposed = build_schedules(ORDERS, SETTINGS)
        self.assertEqual((baseline.total_tardiness_minutes, baseline.setup_minutes), (195, 135))
        self.assertEqual(sequence(proposed), ["D", "B", "C", "A"])
        self.assertEqual((proposed.total_tardiness_minutes, proposed.setup_minutes), (90, 45))

    def test_no_feasible_schedule_raises(self):
        too_long = (Order("A", "Y", 400, 900, 480), Order("B", "Y", 400, 900, 480))
        with self.assertRaises(ValueError):
            build_schedules(too_long, SETTINGS)


class EvaluateTest(unittest.TestCase):
    def test_waits_for_material(self):
        """指標：不會在備料完成前開工。"""
        orders = (Order("A", "Y", 60, due_minute=900, material_ready_minute=600),)
        result = evaluate(orders, SETTINGS, "測試")
        self.assertEqual(result.items[0].start_minute, 600)
        assert_valid_schedule(self, result, orders, SETTINGS)

    def test_changeover_is_counted_only_when_family_changes(self):
        """指標：排程計入規格切換所需時間。"""
        orders = (
            Order("A", "Y", 60, 900, 480),   # 和初始規格相同：不換線
            Order("B", "X", 60, 900, 480),   # Y → X：換線
            Order("C", "X", 60, 900, 480),   # X → X：不換線
        )
        result = evaluate(orders, SETTINGS, "測試")
        self.assertEqual([item.setup_before_minutes for item in result.items], [0, 45, 0])
        self.assertEqual(result.items[1].start_minute, 480 + 60 + 45)
        self.assertEqual((result.setup_count, result.setup_minutes), (1, 45))
        assert_valid_schedule(self, result, orders, SETTINGS)

    def test_overrun_is_marked_infeasible(self):
        """指標：能判斷班別可行性。"""
        orders = (Order("A", "Y", 600, 2000, 480),)
        result = evaluate(orders, SETTINGS, "測試")
        self.assertFalse(result.feasible)
        assert_valid_schedule(self, result, orders, SETTINGS)


if __name__ == "__main__":
    unittest.main()
