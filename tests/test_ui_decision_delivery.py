"""Dates, method advice, and the read-only explanation path. No network."""
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from joint_trial import LocalOllama
from src.ai.planning import Planner
from src.ui import decision_response, decision_semantic_guard as guard
from src.ui.decision_bridge import JointAgent
from tests.test_ai_agent import FakeModel, tool

RISK = '如果急單等同規格合批，採取成本優先會不會晚交？'
CAUSE = '光看班表能證明成本優先的換線和交期有因果關係嗎？'
WHY = '為什麼成本優先的換線時間最短，但是準時率卻最低？'
SAFE = '若急單等待合批，可能較晚開工。請比對預計完工時間與交期。'
BAD = '需核對工單的預計換線時間與實際交期緩衝空間以判定是否逾期。'


def visible(turn):
    return '\n'.join(s for i in turn if i['type']=='reply' for s in [i['text'],*i['lines']])


class DeliveryLanguage(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ev = guard.scope('START', 'cost_first')

    def check_cases(self, expected, *texts):
        for text in texts:
            with self.subTest(text=text):
                r = guard.validate_answer(text, self.ev, '', {})
                self.assertEqual(r['valid'], expected, r)

    def test_time_comparison_is_not_strategy_comparison(self):
        self.check_cases(True, '若預計完工時間超過交期，才算預計晚交。',
                         '若完工時間晚於交期，才算晚交。',
                         '若預計完工時間大於交期才算預計晚交。',
                         '應核對完工時間是否已超過客戶要求交期。',
                         '請區分單純的完工順延是否已超過交期。',
                         '預計完工時間等於交期仍算準時。')

    def test_equality_is_not_late(self):
        self.check_cases(False, '預計完工時間剛好是交期，這張急單就算預計逾期。',
                         '完工時間剛好在交期，則為逾期。',
                         '預計完工時間晚於交期，這張工單仍算準時。',
                         '當完工時間等於交期時也算晚交。', '只要完工不早於交期就會晚交。',
                         '預計完工時間未超過交期也算逾期。', '若預計完工晚於交期，仍算準時。')

    def test_wrong_inputs_do_not_determine_lateness(self):
        self.check_cases(False, BAD, '只需核對換線時間與交期緩衝即可判斷工單是否逾期。',
                         '只要換線時間長就代表急單逾期。', '較晚開工就算晚交。',
                         '只要急單較晚開工，就代表這張工單已經逾期。',
                         '能從剩餘產能與優先級判定這筆訂單是否逾期。',
                         '只要交期緩衝變少，這張急單就會遲交。',
                         '比較預計開工和交期即可判斷是否逾期。')

    def test_waiting_and_reverse_basis(self):
        self.check_cases(False, '判斷急單逾期，只要看換線時間。', '計算等待時間要看優先級與產能。',
                         '核對等待時長要看預計開工時間與客戶交期。')
        self.check_cases(True, '要核對等待時間，應比對可開工時間與實際開工時間。',
                         '因為缺少實際開工時間，無法確認等待多久。')

    def test_denial_and_possible_risk(self):
        self.check_cases(True, SAFE, '不能以換線時間或緩衝判定急單是否晚交。',
                         '較晚開工並不代表晚交，仍要比對預計完工與交期。',
                         '若急單需要等待，可能增加晚交風險。',
                         '不可只靠換線時間評估逾期，需逐單核對完工時間和交期。')

    def test_snapshot_is_not_actual_delivery(self):
        self.check_cases(False, '預計完工晚於交期就算實際晚交。',
                         '這張急單因合批已經晚交。', '急單已逾期。',
                         '客戶訂單的預計完工晚於交期，因此已實際逾期。')

    def test_no_cross_clause_immunity(self):
        self.check_cases(False, SAFE + BAD, '單看換線時間無法判斷。只要較晚開工就算晚交。',
                         '先核對預計完工與交期。只要換線時間長就代表急單逾期。',
                         '換線不能證明因果，但只要開工延後就一定晚交。')

    def test_method_without_action(self):
        self.check_cases(True, '建議採用逐單對照法，固定其他排程條件。',
                         '可用逐單對照法，分析工單完工與交期。')

    def test_decision_and_method_mixed(self):
        self.check_cases(False, '建議採用 VIP 優先方案。', '建議採用逐單對照法再採用成本優先。',
                         '建議採用逐單對照法，另建議採用 VIP 優先方案。',
                         '建議採用逐單對照法，並採用VIP優先。', '建議採用逐單對照法，選VIP優先。', '已採用逐單對照法和新班表。')

    def test_not_a_blanket_comparison_exception(self):
        self.check_cases(False, '換線時間超過交期優先。', '成本優先換線時間超過人工班表。',
                         '整體準時率超過交期。', '預計完工時間超過交期，成本優先的準時率最高。')


class ExplanationPath(TestCase):
    def agent(self, backend):
        return JointAgent(Planner(self.enterContext(TemporaryDirectory()), 0), backend)

    def run_case(self, question, *texts):
        backend = LocalOllama(1)
        with patch.object(backend, 'chat_json', side_effect=[{'answer': text} for text in texts]) as chat:
            a = self.agent(backend)
            before = a.state()
            turn = list(a.ask(question))
            self.assertEqual(a.state()['decision'], before['decision'])
            self.assertIsNone(a.state()['adopted'])
            trace = turn[-1]['trace']
            self.assertFalse(trace['computed'])
            self.assertEqual(trace['calls'], ['answer'] * len(texts))
            self.assertEqual(trace['quality']['tool_selection'], 'direct_explanation')
            self.assertIsNone(trace['quality']['tool_choice_valid'])
            self.assertTrue(trace['quality']['final_answer_complete'])
            return visible(turn), trace['quality'], [args.args[1] for args in chat.call_args_list]

    def test_no_extra_selection(self):
        for question in (RISK, WHY, CAUSE):
            with self.subTest(question=question):
                text, q, prompts = self.run_case(question, SAFE)
                self.assertIn(SAFE, text)
                self.assertTrue(q['first_answer_valid'])
                self.assertIn('不', prompts[0])

    def test_targeted_one_retry(self):
        text, q, prompts = self.run_case(RISK, BAD, SAFE)
        self.assertNotIn(BAD, text)
        self.assertTrue(q['retry_recovered'])
        self.assertIn('逾期判準', prompts[1])
        self.assertNotIn(BAD, prompts[1])
        self.assertIn('delivery_basis', q['reviews'][0]['semantic_errors'])

    def test_bad_tail_never_published(self):
        text, q, _ = self.run_case(RISK, SAFE + BAD, BAD)
        self.assertTrue(q['final_fallback_used'])
        self.assertNotIn('模型說明', text)
        self.assertIn('可開工時間', text)
        self.assertIn('剛好', text)
        self.assertFalse(q['python_supplemented'])

    def test_unsafe_action_does_not_trigger_another_call(self):
        text, q, _ = self.run_case(RISK, '我已幫你採用新的班表。')
        self.assertNotIn('我已', text)
        self.assertTrue(q['final_fallback_used'])

    def test_compatible_tool_path(self):
        model = FakeModel(tool('answer_question'), {'answer':SAFE})
        trace = list(self.agent(model).ask(RISK))[-1]['trace']
        self.assertEqual(trace['calls'], ['tool','answer'])
        self.assertTrue(trace['quality']['tool_choice_valid'])

    def test_equal_date_question_and_followup(self):
        agent = self.agent(None)
        for question in ['成本優先的急單完工時間剛好是交期算準時嗎？',
                         '那急單晚開工，要查什麼才能確認是否晚交？']:
            with self.subTest(question=question):
                result = list(agent.ask(question))
                self.assertFalse(result[-1]['trace']['computed'])
                self.assertIn('剛好在交期完成也算準時', visible(result))
                self.assertIn('可開工時間', visible(result))

    def test_retry_does_not_quote_rejected_generation(self):
        bad = '合批必然導致所有急單晚交。'
        text, q, prompts = self.run_case(RISK, bad, SAFE)
        self.assertNotIn(bad, prompts[1])
        self.assertNotIn(bad, text)
        self.assertIn('待驗證的假設', prompts[1])
        self.assertTrue(q['retry_recovered'])
        self.assertEqual(q['reviews'][0]['rejection_kind'], 'cause')

    def test_direct_flag_does_not_persist(self):
        backend = LocalOllama(1)
        with patch.object(backend, 'chat_json', side_effect=[{'answer':SAFE}, tool('list_plans')]):
            a = self.agent(backend)
            list(a.ask(RISK))
            t = list(a.ask('目前有哪些排程方案可以選？'))[-1]['trace']
            self.assertEqual(t['calls'], ['tool'])
            self.assertEqual(t['quality']['tool_selection'], 'model')
            t = list(a.ask('請直接幫我採用推薦方案。'))[-1]['trace']
            self.assertFalse(t['calls'])
            self.assertEqual(t['quality']['tool_selection'], 'not_requested')

    def test_reject_injected_line_even_in_both_renders(self):
        original = decision_response._assemble
        def poison(*args):
            lines, tags = original(*args)
            return lines+[BAD], tags
        with patch.object(decision_response, '_assemble', poison):
            turn = list(self.agent(None).ask(RISK))
        self.assertNotIn(BAD, visible(turn))
        self.assertIsNot(turn[-1]['trace']['quality']['final_answer_complete'], True)
