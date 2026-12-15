"""Run with python -m unittest src.scheduling.curing.test_strategies."""
import json
from pathlib import Path
import unittest

from .preview import PreviewContext, preview_curing_schedule, recommend_previews
from .stability import STRATEGIES, priority


class StrategyTests(unittest.TestCase):
    def test_preferences(self):
        # missing, A missed, all missed, hours, molds, scrap kg, setup minutes
        a = (0, 0, 6, 10, 3, 30, 90)
        b = (0, 1, 2, 10, 2, 20, 60)
        for policy in STRATEGIES:
            with self.subTest(policy=policy):
                left = priority(a, 40, 10, policy)
                right = priority(b, 0, 0, policy)
                self.assertEqual(left < right, policy == "vip_first")
                self.assertLess(left, priority((1, 0, 0, 0, 0, 0, 0), 0, 0, policy))

    def test_only_strategy_is_model_controlled(self):
        ctx = PreviewContext(event="E03")
        self.assertEqual(preview_curing_schedule(ctx, strategy="vip_first", seed=5)["status"],
                         "invalid_strategy")
        self.assertEqual(preview_curing_schedule(ctx, strategy="balanced")["status"],
                         "missing_context")

    def test_comparison_requires_same_baseline(self):
        path = Path(__file__).with_name("agent_examples.json")
        rows = [pair["response"] for pair in json.loads(path.read_text(encoding="utf-8"))]
        self.assertEqual(recommend_previews(rows)["selected"]["vip_first"], "vip_first")
        rows[0]["base_sha256"] = "other"
        self.assertEqual(recommend_previews(rows)["status"], "invalid_context")
