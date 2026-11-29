"""組員一：資料讀取與檢查。"""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from src.data.loader import load_scenario, to_minute

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCENARIO_PATH = PROJECT_ROOT / "data" / "scenario.json"

BASE_SCENARIO = {
    "scenario_name": "測試案例",
    "shift_start": "08:00",
    "shift_end": "17:00",
    "initial_family": "Y",
    "changeover_minutes": 45,
    "orders": [
        {"order_id": "A", "family": "X", "duration_minutes": 60,
         "due_time": "10:00", "material_ready_time": "08:30"},
        {"order_id": "B", "family": "Y", "duration_minutes": 30,
         "due_time": "12:00", "material_ready_time": "08:00", "urgent": True},
    ],
}


class LoaderTest(unittest.TestCase):
    def load(self, raw: dict):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "scenario.json"
            path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
            return load_scenario(path)

    def test_to_minute(self):
        self.assertEqual(to_minute("00:00"), 0)
        self.assertEqual(to_minute("08:00"), 480)
        self.assertEqual(to_minute("17:30"), 1050)

    def test_converts_times_and_fields(self):
        orders, settings = self.load(BASE_SCENARIO)
        a, b = orders
        self.assertEqual((a.order_id, a.family, a.duration_minutes), ("A", "X", 60))
        self.assertEqual(a.due_minute, 600)
        self.assertEqual(a.material_ready_minute, 510)
        self.assertFalse(a.urgent, "沒寫 urgent 時預設為非急單")
        self.assertTrue(b.urgent)
        self.assertEqual(settings["shift_start_minute"], 480)
        self.assertEqual(settings["shift_end_minute"], 1020)
        self.assertEqual(settings["initial_family"], "Y")
        self.assertEqual(settings["changeover_minutes"], 45)
        self.assertEqual(settings["scenario_name"], "測試案例")

    def test_rejects_duplicate_order_id(self):
        raw = copy.deepcopy(BASE_SCENARIO)
        raw["orders"][1]["order_id"] = "A"
        with self.assertRaises(ValueError):
            self.load(raw)

    def test_rejects_non_positive_duration(self):
        for duration in (0, -10):
            with self.subTest(duration=duration):
                raw = copy.deepcopy(BASE_SCENARIO)
                raw["orders"][0]["duration_minutes"] = duration
                with self.assertRaises(ValueError):
                    self.load(raw)

    def test_project_scenario_is_loadable(self):
        """專案內的 data/scenario.json 必須能被讀取，且時間設定合理。"""
        orders, settings = load_scenario(SCENARIO_PATH)
        self.assertGreater(len(orders), 0)
        self.assertLess(settings["shift_start_minute"], settings["shift_end_minute"])
        self.assertGreaterEqual(settings["changeover_minutes"], 0)


if __name__ == "__main__":
    unittest.main()
