"""組員四：整合測試，用專案內的真實模擬案例把四個模組串起來跑。"""
import subprocess
import sys
import unittest
from pathlib import Path

from src.ai.explainer import explain
from src.data.loader import load_scenario
from src.scheduling.engine import build_schedules
from tests.checks import assert_valid_schedule

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCENARIO_PATH = PROJECT_ROOT / "data" / "scenario.json"


class PipelineTest(unittest.TestCase):
    def test_project_scenario_passes_acceptance_checks(self):
        orders, settings = load_scenario(SCENARIO_PATH)
        baseline, proposed = build_schedules(orders, settings)
        assert_valid_schedule(self, baseline, orders, settings)
        assert_valid_schedule(self, proposed, orders, settings)
        self.assertTrue(proposed.feasible)
        self.assertIsInstance(explain(baseline, proposed), str)


class MainScriptTest(unittest.TestCase):
    def test_main_runs_and_leaves_decision_to_user(self):
        completed = subprocess.run(
            [sys.executable, "main.py"], cwd=PROJECT_ROOT,
            capture_output=True, text=True, encoding="utf-8", timeout=60,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        output = completed.stdout
        # 指標：能比較基準與建議排程
        self.assertIn("依交期排序", output)
        self.assertIn("搜尋排程", output)
        self.assertIn("AI 排程說明", output)
        # 指標：使用者能看見建議並自行決定是否採用
        self.assertIn("需由現場人員確認", output)


if __name__ == "__main__":
    unittest.main()
