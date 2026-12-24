"""Business scope, intent coverage and model rejection controls, without network."""
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from joint_trial import LocalOllama
from src.ai.planning import Planner
from src.ui import decision_requirements as requirements, decision_response as response
from src.ui import decision_semantic_guard as guard
from src.ui.decision_bridge import JointAgent


class ReadOnlyQuestions(TestCase):
    def setUp(self):
        self.agent = JointAgent(Planner(self.enterContext(TemporaryDirectory()), 0))

    def ask(self, question):
        before = self.agent.state()
        events = list(self.agent.ask(question))
        self.assertEqual(events[-1]['type'], 'sync')
        trace = events[-1]['trace']
        self.assertFalse(trace['computed'])
        for key in ('scenario', 'audit', 'decision', 'adopted', 'pending', 'scenarios'):
            self.assertEqual(events[-1]['state'][key], before[key])
        body = '\n'.join(s for x in events if x['type']=='reply' for s in [x['text'], *x['lines']])
        return body.replace(' ', ''), trace['quality']

    def test_on_time_boundary_followup(self):
        self.ask('成本優先合批可能有什麼風險？')
        text, _ = self.ask('那筆急單正好壓在交期完工，能列入準時嗎？')
        self.assertIn('也算準時', text)
        self.assertIn('成本優先', text)

    def test_demonstrative_is_not_a_count(self):
        self.ask('成本優先的換線時間為何最低？')
        for noun in ('這張', '那一張', '該筆'):
            with self.subTest(noun=noun):
                text, _ = self.ask(noun+'急單等多久，晚交與否各核對哪些時間？')
                for field in ('可開工時間', '實際開工時間', '預計完工時間', '交期'):
                    self.assertIn(field, text)
                self.assertNotIn('延遲59張', text)

    def test_count_and_follow_up(self):
        text, _ = self.ask('成本優先有多少張延遲工單？')
        self.assertIn('延遲59張',text)
        text, _ = self.ask('那張急單要看哪些時點才能判斷晚交？')
        self.assertIn('預計完工時間',text)

    def test_reason_and_experiment(self):
        text, _ = self.ask('光憑班表能把急單晚交歸因於成本優先少換線嗎？怎麼驗證？')
        for key in ('控制比較','固定','逐單','無法證實'):
            self.assertIn(key,text)

    def test_explanation_versus_unanchored_difference(self):
        text, _ = self.ask('成本優先節省換線時間，為何準時率反而較低？')
        self.assertIn('合批',text)
        self.assertIn('比較基準',self.ask('成本優先節省了幾小時換線時間？')[0])

    def test_preposed_comparator_both_directions(self):
        for base,owner,direction,percent in [('人工班表','成本優先','節省','58.97%'),
                                               ('成本優先','人工班表','多用','143.70%')]:
            with self.subTest(base=base):
                text, q = self.ask(f'拿{base}當基準，改用{owner}，換線差了幾小時？')
                self.assertIn('以'+base+'為基準，'+owner,text)
                for signal in ('248.25小時', direction, percent):
                    self.assertIn(signal,text)
                self.assertTrue(q['final_answer_complete'])

    def test_requested_units_after_comma(self):
        for question in ('成本優先的換線時間，兩種單位都要，分鐘和小時。',
                         '成本優先換線，請用小時以及分鐘列出。'):
            with self.subTest(question=question):
                text, quality = self.ask(question)
                self.assertIn('10,365分鐘',text)
                self.assertIn('172.75小時',text)
                self.assertTrue(quality['final_answer_complete'])

    def test_keep_kpi_lookup_separate(self):
        text, _ = self.ask('我想核對成本優先的整體準時率是多少？')
        self.assertIn('171/230',text)
        self.assertNotIn('等待時間',text)

    def test_order_independent_counts(self):
        for sep in ('，','、','；',' '):
            with self.subTest(separator=sep):
                text, _ = self.ask(f'延遲的工單先列成本優先{sep}再列VIP優先{sep}各有幾張？')
                self.assertRegex(text,r'成本優先[^。]+延遲59張')
                self.assertRegex(text,r'VIP優先[^。]+延遲5張')

    def test_multiple_subjects_distinct_metrics(self):
        text, _ = self.ask('成本優先換線幾小時，VIP優先延遲幾張？')
        self.assertIn('172.75小時', text)
        self.assertIn('延遲5張',text)
        self.assertNotIn('延遲59張',text)

    def test_population_separated_by_comma(self):
        text, _ = self.ask('限急單，成本優先的延遲工單有多少張？')
        self.assertIn('缺少',text)
        self.assertNotIn('59張',text)
        text, _ = self.ask('只統計A級，成本優先有幾張延遲？')
        self.assertIn('延遲5張',text)
        self.assertNotIn('59張',text)

    def test_explicit_second_population(self):
        text, _ = self.ask('成本優先的急單延遲幾張？另外也列整體延遲幾張。')
        self.assertIn('缺少',text)
        self.assertIn('延遲59張',text)

    def test_parser_drop_detected(self):
        original = requirements.detect
        def partial(*args):
            req = original(*args)
            req['clauses'] = req['clauses'][:1]
            req['subjects'] = req['clauses'][0]['subjects']
            return req
        with patch.object(requirements,'detect',partial):
            _,q = self.ask('VIP優先、成本優先，分別有幾張延遲工單？')
        self.assertIsNot(q.get('final_answer_complete'),True)

    def test_reversed_denominator_cannot_certify_itself(self):
        with patch.object(requirements,'_pair',return_value=['manual','cost_first']):
            _,q = self.ask('以人工班表為基準，成本優先換線相差幾小時？')
        self.assertIsNot(q.get('final_answer_complete'),True)

    def test_dropped_equality_cannot_certify_itself(self):
        original = response._assemble
        def altered(*args):
            lines, tags = original(*args)
            bad, wrong = '剛好在交期完成也算準時','剛好在交期完成就算晚交'
            return [s.replace(bad,wrong) for s in lines], {k:v.replace(bad,wrong) for k,v in tags.items()}
        with patch.object(response,'_assemble',altered):
            text,q=self.ask('成本優先急單完工剛好等於交期，算準時嗎？')
        self.assertNotIn('完成就算晚交',text)
        self.assertIsNot(q.get('final_answer_complete'),True)


    def test_from_to_is_directional_even_for_hours_before_metric(self):
        for question in ('從人工班表改成成本優先，換線時間差多少小時？',
                         '如果從人工排程換到成本優先，能省幾小時的換線？',
                         '以老師的排程為基準，成本優先的換線時數少了多少？'):
            with self.subTest(question=question):
                text,_ = self.ask(question)
                self.assertIn('以人工班表為基準，成本優先', text)
                self.assertIn('248.25小時', text)

    def test_shared_predicate_without_each(self):
        for question in ('比較VIP優先和成本優先的延遲工單有多少張？',
                         'VIP優先有幾張延遲，成本優先呢？'):
            with self.subTest(question=question):
                text,_ = self.ask(question)
                self.assertIn('延遲5張', text)
                self.assertIn('延遲59張', text)

    def test_colloquial_population(self):
        text,_ = self.ask('老師的人工班表上，有多少筆不準時？')
        self.assertIn('未準時44張',text)
        text,_ = self.ask('只統計急單，成本優先有幾筆沒準時交？')
        self.assertIn('缺少',text)
        self.assertNotIn('59張', text)

    def test_explanation_does_not_mutate_filter(self):
        for question in ('成本優先的急單如果完工比原班表晚了一點，就一定超過交期嗎？',
                         '若成本優先工單卡在交期當下才做完，還算準時嗎？'):
            with self.subTest(question=question):
                text,_ = self.ask(question)
                self.assertIn('仍可能準時',text)

    def test_qualitative_adjective_is_not_comparator(self):
        text,_ = self.ask('成本優先的換線比較少，為何準時率更低？')
        self.assertIn('合批',text)

    def test_count_difference(self):
        text,q = self.ask('VIP優先和成本優先，延遲工單數差幾張？')
        self.assertIn('54張', text)
        self.assertIn('成本優先',text)
        self.assertIn('VIP優先',text)
        self.assertTrue(q['final_answer_complete'])


class ModelScope(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ev = guard.scope('START','cost_first')

    def check(self, ok, *samples):
        for text in samples:
            with self.subTest(text=text):
                review = guard.validate_answer(text, self.ev, '', {})
                self.assertEqual(review['valid'],ok,review)

    def test_methods_and_actions(self):
        self.check(True, '目前班表無法證明換線與交期有因果關係。建議採用逐單對照法，固定其他條件。',
                   '建議採用逐單比對方式，固定其他條件。',
                   '建議採用固定其他條件、僅調整一項規則的逐單比對方式進行檢驗。',
                   '建議採用逐筆對照方法，逐一核對工單。')
        self.check(False, '建議採用逐單比對方式，並選VIP優先。',
                   '建議採用逐單比對方式以及成本優先方案。',
                   '建議採用逐單比對法，另建議採用平衡策略。')

    def test_bad_extra_assertions(self):
        self.check(False, '逐單核對等待時間與可開工時間的差距。',
                   '請逐單比對等待與可開工時間差異。',
                   '應核對計畫完工時間。更換策略只影響工單順序。',
                   '成本優先傾向將非關鍵訂單延後。', '整體成本優化傾向延後非關鍵工單。')
        self.check(True, '查證等待時間要比對可開工與實際開工時間。',
                   '不可假設策略只影響工單順序。')

    def test_do_not_retry_invented_policy(self):
        backend = LocalOllama(1)
        agent = JointAgent(Planner(self.enterContext(TemporaryDirectory()),0),backend)
        line = '若完工時間等於交期，仍算準時。策略排序僅影響生產順序。'
        with patch.object(backend,'chat_json',return_value={'answer':line}) as mock:
            result = list(agent.ask('成本優先急單完工剛好在交期，算準時嗎？'))
        self.assertEqual(mock.call_count,1)
        q = result[-1]['trace']['quality']
        self.assertTrue(q['final_fallback_used'])
        self.assertFalse(q['retry_attempted'])
        self.assertTrue(q['final_answer_complete'])
        self.assertNotIn(line,str(result[:-1]))
