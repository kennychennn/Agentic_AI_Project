"""Checks for the portable local entrypoint and compound queries."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from src.ui.decision_bridge import JointAgent
from src.ai.planning import Planner

class ReleaseAgent(TestCase):
    def setUp(self):
        self.a = JointAgent(Planner(self.enterContext(TemporaryDirectory()), iterations=0))
        self.enterContext(patch.object(Planner, '_compute', side_effect=AssertionError('unexpected planning')))

    def ask(self, question, *terms):
        before = self.a.decision.context()
        items = list(self.a.ask(question))
        body = '\n'.join(line for item in items if item['type']=='reply'
                         for line in [item['text'], *item['lines']])
        self.assertTrue(body)
        for term in terms:
            self.assertIn(term, body)
        self.assertEqual(self.a.decision.context(), before)
        self.assertFalse(self.a.ticket or self.a.adopted)
        self.assertFalse(items[-1]['trace']['calls'])
        return items[-1]['trace']['quality']['final_answer_complete']

    def test_portable_help(self):
        html = (Path(__file__).resolve().parents[1]/'docs'/'decision.html').read_text(encoding='utf-8')
        self.assertNotIn('/home/', html[html.index('id="offline"'):html.index('<dialog')])
        self.assertIn('python joint_trial.py', html)
        self.assertNotIn('限本次實驗清單', html)

    def test_population(self):
        self.assertTrue(self.ask('成本優先的A級延遲工單有幾張？','17 張','準時 12 張','延遲 5 張'))
        self.assertTrue(self.ask('整體呢？','延遲 59 張'))

    def test_direction(self):
        self.assertTrue(self.ask('以老師的人工班表為基準，成本優先換線減少百分之多少？','14,895','58.97%'))
        self.assertTrue(self.ask('相較於成本優先，人工班表的換線時間增加幾％？','143.70%'))

    def test_units(self):
        self.assertTrue(self.ask('成本優先換線一共幾小時？','172.75 小時'))
        self.assertFalse(self.ask('成本優先換線總共幾次？','次數'))

    def test_compound(self):
        self.assertTrue(self.ask('請問成本優先較人工班表減少多少換線時間？準時率排名第幾？',
                                 '14,895','第 5 名','並列最高','54 張','23.48 個百分點'))
        self.assertFalse(self.ask('成本優先換線幾小時？換線幾次？','172.75 小時','次數'))

    def test_explanation(self):
        self.assertTrue(self.ask('請說明為何成本優先的延遲工單有這麼多，總共幾張？',
                                 '延遲 59 張','可能','急單','無法證實因果'))

    def test_model_gate(self):
        import joint_trial
        with patch.dict('os.environ', {}, clear=True):
            with patch('sys.argv', ['joint_trial.py','--ollama']), patch.object(joint_trial.server, 'OllamaClient', side_effect=AssertionError('model not authorized')):
                with self.assertRaises(SystemExit) as error:
                    joint_trial.main()
                self.assertEqual(error.exception.code, 2)

    def test_loopback_contract(self):
        from joint_trial import Handler
        self.assertEqual(Handler.page, '/decision.html')
