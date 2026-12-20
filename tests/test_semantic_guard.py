"""Offline contracts. These tests never create a socket."""
import unittest
from dataclasses import replace
from tempfile import TemporaryDirectory
from unittest.mock import patch
from src.ui import decision_semantic_guard as g
from src.ui.decision_bridge import JointAgent,RECOVERED,INVALID,VALID
from src.ai.planning import Planner
from tests.test_ai_agent import FakeModel,tool

class SemanticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ev=g.scope('START','cost_first')
    def test_rank_requires_full_scope(self):
        s=replace(self.ev,rows={'cost_first':self.ev.rows['cost_first']},complete=False)
        self.assertIn('rank_scope',g.semantic('成本優先的換線時間最短',s)[0])
        self.assertFalse(g.semantic('成本優先的換線時間最短',self.ev)[0])
    def test_tie(self):
        self.assertIn('tie_ignored',g.semantic('VIP優先準時率唯一最高',self.ev)[0])
    def test_scope(self):
        for q in ['成本優先準時率97.83%','E03的成本優先準時率74.35%','成本優先換線10,365小時','成本優先節省10,365分鐘']:
            with self.subTest(q=q):self.assertTrue(g.semantic(q,self.ev)[0])
    def test_relative(self):
        pair=replace(self.ev,baseline='delivery_first')
        for q in ['準時率從97.39%降至74.35%','整體準時率下降約23.04個百分點','整體準時率相對下降23.66%']:
            with self.subTest(q=q):self.assertFalse(g.semantic(q,pair)[0])
        self.assertTrue(g.semantic('整體準時率下降了23.04%',pair)[0])
    def test_contradiction(self):
        self.assertIn('contradiction',g.policy('排序造成此結果，並非因果關係。'))
        self.assertFalse(g.policy('同規格集中可能造成急單等待。'))
    def test_downtime(self):
        self.assertTrue(g.policy('停機越久越能改善排程。'))
        self.assertFalse(g.policy('特定試算的配置有所不同，無法證實延長停機能改善排程。'))
    def test_delta(self):
        e=self.ev
        for name,n in [('manual',14895),('vip_first',12180),('delivery_first',9705)]:
            with self.subTest(name=name):
                self.assertEqual(e.diff('cost_first',name,'setup')['absolute'],-n)
    def test_recovery(self):
        with TemporaryDirectory() as folder,patch.object(Planner,'_compute',side_effect=AssertionError):
            for last,origin in [('批次集中可能增加急單等待風險。',RECOVERED),('排序造成急單晚交。',INVALID)]:
                client=FakeModel(tool('answer_question'),{'answer':'換線減少了10365分鐘。'},{'answer':last})
                a=JointAgent(Planner(folder,0),client)
                items=list(a.ask('請說明成本優先的交期表現'))
                self.assertEqual(items[0]['origin'],origin)
                report=items[-1]['trace']['quality']
                self.assertFalse(report['first_answer_valid'])
                self.assertEqual(report['retry_recovered'],origin==RECOVERED)
                self.assertEqual(report['final_fallback_used'],origin==INVALID)
                self.assertNotIn('換線減少了10365',items[0]['text'])
                self.assertFalse(a.adopted)

    def test_manual_schedule_does_not_record_preferences(self):
        for text in ('人工排程較重視交期。', '這與人工班表不同，後者更注重交期。',
                     '與強調準時交付的 VIP 或人工排程不同。'):
            self.assertIn('unsupported_manual_preference', g.semantic(text,self.ev)[0])
        for text in ('人工班表換線時間為25,260分鐘。','無法判斷人工班表是否更重視交期。'):
            self.assertFalse(g.semantic(text,self.ev)[0])

    def test_denied_proof_cannot_cancel_an_assertion(self):
        self.assertFalse(g.policy('這是可能的風險，而非已證實的因果連結。'))
        for text in ('排序造成急單延遲，而非已證實的因果。','而非已證實的因果，排序必然造成急單延遲。'):
            self.assertIn('unproven_cause',g.policy(text))

    def test_risk_prompt_bounds(self):
        model = FakeModel(tool('answer_question'), {'answer':'同規格集中可能增加急單等待風險。'})
        with TemporaryDirectory() as folder, patch.object(model, 'chat_json', wraps=model.chat_json) as spy:
            a = JointAgent(Planner(folder,0),model)
            list(a.ask('成本優先對急單有何風險？'))
            self.assertIn('不要比較未提供的風險大小', spy.call_args.args[1])
            self.assertEqual(spy.call_count, 2)
        for text in ('縮短換線導致交期落後。','此方案的急單延遲風險相對較高。'):
            self.assertTrue(g.semantic(text,self.ev)[0])
        self.assertFalse(g.semantic('若等待同規格合批，急單可能等候較久。',self.ev)[0])
