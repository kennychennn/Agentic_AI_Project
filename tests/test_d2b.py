import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from src.ai.planning import Planner
from src.ui.decision_bridge import JointAgent
from src.ui.decision_routes import route
from src.ui.decision_adapter import load_candidates
from functools import lru_cache
from tests.test_ai_agent import FakeModel,tool

class Dialogue(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.a=JointAgent(Planner(temp.name,0))
        self.enterContext(patch('src.ui.decision_adapter.load_candidates',lru_cache()(load_candidates)))
        self.enterContext(patch.object(Planner,'_compute',side_effect=AssertionError('unexpected solve')))
    def ask(self,t):
        return list(self.a.ask(t))
    def test_dual_ambiguous(self):
        self.ask('整體至少95%，A級至少85%')
        self.ask('那提高至97.83%還有方案嗎？')
        self.assertEqual(self.a.state()['pending'],'metric')
        self.assertEqual(self.a.result['constraints'],dict(overall_pct='95',a_pct='85'))
        self.a.dismiss()
        self.assertFalse(self.a.state()['pending'])
    def test_resolve(self):
        self.ask('整體至少95%，A級至少85%')
        self.ask('提高至97%')
        self.ask('整體提高至97%')
        self.assertFalse(self.a.state()['pending'])
        self.assertEqual(self.a.result['constraints'],dict(overall_pct='97',a_pct='85'))
    def test_readonly_after_adoption(self):
        self.ask('請比較VIP優先')
        self.a.adopt('vip_first')
        previous=self.a.state()
        with patch.object(Planner,'get',side_effect=AssertionError('unexpected Planner')):
            for q in ['為什麼停機時間比較長，累計延遲反而比較低？','請解釋剛才 C07 停機的影響。','剛才的停機事件影響哪些工單？','如果不要執行重排，可以先解釋風險嗎？','C07 沒有故障，不需要重新排程。','目前的整體準時率是多少？','為何成本優先的換線時間最短？','12月15日下午3點C07可能停機2小時']:
                self.ask(q)
                self.assertEqual(previous,self.a.state())
        self.assertTrue(self.a.verified('vip_first'))
        self.ask('整體準時率至少97%')
        self.assertFalse(self.a.verified('vip_first'))
    def test_threshold(self):
        self.ask('整體至少97%，換線最短')
        self.assertEqual(self.a.result['feasible_count'],3)
        self.assertEqual(self.a.result['recommended_strategies'],['delivery_first'])
        r=self.ask('如果提高至97.83%還有方案符合嗎？')
        self.assertIn('97.8260869565',str(r))
        self.assertEqual(self.a.result['feasible_count'],0)
        self.assertEqual(self.a.result['objective'],'change_min')
    def test_scope(self):
        self.ask('整體至少97%')
        self.a.navigate('E03')
        self.assertFalse(self.a.decision.context()['constraints'])
        self.assertIsNone(self.a.result)
        self.assertFalse(self.a.current)
    def test_nongenerative_query(self):
        self.a.client.backend=FakeModel()
        for q,expected in [('整體準時率現在幾成','225/230'),('各方案換線要多少分鐘','10,365')]:
            self.assertIn(expected,str(self.ask(q)))
        self.assertFalse(self.a.client.backend.calls)
    def test_untrusted_action(self):
        self.a.client.backend=FakeModel(tool('report_event'))
        self.ask('列出所有排程策略')
        self.assertFalse(self.a.adopted)
        self.assertEqual(self.a.tool,'list_plans')
    def test_denial(self):
        for q in ('先別執行重排','別採用成本優先','不要取消限制','C07並未故障'):
            self.assertEqual(route(q,self.a.decision.context())[0],'negative')
