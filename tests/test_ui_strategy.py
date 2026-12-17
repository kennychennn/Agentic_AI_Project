"""BR-UI-26 起。直接以組員二的存檔驗證前端，不依賴前端產生的期望值。"""
import hashlib
import json
import unittest
from pathlib import Path

from src.ui.strategy_view import build_strategy_view, verified_selection

ROOT = Path(__file__).resolve().parents[1] / 'outputs/curing'
RUN = ROOT / 'strategies/static_42_360'


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


class StrategyDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = build_strategy_view()
        cls.source = read(RUN / 'comparison.json')

    def test_28_source_and_fingerprints(self):
        rows = self.model['strategies']
        self.assertEqual(len(rows), 5)
        for row in rows:
            folder = RUN / row['id']
            preview = read(folder / 'preview.json')
            self.assertEqual(row['kpis'], read(folder / 'schedule_kpi.json')['KPI'])
            self.assertEqual(len(row['kpis']), 17)
            for key in ('modified_count', 'imminent_count'):
                self.assertEqual(row[key], preview[key])
            self.assertEqual(row['fingerprint'], hashlib.sha256((folder / 'schedule.csv').read_bytes()).hexdigest())
            self.assertEqual(row['dataset'], preview['archive_sha256'])
            self.assertEqual(row['baseline'], preview['base_sha256'])
        self.assertEqual(len({r['fingerprint'] for r in rows}), 4)
        self.assertNotIn(hashlib.sha256((ROOT / 'vns.csv').read_bytes()).hexdigest(),
                         [r['fingerprint'] for r in rows])

    def test_29_reject_unverified_recommendations(self):
        saved = read(RUN / 'recommendations.json')
        self.assertEqual(verified_selection(self.source, saved), saved['selected'])
        for key, value in [('event','E03'), ('seed',45), ('iterations',120),
                           ('base_sha256','bad'), ('archive_sha256','bad')]:
            self.assertFalse(verified_selection([{**self.source[0], key:value}, *self.source[1:]], saved))
        self.assertFalse(verified_selection(self.source, None))
        self.assertFalse(verified_selection(self.source, {**saved, 'selected':{}}))

    def test_41_event_context(self):
        model = build_strategy_view("E03")
        self.assertNotEqual(model["baseline"], self.model["baseline"])
        folder = ROOT / "strategies/E03_45_120"
        self.assertEqual(model["recommendations"], read(folder/"recommendations.json")["selected"])
        self.assertEqual(len(model["strategies"]), 5)
        for row in model["strategies"]:
            preview = read(folder/row["id"]/"preview.json")
            self.assertEqual(preview["kpi"], row["kpis"])
            self.assertEqual(preview["base_sha256"], row["baseline"])
            self.assertEqual(len(row["imminent"]), preview["imminent_count"])
            self.assertEqual(len(row["modified"]), preview["modified_count"])
