"""Independent oracles use integer products and archived UI order records."""
import json
import random
import unittest
from dataclasses import replace
from pathlib import Path

from src.ui.decision_engine import (
    Candidate, analyze_sensitivity, decide, load_candidates, validate_adoption,
)

ROOT = Path(__file__).resolve().parents[1]
VIP, DELIVERY, COST, STABLE, BAL = "vip_first", "delivery_first", "cost_first", "stability_first", "balanced"
CHANGE = "change_min"
SAMPLE = Candidate("START", "static_42_360", "v1", VIP, "VIP", "a"*64,
                   10, 9, 2, 1, 1, 0, 0, 0, 30, 2.5)


class Rules(unittest.TestCase):
    def test_exact_boundary(self):
        self.assertEqual(decide([SAMPLE], {"overall_pct": 90})["feasible_count"], 1)

    def test_just_above(self):
        self.assertEqual(decide([SAMPLE], {"overall_pct": "90.00000001"})["feasible_count"], 0)

    def test_percent_not_ratio(self):
        self.assertEqual(decide([SAMPLE], {"overall_pct": .97})["feasible_count"], 1)

    def test_invalid_values(self):
        for x in (None, "", " ", True, False, "97%", "abc", float("nan"), float("inf"), -1, 101):
            with self.subTest(x=x):
                self.assertEqual(decide([SAMPLE], {"overall_pct": x})["decision_status"], "invalid_input")

    def test_typo(self):
        self.assertFalse(decide([SAMPLE], {"min": 0})["adoption_eligible"])

    def test_bad_objective(self):
        self.assertEqual(decide([SAMPLE], {}, "fixed")["decision_status"], "invalid_input")

    def test_empty(self):
        self.assertFalse(decide([], {})["adoption_eligible"])

    def test_zero_overall(self):
        c = replace(SAMPLE, total=0, on=0, a_total=0, a_on=0, late=0)
        self.assertIn(VIP, decide([c], {})["unknown_candidates"])

    def test_zero_a(self):
        c = replace(SAMPLE, a_total=0, a_on=0)
        self.assertEqual(decide([c], {"a_pct": 0})["unknown_candidates"], [VIP])
        self.assertTrue(decide([c], {})["feasible_count"])

    def test_unknown_objective(self):
        self.assertEqual(decide([SAMPLE], {}, "modified")["decision_status"], "incomplete")

    def test_contradiction(self):
        self.assertIn(VIP, decide([replace(SAMPLE, on=10)], {})["unknown_candidates"])

    def test_missing_field(self):
        self.assertEqual(decide([{}], {})["decision_status"], "invalid_input")

    def test_partial(self):
        x = decide([SAMPLE, replace(SAMPLE, strategy=BAL, on=None)], {}, CHANGE)
        self.assertEqual((x["feasible_count"], x["recommended_strategies"]), (1, []))

    def test_violation(self):
        self.assertEqual(decide([replace(SAMPLE, violations=1)], {})["rejection_reasons"][VIP], ["violations"])

    def test_duplicate(self):
        self.assertEqual(decide([SAMPLE]*2, {})["decision_status"], "invalid_input")

    def test_unknown_strategy(self):
        self.assertFalse(decide([replace(SAMPLE, strategy="manual")], {})["adoption_eligible"])

    def test_mixed_event(self):
        other = replace(SAMPLE, strategy=BAL, scenario="E03", run="E03_45_120")
        self.assertEqual(decide([SAMPLE, other], {})["decision_status"], "version_mismatch")

    def test_mixed_revision(self):
        other = replace(SAMPLE, strategy=BAL, revision="older")
        self.assertEqual(decide([SAMPLE, other], {})["decision_status"], "version_mismatch")

    def test_unfinished_optional(self):
        row = replace(SAMPLE, late=0, unfinished=1, missing_qty=5)
        self.assertTrue(decide([row], {})["feasible_count"])
        self.assertFalse(decide([row], {"require_full": True})["feasible_count"])

    def test_urgent_absent(self):
        self.assertEqual(decide([SAMPLE], {"require_urgent": True})["unknown_candidates"], [VIP])

    def test_compound_limits(self):
        c = replace(SAMPLE, urgent_on=True, modified=2)
        q = dict(require_urgent=True, max_modified=2, max_delay_h=2.5, max_late=1, max_change_min=30)
        self.assertTrue(decide([c], q)["feasible_count"])
        self.assertFalse(decide([c], dict(q, max_late=0))["feasible_count"])

    def test_no_single_relaxation(self):
        r = decide([SAMPLE], dict(overall_pct=99, a_pct=99))
        self.assertEqual(r["relaxation_suggestions"]["a_pct"]["status"], "no_verified_alternative")

    def test_non_mutating(self):
        q = {"overall_pct": 99}
        decide([SAMPLE], q)["constraints"].clear()
        self.assertEqual(q, {"overall_pct": 99})

    def test_determinism(self):
        self.assertEqual(decide([SAMPLE], {}), decide([SAMPLE], {}))

    def test_serialization(self):
        r = decide([SAMPLE], {"a_pct": 60}, CHANGE)
        self.assertEqual(r, json.loads(json.dumps(r, allow_nan=False)))


class Adoption(unittest.TestCase):
    def setUp(self):
        self.old = decide([SAMPLE], {})

    def test_unconfirmed(self):
        self.assertFalse(validate_adoption([SAMPLE], self.old, VIP, {})["download_eligible"])

    def test_confirmed(self):
        self.assertTrue(validate_adoption([SAMPLE], self.old, VIP, {}, confirmed_strategy=VIP)["download_eligible"])

    def test_wrong_strategy(self):
        self.assertFalse(validate_adoption([SAMPLE], self.old, BAL, {})["adoption_eligible"])

    def test_stale_source(self):
        self.assertFalse(validate_adoption([replace(SAMPLE, revision="v2")], self.old, VIP, {})["current_version"])

    def test_changed_schedule(self):
        rows = [replace(SAMPLE, schedule_sha="b"*64)]
        self.assertFalse(validate_adoption(rows, self.old, VIP, {}, confirmed_strategy=VIP)["download_eligible"])

    def test_changed_limits(self):
        r = validate_adoption([SAMPLE], self.old, VIP, {"overall_pct": 80}, confirmed_strategy=VIP)
        self.assertTrue(r["feasible"])
        self.assertFalse(r["download_eligible"])

    def test_forgery(self):
        q = {"overall_pct": 98}
        fake = dict(decide([SAMPLE], q), adoption_eligible=True, feasible_candidates=[VIP])
        self.assertFalse(validate_adoption([SAMPLE], fake, VIP, q)["adoption_eligible"])


class Official(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.start = load_candidates("START")
        cls.event = load_candidates("E03")

    def test_initial(self):
        self.assertEqual({c.strategy: (c.on, c.total, c.change_min) for c in self.start},
                         {VIP: (225,230,22545), BAL: (225,230,22545), DELIVERY: (224,230,20070),
                          COST: (171,230,10365), STABLE: (220,230,19575)})

    def test_compare(self):
        r = decide(self.start, {})
        self.assertEqual((r["feasible_count"], r["recommended_strategies"]), (5, []))

    def test_switches(self):
        for pct, n, winners, cost in [(95,4,[STABLE],19575), (97,3,[DELIVERY],20070),
                                      (97.5,2,[VIP,BAL],22545), (98,0,[],None)]:
            with self.subTest(pct=pct):
                r = decide(self.start, {"overall_pct": pct}, CHANGE)
                self.assertEqual((r["feasible_count"], r["recommended_strategies"], r["min_change_min"]),
                                 (n, winners, cost))

    def test_precision(self):
        for pct, count in [(97.82,2), (97.83,0)]:
            self.assertEqual(decide(self.start, {"overall_pct": pct})["feasible_count"], count)

    def test_hash_tie(self):
        self.assertIn([VIP, BAL], decide(self.start, {})["identical_schedules"])

    def test_delay(self):
        self.assertEqual(decide(self.start, {}, "delay_h")["recommended_strategies"], [VIP, BAL])

    def test_max_rate(self):
        self.assertEqual(decide(self.event, {}, "overall_pct")["recommended_strategies"], [DELIVERY, STABLE, BAL])

    def test_max_a(self):
        self.assertEqual(decide(self.event, {}, "a_pct")["recommended_strategies"], [VIP])

    def test_no_feasible(self):
        r = decide(self.event, dict(overall_pct=95, a_pct=85), CHANGE)
        self.assertFalse(r["adoption_eligible"])
        self.assertEqual(len(r["rejection_reasons"]), 5)
        self.assertEqual(r["constraint_gaps"][DELIVERY]["a_pct"], "15/19")

    def test_safe_relaxations(self):
        q = dict(overall_pct=95, a_pct=85)
        for key, item in decide(self.event, q)["relaxation_suggestions"].items():
            self.assertEqual(item["suggested_pct"], "93.10" if key == "overall_pct" else "84.21")
            r = decide(self.event, {**q, key: item["suggested_pct"]})
            self.assertEqual(r["feasible_candidates"], item["feasible_candidates"])

    def test_event_vip(self):
        r = decide(self.event, dict(overall_pct=93, a_pct=85), CHANGE)
        self.assertEqual(r["feasible_candidates"], [VIP])
        c = next(c for c in self.event if c.strategy == VIP)
        self.assertEqual((c.on,c.total,c.a_on,c.a_total,c.change_min,c.batches), (216,232,17,19,21465,602))

    def test_event_delivery(self):
        c = next(c for c in self.event if c.strategy == DELIVERY)
        self.assertEqual((c.on,c.total,c.a_on,c.a_total), (224,232,16,19))
        self.assertIn(DELIVERY, decide(self.event, {"a_pct":85})["rejected_candidates"])

    def test_teacher(self):
        k = json.loads((ROOT/"outputs/curing/vns_kpi.json").read_text(encoding="utf-8"))
        self.assertEqual(k["KPI"]["延遲總時數"], 190.1)
        for c in self.start:
            if c.strategy in (VIP, BAL):
                self.assertEqual((c.raw_delay_min, c.raw_delay_min/60, c.delay_h), (7566,126.1,126.2))

    def test_ui(self):
        js = (ROOT/"docs/demo-data.js").read_text(encoding="utf-8")
        ui = json.loads(js.split("window.M_FACTORY_DEMO = ")[1].strip().rstrip(";"))
        for rows, key in [(self.start,"enterprise"), (self.event,"enterpriseE03")]:
            for c in rows:
                item = next(i for i in ui[key]["strategies"] if i["id"] == c.strategy)
                self.assertEqual((item["fingerprint"],item["kpis"]["換線總分鐘"]), (c.schedule_sha,c.change_min))

    def test_a_sensitivity(self):
        bands = analyze_sensitivity(self.event, {"overall_pct":95}, "a_pct")
        self.assertEqual(bands[-1]["feasible_count"], 0)
        self.assertEqual(next(b["start_bp"] for b in bands if not b["feasible_count"]), 8422)


class Synthetic(unittest.TestCase):
    def test_brute_force(self):
        rng = random.Random(3501)
        for _ in range(250):
            rows = []
            for key in (VIP, DELIVERY, COST, STABLE, BAL):
                a = rng.randrange(5)
                n = a + rng.randrange(7)
                rows.append(replace(SAMPLE, strategy=key, on=n, late=10-n, a_on=a, a_total=4,
                                    change_min=rng.randrange(5), delay_h=rng.randrange(8)))
            p, q = rng.randrange(101), rng.randrange(101)
            ok = [r for r in rows if r.on*10 >= p and r.a_on*25 >= q]
            for obj, score in [(CHANGE,lambda r:r.change_min), ("delay_h",lambda r:r.delay_h),
                               ("overall_pct",lambda r:-r.on), ("a_pct",lambda r:-r.a_on)]:
                expected = [c.strategy for c in ok if all(score(c) <= score(d) for d in ok)]
                result = decide(rows, dict(overall_pct=p, a_pct=q), obj)
                self.assertEqual(result["recommended_strategies"], expected)
