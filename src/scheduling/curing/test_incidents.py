"""Focused unit tests for custom curing incident input and capacity updates."""
from collections import defaultdict
from datetime import datetime
import unittest

import pandas as pd

from .incidents import apply_batch


class Checker:
    SHIFT_NAMES = ("早班", "中班", "夜班")
    H = 14 * 1440
    origin = datetime(2026, 12, 14, 7)

    def __init__(self):
        self.tables = {
            "輪班表_20261214-20261227": pd.DataFrame([{
                "日期": "2026-12-14", "班別": "夜班",
                "開始時間": "2026-12-14 23:00", "值班組別": "C",
            }]),
            "員工名冊": pd.DataFrame([
                {"員工編號": f"O{i}", "組別": "C", "職務": "硫化操作員"}
                for i in range(6)
            ] + [
                {"員工編號": f"T{i}", "組別": "C", "職務": "換模技術員"}
                for i in range(4)
            ]),
            "請假紀錄_20261214-20261227": pd.DataFrame(
                columns=["員工編號", "日期"]
            ),
            "人力配置規則": pd.DataFrame([
                {"規則代碼": "CURE_PRESS_PER_OP", "數值": "4"},
                {"規則代碼": "MOLD_CREW_SIZE", "數值": "2"},
                {"規則代碼": "NIGHT_MOLD_CREW_MAX", "數值": "1"},
            ]),
        }

    def read_csv(self, path):
        name = path.rsplit("/", 1)[-1].removesuffix(".csv")
        return self.tables[name].copy()

    def tm(self, value):
        return int((datetime.strptime(value, "%Y-%m-%d %H:%M") - self.origin).total_seconds() // 60)

    def ts(self, value):
        from datetime import timedelta
        return (self.origin + timedelta(minutes=value)).strftime("%Y-%m-%d %H:%M")

    @staticmethod
    def shift_of(value):
        return value // 480


def empty_data():
    return {
        "events": [],
        "orders": {"WO1": {"qty": 100, "due": 1000, "sku": "SKU1"}},
        "press": {"C01": {}},
        "down": defaultdict(list),
        "lots": {"LOT1": {"mat": "M1", "qty": 20.0, "t": 1500}},
        "supply": defaultdict(list, {"M1": [(1500, 20.0, "到貨")]}),
        "op_cap": {2: 24},
        "crew_cap": {2: 1},
    }


class CustomIncidentTests(unittest.TestCase):
    def test_shortage_and_quantity_increase_apply_together(self):
        checker, data = Checker(), empty_data()
        _, impacts, failures, targets = apply_batch(checker, data, {
            "at": "2026-12-14 08:00",
            "events": [
                {"type": "staff_shortage", "date": "2026-12-14", "shift": "夜班",
                 "role": "operator", "reduction": 3},
                {"type": "order_quantity_change", "order_id": "WO1", "quantity_delta": 200},
            ],
        })
        self.assertEqual(data["op_cap"][2], 12)
        self.assertEqual(data["orders"]["WO1"]["qty"], 300)
        self.assertEqual([x["after"] for x in impacts], [12, 300])
        self.assertEqual(failures, [])
        self.assertEqual(targets, ["WO1"])

    def test_due_breakdown_and_material_delay_update_inputs(self):
        checker, data = Checker(), empty_data()
        _, impacts, failures, _ = apply_batch(checker, data, {
            "at": "2026-12-14 08:00",
            "events": [
                {"type": "order_due_change", "order_id": "WO1", "due": "2026-12-16 08:00"},
                {"type": "machine_breakdown", "press": "C01", "until": "2026-12-14 15:00"},
                {"type": "material_delay", "lot": "LOT1", "arrival": "2026-12-16 07:00"},
            ],
        })
        self.assertEqual(data["orders"]["WO1"]["due"], checker.tm("2026-12-16 08:00"))
        self.assertEqual(data["down"]["C01"], [(60, checker.tm("2026-12-14 15:00"), "故障")])
        self.assertEqual(data["lots"]["LOT1"]["t"], checker.tm("2026-12-16 07:00"))
        self.assertEqual(data["supply"]["M1"][0][0], checker.tm("2026-12-16 07:00"))
        self.assertEqual(failures[0]["kind"], "機台故障")
        self.assertEqual(len(impacts), 3)

    def test_rejects_excess_staff_shortage(self):
        with self.assertRaisesRegex(ValueError, "僅有 6 位硫化操作員"):
            apply_batch(Checker(), empty_data(), {
                "at": "2026-12-14 08:00",
                "events": [{"type": "staff_shortage", "date": "2026-12-14", "shift": "夜班",
                            "role": "operator", "reduction": 7}],
            })

    def test_rejects_duplicate_order_update_in_one_batch(self):
        update = {"type": "order_quantity_change", "order_id": "WO1", "quantity_delta": 10}
        with self.assertRaisesRegex(ValueError, "重複變更"):
            apply_batch(Checker(), empty_data(), {
                "at": "2026-12-14 08:00", "events": [update, dict(update, quantity_delta=20)],
            })


if __name__ == "__main__":
    unittest.main()
