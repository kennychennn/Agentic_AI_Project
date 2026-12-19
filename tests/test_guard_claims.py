"""Fix-2 regression cases. All values here are Synthetic Fixtures."""
import unittest
from dataclasses import replace
from unittest.mock import patch

from src.ui import decision_semantic_guard as g


class ClaimTest(unittest.TestCase):
    def setUp(self):
        rows = {k: g.record(n, 20, 4, 5, setup, 8, k, 'Synthetic Fixture')
                for k, n, setup in [('cost_first', 16, 38), ('vip_first', 15, 21),
                                    ('balanced', 16, 24)]}
        self.ev = g.Scope('SYN', rows, 'cost_first')

    def review(self, text):
        return g.validate_answer(text, self.ev, g.rank_facts(self.ev, ['cost_first']),
                                 g.plans_for(self.ev, ['cost_first']))

    def test_change_scope(self):
        for ok, text in [(True, '成本優先換線38分鐘，比平衡策略多14分鐘。'),
                         (False, '成本優先換線38分鐘，比平衡策略多17分鐘。'),
                         (False, '換線38分鐘是成本優先省下的時間。'),
                         (True, '成本優先換線至少38分鐘。')]:
            with self.subTest(text=text):
                self.assertEqual(self.review(text)['valid'], ok)

    def test_relative_and_points(self):
        for ok, amount in [(True, '提高5個百分點'), (True, '相對提高6.67%'), (False, '提高5%')]:
            with self.subTest(amount=amount):
                self.assertEqual(self.review('相較VIP優先，成本優先的準時率'+amount+'。')['valid'], ok)

    def test_tie_scope(self):
        self.assertFalse(self.review('成本優先的準時率唯一最高。')['valid'])
        self.assertTrue(self.review('成本優先與平衡策略並列最高準時率。')['valid'])
        self.assertFalse(self.review('成本優先準時率並不高於VIP優先。')['valid'])
        self.ev = replace(self.ev, complete=False)
        self.assertFalse(self.review('成本優先準時率最高。')['valid'])

    def test_assertion_boundary(self):
        self.assertFalse(self.review('也許可以降低換線，已經證明這是延遲的原因。')['valid'])
        self.assertTrue(self.review('無法證明換線縮短造成延遲。')['valid'])

    def test_decimal_ratio(self):
        with patch.object(g.ai, 'check_answer', wraps=g.ai.check_answer) as legacy:
            for x in ('16.0/20', '16/20.00', '１６／２０'):
                with self.subTest(x=x):
                    self.assertTrue(self.review('成本優先的準時率為'+x+'。')['valid'])
            self.assertEqual(legacy.call_count, 3)

    def test_untrusted_numeric_input(self):
        for x in ('16.1/20', '16/0', '16///20', 'NaN', 'Infinity', '9'*6000):
            with self.subTest(x=x[:20]):
                self.assertFalse(self.review('成本優先的準時率為'+x+'。')['valid'])
