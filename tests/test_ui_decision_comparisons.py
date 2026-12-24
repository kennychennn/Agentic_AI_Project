"""Regression examples for multi-sentence comparisons and independent verification."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import joint_trial
from src.ui.decision_completeness import _requested_scope
from tests.test_ui_decision_guidance import AgentCase


class Comparisons(AgentCase):
    def test_old_to_new(self):
        for q,base,subject,hours,percent in (
            ('原來照老師的人工班表生產，現在改排成本優先。光是換線就可以少花幾個小時？',
             '人工班表','成本優先','248.25','58.97'),
            ('從 VIP 優先改回成本優先。換線可以省下多少小時？',
             'VIP優先','成本優先','203.00','54.03')):
            with self.subTest(q=q):
                body,t=self.read(self.agent(),q)
                self.assertIn('以'+base+'為基準，'+subject,body)
                self.assertIn(hours+' 小時',body)
                self.assertIn(percent+'%',body)
                self.assertTrue(t['quality']['final_answer_complete'])

    def test_reverse(self):
        for q in ('從成本優先改回老師的人工班表，換線會多花多少小時？拿原本的成本優先來算，增幅是多少百分比？',
                  '原先用成本優先，現在改用人工班表。換線會多花幾小時？'):
            body,_=self.read(self.agent(),q)
            self.assertIn('以成本優先為基準，人工班表的換線時間多用',body)
            self.assertIn('248.25 小時',body)
            self.assertIn('相對增加約 143.70%',body)

    def test_controlled_cause(self):
        body,t=self.read(self.agent(),'急單晚交，現場把原因歸給成本優先省了換線時間。這個說法有根據嗎？怎樣比對才驗得出來？')
        for item in ('無法證實','固定訂單','設備及產能','逐單','控制比較'):
            self.assertIn(item,body)
        self.assertTrue(t['quality']['final_answer_complete'])

    def test_count_gap(self):
        body,_=self.read(self.agent(),'哪個方案的整體延遲工單比較多，成本優先還是 VIP 優先？多出幾張？')
        self.assertIn('成本優先的延遲工單比VIP優先多 54 張',body)

    def test_reverse_count_gap(self):
        body,_=self.read(self.agent(),'VIP優先和成本優先的延遲工單，VIP優先少了幾張？')
        self.assertIn('VIP優先的延遲工單比成本優先少 54 張',body)

    def test_no_spurious_comparison(self):
        body,_=self.read(self.agent(),'成本優先和 VIP 優先各有幾張延遲工單？')
        self.assertNotIn('54 張',body)
        self.assertIn('59 張',body)
        self.assertIn('延遲 5 張',body)

    def test_choosing_completion(self):
        opt=joint_trial.site_backend(1)
        q='採成本優先後，急單到交期前可用的緩衝縮水了。單憑這個現象就能認定它已經晚交嗎？'
        with patch.object(opt,'chat_json',return_value={'focus':'completion'}):
            body,t=self.read(self.agent(opt),q)
        self.assertEqual(t['quality']['focus_options'],['deadline','completion'])
        self.assertIn('所有批次',body)
        self.assertIn('交期',body)
        self.assertNotIn('控制比較',body)

    def test_reject_waiting_as_late_test(self):
        opt=joint_trial.site_backend(1)
        q='照成本優先排，急單離交期的緩衝縮短了。只憑這點就能報逾期嗎？'
        with patch.object(opt,'chat_json',return_value={'focus':'waiting'}):
            body,t=self.read(self.agent(opt),q)
        self.assertFalse(t['quality']['focus_valid'])
        self.assertNotIn('查證建議',body)
        self.assertIn('預計完工時間',body)


class RawRequest(TestCase):
    pool=SimpleNamespace(rows={
        'manual':{'setup':600},'cost_first':{'setup':300,'counts':{'rate':(4,8)},'unfinished':1},
        'vip_first':{'setup':180,'counts':{'rate':(7,8)},'unfinished':0}})

    def test_raw_delta_not_total(self):
        q='從人工班表改用成本優先，換線少花幾個小時?'
        self.assertIn('incorrect_comparison_basis',_requested_scope(q,['人工班表的換線時間為10.00小時'],self.pool))
        good=['以人工班表為基準，成本優先的換線時間較少，節省300分鐘（約5.00小時）。']
        self.assertIn('incorrect_denominator',_requested_scope(q,good+['相對增加約50.00%'],self.pool))
        self.assertEqual(_requested_scope(q,good+['相對節省約50.00%'],self.pool),[])

    def test_raw_gap_not_totals(self):
        q='成本優先和VIP優先的延遲工單，多出幾張?'
        self.assertIn('missing_or_wrong_count_gap',_requested_scope(q,['延遲3張與1張'],self.pool))
        self.assertIn('missing_or_wrong_count_gap',_requested_scope(q,['成本優先的延遲工單比VIP優先少2張'],self.pool))
        self.assertEqual(_requested_scope(q,['成本優先的延遲工單比VIP優先多2張'],self.pool),[])

    def test_raw_causal_method(self):
        q='把原因歸給減少換線，有依據嗎?'
        self.assertIn('missing_experiment',_requested_scope(q,['無法證實'],self.pool))
