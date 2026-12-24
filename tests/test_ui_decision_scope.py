"""Public, deterministic checks at the decision UI boundary. No network or GPU."""
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from src.ai.messages import RUSH
from src.ai.planning import Planner
from src.ui import decision_bridge as bridge, decision_response as response
from src.ui.decision_adapter import _describe
from tests.test_ai_agent import FakeModel, GOOD, tool

WHY = '為什麼成本優先的換線時間最短，但是準時率卻最低？'
RISK = '成本優先為何換線最少但整體準時率最低，對急單有何風險？'
CAUSE = '光看班表能證明成本優先的換線和交期有因果關係嗎？'


def body(turn):
    item = next(x for x in turn if x['type'] == 'reply')
    return '\n'.join([item['text'], *item.get('lines', [])])


class DecisionExplanation(TestCase):
    def agent(self, model=None):
        return bridge.JointAgent(Planner(self.enterContext(TemporaryDirectory()), 0), model)

    def test_live_threshold_and_proposal_are_different(self):
        agent = self.agent()
        for q, limit, n in [
            ('整體準時率至少97%，在符合條件的方案中選擇換線時間最短的方案。', '97', 3),
            ('如果提高至97.83%還有方案符合嗎？', '97.83', 0),
            ('整體調整至97.82%', '97.82', 2),
        ]:
            answer = body(list(agent.ask(q)))
            result = agent.state()['decision']
            self.assertEqual(result['constraints']['overall_pct'], limit)
            self.assertEqual(len(result['feasible_candidates']), n)
            self.assertEqual(result['objective'], 'change_min')
            if not n:
                self.assertNotIn('未更動限制', answer)
                for part in ('目前生效', '97.83%', '0/5', '225/230', '97.826', '97.82%', '尚未套用'):
                    self.assertIn(part, answer)

    def test_two_conditions_and_no_single_relaxation(self):
        agent = self.agent()
        agent.navigate('E03')
        msg = body(list(agent.ask('整體準時率至少95%，A級至少85%。')))
        self.assertIn('尚未套用', msg)
        result = agent.state()['decision']
        self.assertEqual(result['constraints'], dict(overall_pct='95', a_pct='85'))
        without = _describe(dict(agent.result, relaxation_suggestions={'overall_pct': {}}))
        self.assertNotIn('尚未套用', without)
        self.assertNotIn('未更動限制', without)
        list(agent.ask('整體放寬至93%，其他條件維持不變。'))
        result = agent.state()['decision']
        self.assertEqual(result['constraints'], dict(overall_pct='93', a_pct='85'))
        self.assertEqual(result['feasible_candidates'], ['vip_first'])

    def test_risk_has_a_testable_chain_not_an_asserted_delay(self):
        a = self.agent()
        turn = list(a.ask(RISK))
        for part in ('若', '合批', '可開工時間', '實際開工時間', '預計完工', '交期', '仍可能準時', '無法證實因果'):
            self.assertIn(part, body(turn))
        self.assertTrue(turn[-1]['trace']['quality']['final_answer_complete'])

    def test_tradeoff_explains_waiting(self):
        text = body(list(self.agent().ask(WHY)))
        self.assertIn('交期緩衝', text)
        self.assertIn('較晚開工', text)

    def test_causal_claim_requires_controls(self):
        text = body(list(self.agent().ask(CAUSE)))
        self.assertTrue(text.startswith('現有資料無法證實'))
        for part in ('機台分配', '工單順序', '固定', '逐單'):
            self.assertIn(part, text)

    def test_non_literal_and_follow_up_do_not_preview(self):
        a = self.agent()
        before = a.state()['decision']
        for text in ('成本優先若合批，急單會不會晚交？','那急單要查哪些資料才能確認會不會晚交？',
                     '若急單較晚開工，還能準時嗎？'):
            with self.subTest(text=text):
                turn = list(a.ask(text))
                self.assertNotIn('answer', [e['type'] for e in turn])
                self.assertIn('成本優先', body(turn))
                self.assertIn('可開工時間', body(turn))
                self.assertFalse(turn[-1]['trace']['computed'])
                self.assertEqual(before, a.state()['decision'])

    def test_explanation_cannot_certify_a_missing_method(self):
        a = self.agent()
        original = response._assemble
        def omit(*args):
            lines, tags = original(*args)
            return [line for line in lines if '可開工時間' not in line], tags
        with patch.object(response, '_assemble', omit):
            turn = list(a.ask(RISK))
        self.assertIsNot(turn[-1]['trace']['quality']['final_answer_complete'], True)

    def test_separate_model_evidence_from_python(self):
        for raw, has_fields in [('急單可能需要等待。',False),
                ('若急單等待合批，可能較晚開工。需核對完工時間與客戶交期。',True)]:
            model = FakeModel(tool('answer_question'), {'answer':raw})
            turn = list(self.agent(model).ask(RISK))
            q = turn[-1]['trace']['quality']
            self.assertTrue(q['first_answer_valid'])
            self.assertFalse(q['model_answer_complete'])
            self.assertTrue(q['python_supplemented'])
            self.assertEqual(q['model_explanation_signals']['delivery_check'],has_fields)
            self.assertTrue(q['final_answer_complete'])
            self.assertNotIn('例如「若急單',model.calls[-1][1])

    def test_scope_is_bound_to_event_ids_not_order_name_or_grade(self):
        events = [{'事件類型':RUSH,'工單編號':k} for k in ('old','new')]
        orders = {'old':{'狀態':'準時'},'new':{'狀態':'延遲'},'WO123R':{'狀態':'未排完'}}
        note = bridge.rush_scope(events,orders)
        self.assertIn('本次插入急單 new 延遲', note)
        self.assertIn('old 準時', note)
        self.assertNotIn('WO123R', note)
        self.assertIn('資料不足',bridge.rush_scope(events,{}))
        self.assertIn('資料不足',bridge.rush_scope([{'事件類型':RUSH}],orders))
        self.assertFalse(bridge.rush_scope(events+[{'事件類型':'機台故障'}],orders))

    def test_rush_scope_and_valid_model_wording(self):
        m = FakeModel(tool('compare_plans','vip_first'), {'headline':GOOD})
        a = self.agent(m)
        a.navigate('E03')
        turn = list(a.ask('請比較VIP優先'))
        preview = turn[-2]
        self.assertEqual(preview['source'],'Qwen')
        self.assertIn('本次插入急單 WO2612R002 準時', preview['headline'])
        self.assertIn('WO2612R001 延遲',preview['headline'])
        self.assertIn(GOOD,preview['headline'])
        self.assertIn('模擬人工',preview['other'])
        self.assertTrue(preview['adoptable'])
        self.assertFalse(a.state()['adopted'])

    def test_no_all_rush_overclaim(self):
        wrong = GOOD.replace('讓急單準時','讓所有急單都準時')
        a = self.agent(FakeModel(tool('compare_plans','vip_first'), {'headline':wrong}))
        a.navigate('E03')
        turn = list(a.ask('請比較VIP優先'))
        self.assertNotIn('所有急單都準時',turn[-2]['headline'])
        self.assertNotEqual(turn[-2]['source'],'Qwen')
        self.assertFalse(turn[-1]['trace']['quality']['first_answer_valid'])

    def test_manual_comparison_accepts_synonyms_rejects_swaps(self):
        good = 'VIP 優先方案在 A 級未準時僅有 1 張（人工為 7 張），整體準時率達 97.83%（人工為 80.87%）。'
        for headline, ok in [
            (good,True), (good.replace('僅有','只有').replace('達','為'),True),
            (good.replace('1 張（人工為 7','7 張（人工為 1'),False),
            (good.replace('1 張（人工為 7','5 張（人工為 44'),False),
            (good.replace('97.83%（人工為 80.87','80.87%（人工為 97.83'),False),
            (good.replace('1 張','1 小時'),False),
        ]:
            with self.subTest(headline=headline):
                a = self.agent(FakeModel(tool('compare_plans','vip_first','manual'),{'headline':headline}))
                result = list(a.ask('VIP優先與人工排程有什麼差別？'))
                item = result[-2]
                self.assertEqual(item['source']=='Qwen',ok)
                self.assertEqual(result[-1]['trace']['quality']['first_answer_valid'],ok)
                self.assertIn('老師的人工班表',item['other'])
                metrics = {m['name']:(m['value'],m['other']) for m in item['metrics']}
                self.assertEqual(metrics['未準時工單'],('5 張','44 張'))
                self.assertEqual(metrics['整體準時率'],('97.83%','80.87%'))

    def test_model_cannot_append_a_causal_contradiction(self):
        bad = '僅憑班表無法證實因果。等待合批必然導致急單晚交。'
        m = FakeModel(tool('answer_question'), {'answer':bad}, {'answer':bad})
        turn = list(self.agent(m).ask(RISK))
        q = turn[-1]['trace']['quality']
        self.assertNotIn('必然導致', body(turn))
        self.assertTrue(q['final_fallback_used'])
        self.assertTrue(q['final_answer_complete'])
        self.assertNotIn('model_explanation_signals', q)

    def test_rush_counts_are_not_inferred_from_grade(self):
        t = list(self.agent().ask('成本優先的急單延遲工單有幾張？'))
        self.assertIn('無法以 A 級工單替代',body(t))
        self.assertNotIn('延遲 5 張',body(t))
        self.assertNotIn('延遲 59 張',body(t))

    def test_first_sentence_follows_the_actual_question(self):
        a = self.agent()
        for q, focus in [('成本優先若合批，急單會不會晚交？', '超過交期'),
                         ('那急單要查哪些資料才能確認會不會晚交？','可開工時間'),
                         (RISK,'急單'),(CAUSE,'無法證實')]:
            with self.subTest(question=q):
                self.assertIn(focus,body(list(a.ask(q))).splitlines()[0])

    def test_ambiguous_followup_does_not_select_a_strategy(self):
        a = self.agent()
        list(a.ask('成本優先跟VIP優先換線各幾小時？'))
        events = list(a.ask('那急單要查哪些資料才能確認會不會晚交？'))
        self.assertIn('請指定',body(events))
        self.assertFalse(events[-1]['trace']['calls'])
        self.assertFalse(events[-1]['trace']['computed'])

    def test_explanation_failure_is_not_a_pass_even_if_card_remains(self):
        a = self.agent()
        original = response._assemble
        def incomplete(*args):
            lines, tags = original(*args)
            return [line.replace('機台分配','其他因素') for line in lines], tags
        with patch.object(response,'_assemble',incomplete):
            turn = list(a.ask(CAUSE))
        self.assertIsNot(turn[-1]['trace']['quality']['final_answer_complete'], True)
