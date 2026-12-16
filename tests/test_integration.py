"""組員四：整合測試，用專案內的真實模擬案例把四個模組串起來跑。"""
import json
import shutil
import subprocess
import tempfile
from urllib.parse import quote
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


class ComparisonTest(unittest.TestCase):
    """以無頭 Chrome 執行網站，使用獨立設定檔及記憶體中的展示資料。"""

    @classmethod
    def setUpClass(cls):
        chrome = (shutil.which("google-chrome") or shutil.which("chromium")
                  or shutil.which("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"))
        if not chrome:
            raise unittest.SkipTest("未找到 Chrome 或 Chromium")
        docs = PROJECT_ROOT / "docs"
        html = (docs / "index.html").read_text(encoding="utf-8")
        data = (docs / "demo-data.js").read_text(encoding="utf-8")
        html = html.replace('<script src="./demo-data.js"></script>', f"<script>{data}</script>")
        probe = """
        <script>
        const el = id => document.getElementById(id);
        function readView(tab) {
          el(tab + 'Tab').click();
          el('question').value = '比較方案差異';
          el('askForm').requestSubmit();
          return {
            setup: el('kpiSetup').textContent,
            finish: el('kpiFinish').textContent,
            cards: el('kpiSetupFoot').textContent + el('kpiFinishFoot').textContent,
            summary: document.querySelector('.compare-panel').textContent,
            answer: el('messages').lastElementChild.textContent
          };
        }
        const {baseline, heuristic} = window.M_FACTORY_DEMO;
        const views = ['heuristic', 'baseline', 'heuristic', 'baseline'].map(readView);
        heuristic.orders = baseline.orders;
        heuristic.metrics = {...baseline.metrics};
        views.push(readView('heuristic'));
        heuristic.metrics.setup_minutes += 17;
        heuristic.metrics.setup_count += 2;
        views.push(readView('baseline'));
        heuristic.metrics.makespan_minute += 11;
        views.push(readView('heuristic'));
        document.body.textContent = JSON.stringify(views);
        </script>
        """
        cls.views = cls.run_browser(chrome, html.replace("</body>", probe + "</body>"))
        cls.chrome = chrome
        cls.html = html

    @staticmethod
    def run_browser(chrome, html):
        url = "data:text/html;charset=utf-8," + quote(html)
        with tempfile.TemporaryDirectory() as profile:
            result = subprocess.run(
                [chrome, "--headless", "--disable-background-networking", "--no-first-run",
                 f"--user-data-dir={profile}", "--dump-dom", url],
                capture_output=True, text=True, timeout=40)
        if result.returncode:
            raise RuntimeError(f"Chrome 執行失敗 {result.returncode}: {result.stderr[:250]}")
        return json.loads(result.stdout.split("<body>", 1)[1].split("</body>", 1)[0])

    def check_view(self, index, setup, finish, *changes):
        view = self.views[index]
        self.assertEqual(view["setup"], setup)
        self.assertEqual(view["finish"], finish)
        for area in ("cards", "summary", "answer"):
            for change in changes:
                self.assertIn(change, view[area], area)
            self.assertNotRegex(view[area], r"(提前|減少|節省)\s*-")

    def test_01_suggested(self):
        self.check_view(0, "0 分鐘", "13:45", "減少 3 次", "減少 125 分鐘", "提前 38 分鐘")

    def test_02_baseline(self):
        self.check_view(1, "125 分鐘", "14:23", "減少 3 次", "減少 125 分鐘", "提前 38 分鐘")

    def test_03_equal(self):
        self.check_view(4, "125 分鐘", "14:23", "換線次數無差異", "換線時間無差異", "最晚完工無差異")

    def test_04_longer_setup(self):
        self.check_view(5, "125 分鐘", "14:23", "增加 2 次", "增加 17 分鐘", "最晚完工無差異")

    def test_05_later_finish(self):
        self.check_view(6, "142 分鐘", "14:34", "增加 17 分鐘", "延後 11 分鐘")

    def test_06_switch_repeatedly(self):
        self.assertEqual(self.views[:2], self.views[2:4])
        for view in self.views[2:4]:
            self.assertIn("提前 38 分鐘", view["cards"])

    def abnormal(self, mutation, tab="heuristic"):
        # 在網站初始化前注入異常。每個案例使用獨立的頁面與瀏覽器設定檔。
        setup = """
        const errors = [];
        window.addEventListener('error', e => errors.push(e.message));
        const x = window.M_FACTORY_DEMO;
        """ + mutation
        html = self.html.replace("</script>", setup + "</script>", 1)
        probe = """
        <script>
        const el = id => document.getElementById(id);
        el('TABTab').click();
        document.querySelector('[data-prompt]').click();
        const result = {
          errors, setup: el('kpiSetup').textContent, finish: el('kpiFinish').textContent,
          cards: document.querySelector('.kpis').textContent,
          summary: document.querySelector('.compare-panel').textContent,
          answer: el('messages').lastElementChild.textContent,
          disabled: [...document.querySelectorAll('[role=tab]:disabled')].map(t => t.id),
          selected: document.querySelector('[aria-selected=true]')?.id,
          rows: el('orderRows').querySelectorAll('[data-order]').length,
          bars: document.querySelectorAll('.bar').length,
          failed: document.body.innerText.includes('資料載入失敗'),
          exportDisabled: el('exportCsv').disabled
        };
        document.body.textContent = JSON.stringify(result);
        </script>
        """.replace("TABTab", tab + "Tab")
        result = self.run_browser(self.chrome, html.replace("</body>", probe + "</body>"))
        self.assertEqual(result["errors"], [])
        for area in ("cards", "summary", "answer"):
            self.assertNotRegex(result[area], r"undefined|NaN|Infinity|null|abc")
            self.assertIn("資料不足，無法比較", result[area])
        return result

    def check_setup_gap(self, mutation):
        view = self.abnormal(mutation)
        self.assertEqual(view["setup"], "—")
        for area in ("cards", "summary", "answer"):
            self.assertIn("提前 38 分鐘", view[area])
            self.assertNotIn("減少 125 分鐘", view[area])

    def test_07_missing_setup(self):
        self.check_setup_gap("delete x.heuristic.metrics.setup_minutes;")

    def test_08_null_setup(self):
        self.check_setup_gap("x.heuristic.metrics.setup_minutes = null;")

    def test_09_invalid_setup(self):
        for value in ("'abc'", "''", "NaN", "Infinity"):
            with self.subTest(value=value):
                self.check_setup_gap(f"x.heuristic.metrics.setup_minutes = {value};")

    def check_single(self, missing, available, setup):
        view = self.abnormal(f"delete x.{missing};", missing)
        self.assertEqual(view["disabled"], [missing + "Tab"])
        self.assertEqual(view["selected"], available + "Tab")
        self.assertEqual(view["setup"], setup)
        self.assertEqual((view["rows"], view["bars"]), (20, 20))
        self.assertFalse(view["exportDisabled"])

    def test_10_missing_baseline(self):
        self.check_single("baseline", "heuristic", "0 分鐘")

    def test_11_missing_heuristic(self):
        self.check_single("heuristic", "baseline", "125 分鐘")

    def test_12_missing_metrics(self):
        view = self.abnormal("delete x.baseline.metrics;", "baseline")
        self.assertEqual((view["setup"], view["finish"]), ("—", "—"))
        self.assertEqual(view["rows"], 20)

    def test_13_null_finish(self):
        view = self.abnormal("x.heuristic.metrics.makespan_minute = null;")
        self.assertEqual(view["finish"], "—")
        for area in ("cards", "summary", "answer"):
            self.assertIn("減少 125 分鐘", view[area])
            self.assertNotIn("863", view[area])

    def test_14_no_plans(self):
        view = self.abnormal("delete x.baseline; delete x.heuristic;")
        self.assertTrue(view["failed"])
        self.assertTrue(view["exportDisabled"])
        self.assertEqual(len(view["disabled"]), 2)
        self.assertEqual((view["rows"], view["bars"]), (0, 0))


if __name__ == "__main__":
    unittest.main()
